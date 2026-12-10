"""Kiểm thử toàn diện nâng cấp Chọn đề cố định & Đề ngẫu nhiên (bỏ Dạng câu hỏi & Số lượng câu hỏi)."""

import os
import sys
import threading
from werkzeug.serving import WSGIRequestHandler, make_server
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS_HELPER = os.path.abspath(os.path.join(ROOT, "..", "..", "_luu_tru_du_an", "tests"))
for p in (ROOT, TESTS_HELPER):
    if p not in sys.path:
        sys.path.insert(0, p)

import app as app_mod
import database
import quiz
import security


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    db_path = str(tmp_path / "test_exam_sets.db")
    monkeypatch.setattr(database, "DUONG_DAN_DB", db_path)
    database.khoi_tao_db()
    flask_app = app_mod.app
    flask_app.config["TESTING"] = True
    return flask_app, db_path


def test_01_api_bo_de_va_sinh_de_co_dinh_ngau_nhien(isolated_env):
    flask_app, _ = isolated_env
    client = flask_app.test_client()

    # 1. Theo hạng GPLX: 8 đề cố định + 1 đề ngẫu nhiên, đúng số câu & thời gian chuẩn
    expected_hang = {
        "A": (25, 19),
        "B1": (25, 19),
        "B": (30, 20),
        "C": (35, 22),
        "D": (45, 26),
        "E": (45, 26),
    }
    for ma, (q_cnt, mins) in expected_hang.items():
        res = client.get(f"/api/quiz/sets?quiz_type=hang&scope={ma}")
        assert res.status_code == 200
        data = res.get_json()
        assert data["fixed_set_count"] == 8
        assert data["question_count"] == q_cnt
        assert data["full_test_minutes"] == mins
        assert len(data["sets"]) == 9  # 8 cố định + 1 random
        assert data["sets"][-1]["set_id"] == "random"

    # 2. Theo nhóm biển: 20 câu/đề (biển phụ 19 câu), số đề hợp lý + random
    expected_nhom = {
        "p": (4, 20, 15),
        "w": (5, 20, 15),
        "r": (4, 20, 15),
        "i": (5, 20, 15),
        "s": (2, 19, 14),
    }
    for ma, (fixed_cnt, q_cnt, mins) in expected_nhom.items():
        res = client.get(f"/api/quiz/sets?quiz_type=nhom&scope={ma}")
        assert res.status_code == 200
        data = res.get_json()
        assert data["fixed_set_count"] == fixed_cnt
        assert data["question_count"] == q_cnt
        assert data["full_test_minutes"] == mins
        assert len(data["sets"]) == fixed_cnt + 1

    # 3. Tổng hợp: 10 đề cố định + 1 random, 30 câu/đề, 20 phút, đủ 5 nhóm biển
    res_th = client.get("/api/quiz/sets?quiz_type=tong-hop&scope=all")
    assert res_th.status_code == 200
    d_th = res_th.get_json()
    assert d_th["fixed_set_count"] == 10
    assert d_th["question_count"] == 30
    assert d_th["full_test_minutes"] == 20
    assert len(d_th["sets"]) == 11

    # 4. Kiểm tra deterministic của đề cố định (Hạng B - Đề 1)
    g1 = client.post("/api/quiz/generate", json={"quiz_type": "hang", "scope": "B", "set_id": "de-1"}).get_json()
    g2 = client.post("/api/quiz/generate", json={"quiz_type": "hang", "scope": "B", "set_id": "de-1"}).get_json()
    assert g1["quiz_title"] == "Hạng B – Đề 1"
    assert g1["exam_set_code"] == "hang:B:de-1"
    assert len(g1["questions"]) == 30
    assert [q["dap_an"]["ma"] for q in g1["questions"]] == [q["dap_an"]["ma"] for q in g2["questions"]]
    assert [q["kieu"] for q in g1["questions"]] == [q["kieu"] for q in g2["questions"]]
    # Trộn kết hợp cả 2 dạng câu hỏi
    assert set(q["kieu"] for q in g1["questions"]) == {"nhin-anh", "doc-ten"}

    # 5. Kiểm tra đề ngẫu nhiên trả bộ câu hỏi khác nhau giữa 2 lần liên tiếp
    r1 = client.post("/api/quiz/generate", json={"quiz_type": "hang", "scope": "B", "set_id": "random"}).get_json()
    r2 = client.post("/api/quiz/generate", json={"quiz_type": "hang", "scope": "B", "set_id": "random"}).get_json()
    assert r1["quiz_title"] == "Hạng B – Đề ngẫu nhiên"
    assert len(r1["questions"]) == 30 and len(r2["questions"]) == 30
    assert [q["dap_an"]["ma"] for q in r1["questions"]] != [q["dap_an"]["ma"] for q in r2["questions"]]


