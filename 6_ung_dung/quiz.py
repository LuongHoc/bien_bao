"""API bài tập: kiểm chứng theo cùng danh sách biển mà /api/bien cung cấp."""

import hashlib
import json
import math
import random
import re
import secrets
import sqlite3
from datetime import datetime, timezone
from uuid import UUID

from flask import Blueprint, current_app, jsonify, request, session

import database


class LoiBaiTap(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# Cấu hình chuẩn đề thi Full Test theo từng hạng GPLX (Luật TTATGTĐB 2024)
TU_PHUONG_TIEN = (
    "xe máy", "mô tô", "gắn máy", "ba bánh", "ô tô", "xe tải", "taxi",
    "khách", "xe buýt", "rơ-moóc", "sơ-mi", "máy kéo", "công nông",
    "xích lô", "xe lam", "vật nuôi", "người kéo", "chở hàng",
)

GPLX_CONFIG = (
    {"ma": "A", "ten": "A1, A", "ngan": "Mô tô", "tu": ("xe máy", "mô tô", "gắn máy"),
     "standard_questions": 25, "time_limit_minutes": 19},
    {"ma": "B1", "ten": "B1", "ngan": "Mô tô 3 bánh", "tu": ("xe máy", "mô tô", "gắn máy", "ba bánh"),
     "standard_questions": 25, "time_limit_minutes": 19},
    {"ma": "B", "ten": "B", "ngan": "Ô tô con", "tu": ("ô tô", "taxi"),
     "standard_questions": 30, "time_limit_minutes": 20},
    {"ma": "C", "ten": "C1, C", "ngan": "Ô tô tải", "tu": ("ô tô", "xe tải", "chở hàng"),
     "standard_questions": 35, "time_limit_minutes": 22},
    {"ma": "D", "ten": "D1, D2, D", "ngan": "Ô tô khách", "tu": ("ô tô", "khách", "xe buýt"),
     "standard_questions": 45, "time_limit_minutes": 26},
    {"ma": "E", "ten": "Hạng E", "ngan": "Kéo rơ-moóc", "tu": ("ô tô", "rơ-moóc", "sơ-mi"),
     "standard_questions": 45, "time_limit_minutes": 26},
)
MA_HANG_HOP_LE = {item["ma"] for item in GPLX_CONFIG}
GPLX_BY_MA = {item["ma"]: item for item in GPLX_CONFIG}

NHOM_ORDER = ("p", "w", "r", "i", "s")
TEN_NHOM = {
    "p": "Biển cấm",
    "w": "Biển nguy hiểm",
    "r": "Biển hiệu lệnh",
    "i": "Biển chỉ dẫn",
    "s": "Biển phụ",
}
SO_DE_CO_DINH_HANG = 8
SO_DE_CO_DINH_TONG_HOP = 10
SO_CAU_NHOM_CHUAN = 20
SO_CAU_TONG_HOP_CHUAN = 30
THOI_GIAN_TONG_HOP_PHUT = 20
TONG_HOP_GROUP_WEIGHTS = {"p": 7, "w": 8, "r": 6, "i": 7, "s": 2}


def ky_hieu_nhom(ma):
    c = (ma or "").split(".")[0].upper()
    if c in ("DP", "P"):
        return "p"
    if c == "W":
        return "w"
    if c == "R":
        return "r"
    if c in ("I", "IE"):
        return "i"
    if c == "S":
        return "s"
    return c.lower()


def _bien_hop_le(bien):
    return sorted(
        [b for b in bien if b.get("anh") and not b.get("can_kiem_tra") and not b.get("ma_cu")],
        key=lambda b: (b.get("ma") or ""),
    )


def _loc_bien_theo_hang(hop_le, ma_hang):
    cfg = GPLX_BY_MA.get(ma_hang)
    if not cfg:
        raise LoiBaiTap("Hạng giấy phép lái xe không hợp lệ.")
    out = []
    for b in hop_le:
        ten_lower = (b.get("ten") or "").lower()
        co = [w for w in TU_PHUONG_TIEN if w in ten_lower]
        if not co or any(w in cfg["tu"] for w in co):
            out.append(b)
    return out


def _seed_rng(seed_text):
    digest = hashlib.sha256(seed_text.encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def _thong_so_pham_vi(bien, quiz_type, scope):
    """Trả về thông số chuẩn (pool, fixed_count, question_count, full_minutes, scope_key, base_title)."""
    hop_le = _bien_hop_le(bien)
    if quiz_type == "hang":
        ma_hang = (scope or "B").strip()
        if ma_hang not in GPLX_BY_MA:
            raise LoiBaiTap("Hạng giấy phép lái xe không hợp lệ.")
        cfg = GPLX_BY_MA[ma_hang]
        pool = _loc_bien_theo_hang(hop_le, ma_hang)
        q_count = min(cfg["standard_questions"], len(pool))
        base_title = "Hạng E" if ma_hang == "E" else f"Hạng {cfg['ten']}"
        return {
            "quiz_type": "hang",
            "scope": ma_hang,
            "scope_label": base_title,
            "base_title": base_title,
            "pool": pool,
            "available_questions": len(pool),
            "question_count": q_count,
            "fixed_set_count": SO_DE_CO_DINH_HANG,
            "full_test_minutes": cfg["time_limit_minutes"],
            "full_test_seconds": cfg["time_limit_minutes"] * 60,
        }
    if quiz_type == "nhom":
        ma_nhom = (scope or "p").strip().lower()
        if ma_nhom not in TEN_NHOM:
            raise LoiBaiTap("Nhóm biển báo không hợp lệ.")
        pool = [b for b in hop_le if ky_hieu_nhom(b.get("ma")) == ma_nhom]
        q_count = min(SO_CAU_NHOM_CHUAN, len(pool))
        fixed_count = max(2, min(5, math.ceil(len(pool) / SO_CAU_NHOM_CHUAN))) if pool else 0
        full_minutes = 15 if q_count >= SO_CAU_NHOM_CHUAN else max(5, round(q_count * 45 / 60)) if q_count else 5
        ten_nhom = TEN_NHOM[ma_nhom]
        return {
            "quiz_type": "nhom",
            "scope": ma_nhom,
            "scope_label": ten_nhom,
            "base_title": f"Nhóm {ten_nhom.lower()}",
            "pool": pool,
            "available_questions": len(pool),
            "question_count": q_count,
            "fixed_set_count": fixed_count,
            "full_test_minutes": full_minutes,
            "full_test_seconds": full_minutes * 60,
        }
    if quiz_type == "tong-hop":
        q_count = min(SO_CAU_TONG_HOP_CHUAN, len(hop_le))
        return {
            "quiz_type": "tong-hop",
            "scope": "all",
            "scope_label": "Tổng hợp mọi nhóm biển",
            "base_title": "Tổng hợp",
            "pool": hop_le,
            "available_questions": len(hop_le),
            "question_count": q_count,
            "fixed_set_count": SO_DE_CO_DINH_TONG_HOP,
            "full_test_minutes": THOI_GIAN_TONG_HOP_PHUT,
            "full_test_seconds": THOI_GIAN_TONG_HOP_PHUT * 60,
        }
    raise LoiBaiTap("Loại bài tập không được hỗ trợ để tạo đề.")


def thong_tin_bo_de(bien, quiz_type, scope=None, completed_map=None):
    """Trả về danh sách đề cố định + đề ngẫu nhiên cùng trạng thái đã làm của người dùng."""
    completed_map = completed_map or {}
    spec = _thong_so_pham_vi(bien, quiz_type, scope)
    sets = []
    for idx in range(1, spec["fixed_set_count"] + 1):
        set_id = f"de-{idx}"
        code = f"{spec['quiz_type']}:{spec['scope']}:{set_id}"
        done = completed_map.get(code)
        sets.append({
            "set_id": set_id,
            "exam_set_code": code,
            "label": f"Đề {idx}",
            "is_random": False,
            "question_count": spec["question_count"],
            "completed": bool(done),
            "attempt_count": done["count"] if done else 0,
            "best_accuracy": done["best_accuracy"] if done else None,
        })
    rand_code = f"{spec['quiz_type']}:{spec['scope']}:random"
    rand_done = completed_map.get(rand_code)
    sets.append({
        "set_id": "random",
        "exam_set_code": rand_code,
        "label": "Đề ngẫu nhiên",
        "is_random": True,
        "question_count": spec["question_count"],
        "completed": bool(rand_done),
        "attempt_count": rand_done["count"] if rand_done else 0,
        "best_accuracy": rand_done["best_accuracy"] if rand_done else None,
    })
    return {
        "quiz_type": spec["quiz_type"],
        "scope": spec["scope"],
        "scope_label": spec["scope_label"],
        "base_title": spec["base_title"],
        "available_questions": spec["available_questions"],
        "question_count": spec["question_count"],
        "fixed_set_count": spec["fixed_set_count"],
        "full_test_minutes": spec["full_test_minutes"],
        "full_test_seconds": spec["full_test_seconds"],
        "sets": sets,
    }


def _chon_vong_tron(pool, q_count, set_index, seed_key):
    """Lấy q_count biển không lặp trong 1 đề, phân bổ vòng tròn hạn chế trùng lặp giữa các đề liên tiếp."""
    n = len(pool)
    if n == 0 or q_count <= 0:
        return []
    if q_count >= n:
        items = list(pool)
        _seed_rng(f"{seed_key}:de-{set_index}").shuffle(items)
        return items
    shuffled = list(pool)
    _seed_rng(f"{seed_key}:pool").shuffle(shuffled)
    start = ((set_index - 1) * q_count) % n
    selected = []
    seen = set()
    pos = start
    while len(selected) < q_count and len(seen) < n:
        item = shuffled[pos % n]
        ma = item["ma"]
        if ma not in seen:
            seen.add(ma)
            selected.append(item)
        pos += 1
    return selected


def _chon_tong_hop_can_bang(hop_le, q_count, set_index, is_random=False, rng=None):
    """Phân bổ đều cả 5 nhóm biển báo (p, w, r, i, s) cho đề Tổng hợp."""
    by_group = {g: [] for g in NHOM_ORDER}
    for b in hop_le:
        g = ky_hieu_nhom(b.get("ma"))
        if g in by_group:
            by_group[g].append(b)

    selected = []
    seen_codes = set()
    total_weight = sum(TONG_HOP_GROUP_WEIGHTS.values())
    for g in NHOM_ORDER:
        grp_pool = by_group[g]
        if not grp_pool:
            continue
        quota = max(1, round(q_count * TONG_HOP_GROUP_WEIGHTS[g] / total_weight))
        quota = min(quota, len(grp_pool), q_count - len(selected))
        if quota <= 0:
            continue
        if is_random:
            picked = rng.sample(grp_pool, quota)
        else:
            picked = _chon_vong_tron(grp_pool, quota, set_index, f"bienbao-v1:tong-hop:{g}")
        for b in picked:
            if b["ma"] not in seen_codes:
                seen_codes.add(b["ma"])
                selected.append(b)

    # Bù nếu làm tròn thiếu câu (hoặc cắt nếu dư)
    if len(selected) < q_count:
        remaining = [b for b in hop_le if b["ma"] not in seen_codes]
        if is_random:
            rng.shuffle(remaining)
        else:
            _seed_rng(f"bienbao-v1:tong-hop:extra:de-{set_index}").shuffle(remaining)
        selected.extend(remaining[: q_count - len(selected)])
    selected = selected[:q_count]

    if is_random:
        rng.shuffle(selected)
    else:
        _seed_rng(f"bienbao-v1:tong-hop:order:de-{set_index}").shuffle(selected)
    return selected


def _tao_cau_hoi_tu_danh_sach(selected_signs, all_valid_signs, rng):
    """Tạo danh sách câu hỏi trộn kết hợp linh hoạt (nhin-anh / doc-ten) và 4 phương án."""
    n = len(selected_signs)
    if n == 0:
        return []
    # Trộn cân bằng 50/50 hai dạng câu hỏi
    kinds = ["nhin-anh" if i % 2 == 0 else "doc-ten" for i in range(n)]
    rng.shuffle(kinds)

    by_group = {}
    for b in all_valid_signs:
        by_group.setdefault(ky_hieu_nhom(b.get("ma")), []).append(b)

    questions = []
    for sign, kieu in zip(selected_signs, kinds):
        grp = ky_hieu_nhom(sign.get("ma"))
        same_grp = [x for x in by_group.get(grp, []) if x["ma"] != sign["ma"]]
        other_grp = [x for x in all_valid_signs if ky_hieu_nhom(x.get("ma")) != grp]
        rng.shuffle(same_grp)
        rng.shuffle(other_grp)
        distractors = []
        used_names = {sign.get("ten")}
        for cand in same_grp + other_grp:
            if len(distractors) == 3:
                break
            if cand.get("ten") not in used_names:
                used_names.add(cand.get("ten"))
                distractors.append(cand)
        options = [sign, *distractors]
        rng.shuffle(options)
        questions.append({
            "kieu": kieu,
            "dap_an": sign,
            "lua_chon": options,
        })
    return questions


def sinh_de_thi(bien, quiz_type, scope, set_id):
    """Sinh đề cố định (deterministic) hoặc đề ngẫu nhiên (random) cho 3 dạng bài tập."""
    spec = _thong_so_pham_vi(bien, quiz_type, scope)
    pool = spec["pool"]
    q_count = spec["question_count"]
    if q_count <= 0:
        raise LoiBaiTap("Không đủ biển báo hợp lệ để tạo đề thi.")

    set_id = (set_id or "de-1").strip().lower()
    is_random = set_id == "random"
    set_index = None
    if not is_random:
        m = re.fullmatch(r"de-(\d+)", set_id)
        if not m:
            raise LoiBaiTap("Mã đề không hợp lệ.")
        set_index = int(m.group(1))
        if not 1 <= set_index <= spec["fixed_set_count"]:
            raise LoiBaiTap(f"Đề {set_index} vượt quá số đề hiện có ({spec['fixed_set_count']} đề).")

    exam_set_code = f"{spec['quiz_type']}:{spec['scope']}:{set_id}"
    set_label = "Đề ngẫu nhiên" if is_random else f"Đề {set_index}"
    quiz_title = f"{spec['base_title']} – {set_label}"
    hop_le = _bien_hop_le(bien)

    if is_random:
        rng = secrets.SystemRandom()
        if spec["quiz_type"] == "tong-hop":
            selected = _chon_tong_hop_can_bang(hop_le, q_count, 0, is_random=True, rng=rng)
        else:
            selected = rng.sample(pool, q_count)
            rng.shuffle(selected)
    else:
        if spec["quiz_type"] == "tong-hop":
            selected = _chon_tong_hop_can_bang(hop_le, q_count, set_index, is_random=False)
        else:
            selected = _chon_vong_tron(
                pool, q_count, set_index, f"bienbao-v1:{spec['quiz_type']}:{spec['scope']}"
            )
            # Xáo thứ tự câu hỏi riêng theo mã đề cố định (deterministic)
            _seed_rng(f"bienbao-v1:order:{exam_set_code}").shuffle(selected)
        rng = _seed_rng(f"bienbao-v1:questions:{exam_set_code}")

    questions = _tao_cau_hoi_tu_danh_sach(selected, hop_le, rng)
    return {
        "quiz_type": spec["quiz_type"],
        "scope": spec["scope"],
        "scope_label": spec["scope_label"],
        "set_id": set_id,
        "set_label": set_label,
        "exam_set_code": exam_set_code,
        "quiz_title": quiz_title,
        "is_random": is_random,
        "question_count": len(questions),
        "available_questions": spec["available_questions"],
        "full_test_minutes": spec["full_test_minutes"],
        "full_test_seconds": spec["full_test_seconds"],
        "bank_version": phien_ban_ngan_hang(bien),
        "questions": questions,
    }


def thong_tin_gplx(bien):
    """Tính số lượng biển hợp lệ thực tế và thông số Full Test cho từng hạng GPLX."""
    hop_le = [b for b in bien if b.get("anh") and not b.get("can_kiem_tra") and not b.get("ma_cu")]
    ket_qua = []
    for cfg in GPLX_CONFIG:
        available = 0
        for b in hop_le:
            ten_lower = (b.get("ten") or "").lower()
            co = [w for w in TU_PHUONG_TIEN if w in ten_lower]
            if not co or any(w in cfg["tu"] for w in co):
                available += 1
        full_count = min(cfg["standard_questions"], available)
        ket_qua.append({
            "ma": cfg["ma"],
            "ten": cfg["ten"],
            "ngan": cfg["ngan"],
            "available_questions": available,
            "standard_questions": cfg["standard_questions"],
            "full_test_questions": full_count,
            "time_limit_minutes": cfg["time_limit_minutes"],
            "time_limit_seconds": cfg["time_limit_minutes"] * 60,
        })
    return ket_qua


def phien_ban_ngan_hang(bien):
    raw = json.dumps(bien, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def du_lieu_nop(payload):
    """Chỉ nhận thông tin lần làm thực tế; bỏ qua điểm/đáp án chuẩn giả mạo."""
    if not isinstance(payload, dict):
        raise LoiBaiTap("Bài nộp phải là đối tượng JSON.")
    required = ("submission_id", "quiz_type", "quiz_title", "bank_version",
                "started_at", "submitted_at", "questions")
    if any(key not in payload for key in required):
        raise LoiBaiTap("Bài nộp thiếu thông tin bắt buộc.")
    data = {key: payload[key] for key in required}
    try:
        if str(UUID(data["submission_id"])) != data["submission_id"]:
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise LoiBaiTap("Mã lần nộp không hợp lệ.") from None
    if data["quiz_type"] not in ("nhom", "hang", "tong-hop", "on-sai", "bien-don", "lam-lai-sai"):
        raise LoiBaiTap("Loại bài tập không được hỗ trợ.")
    if (not isinstance(data["quiz_title"], str) or not 1 <= len(data["quiz_title"]) <= 200
            or not data["quiz_title"].strip()):
        raise LoiBaiTap("Tên bài tập không hợp lệ.")
    try:
        data["quiz_title"].encode("utf-8")
    except UnicodeEncodeError:
        raise LoiBaiTap("Tên bài tập chứa ký tự Unicode không hợp lệ.") from None
    if not isinstance(data["bank_version"], str) or not re.fullmatch(r"[0-9a-f]{64}", data["bank_version"]):
        raise LoiBaiTap("Phiên bản dữ liệu biển báo không hợp lệ.")
    for field in ("started_at", "submitted_at"):
        if type(data[field]) is not int:
            raise LoiBaiTap("Thời điểm làm bài phải là số nguyên mili giây Unix.")
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    if not 946684800000 <= data["started_at"] <= data["submitted_at"] <= now_ms + 300000:
        raise LoiBaiTap("Thời điểm bắt đầu hoặc nộp bài không hợp lệ.")

    source_attempt_id = payload.get("source_attempt_id")
    attempt_mode = payload.get("attempt_mode", "retry_wrong" if source_attempt_id is not None else "standard")
    if attempt_mode not in ("standard", "retry_wrong"):
        raise LoiBaiTap("Chế độ bài làm không hợp lệ.")
    if attempt_mode == "retry_wrong":
        if type(source_attempt_id) is not int or source_attempt_id <= 0:
            raise LoiBaiTap("Mã bài làm gốc không hợp lệ.")
        data["source_attempt_id"] = source_attempt_id
        data["attempt_mode"] = "retry_wrong"
    elif source_attempt_id is not None:
        raise LoiBaiTap("Thông tin liên kết bài gốc không hợp lệ.")

    exam_mode = payload.get("exam_mode", "practice")
    if exam_mode not in ("practice", "full_test"):
        raise LoiBaiTap("Chế độ luyện tập / Full Test không hợp lệ.")
    if attempt_mode == "retry_wrong":
        exam_mode = "practice"
    data["exam_mode"] = exam_mode

    time_limit_seconds = payload.get("time_limit_seconds")
    if time_limit_seconds in (None, 0):
        time_limit_seconds = None
    elif type(time_limit_seconds) is not int or not 1 <= time_limit_seconds <= 10800:
        raise LoiBaiTap("Giới hạn thời gian không hợp lệ.")
    if exam_mode == "full_test" and time_limit_seconds is None:
        raise LoiBaiTap("Chế độ Làm Full Test bắt buộc phải có giới hạn thời gian.")
    data["time_limit_seconds"] = time_limit_seconds

    license_class = payload.get("license_class")
    if license_class in (None, ""):
        license_class = None
    elif not isinstance(license_class, str) or license_class not in MA_HANG_HOP_LE:
        raise LoiBaiTap("Hạng giấy phép lái xe không hợp lệ.")
    data["license_class"] = license_class

    exam_set_code = payload.get("exam_set_code")
    if exam_set_code in (None, ""):
        exam_set_code = None
    elif not isinstance(exam_set_code, str) or not re.fullmatch(r"[a-zA-Z0-9:_-]{1,80}", exam_set_code.strip()):
        raise LoiBaiTap("Mã đề thi không hợp lệ.")
    else:
        exam_set_code = exam_set_code.strip()
    data["exam_set_code"] = exam_set_code

    questions = data["questions"]
    if not isinstance(questions, list) or not 1 <= len(questions) <= 100:
        raise LoiBaiTap("Bài làm phải có từ 1 đến 100 câu hỏi.")
    normalized = []
    if attempt_mode == "retry_wrong" and all(
        isinstance(q, dict) and "source_question_order" in q and "question_id" not in q
        for q in questions
    ):
        seen_orders = set()
        for question in questions:
            fields = ("source_question_order", "selected_answer", "marked_for_review")
            if any(key not in question for key in fields):
                raise LoiBaiTap("Thông tin câu hỏi làm lại không đầy đủ.")
            src_order = question["source_question_order"]
            if type(src_order) is not int or not 1 <= src_order <= 100:
                raise LoiBaiTap("Thứ tự câu hỏi gốc không hợp lệ.")
            if src_order in seen_orders:
                raise LoiBaiTap("Câu hỏi gốc bị lặp lại trong cùng bài làm lại.")
            seen_orders.add(src_order)
            selected = question["selected_answer"]
            if selected is not None and (type(selected) is not int or not 0 <= selected < 4):
                raise LoiBaiTap("Đáp án đã chọn không hợp lệ.")
            if type(question["marked_for_review"]) is not bool:
                raise LoiBaiTap("Trạng thái đánh dấu phải là true hoặc false.")
            normalized.append({
                "source_question_order": src_order,
                "selected_answer": selected,
                "marked_for_review": question["marked_for_review"],
            })
    else:
        seen = set()
        for question in questions:
            fields = ("question_id", "option_codes", "selected_answer", "marked_for_review")
            if not isinstance(question, dict) or any(key not in question for key in fields):
                raise LoiBaiTap("Thông tin câu hỏi không đầy đủ.")
            item = {key: question[key] for key in fields}
            qid = item["question_id"]
            if not isinstance(qid, str) or not re.fullmatch(r"(nhin-anh|doc-ten):[^:\s]{1,40}", qid):
                raise LoiBaiTap("Mã hoặc dạng câu hỏi không hợp lệ.")
            if qid.split(":", 1)[1] in seen:
                raise LoiBaiTap("Một biển bị lặp lại trong cùng bài làm.")
            seen.add(qid.split(":", 1)[1])
            options = item["option_codes"]
            if (not isinstance(options, list) or not 1 <= len(options) <= 4
                    or any(not isinstance(code, str) or not 1 <= len(code) <= 40 for code in options)
                    or len(set(options)) != len(options)):
                raise LoiBaiTap("Danh sách lựa chọn không hợp lệ.")
            selected = item["selected_answer"]
            if selected is not None and (type(selected) is not int or not 0 <= selected < len(options)):
                raise LoiBaiTap("Đáp án đã chọn không hợp lệ.")
            if type(item["marked_for_review"]) is not bool:
                raise LoiBaiTap("Trạng thái đánh dấu phải là true hoặc false.")
            normalized.append(item)
    data["questions"] = normalized
    digest = hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=True,
                                       separators=(",", ":")).encode("utf-8")).hexdigest()
    return data, digest


def cham_bai(data, bien, source_detail=None):
    def utc(ms):
        return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    # Chấm điểm lượt làm lại trực tiếp từ toàn bộ dữ liệu chuẩn đã lưu trong SQLite (không lộ đáp án qua client)
    if source_detail is not None and all("source_question_order" in q for q in data["questions"]):
        source_answers = source_detail["answers"]
        if not source_answers:
            raise LoiBaiTap("Bài làm gốc không có câu hỏi để làm lại.", 400)
        src_by_order = {a["question_order"]: a for a in source_answers}
        submitted_orders = [item["source_question_order"] for item in data["questions"]]
        if len(submitted_orders) != len(src_by_order) or set(submitted_orders) != set(src_by_order.keys()):
            raise LoiBaiTap("Danh sách câu hỏi làm lại không khớp với toàn bộ câu hỏi của bài làm gốc.", 400)

        answers = []
        for order, item in enumerate(data["questions"], 1):
            src_ans = src_by_order[item["source_question_order"]]
            opts_snap = src_ans["options_snapshot"]
            selected = item["selected_answer"]
            if selected is not None and not (0 <= selected < len(opts_snap)):
                raise LoiBaiTap("Đáp án đã chọn vượt quá số phương án của câu hỏi.", 400)
            correct = src_ans["correct_answer"]
            status = "skipped" if selected is None else "correct" if selected == correct else "incorrect"
            answers.append({
                "question_order": order,
                "question_id": src_ans["question_id"],
                "sign_code": src_ans["sign_code"],
                "question_snapshot": src_ans["question_snapshot"],
                "options_snapshot": opts_snap,
                "selected_answer": selected,
                "correct_answer": correct,
                "status": status,
                "marked_for_review": item["marked_for_review"],
                "previous_status": src_ans["status"],
                "source_question_order": src_ans["question_order"],
            })

        correct_count = sum(a["status"] == "correct" for a in answers)
        skipped_count = sum(a["status"] == "skipped" for a in answers)
        return {
            "quiz_type": data["quiz_type"],
            "quiz_title": data["quiz_title"],
            "answers": answers,
            "correct_count": correct_count,
            "skipped_count": skipped_count,
            "incorrect_count": len(answers) - correct_count - skipped_count,
            "score": 100 * correct_count / len(answers),
            "started_at": utc(data["started_at"]),
            "finished_at": utc(data["submitted_at"]),
            "duration_seconds": (data["submitted_at"] - data["started_at"] + 500) // 1000,
            "source_attempt_id": data.get("source_attempt_id"),
            "attempt_mode": "retry_wrong",
            "exam_mode": "practice",
            "time_limit_seconds": None,
            "license_class": source_detail["attempt"].get("license_class"),
            "exam_set_code": source_detail["attempt"].get("exam_set_code"),
        }

    if data["bank_version"] != phien_ban_ngan_hang(bien):
        raise LoiBaiTap("Dữ liệu biển báo đã thay đổi. Bài này chưa thể lưu; hãy tải lại dữ liệu để làm bài mới.", 409)
    theo_ma = {sign["ma"]: sign for sign in bien}
    wrong_by_qid = {}
    if source_detail is not None:
        source_answers = source_detail["answers"]
        if not source_answers:
            raise LoiBaiTap("Bài làm gốc không có câu hỏi để làm lại.", 400)
        wrong_by_qid = {a["question_id"]: a for a in source_answers}
        submitted_qids = [item["question_id"] for item in data["questions"]]
        if len(submitted_qids) != len(wrong_by_qid) or set(submitted_qids) != set(wrong_by_qid.keys()):
            raise LoiBaiTap("Danh sách câu hỏi làm lại không khớp với toàn bộ câu hỏi của bài làm gốc.", 400)

    answers = []
    for order, item in enumerate(data["questions"], 1):
        kind, code = item["question_id"].split(":", 1)
        src_ans = wrong_by_qid.get(item["question_id"])
        src_opts_by_code = {o["ma"]: o for o in src_ans["options_snapshot"]} if src_ans else {}

        sign = theo_ma.get(code) or (src_ans["question_snapshot"].get("dap_an") if src_ans else None)
        options = [theo_ma.get(value) or src_opts_by_code.get(value) for value in item["option_codes"]]
        if sign is None or not sign.get("anh") or any(value is None or not value.get("anh") for value in options):
            raise LoiBaiTap("Câu hỏi chứa mã biển không tồn tại hoặc chưa có ảnh.")
        if code not in item["option_codes"] or len({value["ten"] for value in options}) != len(options):
            raise LoiBaiTap("Các lựa chọn không chứa đáp án chuẩn hoặc bị trùng nội dung.")
        correct = item["option_codes"].index(code)
        selected = item["selected_answer"]
        status = "skipped" if selected is None else "correct" if selected == correct else "incorrect"
        prompt = (src_ans["question_snapshot"].get("noi_dung") if src_ans else None) or (
            "Biển báo này có ý nghĩa gì?" if kind == "nhin-anh" else f'Biển nào có ý nghĩa “{sign["ten"]}”?'
        )
        answers.append({
            "question_order": order,
            "question_id": item["question_id"],
            "sign_code": code,
            "question_snapshot": {"kieu": kind, "noi_dung": prompt, "dap_an": sign},
            "options_snapshot": options,
            "selected_answer": selected,
            "correct_answer": correct,
            "status": status,
            "marked_for_review": item["marked_for_review"],
            "previous_status": src_ans["status"] if src_ans else None,
            "source_question_order": src_ans["question_order"] if src_ans else None,
        })
    correct_count = sum(answer["status"] == "correct" for answer in answers)
    skipped_count = sum(answer["status"] == "skipped" for answer in answers)

    return {
        "quiz_type": data["quiz_type"],
        "quiz_title": data["quiz_title"],
        "answers": answers,
        "correct_count": correct_count,
        "skipped_count": skipped_count,
        "incorrect_count": len(answers) - correct_count - skipped_count,
        "score": 100 * correct_count / len(answers),
        "started_at": utc(data["started_at"]),
        "finished_at": utc(data["submitted_at"]),
        "duration_seconds": (data["submitted_at"] - data["started_at"] + 500) // 1000,
        "source_attempt_id": data.get("source_attempt_id"),
        "attempt_mode": data.get("attempt_mode", "standard"),
        "exam_mode": data.get("exam_mode", "practice"),
        "time_limit_seconds": data.get("time_limit_seconds"),
        "license_class": data.get("license_class"),
        "exam_set_code": data.get("exam_set_code"),
    }


def _an_dap_an_ket_qua(result):
    """Ẩn hoàn toàn đáp án đúng, mã biển và giải thích đối với lượt làm lại câu sai."""
    sanitized_answers = []
    for ans in result["answers"]:
        q_snap = ans.get("question_snapshot") or {}
        kieu = q_snap.get("kieu", "nhin-anh")
        dap_an = q_snap.get("dap_an") or {}
        scode = ans.get("sign_code") or ""
        group_code = "p" if scode.startswith("DP") else (scode[0].lower() if scode else "other")
        sanitized_answers.append({
            "question_order": ans["question_order"],
            "group_code": group_code,
            "status": ans["status"],
            "selected_answer": ans["selected_answer"],
            "marked_for_review": ans["marked_for_review"],
            "previous_status": ans.get("previous_status"),
            "source_question_order": ans.get("source_question_order"),
            "question_snapshot": {
                "kieu": kieu,
                "noi_dung": q_snap.get("noi_dung", ""),
                "anh_cau_hoi": dap_an.get("anh") if kieu == "nhin-anh" else None,
            },
            "options_snapshot": [
                {"ten": o.get("ten")} if kieu == "nhin-anh" else {"anh": o.get("anh")}
                for o in (ans.get("options_snapshot") or [])
            ],
        })
    return {"attempt": result["attempt"], "answers": sanitized_answers, "answers_hidden": True}


def cau_hinh_bai_tap(app, lay_danh_sach_bien):
    bp = Blueprint("quiz", __name__, url_prefix="/api/quiz")

    @bp.errorhandler(LoiBaiTap)
    def loi_du_lieu(error):
        return jsonify({"loi": str(error)}), error.status

    @bp.after_request
    def khong_cache(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    def nguoi_dung():
        user_id = session.get("user_id")
        if type(user_id) is not int:
            raise LoiBaiTap("Bạn cần đăng nhập tài khoản để lưu hoặc xem lịch sử học tập.", 401)
        user = database.lay_nguoi_dung(user_id)
        if user is None or user.get("status") not in (None, "active"):
            raise LoiBaiTap("Bạn cần đăng nhập tài khoản đang hoạt động để lưu hoặc xem lịch sử học tập.", 401)
        return user_id

    @bp.get("/gplx-config")
    def cau_hinh_gplx():
        bien = lay_danh_sach_bien()
        return jsonify({
            "classes": thong_tin_gplx(bien),
            "practice_time_options_minutes": [5, 10, 15, 20, 30],
        })

    @bp.get("/sets")
    def danh_sach_bo_de():
        bien = lay_danh_sach_bien()
        quiz_type = (request.args.get("quiz_type") or "hang").strip()
        scope = request.args.get("scope")
        user_id = session.get("user_id")
        completed_map = database.danh_sach_de_da_lam(user_id) if type(user_id) is int else {}
        return jsonify(thong_tin_bo_de(bien, quiz_type, scope=scope, completed_map=completed_map))

    @bp.post("/generate")
    def tao_de_thi():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            raise LoiBaiTap("Dữ liệu yêu cầu tạo đề không hợp lệ.")
        quiz_type = (payload.get("quiz_type") or "").strip()
        scope = payload.get("scope")
        set_id = (payload.get("set_id") or "de-1").strip()
        bien = lay_danh_sach_bien()
        return jsonify(sinh_de_thi(bien, quiz_type, scope, set_id))

    @bp.post("/submit")
    def nop_bai():
        user_id = nguoi_dung()
        token, expected = request.headers.get("X-CSRF-Token", ""), session.get("csrf_token")
        if not isinstance(expected, str) or not expected or not secrets.compare_digest(token.encode(), expected.encode()):
            raise LoiBaiTap("Phiên đăng nhập hoặc CSRF không hợp lệ. Hãy kiểm tra đăng nhập rồi thử lại.", 403)
        if request.content_length is not None and request.content_length > 256 * 1024:
            raise LoiBaiTap("Bài nộp vượt quá dung lượng cho phép.", 413)
        data, digest = du_lieu_nop(request.get_json(silent=True))
        try:
            old = database.tim_bai_nop(user_id, data["submission_id"])
            if old:
                if old["request_hash"] != digest:
                    raise database.MaNopDaDuocSuDung()
                attempt_id, created = old["id"], False
            else:
                source_detail = None
                if data.get("attempt_mode") == "retry_wrong":
                    source_detail = database.chi_tiet_bai_lam(user_id, data["source_attempt_id"])
                    if source_detail is None:
                        raise LoiBaiTap("Không tìm thấy bài làm gốc hoặc bạn không có quyền truy cập.", 404)
                bai = cham_bai(data, lay_danh_sach_bien(), source_detail=source_detail)
                attempt_id, created = database.luu_bai_lam(user_id, data["submission_id"], digest, bai)
            result = database.chi_tiet_bai_lam(user_id, attempt_id)
        except database.MaNopDaDuocSuDung:
            raise LoiBaiTap("Mã lần nộp đã được dùng với nội dung khác.", 409) from None
        except sqlite3.Error:
            current_app.logger.exception("Khong luu duoc bai tap SQLite")
            raise LoiBaiTap("Chưa lưu được kết quả. Bạn có thể thử lưu lại cùng bài nộp.", 500) from None
        if data.get("attempt_mode") == "retry_wrong":
            result = _an_dap_an_ket_qua(result)
        return jsonify({"da_luu": True, "lap_lai": not created, **result}), 201 if created else 200

    @bp.get("/history")
    def lich_su():
        user_id = nguoi_dung()
        try:
            limit = int(request.args.get("limit", "20"))
            offset = int(request.args.get("offset", "0"))
        except ValueError:
            raise LoiBaiTap("Tham số phân trang không hợp lệ.") from None
        if not 1 <= limit <= 100 or offset < 0 or offset > 2147483647:
            raise LoiBaiTap("limit phải từ 1 đến 100; offset phải là số nguyên không âm hợp lệ.")
        quiz_type = request.args.get("quiz_type") or None
        if quiz_type and quiz_type not in ("nhom", "hang", "tong-hop", "on-sai", "bien-don", "lam-lai-sai"):
            raise LoiBaiTap("Loại bài tập lọc không hợp lệ.")
        attempt_mode = request.args.get("attempt_mode") or None
        if attempt_mode and attempt_mode not in ("standard", "retry_wrong"):
            raise LoiBaiTap("Chế độ lọc không hợp lệ.")
        exam_mode = request.args.get("exam_mode") or None
        if exam_mode and exam_mode not in ("practice", "full_test"):
            raise LoiBaiTap("Chế độ làm bài lọc không hợp lệ.")
        return jsonify(database.lich_su_bai_lam(
            user_id, limit, offset, quiz_type=quiz_type,
            attempt_mode=attempt_mode, exam_mode=exam_mode
        ))

    @bp.get("/history/<int:attempt_id>")
    def chi_tiet(attempt_id):
        user_id = nguoi_dung()
        if attempt_id > 9223372036854775807:
            raise LoiBaiTap("Không tìm thấy bài làm.", 404)
        result = database.chi_tiet_bai_lam(user_id, attempt_id)
        if result is None:
            raise LoiBaiTap("Không tìm thấy bài làm.", 404)
        hide_solutions = (
            request.args.get("reveal") == "0"
            or result["attempt"].get("attempt_mode") == "retry_wrong"
        )
        if hide_solutions:
            return jsonify(_an_dap_an_ket_qua(result))
        return jsonify(result)

    @bp.get("/history/<int:attempt_id>/retry-wrong")
    def lay_de_lam_lai(attempt_id):
        user_id = nguoi_dung()
        if attempt_id > 9223372036854775807:
            raise LoiBaiTap("Không tìm thấy bài làm.", 404)
        retry_data = database.de_lam_lai_cau_sai(user_id, attempt_id)
        if retry_data is None:
            raise LoiBaiTap("Không tìm thấy bài làm.", 404)
        if not retry_data["questions"]:
            raise LoiBaiTap("Bài làm gốc không có câu hỏi để làm lại.", 400)
        retry_data["bank_version"] = phien_ban_ngan_hang(lay_danh_sach_bien())
        return jsonify(retry_data)

    app.register_blueprint(bp)
