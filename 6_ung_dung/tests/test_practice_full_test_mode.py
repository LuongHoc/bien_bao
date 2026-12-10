"""Kiểm thử nâng cấp chức năng Bài tập: Chế độ Luyện tập (tùy chỉnh thời gian) & Làm Full Test."""

import os
import sqlite3
import sys
import threading
import time
import uuid
from datetime import datetime, timezone

import pytest
from werkzeug.serving import WSGIRequestHandler, make_server

APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

ARCHIVE_TESTS_DIR = r"D:\nhandang\_luu_tru_du_an\tests"
if os.path.isdir(ARCHIVE_TESTS_DIR) and ARCHIVE_TESTS_DIR not in sys.path:
    sys.path.insert(0, ARCHIVE_TESTS_DIR)

import app as flask_app_module
import database
import quiz
import security


def _create_and_login(client, username, password="UserPass123!"):
    pwd_hash = security.bam_mat_khau(password)
    uid = database.dang_ky_tai_khoan(f"Hoc Vien {username}", username, pwd_hash)
    login = client.post("/api/auth/login", json={"tai_khoan": username, "mat_khau": password})
    assert login.status_code == 200, login.get_json()
    return uid, login.get_json()["csrf_token"]


def _build_questions(signs, count):
    qs = []
    for i in range(count):
        target = signs[i]
        distractors = [s for s in signs if s["ma"] != target["ma"] and s["ten"] != target["ten"]][:3]
        opts = [target["ma"]] + [d["ma"] for d in distractors]
        qs.append({
            "question_id": f"nhin-anh:{target['ma']}",
            "option_codes": opts,
            "selected_answer": 0 if i % 2 == 0 else 1,
            "marked_for_review": False,
        })
    return qs


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    db_path = str(tmp_path / "test_exam_mode.db")
    monkeypatch.setattr(database, "THU_MUC_DB", str(tmp_path))
    monkeypatch.setattr(database, "DUONG_DAN_DB", db_path)
    database.khoi_tao_db(db_path)

    app = flask_app_module.app
    app.config["TESTING"] = True
    return app, db_path


def test_01_api_gplx_config_va_nop_bai_practice_full_test(isolated_env):
    app, _ = isolated_env
    client = app.test_client()

    # 1. API cấu hình GPLX trả đủ 6 hạng với dữ liệu biển thực tế
    cfg_res = client.get("/api/quiz/gplx-config")
    assert cfg_res.status_code == 200
    cfg = cfg_res.get_json()
    by_ma = {c["ma"]: c for c in cfg["classes"]}
    assert set(by_ma.keys()) == {"A", "B1", "B", "C", "D", "E"}
    assert by_ma["A"]["full_test_questions"] == 25 and by_ma["A"]["time_limit_minutes"] == 19
    assert by_ma["B1"]["full_test_questions"] == 25 and by_ma["B1"]["time_limit_minutes"] == 19
    assert by_ma["B"]["full_test_questions"] == 30 and by_ma["B"]["time_limit_minutes"] == 20
    assert by_ma["C"]["full_test_questions"] == 40 and by_ma["C"]["time_limit_minutes"] == 22
    assert by_ma["D"]["full_test_questions"] == 45 and by_ma["D"]["time_limit_minutes"] == 26
    assert by_ma["E"]["full_test_questions"] == 45 and by_ma["E"]["time_limit_minutes"] == 26
    for c in cfg["classes"]:
        assert c["available_questions"] >= c["full_test_questions"] > 0

    _, csrf = _create_and_login(client, "hv_mode_01")
    bien = flask_app_module.danh_sach_bien()
    valid_signs = [b for b in bien if b.get("anh") and not b.get("can_kiem_tra") and not b.get("ma_cu")]
    bank_ver = quiz.phien_ban_ngan_hang(bien)
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

    # 2. Nộp bài Luyện tập không giới hạn thời gian
    p1 = client.post(
        "/api/quiz/submit",
        headers={"X-CSRF-Token": csrf},
        json={
            "submission_id": str(uuid.uuid4()),
            "quiz_type": "hang",
            "quiz_title": "Hạng B",
            "bank_version": bank_ver,
            "started_at": now_ms - 45000,
            "submitted_at": now_ms,
            "exam_mode": "practice",
            "time_limit_seconds": None,
            "license_class": "B",
            "questions": _build_questions(valid_signs, 5),
        },
    )
    assert p1.status_code == 201, p1.get_json()
    a1 = p1.get_json()["attempt"]
    assert a1["exam_mode"] == "practice"
    assert a1["time_limit_seconds"] is None
    assert a1["license_class"] == "B"

    # 3. Nộp bài Luyện tập có giới hạn 10 phút
    p2 = client.post(
        "/api/quiz/submit",
        headers={"X-CSRF-Token": csrf},
        json={
            "submission_id": str(uuid.uuid4()),
            "quiz_type": "hang",
            "quiz_title": "Hạng A1, A",
            "bank_version": bank_ver,
            "started_at": now_ms - 120000,
            "submitted_at": now_ms,
            "exam_mode": "practice",
            "time_limit_seconds": 600,
            "license_class": "A",
            "questions": _build_questions(valid_signs, 5),
        },
    )
    assert p2.status_code == 201, p2.get_json()
    a2 = p2.get_json()["attempt"]
    assert a2["exam_mode"] == "practice"
    assert a2["time_limit_seconds"] == 600
    assert a2["license_class"] == "A"

    # 4. Nộp Full Test thiếu time_limit_seconds phải bị từ chối 400
    bad_ft = client.post(
        "/api/quiz/submit",
        headers={"X-CSRF-Token": csrf},
        json={
            "submission_id": str(uuid.uuid4()),
            "quiz_type": "hang",
            "quiz_title": "Hạng B – Full Test",
            "bank_version": bank_ver,
            "started_at": now_ms - 120000,
            "submitted_at": now_ms,
            "exam_mode": "full_test",
            "time_limit_seconds": None,
            "license_class": "B",
            "questions": _build_questions(valid_signs, 30),
        },
    )
    assert bad_ft.status_code == 400

    # 5. Nộp Full Test hợp lệ (Hạng B, 30 câu, 20 phút)
    ft = client.post(
        "/api/quiz/submit",
        headers={"X-CSRF-Token": csrf},
        json={
            "submission_id": str(uuid.uuid4()),
            "quiz_type": "hang",
            "quiz_title": "Hạng B – Full Test",
            "bank_version": bank_ver,
            "started_at": now_ms - 300000,
            "submitted_at": now_ms,
            "exam_mode": "full_test",
            "time_limit_seconds": 1200,
            "license_class": "B",
            "questions": _build_questions(valid_signs, 30),
        },
    )
    assert ft.status_code == 201, ft.get_json()
    aft = ft.get_json()["attempt"]
    assert aft["exam_mode"] == "full_test"
    assert aft["time_limit_seconds"] == 1200
    assert aft["license_class"] == "B"
    assert aft["question_count"] == 30

    # 6. Lọc lịch sử theo exam_mode
    h_ft = client.get("/api/quiz/history?exam_mode=full_test").get_json()
    assert h_ft["total"] == 1 and h_ft["attempts"][0]["id"] == aft["id"]
    h_pr = client.get("/api/quiz/history?exam_mode=practice").get_json()
    assert h_pr["total"] == 2