def test_02_e2e_trinh_duyet_chon_de_3_trang_desktop_mobile(isolated_env):
    chrome_cdp = pytest.importorskip("chrome_cdp")
    flask_app, _ = isolated_env

    pwd_hash = security.bam_mat_khau("UserPass123!")
    database.dang_ky_tai_khoan("Hoc Vien Bo De", "hv_bode_e2e", pwd_hash)

    class _QuietHandler(WSGIRequestHandler):
        def log_request(self, *args, **kwargs):
            pass

    server = make_server("127.0.0.1", 0, flask_app, threaded=True, request_handler=_QuietHandler)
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
                    body: JSON.stringify({ tai_khoan: 'hv_bode_e2e', mat_khau: 'UserPass123!' })
                });
                location.href = '/app#/bai-tap/hang';
            })()
        """)
        browser.wait("document.querySelectorAll('#chon-de-grid .tl-de-btn').length === 9")

        # 1. Xác nhận gỡ bỏ hoàn toàn Dạng câu hỏi & Số lượng câu hỏi trên cả 3 trang
        for route, expected_btn_count in [("#/bai-tap/hang", 9), ("#/bai-tap/nhom", 5), ("#/bai-tap/tong-hop", 11)]:
            browser.evaluate(f"location.hash = '{route}'")
            browser.wait(f"document.querySelectorAll('#chon-de-grid .tl-de-btn').length === {expected_btn_count}")
            state_p = browser.evaluate("""({
                hasDang: document.querySelectorAll('[data-dang]').length,
                hasSo: document.querySelectorAll('[data-so]').length,
                hasRandom: Boolean(document.querySelector('.tl-de-random')),
                hasTime: Boolean(document.querySelector('#chon-thoi-gian')),
                ttDe: document.querySelector('#tt-de')?.textContent?.trim() || ''
            })""")
            assert state_p["hasDang"] == 0
            assert state_p["hasSo"] == 0
            assert state_p["hasRandom"] is True
            assert state_p["hasTime"] is True
            assert "Đề 1" in state_p["ttDe"]

            # Chuyển sang tab Làm Full Test
            browser.evaluate("document.querySelector('[data-che-do=\"full_test\"]').click()")
            browser.wait("Boolean(document.querySelector('#ft-info-card'))")
            assert browser.evaluate("document.querySelectorAll('#chon-de-grid .tl-de-btn').length") == expected_btn_count
            assert browser.evaluate("document.querySelectorAll('[data-dang], [data-so]').length") == 0

        # 2. Hạng B - Đề 1 ở Luyện tập vs Full Test trả cùng bộ 30 câu cố định
        browser.evaluate("location.hash = '#/bai-tap/hang'")
        browser.wait("document.querySelectorAll('#chon-de-grid .tl-de-btn').length === 9")
        browser.evaluate("document.querySelector('[data-hang=\"B\"]').click()")
        browser.evaluate("document.querySelector('[data-de=\"de-1\"]').click()")
        browser.evaluate("document.querySelector('#bat-dau').click()")
        browser.wait("location.hash === '#/bai-tap/lam' && window.__BIENBAO_BT.cau.length === 30")
        codes_practice = browser.evaluate("window.__BIENBAO_BT.cau.map(c => c.dap_an.ma)")
        assert browser.evaluate("window.__BIENBAO_BT.gioiHanGiay") is None

        # Quay lại chọn Hạng B - Đề 1 ở Full Test
        browser.evaluate("window.__BIENBAO_BT.dangLam = false; location.hash = '#/bai-tap/hang'")
        browser.wait("document.querySelectorAll('#chon-de-grid .tl-de-btn').length === 9")
        browser.evaluate("document.querySelector('[data-che-do=\"full_test\"]').click()")
        browser.wait("Boolean(document.querySelector('#ft-info-card'))")
        browser.evaluate("document.querySelector('[data-hang=\"B\"]').click()")
        browser.evaluate("document.querySelector('[data-de=\"de-1\"]').click()")
        browser.evaluate("document.querySelector('#bat-dau').click()")
        browser.wait("location.hash === '#/bai-tap/lam' && window.__BIENBAO_BT.cau.length === 30")
        codes_full = browser.evaluate("window.__BIENBAO_BT.cau.map(c => c.dap_an.ma)")
        assert codes_full == codes_practice
        assert browser.evaluate("window.__BIENBAO_BT.gioiHanGiay") == 1200

        # 3. Chuyển 5 nhóm biển ở /bai-tap/nhom cập nhật đúng số đề & số câu (kể cả Biển phụ 19 câu)
        browser.evaluate("window.__BIENBAO_BT.dangLam = false; location.hash = '#/bai-tap/nhom'")
        browser.wait("document.querySelectorAll('[data-loai]').length === 5")
        for grp, exp_total_btns, exp_q in [("p", 5, "20 câu"), ("w", 6, "20 câu"), ("r", 5, "20 câu"), ("i", 6, "20 câu"), ("s", 3, "19 câu")]:
            browser.evaluate(f"document.querySelector('[data-loai=\"{grp}\"]').click()")
            browser.wait(f"document.querySelectorAll('#chon-de-grid .tl-de-btn').length === {exp_total_btns}")
            assert exp_q in browser.evaluate("document.querySelector('#tt-de').textContent")

        # 4. Hoàn thành Tổng hợp - Đề 1 -> lưu tên đề trong Lịch sử & hiện dấu tích ✓ trên nút Đề 1
        browser.evaluate("location.hash = '#/bai-tap/tong-hop'")
        browser.wait("document.querySelectorAll('#chon-de-grid .tl-de-btn').length === 11")
        browser.evaluate("document.querySelector('[data-de=\"de-1\"]').click()")
        browser.evaluate("document.querySelector('#bat-dau').click()")
        browser.wait("location.hash === '#/bai-tap/lam' && window.__BIENBAO_BT.cau.length === 30")
        # Chọn đáp án câu 1 và nộp bài
        browser.evaluate("document.querySelector('.phuong-an button[data-j=\"0\"]').click()")
        browser.evaluate("document.querySelector('#nop').click()")
        browser.wait("Boolean(document.querySelector('#xac-nhan-nop'))")
        browser.evaluate("document.querySelector('#xac-nhan-nop').click()")
        browser.wait("location.hash === '#/bai-tap/ket-qua' && window.__BIENBAO_BT?.lanNop?.trangThai === 'da-luu'")

        # Mở Lịch sử học tập kiểm tra tên bài
        browser.evaluate("location.hash = '#/lich-su'")
        browser.wait("document.querySelectorAll('.ls-history-row').length >= 1")
        hist_text = browser.evaluate("document.querySelector('.ls-history-row').textContent")
        assert "Tổng hợp – Đề 1" in hist_text

        # Quay lại /bai-tap/tong-hop kiểm tra dấu tích xanh ✓ trên nút Đề 1
        browser.evaluate("location.hash = '#/bai-tap/tong-hop'")
        browser.wait("Boolean(document.querySelector('[data-de=\"de-1\"] .tl-de-done'))")
        assert browser.evaluate("document.querySelector('[data-de=\"de-1\"]').classList.contains('is-done')") is True

        # 5. Kiểm tra Mobile (390x844) không tràn ngang
        browser.call("Emulation.setDeviceMetricsOverride", {
            "width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True
        })
        browser.evaluate("location.hash = '#/bai-tap/hang'")
        browser.wait("document.querySelectorAll('#chon-de-grid .tl-de-btn').length === 9")
        overflow = browser.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        assert overflow <= 2, f"Tràn ngang trên mobile: {overflow}px"
    finally:
        browser.close()
        server.shutdown()
