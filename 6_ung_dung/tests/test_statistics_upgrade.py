"""Kiểm thử nâng cấp trang Thống kê học tập (lấy cảm hứng từ Study4)."""

import os
import sqlite3
import sys
import threading
import uuid
from datetime import datetime, timedelta, timezone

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


def _build_questions(signs, results_pattern):
    """results_pattern: list of 'correct' | 'incorrect' | 'skipped'."""
    qs = []
    for i, st in enumerate(results_pattern):
        target = signs[i]
        distractors = [s for s in signs if s["ma"] != target["ma"] and s["ten"] != target["ten"]][:3]
        opts = [target["ma"]] + [d["ma"] for d in distractors]
        kind = "nhin-anh" if i % 2 == 0 else "doc-ten"
        sel = 0 if st == "correct" else (1 if st == "incorrect" else None)
        qs.append({
            "question_id": f"{kind}:{target['ma']}",
            "option_codes": opts,
            "selected_answer": sel,
            "marked_for_review": False,
        })
    return qs


def _submit_attempt(client, csrf, bank_ver, signs, *, days_ago, quiz_type, title, exam_mode,
                    time_limit_seconds, duration_s, pattern, license_class=None):
    end_dt = datetime.now(timezone.utc) - timedelta(days=days_ago)
    end_ms = int(end_dt.timestamp() * 1000)
    start_ms = end_ms - duration_s * 1000
    res = client.post(
        "/api/quiz/submit",
        headers={"X-CSRF-Token": csrf},
        json={
            "submission_id": str(uuid.uuid4()),
            "quiz_type": quiz_type,
            "quiz_title": title,
            "bank_version": bank_ver,
            "started_at": start_ms,
            "submitted_at": end_ms,
            "exam_mode": exam_mode,
            "time_limit_seconds": time_limit_seconds,
            "license_class": license_class,
            "questions": _build_questions(signs, pattern),
        },
    )
    assert res.status_code == 201, res.get_json()
    return res.get_json()["attempt"]["id"]


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    db_path = str(tmp_path / "test_stats_v11.db")
    monkeypatch.setattr(database, "THU_MUC_DB", str(tmp_path))
    monkeypatch.setattr(database, "DUONG_DAN_DB", db_path)
    database.khoi_tao_db(db_path)

    app = flask_app_module.app
    app.config["TESTING"] = True
    return app, db_path


