# -*- coding: utf-8 -*-
"""
test_learning_history_upgrade.py - Bộ kiểm thử tự động toàn diện cho chức năng
Lịch sử học tập, Đáp án bài làm 2 cột rút gọn (Study4-style) và Chế độ Làm lại
toàn bộ câu hỏi kèm màu trạng thái lần trước (Xanh / Đỏ / Xám).

Tất cả kiểm thử ghi đều chạy trên SQLite tạm độc lập (không ghi dữ liệu giả vào users.db thật).
"""

import copy
import json
import os
import sqlite3
import sys
import threading
import time
from uuid import uuid4

import pytest
from flask import Flask, jsonify, send_from_directory
from werkzeug.serving import WSGIRequestHandler, make_server

GOC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if GOC not in sys.path:
    sys.path.insert(0, GOC)

import auth
import database
import learning
import quiz
import security


def _load_real_signs(limit=24):
    """Đọc 24 biển báo thật từ thu_vien_bien.json có ảnh tồn tại trong static/bien_chuan."""
    tv_path = os.path.join(GOC, "du_lieu", "thu_vien_bien.json")
    bien_chuan_dir = os.path.join(GOC, "static", "bien_chuan")
    raw = json.load(open(tv_path, encoding="utf-8"))
    result = []
    seen_ten = set()
    for b in raw:
        ma = b["ma"]
        ten = b.get("ten", "").strip()
        if not ten or ten in seen_ten:
            continue
        fname = ma.replace("(", "_").replace(")", "").replace(",", "_") + ".png"
        if not os.path.isfile(os.path.join(bien_chuan_dir, fname)):
            continue
        seen_ten.add(ten)
        result.append({
            "ma": ma,
            "ten": ten,
            "nhom": b.get("nhom", "Biển báo cấm"),
            "anh": f"/bien_chuan/{fname}",
            "y_nghia": b.get("y_nghia") or f"Ý nghĩa biển {ma}: {ten}",
            "ghi_chu": b.get("ghi_chu") or "",
            "can_kiem_tra": False,
            "ma_cu": False,
        })
        if len(result) >= limit:
            break
    assert len(result) >= 24
    return result


REAL_SIGNS = _load_real_signs(24)


@pytest.fixture()
def env_setup(tmp_path, monkeypatch):
    """Tạo môi trường Flask + SQLite tạm thời tách biệt hoàn toàn với users.db thật."""
    db_path = str(tmp_path / "test_history_v3.db")
    monkeypatch.setattr(database, "THU_MUC_DB", str(tmp_path))
    monkeypatch.setattr(database, "DUONG_DAN_DB", db_path)
    database.khoi_tao_db(db_path)

    test_app = Flask(
        __name__,
        static_folder=os.path.join(GOC, "static"),
        static_url_path="",
    )
    test_app.config.update(
        TESTING=True,
        SECRET_KEY="test-secret-history-v3-key",
    )
    auth.cau_hinh_dang_nhap(test_app)
    quiz.cau_hinh_bai_tap(test_app, lambda: copy.deepcopy(REAL_SIGNS))
    learning.cau_hinh_thong_ke(test_app, lambda: copy.deepcopy(REAL_SIGNS))

    pwd_hash = security.bam_mat_khau("MatKhauAnToan123!")
    u1_id = database.dang_ky_tai_khoan("Học Viên Một", "hocvien1", pwd_hash)
    u2_id = database.dang_ky_tai_khoan("Học Viên Hai", "hocvien2", pwd_hash)

    bank_ver = quiz.phien_ban_ngan_hang(REAL_SIGNS)
    return {
        "app": test_app,
        "db_path": db_path,
        "u1_id": u1_id,
        "u2_id": u2_id,
        "bank_version": bank_ver,
    }


def _login(client, username, password="MatKhauAnToan123!"):
    res = client.post("/api/auth/login", json={"tai_khoan": username, "mat_khau": password})
    assert res.status_code == 200
    return res.get_json()["csrf_token"]


