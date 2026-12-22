"""Hàm áp dụng đề xuất AI (JavaScript, chạy bằng Node) + bảo mật các endpoint AI/xuất mới."""
import json
import os
import shutil
import subprocess
import time
import unittest
from unittest import mock

import helpers
from helpers import login_client
import ai_review
import app as appmod
import db

JS = os.path.join(helpers.ROOT, "static", "js", "aireview.js")


@unittest.skipUnless(shutil.which("node"), "cần Node.js để kiểm thử mã JavaScript")
class ApplyToTextTests(unittest.TestCase):
    def run_js(self, cases):
        code = ("global.window = {}; global.document = {};\n"
                f"require({json.dumps(JS)}); const f = window.AIReview.applyToText;\n"
                f"const cases = {json.dumps(cases)};\n"
                "console.log(JSON.stringify(cases.map(c => f(c[0], c[1], c[2], c[3]))));")
        out = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_cases(self):
        r = self.run_js([
            ["a\nb\nc", "b", "B", 0],                         # thay đúng dòng, không đụng dòng khác
            ["x\nx\nx", "x", "Y", 1],                         # dòng trùng nội dung: đúng lần xuất hiện thứ 2
            ["a\nb", "zzz", "Q", 0],                          # dòng đã bị sửa/không còn: KHÔNG áp dụng
            ["một hai ba bốn", "hai ba", "HAI BA", 0],        # văn bản đã nối dòng: chuỗi con duy nhất -> thay đúng chỗ
            ["lặp lặp", "lặp", "L", 0],                       # chuỗi con xuất hiện 2 lần, không có nguyên dòng: mơ hồ -> không áp dụng
            ["a", "a", "a", 0],                               # không có thay đổi
            ["a", "", "b", 0],
            ["Tiêu đề\n\nDòng 1\nDòng 2", "Dòng 2", "Dòng hai", 0],
        ])
        self.assertEqual(r[0], "a\nB\nc")
        self.assertEqual(r[1], "x\nY\nx")
        self.assertIsNone(r[2])
        self.assertEqual(r[3], "một HAI BA bốn")
        self.assertIsNone(r[4])
        self.assertIsNone(r[5])
        self.assertIsNone(r[6])
        self.assertEqual(r[7], "Tiêu đề\n\nDòng 1\nDòng hai")


class EndpointSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.admin = login_client(appmod.app, "admin", "Admin@123")
        for name in ("secA", "secB"):
            if not db.q1("SELECT id FROM users WHERE username=?", (name,)):
                cls.admin.post("/api/admin/users", json={"username": name, "password": "matkhau1", "role": "user", "full_name": name})
        cls.a = login_client(appmod.app, "secA", "matkhau1")
        cls.b = login_client(appmod.app, "secB", "matkhau1")
        cls.anon = helpers.anonymous_client(appmod.app)

    def test_anonymous_is_rejected_everywhere(self):
        for method, url, body in (("post", "/api/ai/start", {"lines": [{"i": 0, "text": "a"}]}), ("get", "/api/ai/abc", None), ("post", "/api/ai/abc/retry", {}),
                                  ("post", "/api/export-text", {"text": "a", "format": "txt"}), ("post", "/api/export-pdf", {"text": "a"}),
                                  ("post", "/api/docs/1/ai-review", {}), ("get", "/api/docs/1/ai-review", None), ("post", "/api/docs/1/ai-decisions", {})):
            r = getattr(self.anon, method)(url, json=body) if body is not None else getattr(self.anon, method)(url)
            self.assertEqual(r.status_code, 401, f"{method} {url}")

    def test_job_belongs_to_its_owner(self):
        with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "k"}), mock.patch.object(ai_review, "_call", side_effect=lambda p, d, im=None: (json.dumps({"lines": [{"i": 0, "s": "ok"}]}), "STOP", "m")):
            jid = self.a.post("/api/ai/start", json={"lines": [{"i": 0, "text": "xin chào", "conf": 90}]}).get_json()["job_id"]
            self.assertEqual(self.b.get(f"/api/ai/{jid}").status_code, 404)
            self.assertEqual(self.b.post(f"/api/ai/{jid}/retry").status_code, 409)
            for _ in range(100):
                j = self.a.get(f"/api/ai/{jid}").get_json()
                if j["state"] != "running":
                    break
                time.sleep(0.02)
            self.assertEqual(j["state"], "complete")
            self.assertEqual(self.admin.get(f"/api/ai/{jid}").status_code, 200)       # quản trị viên xem được

    def test_input_validation(self):
        with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "k"}):
            self.assertEqual(self.a.post("/api/ai/start", json={"lines": []}).status_code, 400)
            self.assertEqual(self.a.post("/api/ai/start", json={"lines": "x"}).status_code, 400)
            self.assertEqual(self.a.post("/api/ai/start", json={"lines": [{"i": 0, "text": "a"}, {"i": 0, "text": "b"}]}).status_code, 400)   # trùng số dòng
            self.assertEqual(self.a.post("/api/ai/start", data="không phải json", content_type="application/json").status_code, 400)
        r = self.a.post("/api/export-text", json={"text": "x" * (appmod.MAX_EXPORT_CHARS + 1), "format": "txt"})
        self.assertEqual(r.status_code, 413)

    def test_filename_cannot_inject_path_or_header(self):
        r = self.a.post("/api/export-text", json={"text": "a", "format": "txt", "filename": "../../x\r\nSet-Cookie: a=b"})
        self.assertEqual(r.status_code, 200)
        cd = r.headers["Content-Disposition"]
        self.assertNotIn("..", cd)
        self.assertNotIn("\n", cd)


if __name__ == "__main__":
    unittest.main()
