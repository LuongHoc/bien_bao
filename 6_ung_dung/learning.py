"""API thống kê chỉ đọc, theo tài khoản trong Flask Session."""

import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

from flask import Blueprint, current_app, g, jsonify, request, session

import database


# Cùng cách kyHieu/TEN_LOAI trong app.js: DP thuộc nhóm p, R.E thuộc r.
_NHOM_BIEN = {"p": "Biển cấm", "w": "Biển nguy hiểm", "r": "Biển hiệu lệnh",
              "i": "Biển chỉ dẫn", "s": "Biển phụ", "other": "Khác"}
_CHUA_DONG_BO = "Tiến độ đã học hiện lưu trong localStorage; chưa có chức năng đồng bộ tiến độ sang SQLite."


def _utc(value):
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _tien_do(user_id, bien):
    # Không suy ra đã học từ câu đúng hoặc sign_review_stats.
    theo_ma = {item["ma"]: item for item in bien}
    recorded = {row["sign_code"]: row["is_learned"] for row in database.tien_do_da_luu(user_id)}
    groups = {code: {"group_code": code, "group_name": name, "total_signs": 0,
                     "learned_signs": None, "learned_percent": None,
                     "recorded_progress_rows": 0, "recorded_learned_signs": 0}
              for code, name in _NHOM_BIEN.items()}
    for ma in theo_ma:
        code = "p" if ma.startswith("DP") else ma[0].lower()
        group = groups.get(code, groups["other"])
        group["total_signs"] += 1
        group["recorded_progress_rows"] += int(ma in recorded)
        group["recorded_learned_signs"] += int(recorded.get(ma) == 1)
    result_groups = [group for code, group in groups.items() if code != "other" or group["total_signs"]]
    return {"source": "sqlite", "sync_status": "not_synced", "sync_supported": False,
            "message": _CHUA_DONG_BO, "total_signs": len(theo_ma),
            "learned_signs": None, "learned_percent": None,
            "recorded_progress_rows": sum(group["recorded_progress_rows"] for group in result_groups),
            "recorded_learned_signs": sum(group["recorded_learned_signs"] for group in result_groups),
            "unmapped_progress_rows": sum(ma not in theo_ma for ma in recorded), "groups": result_groups}