def _build_20_questions_9_right_11_wrong():
    """Tạo đúng đề 20 câu: 9 câu đúng (index 0..8), 11 câu sai (index 9..19), 0 câu bỏ qua."""
    questions = []
    for i in range(20):
        target = REAL_SIGNS[i]
        distractors = [REAL_SIGNS[(i + offset) % 24] for offset in (1, 2, 3)]
        opts = [target["ma"], distractors[0]["ma"], distractors[1]["ma"], distractors[2]["ma"]]
        # Câu 1..9 đúng (chọn 0 == target), Câu 10..20 sai (chọn 1 != target)
        selected = 0 if i < 9 else 1
        kind = "nhin-anh" if i % 2 == 0 else "doc-ten"
        questions.append({
            "question_id": f"{kind}:{target['ma']}",
            "option_codes": opts,
            "selected_answer": selected,
            "marked_for_review": (i == 9),
        })
    return questions


def _make_payload(bank_version, questions, quiz_type="tong-hop", quiz_title="Luyện tập tổng hợp 20 câu", **extra):
    now_ms = int(time.time() * 1000)
    data = {
        "submission_id": str(uuid4()),
        "quiz_type": quiz_type,
        "quiz_title": quiz_title,
        "bank_version": bank_version,
        "started_at": now_ms - 65000,
        "submitted_at": now_ms,
        "questions": questions,
    }
    data.update(extra)
    return data


def test_01_lam_lai_du_20_cau_kem_trang_thai_lan_truoc_va_khong_lo_dap_an(env_setup):
    """Kiểm thử API backend cho bài 20 câu (9 đúng, 11 sai, 0 bỏ qua):
    - GET /retry-wrong trả đủ 20 câu theo đúng thứ tự 1..20 (không lọc còn 11 câu).
    - 9 câu mang previous_status='correct', 11 câu mang previous_status='incorrect'.
    - Tuyệt đối không lộ correct_answer, question_id, mã biển đáp án hay giải thích y_nghia.
    - Nộp bài làm lại lưu thành lượt mới độc lập, bài gốc vẫn giữ nguyên 9 đúng / 11 sai.
    """
    client = env_setup["app"].test_client()
    csrf = _login(client, "hocvien1")

    orig_payload = _make_payload(env_setup["bank_version"], _build_20_questions_9_right_11_wrong())
    res_orig = client.post("/api/quiz/submit", json=orig_payload, headers={"X-CSRF-Token": csrf})
    assert res_orig.status_code == 201
    orig_att = res_orig.get_json()["attempt"]
    assert orig_att["question_count"] == 20
    assert orig_att["correct_count"] == 9
    assert orig_att["incorrect_count"] == 11
    assert orig_att["skipped_count"] == 0
    assert orig_att["accuracy_percent"] == 45.0

    # Gọi API làm lại -> phải trả đủ 20 câu
    res_retry = client.get(f"/api/quiz/history/{orig_att['id']}/retry-wrong")
    assert res_retry.status_code == 200
    retry_data = res_retry.get_json()
    assert retry_data["question_count"] == 20
    assert retry_data["wrong_count"] == 11
    assert len(retry_data["questions"]) == 20

    prev_statuses = [q["previous_status"] for q in retry_data["questions"]]
    assert prev_statuses.count("correct") == 9
    assert prev_statuses.count("incorrect") == 11
    assert prev_statuses.count("skipped") == 0
    assert [q["source_question_order"] for q in retry_data["questions"]] == list(range(1, 21))

    # Kiểm tra ZERO answer leak trên API JSON
    for q in retry_data["questions"]:
        assert "correct_answer" not in q
        assert "selected_answer" not in q
        assert "question_id" not in q
        for opt in q["options"]:
            assert "ma" not in opt
            assert "y_nghia" not in opt

    # Học viên làm lại cả 20 câu: chọn đúng 15 câu (0..14), sai 3 câu (15..17), bỏ qua 2 câu (18..19)
    retry_submit_questions = [
        {
            "source_question_order": q["source_question_order"],
            "selected_answer": 0 if idx < 15 else (2 if idx < 18 else None),
            "marked_for_review": False,
        }
        for idx, q in enumerate(retry_data["questions"])
    ]
    retry_payload = _make_payload(
        retry_data["bank_version"],
        retry_submit_questions,
        quiz_type="lam-lai-sai",
        quiz_title="Làm lại: Luyện tập tổng hợp 20 câu",
        source_attempt_id=orig_att["id"],
        attempt_mode="retry_wrong",
    )
    res_sub = client.post("/api/quiz/submit", json=retry_payload, headers={"X-CSRF-Token": csrf})
    assert res_sub.status_code == 201
    sub_data = res_sub.get_json()
    assert sub_data["answers_hidden"] is True
    new_att = sub_data["attempt"]
    assert new_att["id"] != orig_att["id"]
    assert new_att["source_attempt_id"] == orig_att["id"]
    assert new_att["attempt_mode"] == "retry_wrong"
    assert new_att["question_count"] == 20
    assert new_att["correct_count"] == 15
    assert new_att["incorrect_count"] == 3
    assert new_att["skipped_count"] == 2
    assert [a["previous_status"] for a in sub_data["answers"]].count("correct") == 9
    assert [a["previous_status"] for a in sub_data["answers"]].count("incorrect") == 11
    for a in sub_data["answers"]:
        assert "correct_answer" not in a
        assert "question_id" not in a

    # Xác nhận bài gốc không bị thay đổi hay ghi đè
    orig_after = client.get(f"/api/quiz/history/{orig_att['id']}").get_json()["attempt"]
    assert orig_after["correct_count"] == 9
    assert orig_after["incorrect_count"] == 11
    assert orig_after["skipped_count"] == 0

    # Có thể tiếp tục làm lại lần 2 từ lượt làm lại vừa nộp (hiển thị 15 xanh, 3 đỏ, 2 xám)
    res_retry2 = client.get(f"/api/quiz/history/{new_att['id']}/retry-wrong")
    assert res_retry2.status_code == 200
    r2_statuses = [q["previous_status"] for q in res_retry2.get_json()["questions"]]
    assert r2_statuses.count("correct") == 15
    assert r2_statuses.count("incorrect") == 3
    assert r2_statuses.count("skipped") == 2


