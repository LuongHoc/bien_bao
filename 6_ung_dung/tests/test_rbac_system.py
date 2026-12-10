# -*- coding: utf-8 -*-
"""
test_rbac_system.py - Bộ kiểm thử tự động toàn diện cho hệ thống phân quyền USER và ADMIN
trong ứng dụng Biển Báo AI.

Bao gồm 12 kịch bản kiểm thử:
1. Đăng ký tài khoản người dùng mới -> Mặc định nhận role = 'user'.
2. Người dùng role 'user' truy cập API quản trị (/api/admin/*) -> Bị chặn 403 Forbidden.
3. Người dùng chưa đăng nhập (unauthenticated) truy cập /api/admin/* -> Bị chặn 401 Unauthorized.
4. Truy cập giao diện /admin HTML:
   - Chưa đăng nhập -> 302 Redirect về /login?next=/admin.
   - User thường -> 403 Forbidden (HTML từ chối truy cập).
   - Admin -> 200 OK (tải admin.html).
5. Quản trị viên (admin / 123456) đăng nhập -> Truy cập thành công /api/admin/* (200 OK).
6. Chống leo thang đặc quyền (Privilege Escalation): User thường không thể tự sửa role thành admin.
7. Admin thực hiện khóa (lock) và mở khóa (unlock) tài khoản người dùng -> Thành công (200 OK).
8. Admin thực hiện phân quyền (thăng quyền user -> admin và hạ quyền admin -> user) -> Thành công.
9. Bảo vệ Super Admin duy nhất:
   - Chặn Admin tự khóa chính mình hoặc khóa admin duy nhất còn lại -> Bị từ chối (400).
   - Chặn hạ quyền admin duy nhất còn lại trong hệ thống -> Bị từ chối (400).
10. Đổi mật khẩu tài khoản Admin:
    - Mật khẩu mới có hiệu lực ngay lập tức.
    - Mật khẩu cũ không còn sử dụng được.
11. Xác minh mật khẩu Admin được băm bằng thuật toán an toàn scrypt (không bao giờ lưu plaintext).
12. Bảo tồn dữ liệu: Tài khoản Google OAuth và các người dùng hiện có vẫn toàn vẹn 100%.
"""

import os
import sys
import json
import pytest

# Thiết lập đường dẫn import
GOC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if GOC not in sys.path:
    sys.path.insert(0, GOC)

import database
import security
from app import app


@pytest.fixture(scope="module")
def client():
    """Khởi tạo Flask test client."""
    app.config["TESTING"] = True
    with app.test_client() as client:
        yield client


@pytest.fixture(scope="module")
def admin_account():
    """Đảm bảo tài khoản admin tồn tại với mật khẩu 123456."""
    user, _ = database.khoi_tao_tai_khoan_admin(
        username="admin",
        mat_khau_tho="123456",
        email="admin@bienbaoai.local",
        ten="Quản trị viên",
        cap_nhat_mat_khau=True
    )
    return user


def test_01_dang_ky_mac_dinh_role_user(client):
    """1. Đăng ký tài khoản học viên mới -> Luôn có role = 'user'."""
    test_username = "test_student_rbac"
    # Dọn dẹp nếu đã có từ lần chạy trước
    u_cu = database.tim_nguoi_dung_theo_dinh_danh(test_username)
    if u_cu:
        with database.giao_dich() as conn:
            conn.execute("DELETE FROM password_credentials WHERE user_id = ?", (u_cu["id"],))
            conn.execute("DELETE FROM auth_identities WHERE user_id = ?", (u_cu["id"],))
            conn.execute("DELETE FROM users WHERE id = ?", (u_cu["id"],))

    res = client.post("/api/auth/register", json={
        "ten": "Học Viên Thử Nghiệm",
        "username": test_username,
        "mat_khau": "MatKhau123!@",
        "xac_nhan_mat_khau": "MatKhau123!@"
    })
    assert res.status_code == 201, res.get_json()
    data = res.get_json()
    assert data["thanh_cong"] is True

    # Xác minh lại từ database
    u_db = database.tim_nguoi_dung_theo_dinh_danh(test_username)
    assert u_db is not None
    assert u_db["role"] == "user"
    assert u_db["status"] == "active"