def cau_hinh_thong_ke(app, lay_danh_sach_bien):
    bp = Blueprint("learning", __name__, url_prefix="/api/learning")

    @bp.before_request
    def yeu_cau_dang_nhap():
        user_id = session.get("user_id")
        if type(user_id) is not int:
            return jsonify({"loi": "Bạn cần đăng nhập tài khoản để xem thống kê học tập."}), 401
        user = database.lay_nguoi_dung(user_id)
        if user is None or user.get("status") not in (None, "active"):
            return jsonify({"loi": "Bạn cần đăng nhập tài khoản đang hoạt động để xem thống kê học tập."}), 401
        g.learning_user_id = user_id

    @bp.after_request
    def khong_cache(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    @bp.errorhandler(sqlite3.Error)
    def loi_doc_db(error):
        current_app.logger.exception("Khong doc duoc thong ke hoc tap SQLite")
        return jsonify({"loi": "Chưa đọc được thống kê học tập. Hãy thử lại sau."}), 500

    @bp.get("/overview")
    def tong_quan():
        data = database.thong_ke_tong_quan(g.learning_user_id)
        return jsonify({"source": "sqlite", **data, "learned_signs": None,
                        "progress_sync_status": "not_synced"})

    @bp.get("/trend")
    def tien_bo():
        period = request.args.get("period", "30d")
        if period not in ("7d", "30d", "90d", "all"):
            return jsonify({"loi": "period phải là 7d, 30d, 90d hoặc all."}), 400
        now = datetime.now(timezone.utc)
        days_map = {"7d": 7, "30d": 30, "90d": 90}
        start = None if period == "all" else _utc(now - timedelta(days=days_map[period]))
        end = None if period == "all" else _utc(now)
        attempts = database.thong_ke_tien_bo(g.learning_user_id, start, end)
        return jsonify({"source": "sqlite", "period": period, "timezone": "UTC",
                        "range_start": start, "range_end": end, "attempts": attempts})

    @bp.get("/dashboard")
    def bang_thong_ke():
        period = request.args.get("period", "30d")
        if period not in ("7d", "30d", "90d", "all"):
            return jsonify({"loi": "Khoảng thời gian phải là 7d, 30d, 90d hoặc all."}), 400
        quiz_type = (request.args.get("quiz_type") or "").strip() or None
        if quiz_type and quiz_type not in ("hang", "nhom", "tong-hop", "on-sai", "bien-don", "lam-lai-sai"):
            return jsonify({"loi": "Loại bài tập lọc không hợp lệ."}), 400
        exam_mode = (request.args.get("exam_mode") or "").strip() or None
        if exam_mode and exam_mode not in ("practice", "full_test"):
            return jsonify({"loi": "Chế độ làm bài lọc không hợp lệ."}), 400

        now = datetime.now(timezone.utc)
        days_map = {"7d": 7, "30d": 30, "90d": 90}
        start = None if period == "all" else _utc(now - timedelta(days=days_map[period]))
        end = None if period == "all" else _utc(now)

        data = database.thong_ke_dashboard(
            g.learning_user_id,
            bat_dau=start,
            ket_thuc=end,
            quiz_type=quiz_type,
            exam_mode=exam_mode,
        )
        return jsonify({
            "source": "sqlite",
            "period": period,
            "quiz_type": quiz_type or "",
            "exam_mode": exam_mode or "",
            "range_start": start,
            "range_end": end,
            **data,
        })

    @bp.get("/goal")
    def lay_muc_tieu():
        return jsonify({"goal": database.lay_muc_tieu_hoc_tap(g.learning_user_id)})

    @bp.post("/goal")
    def luu_muc_tieu():
        token, expected = request.headers.get("X-CSRF-Token", ""), session.get("csrf_token")
        if not isinstance(expected, str) or not expected or not secrets.compare_digest(token.encode(), expected.encode()):
            return jsonify({"loi": "Phiên đăng nhập hoặc CSRF không hợp lệ. Vui lòng tải lại trang."}), 403
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"loi": "Dữ liệu mục tiêu không hợp lệ."}), 400

        goal_type = payload.get("goal_type", "accuracy")
        if goal_type not in ("accuracy", "score"):
            return jsonify({"loi": "Loại mục tiêu phải là 'accuracy' hoặc 'score'."}), 400

        target_accuracy = None
        target_score = None
        if goal_type == "accuracy":
            try:
                val = float(payload.get("target_accuracy"))
            except (TypeError, ValueError):
                return jsonify({"loi": "Độ chính xác mục tiêu phải là số từ 1 đến 100."}), 400
            if not (1.0 <= val <= 100.0):
                return jsonify({"loi": "Độ chính xác mục tiêu phải nằm trong khoảng 1% đến 100%."}), 400
            target_accuracy = round(val, 1)
        else:
            try:
                val = float(payload.get("target_score"))
            except (TypeError, ValueError):
                return jsonify({"loi": "Điểm mục tiêu phải là số từ 0.5 đến 10."}), 400
            if not (0.5 <= val <= 10.0):
                return jsonify({"loi": "Điểm mục tiêu phải nằm trong khoảng 0.5 đến 10."}), 400
            target_score = round(val, 1)

        note = payload.get("note")
        if note is not None:
            if not isinstance(note, str) or len(note) > 200:
                return jsonify({"loi": "Ghi chú mục tiêu tối đa 200 ký tự."}), 400
            note = note.strip() or None

        goal = database.luu_muc_tieu_hoc_tap(
            g.learning_user_id,
            goal_type=goal_type,
            target_accuracy=target_accuracy,
            target_score=target_score,
            note=note,
        )
        return jsonify({"da_luu": True, "goal": goal}), 200

    @bp.get("/mistakes")
    def loi_sai():
        return jsonify({"source": "sqlite.quiz_answers", **database.thong_ke_loi_sai(g.learning_user_id)})

    @bp.get("/progress")
    def tien_do():
        return jsonify(_tien_do(g.learning_user_id, lay_danh_sach_bien()))

    app.register_blueprint(bp)