def test_01_api_dashboard_va_muc_tieu_hoc_tap(isolated_env):
    app, _ = isolated_env
    client = app.test_client()

    # 1. Tài khoản mới chưa có bài làm -> không lỗi chia cho 0 / NaN
    _, csrf = _create_and_login(client, "hv_stats_01")
    empty_res = client.get("/api/learning/dashboard?period=30d")
    assert empty_res.status_code == 200
    ed = empty_res.get_json()
    assert ed["global_overview"]["completed_attempts"] == 0
    assert ed["tab_summary"]["accuracy_percent"] is None
    assert ed["tab_summary"]["avg_duration_seconds"] is None
    assert ed["tab_summary"]["average_score_10"] is None
    assert ed["tab_summary"]["best_score_10"] is None
    assert ed["goal"] is None

    # 2. Tạo 3 bài làm ở các mốc thời gian & dạng bài khác nhau
    bien = flask_app_module.danh_sach_bien()
    valid_signs = [b for b in bien if b.get("anh") and not b.get("can_kiem_tra") and not b.get("ma_cu")]
    bank_ver = quiz.phien_ban_ngan_hang(bien)

    _submit_attempt(
        client, csrf, bank_ver, valid_signs,
        days_ago=2, quiz_type="hang", title="Hạng B – Full Test",
        exam_mode="full_test", time_limit_seconds=1200, duration_s=120,
        pattern=["correct", "correct", "correct", "correct", "incorrect"],
        license_class="B",
    )
    _submit_attempt(
        client, csrf, bank_ver, valid_signs,
        days_ago=15, quiz_type="nhom", title="Nhóm biển cấm",
        exam_mode="practice", time_limit_seconds=None, duration_s=90,
        pattern=["correct", "correct", "correct", "incorrect", "skipped"],
    )
    _submit_attempt(
        client, csrf, bank_ver, valid_signs,
        days_ago=55, quiz_type="tong-hop", title="Luyện tập tổng hợp",
        exam_mode="practice", time_limit_seconds=600, duration_s=60,
        pattern=["correct", "correct", "correct", "correct", "correct"],
    )

    # Kiểm tra lọc theo khoảng thời gian: 7d (1), 30d (2), 90d (3), all (3)
    d7 = client.get("/api/learning/dashboard?period=7d").get_json()
    assert d7["global_overview"]["completed_attempts"] == 1
    assert d7["tab_summary"]["best_is_full_test"] is True

    d30 = client.get("/api/learning/dashboard?period=30d").get_json()
    assert d30["global_overview"]["completed_attempts"] == 2
    assert d30["tab_summary"]["total_questions"] == 10
    assert d30["tab_summary"]["correct_answers"] == 7
    assert d30["tab_summary"]["incorrect_answers"] == 2
    assert d30["tab_summary"]["skipped_questions"] == 1
    assert sum(g["total_count"] for g in d30["group_breakdown"]) == 10
    assert sum(k["total_count"] for k in d30["question_kind_breakdown"]) == 10

    d90 = client.get("/api/learning/dashboard?period=90d").get_json()
    assert d90["global_overview"]["completed_attempts"] == 3
    assert len(d90["trend"]) == 3

    # Lọc theo tab quiz_type và exam_mode
    d_hang = client.get("/api/learning/dashboard?period=90d&quiz_type=hang").get_json()
    assert d_hang["tab_summary"]["completed_attempts"] == 1
    assert d_hang["global_overview"]["completed_attempts"] == 3  # Tổng quan cấp 1 chỉ lọc theo thời gian

    d_ft = client.get("/api/learning/dashboard?period=90d&exam_mode=full_test").get_json()
    assert d_ft["tab_summary"]["completed_attempts"] == 1
    assert d_ft["tab_summary"]["best_is_full_test"] is True

    # 3. Lưu & cập nhật Mục tiêu học tập (có kiểm tra CSRF và validation)
    no_csrf = client.post("/api/learning/goal", json={"goal_type": "accuracy", "target_accuracy": 90})
    assert no_csrf.status_code == 403

    bad_val = client.post("/api/learning/goal", headers={"X-CSRF-Token": csrf},
                          json={"goal_type": "accuracy", "target_accuracy": 150})
    assert bad_val.status_code == 400

    ok_acc = client.post("/api/learning/goal", headers={"X-CSRF-Token": csrf},
                         json={"goal_type": "accuracy", "target_accuracy": 90})
    assert ok_acc.status_code == 200
    assert ok_acc.get_json()["goal"]["target_accuracy"] == 90.0

    ok_score = client.post("/api/learning/goal", headers={"X-CSRF-Token": csrf},
                           json={"goal_type": "score", "target_score": 8.5})
    assert ok_score.status_code == 200
    assert ok_score.get_json()["goal"]["goal_type"] == "score"
    assert ok_score.get_json()["goal"]["target_score"] == 8.5


def test_02_bao_ton_users_db_that_schema_v11():
    real_db = os.path.join(APP_DIR, "instance", "users.db")
    assert os.path.exists(real_db)
    conn = sqlite3.connect(f"file:{real_db}?mode=ro", uri=True)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] >= 11
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='user_learning_goals'"
        ).fetchone() is not None
        assert conn.execute("SELECT COUNT(*) FROM quiz_attempts").fetchone()[0] >= 4
    finally:
        conn.close()