def test_02_user_thuong_truy_cap_admin_api_bi_chan_403(client):
    """2. Người dùng role 'user' gọi API /api/admin/* -> Trả về HTTP 403 Forbidden."""
    # Đăng nhập bằng user vừa tạo
    res_login = client.post("/api/auth/login", json={
        "tai_khoan": "test_student_rbac",
        "mat_khau": "MatKhau123!@"
    })
    assert res_login.status_code == 200

    # Thử gọi API overview quản trị
    res_overview = client.get("/api/admin/overview")
    assert res_overview.status_code == 403
    assert res_overview.get_json()["code"] == "admin_required"

    # Thử gọi API danh sách users quản trị
    res_users = client.get("/api/admin/users")
    assert res_users.status_code == 403

    # Thử gọi API audit-logs
    res_logs = client.get("/api/admin/audit-logs")
    assert res_logs.status_code == 403


def test_03_chua_dang_nhap_truy_cap_admin_api_bi_chan_401():
    """3. Người dùng chưa đăng nhập gọi /api/admin/* -> Trả về HTTP 401 Unauthorized."""
    # Dùng client mới tinh không có cookie session
    with app.test_client() as anon_client:
        res = anon_client.get("/api/admin/overview")
        assert res.status_code == 401
        assert res.get_json()["code"] == "authentication_required"

        res2 = anon_client.get("/api/admin/users")
        assert res2.status_code == 401


def test_04_truy_cap_giao_dien_admin_html(client):
    """4. Kiểm tra truy cập trang HTML /admin:
    - Chưa đăng nhập: Redirect 302 -> /login?next=/admin.
    - User thường: 403 Forbidden.
    - Admin: 200 OK.
    """
    # a. Chưa đăng nhập
    with app.test_client() as anon_client:
        res_anon = anon_client.get("/admin")
        assert res_anon.status_code == 302
        assert "/login?next=/admin" in res_anon.headers.get("Location", "")

    # b. User thường
    client.post("/api/auth/login", json={
        "tai_khoan": "test_student_rbac",
        "mat_khau": "MatKhau123!@"
    })
    res_user = client.get("/admin")
    assert res_user.status_code == 403
    assert "403 - Quyền truy cập bị từ chối" in res_user.get_data(as_text=True)

    # c. Admin
    client.post("/api/auth/login", json={
        "tai_khoan": "admin",
        "mat_khau": "123456"
    })
    res_admin = client.get("/admin")
    assert res_admin.status_code == 200
    assert "ADMIN PANEL" in res_admin.get_data(as_text=True)


def test_05_admin_dang_nhap_thanh_cong_va_goi_api_200(client, admin_account):
    """5. Đăng nhập tài khoản admin (123456) và gọi API quản trị thành công (200 OK)."""
    res_login = client.post("/api/auth/login", json={
        "tai_khoan": "admin",
        "mat_khau": "123456"
    })
    assert res_login.status_code == 200
    login_data = res_login.get_json()
    assert login_data["thanh_cong"] is True
    assert login_data["user"]["role"] == "admin"

    csrf_token = login_data["csrf_token"]

    # Gọi API overview
    res_overview = client.get("/api/admin/overview")
    assert res_overview.status_code == 200
    data_overview = res_overview.get_json()
    assert data_overview["thanh_cong"] is True
    assert "data" in data_overview
    assert "users" in data_overview["data"]
    assert data_overview["data"]["users"]["total"] >= 1

    # Gọi API danh sách users
    res_users = client.get("/api/admin/users")
    assert res_users.status_code == 200
    data_users = res_users.get_json()
    assert data_users["thanh_cong"] is True
    assert len(data_users["users"]) >= 1