def test_02_phan_tach_tai_khoan_va_dang_nhap_lai(env_setup):
    """Hai tài khoản khác nhau không thể xem lịch sử hoặc làm lại bài của nhau."""
    c1 = env_setup["app"].test_client()
    csrf1 = _login(c1, "hocvien1")
    res = c1.post(
        "/api/quiz/submit",
        json=_make_payload(env_setup["bank_version"], _build_20_questions_9_right_11_wrong()),
        headers={"X-CSRF-Token": csrf1},
    )
    att_id = res.get_json()["attempt"]["id"]

    c2 = env_setup["app"].test_client()
    _login(c2, "hocvien2")
    assert c2.get("/api/quiz/history").get_json()["total"] == 0
    assert c2.get(f"/api/quiz/history/{att_id}").status_code == 404
    assert c2.get(f"/api/quiz/history/{att_id}/retry-wrong").status_code == 404


def test_03_giao_dien_trinh_duyet_20_cau_va_dap_an_2_cot_desktop_mobile(env_setup):
    """Kiểm thử E2E thực tế trên Chrome/Edge headless cho đủ 11 yêu cầu kiểm thử Lần 3."""
    cdp_dir = r"D:\nhandang\_luu_tru_du_an\tests"
    if cdp_dir not in sys.path:
        sys.path.append(cdp_dir)
    import chrome_cdp

    if not chrome_cdp.find_chrome():
        pytest.skip("Không tìm thấy Chrome/Edge để chạy kiểm thử trình duyệt.")

    app_inst = env_setup["app"]
    static_dir = os.path.join(GOC, "static")

    @app_inst.get("/app")
    def _serve_app():
        return send_from_directory(static_dir, "index.html")

    @app_inst.get("/api/bien")
    def _serve_bien():
        return jsonify({
            "bien": REAL_SIGNS,
            "nhom": list(dict.fromkeys(b["nhom"] for b in REAL_SIGNS)),
            "nguong": 0.5,
            "quiz_bank_version": env_setup["bank_version"],
        })

    @app_inst.get("/api/anh_nen")
    def _serve_anh_nen():
        return jsonify([])

    # Tạo bài gốc 20 câu (9 đúng, 11 sai, 0 bỏ qua)
    seed_client = app_inst.test_client()
    csrf = _login(seed_client, "hocvien1")
    seed_res = seed_client.post(
        "/api/quiz/submit",
        json=_make_payload(env_setup["bank_version"], _build_20_questions_9_right_11_wrong()),
        headers={"X-CSRF-Token": csrf},
    )
    assert seed_res.status_code == 201
    orig_id = seed_res.get_json()["attempt"]["id"]

    class _QuietHandler(WSGIRequestHandler):
        def log_request(self, *args, **kwargs):
            pass

    server = make_server("127.0.0.1", 0, app_inst, threaded=True, request_handler=_QuietHandler)
    port = server.server_port
    threading.Thread(target=server.serve_forever, daemon=True).start()

    browser = chrome_cdp.Chrome()
    try:
        # 1. Desktop (1366x860): Đăng nhập và mở trang Chi tiết kết quả bài 20 câu
        browser.call("Emulation.setDeviceMetricsOverride", {"width": 1366, "height": 860, "deviceScaleFactor": 1, "mobile": False})
        browser.call("Page.navigate", {"url": f"http://127.0.0.1:{port}/login"})
        browser.wait("Boolean(document.getElementById('login-email'))")
        browser.evaluate(f"""
            (async () => {{
                await fetch('/api/auth/login', {{
                    method: 'POST',
                    headers: {{'Content-Type': 'application/json'}},
                    body: JSON.stringify({{tai_khoan: 'hocvien1', mat_khau: 'MatKhauAnToan123!'}})
                }});
                location.href = '/app#/lich-su/{orig_id}';
            }})()
        """)
        browser.wait("document.querySelectorAll('.ls-cmp-item').length === 20")

        # 9) Kiểm tra Đáp án bài làm chia thành ĐÚNG 2 CỘT song song trên máy tính & mặc định thu gọn toàn bộ
        cols_info = browser.evaluate("""
            (() => {
                const wrap = document.querySelector('.ls-cmp-columns');
                const cols = document.querySelectorAll('.ls-cmp-col');
                const r0 = cols[0].getBoundingClientRect();
                const r1 = cols[1].getBoundingClientRect();
                return {
                    colCount: cols.length,
                    leftItems: cols[0].querySelectorAll('.ls-cmp-item').length,
                    rightItems: cols[1].querySelectorAll('.ls-cmp-item').length,
                    sideBySide: r1.left > r0.right - 5 && Math.abs(r0.top - r1.top) < 5,
                    expandedInitially: document.querySelectorAll('.ls-acc-detail-panel').length
                };
            })()
        """)
        assert cols_info["colCount"] == 2
        assert cols_info["leftItems"] == 10
        assert cols_info["rightItems"] == 10
        assert cols_info["sideBySide"] is True
        assert cols_info["expandedInitially"] == 0

        # 10) Nhấn [Chi tiết] ở Câu 2 -> Chỉ mở đúng Câu 2, các câu khác vẫn đóng; nhấn Thu gọn -> đóng lại
        browser.evaluate("document.querySelector('[data-toggle-detail=\"2\"]').click()")
        browser.wait("document.querySelectorAll('.ls-acc-detail-panel').length === 1")
        assert browser.evaluate("Boolean(document.getElementById('ls-cmp-detail-2'))") is True
        assert browser.evaluate("document.querySelector('[data-toggle-detail=\"2\"]').textContent.trim()") == "Thu gọn"
        browser.evaluate("document.querySelector('[data-toggle-detail=\"2\"]').click()")
        browser.wait("document.querySelectorAll('.ls-acc-detail-panel').length === 0")

        # Kiểm tra bộ lọc Đúng (9) / Sai (11)
        browser.evaluate("document.querySelector('[data-cmp-filter=\"incorrect\"]').click()")
        browser.wait("document.querySelectorAll('.ls-cmp-item').length === 11")
        browser.evaluate("document.querySelector('[data-cmp-filter=\"correct\"]').click()")
        browser.wait("document.querySelectorAll('.ls-cmp-item').length === 9")
        browser.evaluate("document.querySelector('[data-cmp-filter=\"all\"]').click()")
        browser.wait("document.querySelectorAll('.ls-cmp-item').length === 20")

        # 1-5) Nhấn nút Làm lại -> Vào màn hình Làm lại đủ 20 câu (9 xanh, 11 đỏ, 0 đáp án điền sẵn, 0 đáp án đúng lộ)
        browser.evaluate("document.getElementById('ls-btn-retry-wrong').click()")
        browser.wait("document.querySelectorAll('.ls-retry-q-card').length === 20")

        retry_ui = browser.evaluate("""
            (() => ({
                cardCount: document.querySelectorAll('.ls-retry-q-card').length,
                navCount: document.querySelectorAll('.ls-retry-nav-btn').length,
                navGreen: document.querySelectorAll('.ls-retry-nav-btn.prev-correct').length,
                navRed: document.querySelectorAll('.ls-retry-nav-btn.prev-incorrect').length,
                preFilled: document.querySelectorAll('.phuong-an button.da-chon').length,
                leakedCorrect: document.querySelectorAll('.ls-opt-correct, .ls-explanation-box').length
            }))()
        """)
        assert retry_ui == {
            "cardCount": 20,
            "navCount": 20,
            "navGreen": 9,
            "navRed": 11,
            "preFilled": 0,
            "leakedCorrect": 0,
        }

        # 6-7) Trả lời lại cả 20 câu và nộp bài
        browser.evaluate("""
            for (let i = 0; i < 20; i++) {
                document.querySelector(`[data-retry-q="${i}"][data-retry-opt="0"]`).click();
            }
        """)
        browser.wait("document.querySelectorAll('.ls-retry-nav-btn.has-new-answer').length === 20")
        browser.evaluate("document.getElementById('ls-retry-submit').click()")

        # Tự động chuyển tới trang kết quả lượt làm lại mới (20/20 đúng, không lộ đáp án/giải thích)
        browser.wait(f"location.hash.startsWith('#/lich-su/') && location.hash !== '#/lich-su/{orig_id}/lam-lai' && document.querySelectorAll('.ls-cmp-item').length === 20")
        new_correct_text = browser.evaluate("document.querySelector('.ls-stat-card.ok .ls-stat-val')?.textContent || ''")
        assert "20" in new_correct_text

        # 11) Kiểm tra giao diện Điện thoại (390x844): 1 cột gọn, không tràn ngang, 0 lỗi JS
        browser.call("Emulation.setDeviceMetricsOverride", {"width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True})
        browser.evaluate(f"location.hash = '#/lich-su/{orig_id}'")
        browser.wait("document.querySelectorAll('.ls-cmp-item').length === 20")
        mobile_check = browser.evaluate("""
            (() => {
                const cols = document.querySelectorAll('.ls-cmp-col');
                const r0 = cols[0].getBoundingClientRect();
                const r1 = cols[1].getBoundingClientRect();
                return {
                    stackedOneCol: r1.top >= r0.bottom - 2,
                    noOverflow: document.documentElement.scrollWidth <= window.innerWidth + 2
                };
            })()
        """)
        assert mobile_check["stackedOneCol"] is True
        assert mobile_check["noOverflow"] is True
        assert browser.errors == []
    finally:
        browser.close()
        server.shutdown()
        server.server_close()


def test_04_bao_ton_du_lieu_lich_su_cu_trong_users_db_that():
    """Kiểm tra chỉ đọc trên users.db thật: Schema v9 và dữ liệu cũ nguyên vẹn."""
    real_db = os.path.join(GOC, "instance", "users.db")
    assert os.path.isfile(real_db)
    conn = sqlite3.connect(f"file:{real_db}?mode=ro", uri=True)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] >= 9
        assert conn.execute("SELECT COUNT(*) FROM quiz_attempts").fetchone()[0] >= 4
    finally:
        conn.close()