def test_03_e2e_trinh_duyet_thong_ke_study4_desktop_mobile(isolated_env):
    chrome_cdp = pytest.importorskip("chrome_cdp")
    app, _ = isolated_env

    # Tạo 1 tài khoản rỗng và 1 tài khoản có 3 bài làm thực tế
    seed_client = app.test_client()
    _create_and_login(seed_client, "hv_empty_tk")

    seed_client2 = app.test_client()
    _, csrf2 = _create_and_login(seed_client2, "hv_full_tk")
    bien = flask_app_module.danh_sach_bien()
    valid_signs = [b for b in bien if b.get("anh") and not b.get("can_kiem_tra") and not b.get("ma_cu")]
    bank_ver = quiz.phien_ban_ngan_hang(bien)

    aid1 = _submit_attempt(
        seed_client2, csrf2, bank_ver, valid_signs,
        days_ago=2, quiz_type="hang", title="Hạng B – Full Test",
        exam_mode="full_test", time_limit_seconds=1200, duration_s=125,
        pattern=["correct", "correct", "correct", "correct", "incorrect"],
        license_class="B",
    )
    _submit_attempt(
        seed_client2, csrf2, bank_ver, valid_signs,
        days_ago=15, quiz_type="nhom", title="Nhóm biển cấm",
        exam_mode="practice", time_limit_seconds=None, duration_s=85,
        pattern=["correct", "correct", "correct", "incorrect", "skipped"],
    )
    _submit_attempt(
        seed_client2, csrf2, bank_ver, valid_signs,
        days_ago=50, quiz_type="tong-hop", title="Luyện tập tổng hợp",
        exam_mode="practice", time_limit_seconds=600, duration_s=70,
        pattern=["correct", "correct", "correct", "correct", "correct"],
    )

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

        # A. Kiểm tra tài khoản rỗng (không có bài làm nào) -> không NaN / Infinity
        browser.call("Page.navigate", {"url": f"{base_url}/login"})
        browser.wait("Boolean(document.getElementById('login-email'))")
        browser.evaluate("""
            (async () => {
                await fetch('/api/auth/login', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    credentials: 'same-origin',
                    body: JSON.stringify({ tai_khoan: 'hv_empty_tk', mat_khau: 'UserPass123!' })
                });
                location.href = '/app#/thong-ke';
            })()
        """)
        browser.wait("Boolean(document.querySelector('#tk-open-goal-modal'))")
        empty_text = browser.evaluate("document.querySelector('.tk-page').innerText")
        assert "NaN" not in empty_text and "Infinity" not in empty_text
        assert browser.evaluate("document.querySelector('#tk-ov-attempts').textContent.trim()").startswith("0")

        # B. Đăng nhập tài khoản có dữ liệu thực tế
        browser.evaluate("""
            (async () => {
                await fetch('/api/auth/login', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    credentials: 'same-origin',
                    body: JSON.stringify({ tai_khoan: 'hv_full_tk', mat_khau: 'UserPass123!' })
                });
                location.href = '/app#/thong-ke';
                location.reload();
            })()
        """)
        browser.wait("document.querySelector('#tk-ov-attempts')?.textContent?.trim()?.startsWith('2')")

        # 1. Mặc định 30 ngày gần nhất (2 bài), 5 thẻ chi tiết, biểu đồ có nhãn %
        init_ui = browser.evaluate("""({
            periodVal: document.querySelector('#tk-period-select')?.value,
            ovAttempts: document.querySelector('#tk-ov-attempts')?.textContent?.trim(),
            tabAttempts: document.querySelector('#tk-tab-attempts')?.textContent?.trim(),
            chartPoints: document.querySelectorAll('[data-tk-point]').length,
            chartVals: document.querySelectorAll('.tk-chart-val').length,
            breakdownRows: document.querySelectorAll('.tk-breakdown-table tbody tr').length,
            reviewItems: document.querySelectorAll('.tk-review-item').length,
        })""")
        assert init_ui["periodVal"] == "30d"
        assert init_ui["ovAttempts"].startswith("2")
        assert init_ui["tabAttempts"] == "2"
        assert init_ui["chartPoints"] == 2
        assert init_ui["chartVals"] == 2
        assert init_ui["breakdownRows"] == 5
        assert init_ui["reviewItems"] >= 1

        # 2. Đổi bộ lọc thời gian sang 90 ngày -> 3 bài; bấm Đặt lại -> về 30 ngày (2 bài)
        browser.evaluate("""
            const sel = document.querySelector('#tk-period-select');
            sel.value = '90d';
            document.querySelector('#tk-filter-apply').click();
        """)
        browser.wait("document.querySelector('#tk-ov-attempts')?.textContent?.trim()?.startsWith('3')")
        browser.evaluate("document.querySelector('#tk-filter-reset').click()")
        browser.wait("document.querySelector('#tk-ov-attempts')?.textContent?.trim()?.startsWith('2')")

        # 3. Thiết lập Mục tiêu học tập (90%), reload trang (F5) để kiểm tra lưu bền vững DB
        browser.evaluate("document.querySelector('#tk-open-goal-modal').click()")
        browser.wait("Boolean(document.querySelector('#tk-goal-acc-input'))")
        browser.evaluate("""
            document.querySelector('#tk-goal-acc-input').value = '90';
            document.querySelector('#tk-goal-save').click();
        """)
        browser.wait("document.querySelector('#tk-goal-card')?.textContent?.includes('90')")

        # Reload trang (F5)
        browser.call("Page.reload", {"ignoreCache": True})
        browser.wait("document.querySelector('#tk-goal-card')?.textContent?.includes('90')")
        assert "Còn thiếu" in browser.evaluate("document.querySelector('#tk-goal-card').textContent")

        # 4. Chuyển tab Theo hạng GPLX & chuyển sub-tab Theo dạng câu hỏi
        browser.evaluate("document.querySelector('[data-quiz-type=\"hang\"]').click()")
        browser.wait("document.querySelector('#tk-tab-attempts')?.textContent?.trim() === '1'")
        browser.evaluate("document.querySelector('[data-tk-action=\"breakdown-tab\"][data-tab=\"kind\"]').click()")
        browser.wait("document.querySelectorAll('.tk-breakdown-table tbody tr').length === 2")

        # Quay về tab Tất cả
        browser.evaluate("document.querySelector('[data-quiz-type=\"\"]').click()")
        browser.wait("document.querySelector('#tk-tab-attempts')?.textContent?.trim() === '2'")

        # 5. Xác nhận 3 thành phần đã xóa và nút góc trên phải hiển thị "Xem tất cả" điều hướng đúng #/lich-su
        hist_head = browser.evaluate("""({
            hasSubtitle: Boolean(document.querySelector('.tk-history-section .tk-section-head p')),
            hasTotalTag: Boolean(document.querySelector('#tk-history-total')),
            hasBottomBtn: Boolean(document.querySelector('#tk-open-all-modal')),
            viewAllText: document.querySelector('#tk-view-all-history')?.textContent?.trim(),
        })""")
        assert hist_head["hasSubtitle"] is False
        assert hist_head["hasTotalTag"] is False
        assert hist_head["hasBottomBtn"] is False
        assert hist_head["viewAllText"] == "Xem tất cả"
        browser.evaluate("document.querySelector('#tk-view-all-history').click()")
        browser.wait("location.hash === '#/lich-su'")

        # 6. Kiểm tra Mobile (390x844) không tràn ngang
        browser.call("Emulation.setDeviceMetricsOverride", {
            "width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True
        })
        browser.call("Page.navigate", {"url": f"{base_url}/app#/thong-ke"})
        browser.wait("Boolean(document.querySelector('#tk-ov-attempts'))")
        overflow = browser.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert overflow <= 2

        assert not getattr(browser, "exceptions", []), f"JS exceptions: {getattr(browser, 'exceptions', [])}"
    finally:
        browser.close()
        server.shutdown()
