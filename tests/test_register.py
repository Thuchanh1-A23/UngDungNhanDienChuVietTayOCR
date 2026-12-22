"""Đăng ký tài khoản tự do: luôn vai trò user, chống trùng/mạo danh/hàng loạt, tắt được bằng OCR_ALLOW_REGISTER=0."""
import unittest
from unittest import mock

import helpers
from helpers import anonymous_client, login_client
import app as appmod
import auth
import db


class RegisterTests(unittest.TestCase):
    def setUp(self):
        auth._registered.clear()
        self.c = anonymous_client(appmod.app)

    def reg(self, client=None, **kw):
        body = {"username": "svnguyen", "password": "matkhau1", "confirm_password": "matkhau1", "full_name": "Nguyễn Sinh Viên", **kw}
        return (client or self.c).post("/api/register", json=body)

    def test_register_creates_user_role_and_logs_in(self):
        r = self.reg(username="sv_one")
        self.assertEqual(r.status_code, 200, r.get_json())
        u = r.get_json()["user"]
        self.assertEqual((u["username"], u["role"], u["full_name"]), ("sv_one", "user", "Nguyễn Sinh Viên"))
        me = self.c.get("/api/me").get_json()
        self.assertEqual(me["user"]["username"], "sv_one")                   # đã đăng nhập luôn
        self.assertEqual(self.c.get("/api/docs").status_code, 200)

    def test_client_cannot_choose_role(self):
        r = self.reg(username="sv_hacker", role="admin", active=1)
        self.assertEqual(r.get_json()["user"]["role"], "user")
        self.assertEqual(db.q1("SELECT role FROM users WHERE username='sv_hacker'")["role"], "user")
        self.assertEqual(self.c.get("/api/admin/users").status_code, 403)     # không vào được khu quản trị

    def test_password_is_hashed_and_can_login_later(self):
        self.reg(username="sv_two", password="matkhau2", confirm_password="matkhau2")
        row = db.q1("SELECT password_hash FROM users WHERE username='sv_two'")
        self.assertNotIn("matkhau2", row["password_hash"])
        other = anonymous_client(appmod.app)
        self.assertEqual(other.post("/api/login", json={"username": "sv_two", "password": "matkhau2"}).status_code, 200)

    def test_validation(self):
        self.assertEqual(self.reg(username="a b").status_code, 400)           # ký tự không hợp lệ
        self.assertEqual(self.reg(username="ab").status_code, 400)            # quá ngắn
        self.assertEqual(self.reg(username="sv_x", password="123", confirm_password="123").status_code, 400)
        self.assertEqual(self.reg(username="sv_y", confirm_password="khac").status_code, 400)
        self.assertEqual(self.reg(username="sv_same", password="sv_same", confirm_password="sv_same").status_code, 400)
        self.assertIsNone(db.q1("SELECT id FROM users WHERE username IN ('sv_x','sv_y','sv_same')"))

    def test_duplicate_is_case_insensitive_so_nobody_can_impersonate_admin(self):
        self.assertEqual(self.reg(username="Admin").status_code, 409)
        self.assertEqual(self.reg(username="ADMIN").status_code, 409)
        self.assertEqual(self.reg(username="sv_dup").status_code, 200)
        self.assertEqual(self.reg(client=anonymous_client(appmod.app), username="SV_DUP").status_code, 409)

    def test_rate_limit_per_ip(self):
        for i in range(auth.REGISTER_MAX_PER_HOUR):
            self.assertEqual(self.reg(client=anonymous_client(appmod.app), username=f"sv_rl{i}").status_code, 200)
        r = self.reg(client=anonymous_client(appmod.app), username="sv_rl_over")
        self.assertEqual(r.status_code, 429)
        self.assertIsNone(db.q1("SELECT id FROM users WHERE username='sv_rl_over'"))

    def test_can_be_disabled(self):
        with mock.patch.dict("os.environ", {"OCR_ALLOW_REGISTER": "0"}):
            r = self.reg(username="sv_off")
            self.assertEqual(r.status_code, 403)
            self.assertIsNone(db.q1("SELECT id FROM users WHERE username='sv_off'"))
            page = anonymous_client(appmod.app).get("/login").get_data(as_text=True)
            self.assertNotIn("toRegister", page)
        page = anonymous_client(appmod.app).get("/login").get_data(as_text=True)
        self.assertIn("toRegister", page)                                      # mặc định bật

    def test_cross_origin_post_rejected(self):
        r = self.c.post("/api/register", json={"username": "sv_csrf", "password": "matkhau1"}, headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status_code, 403)
        self.assertIsNone(db.q1("SELECT id FROM users WHERE username='sv_csrf'"))

    def test_history_records_registration(self):
        self.reg(username="sv_hist")
        admin = login_client(appmod.app, "admin", "Admin@123")
        items = admin.get("/api/history?limit=200").get_json()
        text = str(items)
        self.assertIn("sv_hist", text)
        self.assertIn("Đăng ký tài khoản", text)

    def test_two_users_cannot_see_each_others_documents(self):
        a = anonymous_client(appmod.app); b = anonymous_client(appmod.app)
        self.reg(client=a, username="sv_a"); self.reg(client=b, username="sv_b")
        up = a.post("/api/docs/upload", data={"files": [(__import__("io").BytesIO(helpers.png_bytes()), "x.png")], "auto_ocr": "0"}, content_type="multipart/form-data")
        did = up.get_json()["ids"][0]
        self.assertEqual(a.get(f"/api/docs/{did}").status_code, 200)
        self.assertEqual(b.get(f"/api/docs/{did}").status_code, 404)


if __name__ == "__main__":
    unittest.main()