def test_02_bao_ton_lich_su_cu_trong_users_db_that():
    real_db = os.path.join(APP_DIR, "instance", "users.db")
    assert os.path.exists(real_db)
    conn = sqlite3.connect(f"file:{real_db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] >= 10
        rows = conn.execute(
            "SELECT id, quiz_title, exam_mode, time_limit_seconds FROM quiz_attempts"
        ).fetchall()
        assert len(rows) >= 4
        for r in rows:
            assert r["exam_mode"] in ("practice", "full_test")
    finally:
        conn.close()


def test_03_e2e_trinh_duyet_luyen_tap_full_test_dong_ho_desktop_mobile(isolated_env):
    chrome_cdp = pytest.importorskip("chrome_cdp")
    app, _ = isolated_env

    pwd_hash = security.bam_mat_khau("UserPass123!")
    database.dang_ky_tai_khoan("Hoc Vien E2E", "hv_e2e_ft", pwd_hash)

    class _QuietHandler(WSGIRequestHandler):
        def log_request(self, *args, **kwargs):
            pass

    server = make_server("127.0.0.1", 0, app, threaded=True, request_handler=_QuietHandler)
    port = server.server_port
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{port}"

    browser = chrome_cdp.Chrome()
    try:
        browser.call("Emulation.setDeviceMetricsOverride", {
            "width": 1366, "height": 860, "deviceScaleFactor": 1, "mobile": False
        })
        browser.call("Page.navigate", {"url": f"{base_url}/login"})
        browser.wait("Boolean(document.getElementById('login-email'))")
        browser.evaluate("""
            (async () => {
                await fetch('/api/auth/login', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    credentials: 'same-origin',
                    body: JSON.stringify({ tai_khoan: 'hv_e2e_ft', mat_khau: 'UserPass123!' })
                });
                location.href = '/app#/bai-tap/hang';
            })()
        """)
        browser.wait("document.querySelectorAll('.bt-mode-tab').length === 2 && Boolean(document.querySelector('#chon-thoi-gian'))")

        # 1. Mặc định Tab 1: Luyện tập
        init_state = browser.evaluate("""({
            activeTab: document.querySelector('.bt-mode-tab.active')?.dataset?.cheDo,
            hasTip: !!document.querySelector('.bt-mode-tip.practice'),
            timeVal: document.querySelector('#chon-thoi-gian')?.value,
            ttMode: document.querySelector('#tt-che-do')?.textContent?.trim(),
            ttTime: document.querySelector('#tt-thoi-gian')?.textContent?.trim(),
            btnText: document.querySelector('#bat-dau')?.textContent?.trim(),
        })""")
        assert init_state["activeTab"] == "practice"
        assert init_state["hasTip"] is True
        assert init_state["timeVal"] == ""
        assert init_state["ttMode"] == "Luyện tập"
        assert init_state["ttTime"] == "Không giới hạn"
        assert "Bắt đầu luyện tập" in init_state["btnText"]

        # 2. Chuyển sang Tab 2: Làm Full Test & kiểm tra cập nhật thời gian thực theo hạng GPLX
        browser.evaluate("document.querySelector('[data-che-do=\"full_test\"]').click()")
        browser.wait("Boolean(document.querySelector('#ft-info-card'))")

        ft_b = browser.evaluate("""({
            ttMode: document.querySelector('#tt-che-do')?.textContent?.trim(),
            ttModeClass: document.querySelector('#tt-che-do .bt-mode-badge')?.className,
            ftCau: document.querySelector('#ft-so-cau')?.textContent?.trim(),
            ftGio: document.querySelector('#ft-thoi-gian')?.textContent?.trim(),
            ttTime: document.querySelector('#tt-thoi-gian')?.textContent?.trim(),
            btnText: document.querySelector('#bat-dau')?.textContent?.trim(),
            hasNotice: !!document.querySelector('.bt-mode-notice.full-test'),
        })""")
        assert ft_b["ttMode"] == "Full Test"
        assert "full-test" in ft_b["ttModeClass"]
        assert ft_b["ftCau"] == "30 câu"
        assert ft_b["ftGio"] == "20 phút"
        assert "20 phút" in ft_b["ttTime"]
        assert "Bắt đầu làm Full Test" in ft_b["btnText"]
        assert ft_b["hasNotice"] is True

        # Chọn Hạng C -> 40 câu, 22 phút
        browser.evaluate("document.querySelector('[data-hang=\"C\"]').click()")
        ft_c = browser.evaluate("""({
            ftCau: document.querySelector('#ft-so-cau')?.textContent?.trim(),
            ftGio: document.querySelector('#ft-thoi-gian')?.textContent?.trim(),
            ttHang: document.querySelector('#tt-hang')?.textContent?.trim(),
        })""")
        assert ft_c["ftCau"] == "40 câu"
        assert ft_c["ftGio"] == "22 phút"
        assert "C1, C" in ft_c["ttHang"]

        # 3. Luyện tập KHÔNG giới hạn thời gian -> đồng hồ đếm xuôi, nộp thủ công
        browser.evaluate("document.querySelector('[data-che-do=\"practice\"]').click()")
        browser.wait("Boolean(document.querySelector('#chon-thoi-gian'))")
        browser.evaluate("document.querySelector('[data-so=\"5\"]').click()")
        browser.evaluate("document.querySelector('#bat-dau').click()")
        browser.wait("location.hash === '#/bai-tap/lam' && Boolean(document.querySelector('#dong-ho'))")

        assert "dem-xuoi" in browser.evaluate("document.querySelector('#dong-ho').className")
        browser.wait("document.querySelector('#dong-ho span')?.textContent?.trim() !== '00:00'", timeout=4)
        browser.evaluate("document.querySelector('[data-j=\"0\"]').click()")
        browser.evaluate("document.querySelector('#nop').click()")
        browser.wait("Boolean(document.querySelector('#xac-nhan-nop'))")
        browser.evaluate("document.querySelector('#xac-nhan-nop').click()")
        browser.wait("location.hash === '#/bai-tap/ket-qua' && Boolean(window.__BIENBAO_BT?.lanNop?.trangThai === 'da-luu')")

        kq_pr = browser.evaluate("""({
            badge: document.querySelector('.kq-badge-row .bt-mode-badge')?.textContent?.trim(),
            limitText: document.querySelector('.kq-chi-tiet-card.mau-tim small')?.textContent?.trim(),
        })""")
        assert kq_pr["badge"] == "Luyện tập"
        assert kq_pr["limitText"] == "Không giới hạn"

        # 4. Luyện tập CÓ giới hạn thời gian (5 phút) -> cảnh báo < 1 phút & tự động nộp khi về 00:00
        browser.call("Page.navigate", {"url": f"{base_url}/app#/bai-tap/hang"})
        browser.wait("Boolean(document.querySelector('#chon-thoi-gian'))")
        browser.evaluate("""
            const sel = document.querySelector('#chon-thoi-gian');
            sel.value = '5';
            sel.dispatchEvent(new Event('change'));
        """)
        assert "5 phút" in browser.evaluate("document.querySelector('#tt-thoi-gian').textContent")
        browser.evaluate("document.querySelector('[data-so=\"5\"]').click()")
        browser.evaluate("document.querySelector('#bat-dau').click()")
        browser.wait("location.hash === '#/bai-tap/lam' && Boolean(document.querySelector('#dong-ho.dem-nguoc'))")

        # Còn 30 giây -> class cảnh báo .sap-het-gio
        browser.evaluate("window.__BIENBAO_BT.batDau = Date.now() - (window.__BIENBAO_BT.gioiHanGiay - 30) * 1000;")
        browser.wait("Boolean(document.querySelector('#dong-ho')?.classList?.contains('sap-het-gio'))", timeout=4)

        # Về 00:00 -> tự động nộp bài và chuyển sang kết quả
        browser.evaluate("window.__BIENBAO_BT.batDau = Date.now() - (window.__BIENBAO_BT.gioiHanGiay + 1) * 1000;")
        browser.wait("location.hash === '#/bai-tap/ket-qua' && Boolean(window.__BIENBAO_BT?.lanNop?.trangThai === 'da-luu')", timeout=6)
        assert browser.evaluate("Boolean(document.querySelector('.bt-auto-submit-tag'))") is True

        # 5. Làm Full Test Hạng B (30 câu, 20 phút) -> nộp thủ công
        browser.call("Page.navigate", {"url": f"{base_url}/app#/bai-tap/hang"})
        browser.wait("Boolean(document.querySelector('[data-che-do=\"full_test\"]'))")
        browser.evaluate("document.querySelector('[data-che-do=\"full_test\"]').click()")
        browser.wait("Boolean(document.querySelector('[data-hang=\"B\"]'))")
        browser.evaluate("document.querySelector('[data-hang=\"B\"]').click()")
        browser.evaluate("document.querySelector('#bat-dau').click()")
        browser.wait("location.hash === '#/bai-tap/lam' && Boolean(document.querySelector('.bt-dau .bt-mode-badge.full-test'))")

        ft_run = browser.evaluate("""({
            qCount: window.__BIENBAO_BT.cau.length,
            limitSec: window.__BIENBAO_BT.gioiHanGiay,
            badge: document.querySelector('.bt-dau .bt-mode-badge.full-test')?.textContent?.trim(),
        })""")
        assert ft_run["qCount"] == 30
        assert ft_run["limitSec"] == 1200
        assert ft_run["badge"] == "Full Test"

        browser.evaluate("document.querySelector('[data-j=\"0\"]').click()")
        browser.evaluate("document.querySelector('#nop').click()")
        browser.wait("Boolean(document.querySelector('#xac-nhan-nop'))")
        browser.evaluate("document.querySelector('#xac-nhan-nop').click()")
        browser.wait("location.hash === '#/bai-tap/ket-qua' && Boolean(window.__BIENBAO_BT?.lanNop?.trangThai === 'da-luu')", timeout=6)
        assert browser.evaluate("document.querySelector('.kq-badge-row .bt-mode-badge.full-test')?.textContent?.trim()") == "Full Test"

        # 6. Lịch sử học tập hiển thị nhãn Full Test (xanh lá) và Luyện tập (cam)
        browser.call("Page.navigate", {"url": f"{base_url}/app#/lich-su"})
        browser.wait("document.querySelectorAll('.ls-attempt-card').length >= 3")
        hist_badges = browser.evaluate("""({
            fullCount: document.querySelectorAll('.ls-attempt-card .bt-mode-badge.full-test').length,
            practiceCount: document.querySelectorAll('.ls-attempt-card .bt-mode-badge.practice').length,
        })""")
        assert hist_badges["fullCount"] == 1
        assert hist_badges["practiceCount"] == 2

        # 7. Kiểm tra Mobile (390x844) không tràn ngang
        browser.call("Emulation.setDeviceMetricsOverride", {
            "width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True
        })
        browser.call("Page.navigate", {"url": f"{base_url}/app#/bai-tap/hang"})
        browser.wait("document.querySelectorAll('.bt-mode-tab').length === 2")
        overflow_p = browser.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert overflow_p <= 2
        browser.evaluate("document.querySelector('[data-che-do=\"full_test\"]').click()")
        browser.wait("Boolean(document.querySelector('#ft-info-card'))")
        overflow_ft = browser.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert overflow_ft <= 2

        assert not getattr(browser, "exceptions", []), f"JS exceptions: {getattr(browser, 'exceptions', [])}"
    finally:
        browser.close()
        server.shutdown()


def test_04_e2e_sidebar_3_the_nhom_tong_hop_va_khoang_cach_css(isolated_env):
    """Kiểm thử toàn bộ Phần 5: Sidebar 5 mục, /bai-tap 3 thẻ 3 cột, 2 tab cho Nhóm & Tổng hợp,
    đo khoảng cách dọc thực tế giữa mục 1-2-3-4 trên cả 3 trang (Desktop & Mobile)."""
    chrome_cdp = pytest.importorskip("chrome_cdp")
    app, _ = isolated_env

    pwd_hash = security.bam_mat_khau("UserPass123!")
    database.dang_ky_tai_khoan("Hoc Vien UI", "hv_e2e_ui", pwd_hash)

    class _QuietHandler(WSGIRequestHandler):
        def log_request(self, *args, **kwargs):
            pass

    server = make_server("127.0.0.1", 0, app, threaded=True, request_handler=_QuietHandler)
    port = server.server_port
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{port}"

    browser = chrome_cdp.Chrome()
    try:
        browser.call("Emulation.setDeviceMetricsOverride", {
            "width": 1366, "height": 860, "deviceScaleFactor": 1, "mobile": False
        })
        browser.call("Page.navigate", {"url": f"{base_url}/login"})
        browser.wait("Boolean(document.getElementById('login-email'))")
        browser.evaluate("""
            (async () => {
                await fetch('/api/auth/login', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    credentials: 'same-origin',
                    body: JSON.stringify({ tai_khoan: 'hv_e2e_ui', mat_khau: 'UserPass123!' })
                });
                location.href = '/app#/bai-tap';
            })()
        """)
        browser.wait("document.querySelectorAll('.bt-ht').length === 3")

        # 1. Sidebar không còn mục Lịch sử học tập (chỉ còn 5 mục chính)
        menu_items = browser.evaluate("Array.from(document.querySelectorAll('#menu a')).map(a => a.textContent.trim())")
        assert menu_items == ["Trang chủ", "Học biển báo", "Bài tập", "Nhận dạng", "Thống kê"]

        # 2. Trang /bai-tap chỉ còn 3 thẻ xếp 3 cột cân đối & chỉ số "3 Chế độ luyện"
        overview = browser.evaluate("""(() => {
            const cards = Array.from(document.querySelectorAll('.bt-ht'));
            const rects = cards.map(c => c.getBoundingClientRect());
            const stats = Array.from(document.querySelectorAll('.bt-tq-stat-item')).map(s => s.textContent.trim());
            return {
                titles: cards.map(c => c.querySelector('b')?.textContent?.trim()),
                sameRow: rects.length === 3 && Math.abs(rects[0].top - rects[1].top) < 5 && Math.abs(rects[1].top - rects[2].top) < 5,
                equalWidths: rects.length === 3 && Math.abs(rects[0].width - rects[1].width) < 4 && Math.abs(rects[1].width - rects[2].width) < 4,
                stats,
                hasHistoryBtn: Boolean(document.querySelector('a[href=\"#/lich-su\"]')),
            };
        })()""")
        assert overview["titles"] == ["Theo nhóm biển", "Theo hạng GPLX", "Tổng hợp"]
        assert overview["sameRow"] is True
        assert overview["equalWidths"] is True
        assert any("3" in s and "Chế độ luyện" in s for s in overview["stats"])
        assert overview["hasHistoryBtn"] is True

        # 3. Kiểm tra 2 tab Luyện tập & Full Test + đo khoảng cách dọc trên cả 3 trang (Desktop)
        for route in ("nhom", "hang", "tong-hop"):
            browser.call("Page.navigate", {"url": f"{base_url}/app#/bai-tap/{route}"})
            browser.wait("document.querySelectorAll('.bt-mode-tab').length === 2 && Boolean(document.querySelector('#chon-thoi-gian'))")

            # Đo khoảng cách dọc giữa các .tl-muc trong tab Luyện tập
            gaps = browser.evaluate("""(() => {
                const secs = Array.from(document.querySelectorAll('#tl-mode-panel .tl-muc'));
                const res = [];
                for (let i = 0; i < secs.length - 1; i++) {
                    const r1 = secs[i].getBoundingClientRect();
                    const r2 = secs[i + 1].getBoundingClientRect();
                    res.push(Math.round(r2.top - r1.bottom));
                }
                return { count: secs.length, gaps: res };
            })()""")
            assert gaps["count"] >= 3
            assert all(g >= 20 for g in gaps["gaps"]), f"Spacing too tight on {route}: {gaps}"

            # Chuyển sang tab Làm Full Test và kiểm tra cập nhật khung bên phải
            browser.evaluate("document.querySelector('[data-che-do=\"full_test\"]').click()")
            browser.wait("Boolean(document.querySelector('#ft-info-card'))")
            ft_ui = browser.evaluate("""({
                mode: document.querySelector('#tt-che-do')?.textContent?.trim(),
                btn: document.querySelector('#bat-dau')?.textContent?.trim(),
                time: document.querySelector('#tt-thoi-gian')?.textContent?.trim(),
            })""")
            assert ft_ui["mode"] == "Full Test"
            assert "Bắt đầu làm Full Test" in ft_ui["btn"]
            assert "phút" in ft_ui["time"]

        # 4. Chạy thử 1 bài Full Test ở dạng Theo nhóm biển và 1 bài Luyện tập ở dạng Tổng hợp -> lưu lịch sử
        browser.call("Page.navigate", {"url": f"{base_url}/app#/bai-tap/nhom"})
        browser.wait("document.querySelectorAll('.bt-mode-tab').length === 2")
        browser.evaluate("document.querySelector('[data-che-do=\"full_test\"]').click()")
        browser.wait("Boolean(document.querySelector('#ft-info-card'))")
        browser.evaluate("document.querySelector('#bat-dau').click()")
        browser.wait("location.hash === '#/bai-tap/lam' && Boolean(document.querySelector('.bt-dau .bt-mode-badge.full-test'))")
        browser.evaluate("document.querySelector('[data-j=\"0\"]').click()")
        browser.evaluate("document.querySelector('#nop').click()")
        browser.wait("Boolean(document.querySelector('#xac-nhan-nop'))")
        browser.evaluate("document.querySelector('#xac-nhan-nop').click()")
        browser.wait("location.hash === '#/bai-tap/ket-qua' && Boolean(window.__BIENBAO_BT?.lanNop?.trangThai === 'da-luu')", timeout=6)

        browser.call("Page.navigate", {"url": f"{base_url}/app#/bai-tap/tong-hop"})
        browser.wait("Boolean(document.querySelector('#chon-thoi-gian'))")
        browser.evaluate("document.querySelector('[data-so=\"5\"]').click()")
        browser.evaluate("document.querySelector('#bat-dau').click()")
        browser.wait("location.hash === '#/bai-tap/lam' && Boolean(document.querySelector('#dong-ho.dem-xuoi'))")
        browser.evaluate("document.querySelector('[data-j=\"0\"]').click()")
        browser.evaluate("document.querySelector('#nop').click()")
        browser.wait("Boolean(document.querySelector('#xac-nhan-nop'))")
        browser.evaluate("document.querySelector('#xac-nhan-nop').click()")
        browser.wait("location.hash === '#/bai-tap/ket-qua' && Boolean(window.__BIENBAO_BT?.lanNop?.trangThai === 'da-luu')", timeout=6)

        # 5. Bấm "Lịch sử học tập đầy đủ >" từ /bai-tap -> trang #/lich-su vẫn hoạt động bình thường
        browser.call("Page.navigate", {"url": f"{base_url}/app#/bai-tap"})
        browser.wait("Boolean(document.querySelector('a[href=\"#/lich-su\"]'))")
        browser.evaluate("document.querySelector('a[href=\"#/lich-su\"]').click()")
        browser.wait("location.hash === '#/lich-su' && document.querySelectorAll('.ls-attempt-card').length >= 2")
        hist = browser.evaluate("""({
            fullCount: document.querySelectorAll('.ls-attempt-card .bt-mode-badge.full-test').length,
            practiceCount: document.querySelectorAll('.ls-attempt-card .bt-mode-badge.practice').length,
        })""")
        assert hist["fullCount"] == 1
        assert hist["practiceCount"] == 1

        # 6. Kiểm tra Mobile (390x844) không tràn ngang & khoảng cách dọc >= 20px
        browser.call("Emulation.setDeviceMetricsOverride", {
            "width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True
        })
        browser.call("Page.navigate", {"url": f"{base_url}/app#/bai-tap/hang"})
        browser.wait("Boolean(document.querySelector('#chon-thoi-gian'))")
        mob = browser.evaluate("""(() => {
            const secs = Array.from(document.querySelectorAll('#tl-mode-panel .tl-muc'));
            const gaps = [];
            for (let i = 0; i < secs.length - 1; i++) {
                gaps.push(Math.round(secs[i + 1].getBoundingClientRect().top - secs[i].getBoundingClientRect().bottom));
            }
            return {
                overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                gaps,
            };
        })()""")
        assert mob["overflow"] <= 2
        assert all(g >= 20 for g in mob["gaps"]), f"Mobile spacing too tight: {mob}"

        assert not getattr(browser, "exceptions", []), f"JS exceptions: {getattr(browser, 'exceptions', [])}"
    finally:
        browser.close()
        server.shutdown()


def test_05_e2e_ket_qua_bai_tap_dong_bo_lich_su(isolated_env):
    """Kiểm thử Phần 4: Đồng bộ /bai-tap/ket-qua theo /lich-su/:id (xóa lưới cũ, dùng chung 2 khối
    Phân tích chi tiết kết quả + Đáp án bài làm 2 cột, cuộn câu, 4 bộ lọc, Chi tiết, Desktop & Mobile)."""
    chrome_cdp = pytest.importorskip("chrome_cdp")
    app, _ = isolated_env

    pwd_hash = security.bam_mat_khau("UserPass123!")
    database.dang_ky_tai_khoan("Hoc Vien KQ", "hv_e2e_kq", pwd_hash)

    class _QuietHandler(WSGIRequestHandler):
        def log_request(self, *args, **kwargs):
            pass

    server = make_server("127.0.0.1", 0, app, threaded=True, request_handler=_QuietHandler)
    port = server.server_port
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{port}"

    browser = chrome_cdp.Chrome()
    try:
        browser.call("Emulation.setDeviceMetricsOverride", {
            "width": 1366, "height": 860, "deviceScaleFactor": 1, "mobile": False
        })
        browser.call("Page.navigate", {"url": f"{base_url}/login"})
        browser.wait("Boolean(document.getElementById('login-email'))")
        browser.evaluate("""
            (async () => {
                await fetch('/api/auth/login', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    credentials: 'same-origin',
                    body: JSON.stringify({ tai_khoan: 'hv_e2e_kq', mat_khau: 'UserPass123!' })
                });
                location.href = '/app#/bai-tap/hang';
            })()
        """)
        browser.wait("document.querySelectorAll('.bt-mode-tab').length === 2")

        # 1. Làm 1 bài Full Test Hạng A (25 câu) có đúng 1 câu Đúng, 1 câu Sai, 23 câu Bỏ qua
        browser.evaluate("document.querySelector('[data-che-do=\"full_test\"]').click()")
        browser.wait("Boolean(document.querySelector('[data-hang=\"A\"]'))")
        browser.evaluate("document.querySelector('[data-hang=\"A\"]').click()")
        browser.evaluate("document.querySelector('#bat-dau').click()")
        browser.wait("location.hash === '#/bai-tap/lam' && window.__BIENBAO_BT.cau.length === 25")

        # Chọn câu 1 đúng, câu 2 sai, câu 3..25 bỏ qua rồi nộp
        browser.evaluate("""
            const bt = window.__BIENBAO_BT;
            const c0 = bt.cau[0];
            c0.chon = c0.lua_chon.indexOf(c0.dap_an);
            const c1 = bt.cau[1];
            const right1 = c1.lua_chon.indexOf(c1.dap_an);
            c1.chon = (right1 + 1) % c1.lua_chon.length;
        """)
        browser.evaluate("document.querySelector('#nop').click()")
        browser.wait("Boolean(document.querySelector('#xac-nhan-nop'))")
        browser.evaluate("document.querySelector('#xac-nhan-nop').click()")
        browser.wait("location.hash === '#/bai-tap/ket-qua' && Boolean(window.__BIENBAO_BT?.lanNop?.trangThai === 'da-luu')", timeout=6)

        # 2. Xác nhận khối lưới cũ đã xóa, 2 khối mới hiển thị đầy đủ
        kq_state = browser.evaluate("""({
            hasOldGrid: Boolean(document.querySelector('.kq-dap-an-the, .kq-luoi')),
            hasAnalysis: Boolean(document.querySelector('#ls-analysis-section')),
            hasCompact: Boolean(document.querySelector('#ls-compact-section')),
            totalItems: document.querySelectorAll('.ls-cmp-item').length,
            colCount: document.querySelectorAll('.ls-cmp-col').length,
            totalRowText: document.querySelector('.ls-total-row')?.textContent?.trim(),
            attemptId: window.__BIENBAO_BT.ketQua?.attempt_id,
        })""")
        assert kq_state["hasOldGrid"] is False
        assert kq_state["hasAnalysis"] is True
        assert kq_state["hasCompact"] is True
        assert kq_state["totalItems"] == 25
        assert kq_state["colCount"] == 2
        assert kq_state["attemptId"] is not None

        # 3. Nhấn nút tròn số câu 2 trong bảng Phân tích -> highlight #ls-cmp-q-2
        browser.evaluate("document.querySelector('.ls-q-circle[data-scroll-q=\"2\"]').click()")
        assert browser.evaluate("document.getElementById('ls-cmp-q-2').classList.contains('ls-pulse-focus')") is True

        # 4. Kiểm tra 4 bộ lọc: Tất cả (25), Đúng (1), Sai (1), Bỏ qua (23)
        browser.evaluate("document.querySelector('[data-cmp-filter=\"correct\"]').click()")
        assert browser.evaluate("document.querySelectorAll('.ls-cmp-item').length") == 1
        browser.evaluate("document.querySelector('[data-cmp-filter=\"incorrect\"]').click()")
        assert browser.evaluate("document.querySelectorAll('.ls-cmp-item').length") == 1
        browser.evaluate("document.querySelector('[data-cmp-filter=\"skipped\"]').click()")
        assert browser.evaluate("document.querySelectorAll('.ls-cmp-item').length") == 23
        browser.evaluate("document.querySelector('[data-cmp-filter=\"all\"]').click()")
        assert browser.evaluate("document.querySelectorAll('.ls-cmp-item').length") == 25

        # 5. Nhấn Chi tiết ở câu 1 (đúng), câu 2 (sai), câu 3 (bỏ qua) -> hiện panel chi tiết
        for qn in (1, 2, 3):
            browser.evaluate(f"document.querySelector('[data-toggle-detail=\"{qn}\"]').click()")
            assert browser.evaluate(f"Boolean(document.getElementById('ls-cmp-detail-{qn}')?.querySelector('.ls-acc-detail-panel'))") is True

        # 6. Đối chiếu số liệu với trang /lich-su/:id
        aid = kq_state["attemptId"]
        browser.call("Page.navigate", {"url": f"{base_url}/app#/lich-su/{aid}"})
        browser.wait("Boolean(document.querySelector('.ls-hero-result')) && document.querySelectorAll('.ls-cmp-item').length === 25")
        hist_total = browser.evaluate("document.querySelector('.ls-total-row')?.textContent?.trim()")
        assert hist_total == kq_state["totalRowText"]

        # 7. Kiểm tra nút Xem đáp án và Làm lại hoạt động
        browser.evaluate("document.querySelector('#ls-btn-view-answers').click()")
        browser.wait(f"location.hash === '#/lich-su/{aid}/dap-an'")
        browser.call("Page.navigate", {"url": f"{base_url}/app#/lich-su/{aid}"})
        browser.wait("Boolean(document.querySelector('#ls-btn-retry-wrong'))")
        browser.evaluate("document.querySelector('#ls-btn-retry-wrong').click()")
        browser.wait(f"location.hash === '#/lich-su/{aid}/lam-lai'")

        # 8. Kiểm tra Mobile (390x844) không tràn ngang
        browser.call("Emulation.setDeviceMetricsOverride", {
            "width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True
        })
        browser.call("Page.navigate", {"url": f"{base_url}/app#/bai-tap/ket-qua"})
        browser.wait("Boolean(document.querySelector('#ls-analysis-section'))")
        overflow = browser.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert overflow <= 2

        assert not getattr(browser, "exceptions", []), f"JS exceptions: {getattr(browser, 'exceptions', [])}"
    finally:
        browser.close()
        server.shutdown()


def test_06_e2e_xem_dap_an_chi_tiet_2_cot_readonly(isolated_env):
    """Kiểm thử Phần 6: Trang /lich-su/:id/dap-an hiển thị đầy đủ câu hỏi 2 cột read-only
    cho cả 2 dạng (nhìn hình & đọc tên chọn hình), đủ 3 trạng thái đúng/sai/bỏ qua,
    thanh điều hướng sticky bên phải tự reset filter khi cuộn, Desktop & Mobile."""
    chrome_cdp = pytest.importorskip("chrome_cdp")
    app, _ = isolated_env

    seed_client = app.test_client()
    _, csrf = _create_and_login(seed_client, "hv_e2e_dapan")
    bien = flask_app_module.danh_sach_bien()
    valid_signs = [b for b in bien if b.get("anh") and not b.get("can_kiem_tra") and not b.get("ma_cu")]
    bank_ver = quiz.phien_ban_ngan_hang(bien)

    # Tạo đề 6 câu gồm cả 2 dạng (nhin-anh, doc-ten) và đủ 3 trạng thái:
    # Câu 1 (nhin-anh, đúng), Câu 2 (doc-ten, sai), Câu 3 (nhin-anh, bỏ qua),
    # Câu 4 (doc-ten, đúng), Câu 5 (nhin-anh, sai), Câu 6 (doc-ten, bỏ qua)
    specs = [
        ("nhin-anh", 0),
        ("doc-ten", 1),
        ("nhin-anh", None),
        ("doc-ten", 0),
        ("nhin-anh", 1),
        ("doc-ten", None),
    ]
    questions = []
    for idx, (kind, sel) in enumerate(specs):
        target = valid_signs[idx]
        distractors = [s for s in valid_signs if s["ma"] != target["ma"] and s["ten"] != target["ten"]][:3]
        opts = [target["ma"]] + [d["ma"] for d in distractors]
        questions.append({
            "question_id": f"{kind}:{target['ma']}",
            "option_codes": opts,
            "selected_answer": sel,
            "marked_for_review": False,
        })

    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    sub_res = seed_client.post(
        "/api/quiz/submit",
        headers={"X-CSRF-Token": csrf},
        json={
            "submission_id": str(uuid.uuid4()),
            "quiz_type": "tong-hop",
            "quiz_title": "Luyện tập tổng hợp",
            "bank_version": bank_ver,
            "started_at": now_ms - 60000,
            "submitted_at": now_ms,
            "exam_mode": "practice",
            "time_limit_seconds": None,
            "questions": questions,
        },
    )
    assert sub_res.status_code == 201, sub_res.get_json()
    aid = sub_res.get_json()["attempt"]["id"]

    class _QuietHandler(WSGIRequestHandler):
        def log_request(self, *args, **kwargs):
            pass

    server = make_server("127.0.0.1", 0, app, threaded=True, request_handler=_QuietHandler)
    port = server.server_port
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{port}"

    browser = chrome_cdp.Chrome()
    try:
        browser.call("Emulation.setDeviceMetricsOverride", {
            "width": 1366, "height": 860, "deviceScaleFactor": 1, "mobile": False
        })
        browser.call("Page.navigate", {"url": f"{base_url}/login"})
        browser.wait("Boolean(document.getElementById('login-email'))")
        browser.evaluate(f"""
            (async () => {{
                await fetch('/api/auth/login', {{
                    method: 'POST',
                    headers: {{ 'Content-Type': 'application/json' }},
                    credentials: 'same-origin',
                    body: JSON.stringify({{ tai_khoan: 'hv_e2e_dapan', mat_khau: 'UserPass123!' }})
                }});
                location.href = '/app#/lich-su/{aid}/dap-an';
            }})()
        """)
        browser.wait("document.querySelectorAll('.ls-ans-card').length === 6")

        info = browser.evaluate("""(() => {
            const listRect = document.querySelector('.ls-ans-review-list').getBoundingClientRect();
            const navRect = document.querySelector('.ls-ans-review-sidebar').getBoundingClientRect();
            const q1 = document.getElementById('ls-rev-q-1');
            const q2 = document.getElementById('ls-rev-q-2');
            const q3 = document.getElementById('ls-rev-q-3');
            return {
                hasOldCompact: Boolean(document.querySelector('.ls-cmp-columns')),
                sideBySide: navRect.left > listRect.right - 5,
                navCount: document.querySelectorAll('.ls-ans-nav-btn').length,
                navCorrect: document.querySelectorAll('.ls-ans-nav-btn.is-correct').length,
                navIncorrect: document.querySelectorAll('.ls-ans-nav-btn.is-incorrect').length,
                navSkipped: document.querySelectorAll('.ls-ans-nav-btn.is-skipped').length,
                // Câu 1 (nhin-anh, đúng): có ảnh đề bài, có opt-correct.is-chosen, không hiện dòng kết luận sai
                q1HasImg: Boolean(q1.querySelector('.ls-ans-q-img img')),
                q1CorrectChosen: Boolean(q1.querySelector('.ls-opt-correct.is-chosen')),
                q1HasCorrectLine: Boolean(q1.querySelector('.ls-ans-correct-line')),
                // Câu 2 (doc-ten, sai): có lưới ảnh 4 phương án, có cả đỏ + xanh + dòng Đáp án đúng
                q2ImgOpts: q2.querySelectorAll('.ls-opt-list.grid-img .ls-opt-img img').length,
                q2HasWrong: Boolean(q2.querySelector('.ls-opt-wrong.is-chosen')),
                q2HasCorrect: Boolean(q2.querySelector('.ls-opt-correct')),
                q2HasCorrectLine: Boolean(q2.querySelector('.ls-ans-correct-line')),
                // Câu 3 (bỏ qua): có nhãn Chưa trả lời, có xanh + dòng Đáp án đúng
                q3Unanswered: Boolean(q3.querySelector('.ls-ans-unanswered-tag')),
                q3HasCorrectLine: Boolean(q3.querySelector('.ls-ans-correct-line')),
                // Read-only options
                optsDisabled: document.querySelectorAll('.ls-ans-opt[aria-disabled="true"]').length,
            };
        })()""")
        assert info["hasOldCompact"] is False
        assert info["sideBySide"] is True
        assert info["navCount"] == 6
        assert info["navCorrect"] == 2 and info["navIncorrect"] == 2 and info["navSkipped"] == 2
        assert info["q1HasImg"] is True and info["q1CorrectChosen"] is True and info["q1HasCorrectLine"] is False
        assert info["q2ImgOpts"] == 4 and info["q2HasWrong"] is True and info["q2HasCorrect"] is True and info["q2HasCorrectLine"] is True
        assert info["q3Unanswered"] is True and info["q3HasCorrectLine"] is True
        assert info["optsDisabled"] == 24

        # Lọc chỉ xem "Sai" (2 câu), sau đó bấm Câu 1 (Đúng) trên thanh điều hướng -> tự reset về Tất cả & highlight
        browser.evaluate("document.querySelector('[data-rev-filter=\"incorrect\"]').click()")
        assert browser.evaluate("document.querySelectorAll('.ls-ans-card').length") == 2
        browser.evaluate("document.querySelector('[data-rev-scroll=\"1\"]').click()")
        assert browser.evaluate("document.querySelectorAll('.ls-ans-card').length") == 6
        assert browser.evaluate("document.getElementById('ls-rev-q-1').classList.contains('ls-pulse-focus')") is True

        # Xác nhận đã xóa thanh top-nav (Danh sách lịch sử & Làm lại bài) trên trang Xem đáp án
        assert browser.evaluate("Boolean(document.querySelector('.ls-review-mode-page .ls-top-nav'))") is False

        # Mobile (390x844): thanh điều hướng xếp trên, không tràn ngang
        browser.call("Emulation.setDeviceMetricsOverride", {
            "width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True
        })
        browser.call("Page.navigate", {"url": f"{base_url}/app#/lich-su/{aid}/dap-an"})
        browser.wait("document.querySelectorAll('.ls-ans-card').length === 6")
        mob = browser.evaluate("""({
            overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
            navAboveList: document.querySelector('.ls-ans-review-sidebar').getBoundingClientRect().top < document.querySelector('.ls-ans-review-list').getBoundingClientRect().top,
        })""")
        assert mob["overflow"] <= 2
        assert mob["navAboveList"] is True

        assert not getattr(browser, "exceptions", []), f"JS exceptions: {getattr(browser, 'exceptions', [])}"
    finally:
        browser.close()
        server.shutdown()


def test_07_e2e_nut_quay_lai_toan_cuc_va_route_stack(isolated_env):
    """Kiểm thử Phần 4: Nút Quay lại dùng chung toàn ứng dụng, ngăn xếp lịch sử nội bộ,
    điều hướng theo ngữ cảnh (Thống kê / Bài tập -> Chi tiết), xác nhận khi đang làm bài,
    fallback khi mở link trực tiếp, không trùng lặp nút và responsive Mobile."""
    chrome_cdp = pytest.importorskip("chrome_cdp")
    app, _ = isolated_env

    seed_client = app.test_client()
    _, csrf = _create_and_login(seed_client, "hv_e2e_nav")
    bien = flask_app_module.danh_sach_bien()
    valid_signs = [b for b in bien if b.get("anh") and not b.get("can_kiem_tra") and not b.get("ma_cu")]
    bank_ver = quiz.phien_ban_ngan_hang(bien)
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

    sub_res = seed_client.post(
        "/api/quiz/submit",
        headers={"X-CSRF-Token": csrf},
        json={
            "submission_id": str(uuid.uuid4()),
            "quiz_type": "hang",
            "quiz_title": "Hạng B",
            "bank_version": bank_ver,
            "started_at": now_ms - 40000,
            "submitted_at": now_ms,
            "exam_mode": "practice",
            "time_limit_seconds": None,
            "license_class": "B",
            "questions": _build_questions(valid_signs, 5),
        },
    )
    assert sub_res.status_code == 201
    aid = sub_res.get_json()["attempt"]["id"]

    class _QuietHandler(WSGIRequestHandler):
        def log_request(self, *args, **kwargs):
            pass

    server = make_server("127.0.0.1", 0, app, threaded=True, request_handler=_QuietHandler)
    port = server.server_port
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{port}"

    browser = chrome_cdp.Chrome()
    try:
        browser.call("Emulation.setDeviceMetricsOverride", {
            "width": 1366, "height": 860, "deviceScaleFactor": 1, "mobile": False
        })
        browser.call("Page.navigate", {"url": f"{base_url}/login"})
        browser.wait("Boolean(document.getElementById('login-email'))")
        browser.evaluate("""
            (async () => {
                await fetch('/api/auth/login', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    credentials: 'same-origin',
                    body: JSON.stringify({ tai_khoan: 'hv_e2e_nav', mat_khau: 'UserPass123!' })
                });
                location.href = '/app#/';
            })()
        """)
        browser.wait("Boolean(document.getElementById('app-global-back-btn'))")

        # 1. Trang chủ -> Học biển báo -> Chi tiết 1 biển -> bấm Quay lại 2 lần liên tiếp
        browser.evaluate("location.hash = '#/hoc'")
        browser.wait("location.hash === '#/hoc'")
        first_ma = valid_signs[0]["ma"]
        browser.evaluate(f"location.hash = '#/hoc/{first_ma}'")
        browser.wait("Boolean(document.querySelector('.chi-tiet'))")
        # Không còn nút quay lại cục bộ trùng lặp
        assert browser.evaluate("document.querySelectorAll('.quay-lai, .ls-back-btn').length") == 0

        browser.evaluate("document.getElementById('app-global-back-btn').click()")
        browser.wait("location.hash === '#/hoc'")
        browser.evaluate("document.getElementById('app-global-back-btn').click()")
        browser.wait("location.hash === '#/'")

        # 2. Ngữ cảnh: Thống kê -> Chi tiết bài làm -> Quay lại phải về đúng Thống kê
        browser.evaluate("location.hash = '#/thong-ke'")
        browser.wait("Boolean(document.querySelector('#tk-ov-attempts'))")
        browser.evaluate(f"location.hash = '#/lich-su/{aid}'")
        browser.wait("Boolean(document.querySelector('.ls-hero-result'))")
        assert browser.evaluate("document.querySelectorAll('.quay-lai, .ls-back-btn').length") == 0
        browser.evaluate("document.getElementById('app-global-back-btn').click()")
        browser.wait("location.hash === '#/thong-ke'")

        # Ngữ cảnh: Bài tập -> Chi tiết bài làm -> Quay lại phải về đúng Bài tập
        browser.evaluate("location.hash = '#/bai-tap'")
        browser.wait("document.querySelectorAll('.bt-ht').length === 3")
        browser.evaluate(f"location.hash = '#/lich-su/{aid}'")
        browser.wait("Boolean(document.querySelector('.ls-hero-result'))")
        browser.evaluate("document.getElementById('app-global-back-btn').click()")
        browser.wait("location.hash === '#/bai-tap'")

        # 3. Đang làm bài tập -> bấm Quay lại -> hiện hộp thoại cảnh báo -> đồng ý thì dừng timer & quay lại
        browser.evaluate("location.hash = '#/bai-tap/hang'")
        browser.wait("Boolean(document.querySelector('#bat-dau'))")
        assert browser.evaluate("document.querySelectorAll('.quay-lai, .ls-back-btn').length") == 0
        browser.evaluate("document.querySelector('[data-so=\"5\"]').click()")
        browser.evaluate("document.querySelector('#bat-dau').click()")
        browser.wait("location.hash === '#/bai-tap/lam' && window.__BIENBAO_BT.dangLam === true")

        # Bấm Quay lại -> modal xác nhận mở ra -> chọn Ở lại
        browser.evaluate("document.getElementById('app-global-back-btn').click()")
        browser.wait("Boolean(document.getElementById('app-leave-confirm-modal')?.open)")
        browser.evaluate("document.getElementById('app-leave-stay').click()")
        assert browser.evaluate("location.hash === '#/bai-tap/lam' && window.__BIENBAO_BT.dangLam === true") is True

        # Bấm Quay lại lần nữa -> chọn Rời đi & Quay lại -> dừng bài làm và về #/bai-tap/hang
        browser.evaluate("document.getElementById('app-global-back-btn').click()")
        browser.wait("Boolean(document.getElementById('app-leave-confirm-modal')?.open)")
        browser.evaluate("document.getElementById('app-leave-go').click()")
        browser.wait("location.hash === '#/bai-tap/hang' && window.__BIENBAO_BT.dangLam === false")

        # 4. Fallback khi không có lịch sử (mở trực tiếp URL con)
        browser.evaluate("window.__BIENBAO_NAV.clearStack(); location.hash = '#/bai-tap/hang';")
        browser.wait("location.hash === '#/bai-tap/hang'")
        browser.evaluate("window.__BIENBAO_NAV.clearStack(); document.getElementById('app-global-back-btn').click();")
        browser.wait("location.hash === '#/bai-tap'")

        browser.evaluate(f"window.__BIENBAO_NAV.clearStack(); location.hash = '#/lich-su/{aid}/dap-an';")
        browser.wait("document.querySelectorAll('.ls-ans-card').length === 5")
        assert browser.evaluate("document.querySelectorAll('.quay-lai, .ls-back-btn').length") == 0
        browser.evaluate("window.__BIENBAO_NAV.clearStack(); document.getElementById('app-global-back-btn').click();")
        browser.wait(f"location.hash === '#/lich-su/{aid}'")

        # 5. Kiểm tra Mobile (390x844) không tràn ngang
        browser.call("Emulation.setDeviceMetricsOverride", {
            "width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True
        })
        browser.evaluate("location.hash = '#/bai-tap'")
        browser.wait("document.querySelectorAll('.bt-ht').length === 3")
        assert browser.evaluate("Boolean(document.getElementById('app-global-back-btn'))") is True
        assert browser.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 2

        assert not getattr(browser, "exceptions", []), f"JS exceptions: {getattr(browser, 'exceptions', [])}"
    finally:
        browser.close()
        server.shutdown()


def test_08_e2e_lich_su_4_kpi_va_bang_6_cot_thang_hang(isolated_env):
    """Kiểm thử Phần 5: Trang /app#/lich-su có 4 thẻ KPI cập nhật theo bộ lọc, bảng 6 cột
    chiếm đủ 100% chiều rộng và thẳng hàng tuyệt đối giữa <th> và <td> (sai số <= 1px),
    điều hướng Xem chi tiết + Quay lại, và responsive Mobile."""
    chrome_cdp = pytest.importorskip("chrome_cdp")
    app, _ = isolated_env

    seed_client = app.test_client()
    _, csrf = _create_and_login(seed_client, "hv_e2e_ls_table")
    bien = flask_app_module.danh_sach_bien()
    valid_signs = [b for b in bien if b.get("anh") and not b.get("can_kiem_tra") and not b.get("ma_cu")]
    bank_ver = quiz.phien_ban_ngan_hang(bien)
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

    # Tạo 1 bài Full Test Hạng B và 1 bài Luyện tập Nhóm biển
    r1 = seed_client.post(
        "/api/quiz/submit",
        headers={"X-CSRF-Token": csrf},
        json={
            "submission_id": str(uuid.uuid4()),
            "quiz_type": "hang",
            "quiz_title": "Hạng B – Full Test",
            "bank_version": bank_ver,
            "started_at": now_ms - 90000,
            "submitted_at": now_ms - 10000,
            "exam_mode": "full_test",
            "time_limit_seconds": 1200,
            "license_class": "B",
            "questions": _build_questions(valid_signs, 10),
        },
    )
    assert r1.status_code == 201
    aid1 = r1.get_json()["attempt"]["id"]

    r2 = seed_client.post(
        "/api/quiz/submit",
        headers={"X-CSRF-Token": csrf},
        json={
            "submission_id": str(uuid.uuid4()),
            "quiz_type": "nhom",
            "quiz_title": "Nhóm biển cấm",
            "bank_version": bank_ver,
            "started_at": now_ms - 30000,
            "submitted_at": now_ms,
            "exam_mode": "practice",
            "time_limit_seconds": None,
            "questions": _build_questions(valid_signs, 5),
        },
    )
    assert r2.status_code == 201

    class _QuietHandler(WSGIRequestHandler):
        def log_request(self, *args, **kwargs):
            pass

    server = make_server("127.0.0.1", 0, app, threaded=True, request_handler=_QuietHandler)
    port = server.server_port
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{port}"

    browser = chrome_cdp.Chrome()
    try:
        browser.call("Emulation.setDeviceMetricsOverride", {
            "width": 1366, "height": 860, "deviceScaleFactor": 1, "mobile": False
        })
        browser.call("Page.navigate", {"url": f"{base_url}/login"})
        browser.wait("Boolean(document.getElementById('login-email'))")
        browser.evaluate("""
            (async () => {
                await fetch('/api/auth/login', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    credentials: 'same-origin',
                    body: JSON.stringify({ tai_khoan: 'hv_e2e_ls_table', mat_khau: 'UserPass123!' })
                });
                location.href = '/app#/lich-su';
            })()
        """)
        browser.wait("document.querySelectorAll('.ls-history-row').length === 2")

        # 1. Kiểm tra 4 thẻ KPI, display: table-row, bảng 100% width và thẳng hàng tuyệt đối 6 cột
        layout = browser.evaluate("""(() => {
            const wrap = document.querySelector('.ls-hist-table-wrap');
            const table = document.querySelector('.ls-hist-table');
            const ths = Array.from(table.querySelectorAll('thead th'));
            const tds = Array.from(table.querySelectorAll('tbody tr:first-child td'));
            const trDisplay = getComputedStyle(table.querySelector('tbody tr')).display;
            const diffs = ths.map((th, i) => {
                const r1 = th.getBoundingClientRect();
                const r2 = tds[i].getBoundingClientRect();
                return {
                    leftDiff: Math.abs(r1.left - r2.left),
                    widthDiff: Math.abs(r1.width - r2.width),
                };
            });
            return {
                kpiCount: document.querySelectorAll('.ls-kpi-card').length,
                kpiTotal: document.querySelector('#ls-kpi-total')?.textContent?.trim(),
                trDisplay,
                fullWidth: table.getBoundingClientRect().width >= wrap.getBoundingClientRect().width - 4,
                colCount: ths.length,
                maxLeftDiff: Math.max(...diffs.map(d => d.leftDiff)),
                maxWidthDiff: Math.max(...diffs.map(d => d.widthDiff)),
                miniBars: document.querySelectorAll('.ls-mini-bar').length,
                hasNaN: document.querySelector('.ls-page').innerText.includes('NaN'),
            };
        })()""")
        assert layout["kpiCount"] == 4
        assert layout["kpiTotal"].startswith("2")
        assert layout["trDisplay"] == "table-row"
        assert layout["fullWidth"] is True
        assert layout["colCount"] == 6
        assert layout["maxLeftDiff"] <= 1.5
        assert layout["maxWidthDiff"] <= 1.5
        assert layout["miniBars"] == 2
        assert layout["hasNaN"] is False

        # 2. Lọc theo chế độ Full Test -> KPI và bảng cùng cập nhật về 1 bài
        browser.evaluate("""
            const sel = document.getElementById('ls-filter-exam-mode');
            sel.value = 'full_test';
            sel.dispatchEvent(new Event('change'));
        """)
        browser.wait("document.querySelectorAll('.ls-history-row').length === 1")
        assert browser.evaluate("document.querySelector('#ls-kpi-total')?.textContent?.trim()").startswith("1")

        # 3. Bấm Xem chi tiết -> #/lich-su/:id, rồi bấm Quay lại -> về đúng #/lich-su
        browser.evaluate("document.querySelector('.ls-row-detail-btn').click()")
        browser.wait(f"location.hash === '#/lich-su/{aid1}'")
        browser.evaluate("document.getElementById('app-global-back-btn').click()")
        browser.wait("location.hash === '#/lich-su'")

        # 4. Kiểm tra Mobile (390x844) không tràn trang
        browser.call("Emulation.setDeviceMetricsOverride", {
            "width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True
        })
        browser.wait("document.querySelectorAll('.ls-kpi-card').length === 4")
        assert browser.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 2

        assert not getattr(browser, "exceptions", []), f"JS exceptions: {getattr(browser, 'exceptions', [])}"
    finally:
        browser.close()
        server.shutdown()