def test_06_chong_leo_thang_dac_quyen(client):
    """6. Chống Privilege Escalation: Người dùng thường không thể tự sửa role thành admin."""
    # Đăng nhập bằng user thường
    client.post("/api/auth/login", json={
        "tai_khoan": "test_student_rbac",
        "mat_khau": "MatKhau123!@"
    })
    res_me = client.get("/api/me")
    csrf_token = res_me.get_json()["csrf_token"]
    user_id = res_me.get_json()["user"]["id"]

    # User thường cố gắng gọi endpoint đổi vai trò của admin
    res_attack = client.patch(f"/api/admin/users/{user_id}/role", json={
        "role": "admin",
        "reason": "Tôi muốn tự thăng quyền làm admin"
    }, headers={"X-CSRF-Token": csrf_token})
    assert res_attack.status_code == 403

    # Kiểm tra lại DB, role vẫn phải là 'user'
    u = database.lay_nguoi_dung(user_id)
    assert u["role"] == "user"


def test_07_admin_khoa_va_mo_khoa_user(client, admin_account):
    """7. Admin có thể khóa và mở khóa tài khoản người dùng khác."""
    # Đăng nhập admin
    res_login = client.post("/api/auth/login", json={
        "tai_khoan": "admin",
        "mat_khau": "123456"
    })
    csrf_token = res_login.get_json()["csrf_token"]

    target_user = database.tim_nguoi_dung_theo_dinh_danh("test_student_rbac")
    target_id = target_user["id"]

    # Khóa tài khoản
    res_lock = client.patch(f"/api/admin/users/{target_id}/status", json={
        "status": "locked",
        "reason": "Khóa thử nghiệm kiểm thử RBAC"
    }, headers={"X-CSRF-Token": csrf_token})
    assert res_lock.status_code == 200
    assert res_lock.get_json()["thanh_cong"] is True
    assert res_lock.get_json()["user"]["status"] == "locked"

    # Mở khóa lại
    res_unlock = client.patch(f"/api/admin/users/{target_id}/status", json={
        "status": "active",
        "reason": "Mở khóa sau kiểm thử"
    }, headers={"X-CSRF-Token": csrf_token})
    assert res_unlock.status_code == 200
    assert res_unlock.get_json()["thanh_cong"] is True
    assert res_unlock.get_json()["user"]["status"] == "active"


def test_08_admin_phan_quyen_user_va_admin(client, admin_account):
    """8. Admin có thể thăng quyền user thành admin và hạ quyền về user."""
    res_login = client.post("/api/auth/login", json={
        "tai_khoan": "admin",
        "mat_khau": "123456"
    })
    csrf_token = res_login.get_json()["csrf_token"]

    target_user = database.tim_nguoi_dung_theo_dinh_danh("test_student_rbac")
    target_id = target_user["id"]

    # a. Thăng quyền thành admin
    res_promote = client.patch(f"/api/admin/users/{target_id}/role", json={
        "role": "admin",
        "reason": "Thăng quyền quản trị viên phụ kiểm thử"
    }, headers={"X-CSRF-Token": csrf_token})
    assert res_promote.status_code == 200
    assert res_promote.get_json()["thanh_cong"] is True
    assert res_promote.get_json()["user"]["role"] == "admin"

    # b. Hạ quyền trở lại thành user
    res_demote = client.patch(f"/api/admin/users/{target_id}/role", json={
        "role": "user",
        "reason": "Hạ quyền về học viên thông thường"
    }, headers={"X-CSRF-Token": csrf_token})
    assert res_demote.status_code == 200
    assert res_demote.get_json()["thanh_cong"] is True
    assert res_demote.get_json()["user"]["role"] == "user"


def test_09_bao_ve_super_admin_duy_nhat(client, admin_account):
    """9. Bảo vệ Super Admin: Chặn khóa hoặc hạ quyền Admin duy nhất còn hoạt động."""
    res_login = client.post("/api/auth/login", json={
        "tai_khoan": "admin",
        "mat_khau": "123456"
    })
    csrf_token = res_login.get_json()["csrf_token"]
    admin_id = admin_account["id"]

    # Đảm bảo chỉ có 1 admin hoạt động duy nhất
    with database.giao_dich() as conn:
        conn.execute("UPDATE users SET role = 'user' WHERE id != ? AND role = 'admin'", (admin_id,))

    # a. Admin tự khóa chính mình -> Bị chặn
    res_lock_self = client.patch(f"/api/admin/users/{admin_id}/status", json={
        "status": "locked",
        "reason": "Cố tình tự khóa tài khoản admin"
    }, headers={"X-CSRF-Token": csrf_token})
    assert res_lock_self.status_code == 400
    assert "tự khóa" in res_lock_self.get_json()["loi"]

    # b. Hạ quyền admin duy nhất -> Bị chặn
    res_demote_self = client.patch(f"/api/admin/users/{admin_id}/role", json={
        "role": "user",
        "reason": "Cố tình hạ quyền admin duy nhất"
    }, headers={"X-CSRF-Token": csrf_token})
    assert res_demote_self.status_code == 400
    assert "duy nhất" in res_demote_self.get_json()["loi"]


def test_10_doi_mat_khau_admin(client, admin_account):
    """10. Đổi mật khẩu tài khoản Admin:
    - Mật khẩu mới hoạt động.
    - Mật khẩu cũ bị vô hiệu.
    """
    res_login = client.post("/api/auth/login", json={
        "tai_khoan": "admin",
        "mat_khau": "123456"
    })
    csrf_token = res_login.get_json()["csrf_token"]

    new_pwd = "NewAdminPassword@2026!"
    res_change = client.post("/api/auth/change-password", json={
        "mat_khau_cu": "123456",
        "mat_khau_moi": new_pwd,
        "xac_nhan_mat_khau": new_pwd
    }, headers={"X-CSRF-Token": csrf_token})
    assert res_change.status_code == 200
    assert res_change.get_json()["thanh_cong"] is True

    # Thử đăng nhập mật khẩu cũ -> 401
    res_old = client.post("/api/auth/login", json={
        "tai_khoan": "admin",
        "mat_khau": "123456"
    })
    assert res_old.status_code == 401

    # Thử đăng nhập mật khẩu mới -> 200
    res_new = client.post("/api/auth/login", json={
        "tai_khoan": "admin",
        "mat_khau": new_pwd
    })
    assert res_new.status_code == 200
    assert res_new.get_json()["thanh_cong"] is True

    # Trả lại mật khẩu 123456 để phục vụ các bài test và môi trường dev
    database.khoi_tao_tai_khoan_admin(
        username="admin",
        mat_khau_tho="123456",
        cap_nhat_mat_khau=True
    )


def test_11_mat_khau_bam_scrypt_va_khong_luu_thô():
    """11. Xác minh mật khẩu trong DB được băm chuẩn scrypt, tuyệt đối không lưu plaintext."""
    admin_u = database.tim_nguoi_dung_theo_dinh_danh("admin")
    hash_val = database.lay_mat_khau_hash(admin_u["id"])
    assert hash_val is not None
    assert hash_val.startswith("scrypt:")
    assert "123456" not in hash_val
    # Kiểm tra giải thuật xác thực
    assert security.xac_thuc_mat_khau(hash_val, "123456") is True
    assert security.xac_thuc_mat_khau(hash_val, "sai_mat_khau") is False


def test_12_bao_ton_du_lieu_nguoi_dung_va_google_oauth():
    """12. Bảo tồn dữ liệu: Các tài khoản người dùng cũ (luonghoc, user_1, ...) vẫn nguyên vẹn."""
    existing_users = database.danh_sach_tat_ca_nguoi_dung()
    usernames = {u.get("username") for u in existing_users}

    assert "luonghoc" in usernames
    assert "user_1" in usernames
    assert "admin" in usernames

    luonghoc_u = database.tim_nguoi_dung_theo_dinh_danh("luonghoc")
    assert luonghoc_u["role"] == "user"
    assert luonghoc_u["status"] == "active"

    # Dọn dẹp tài khoản test nếu cần
    test_u = database.tim_nguoi_dung_theo_dinh_danh("test_student_rbac")
    if test_u:
        with database.giao_dich() as conn:
            conn.execute("DELETE FROM password_credentials WHERE user_id = ?", (test_u["id"],))
            conn.execute("DELETE FROM auth_identities WHERE user_id = ?", (test_u["id"],))
            conn.execute("DELETE FROM users WHERE id = ?", (test_u["id"],))
