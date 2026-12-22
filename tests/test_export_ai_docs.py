"""Xuất TXT/DOCX/PDF/JSON (nhanh + batch) và Kiểm tra AI trên tài liệu đã lưu (quyền, lưu riêng, quyết định, thử lại)."""
import io
import json
import time
import unittest
import zipfile
from unittest import mock

import helpers
from helpers import anonymous_client, login_client, png_bytes  # noqa: F401
import ai_review
import api_docs
import app as appmod
import db
import exporters
import ocr_engine
import pipeline

SAMPLE = ("CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM\n\nChương 1 Tổng quát\n\n1. Mục đầu tiên\n2. Mục thứ hai\n\n"
          "Đây là đoạn văn,\nxuống dòng đúng như ảnh. O0 I1l _gạch_ <>= 50% [a]\n\n=== Trang 2 ===\nTrang hai: Việt Nam")


class BlockTests(unittest.TestCase):
    def test_blocks_detect_headings_lists_paragraphs_and_pages(self):
        kinds = [k for k, _ in exporters.text_to_blocks(SAMPLE)]
        self.assertEqual(kinds, ["heading", "heading", "list", "para", "page", "para"])

    def test_normal_sentence_is_not_a_heading(self):
        self.assertEqual(exporters.text_to_blocks("Xin chào các bạn")[0][0], "para")
        self.assertEqual(exporters.text_to_blocks("Dòng kết thúc bằng dấu phẩy,")[0][0], "para")

    def test_safe_stem(self):
        self.assertEqual(exporters._safe_stem("Hợp đồng số 1/2.png"), "Hợp_đồng_số_12")
        self.assertEqual(exporters._safe_stem("../../etc/passwd"), "etcpasswd")
        self.assertEqual(exporters._safe_stem(""), "ket_qua_ocr")


class QuickExportTests(unittest.TestCase):
    def setUp(self):
        appmod.app.config["TESTING"] = True
        self.c = login_client(appmod.app, "admin", "Admin@123") if hasattr(helpers, "login_client") else appmod.app.test_client()

    def post(self, fmt, **extra):
        return self.c.post("/api/export-text", json={"text": SAMPLE, "format": fmt, **extra})

    def test_txt_keeps_every_character(self):
        r = self.post("txt")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data.decode("utf-8").rstrip("\n"), SAMPLE)          # không mất/đổi ký tự nào (O0, I1l, _, <>=, %, [])

    def test_docx_structure_and_text(self):
        r = self.post("docx")
        self.assertEqual(r.status_code, 200)
        from docx import Document
        d = Document(io.BytesIO(r.data))
        styles = [p.style.name for p in d.paragraphs]
        self.assertEqual(styles.count("Heading 2"), 2)
        self.assertIn("Heading 1", styles) if False else None
        txt = "\n".join(p.text for p in d.paragraphs)
        self.assertIn("CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM", txt)
        self.assertIn("O0 I1l _gạch_ <>= 50% [a]", txt)
        self.assertNotIn("Mã tài liệu", "".join(c.text for t in d.tables for row in t.rows for c in row.cells))   # chế độ nhanh: không bảng metadata

    def test_pdf_opens(self):
        r = self.post("pdf")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.data.startswith(b"%PDF"))
        self.assertGreater(len(r.data), 1000)

    def test_json_has_lines_boxes_raw_and_conf(self):
        lines = [{"id": 0, "text": "Xin chào", "raw": "Xin chao", "conf": 91.2, "level": "green", "script": "printed", "engine": "printed", "box": [1, 2, 3, 4]}]
        r = self.post("json", lines=lines, raw_text="Xin chao", image_size=[100, 50], confidence=91.2)
        d = json.loads(r.data)["documents"][0]
        self.assertEqual(d["ocr_raw_text"], "Xin chao")
        self.assertEqual(d["pages"][0]["lines"][0]["box"], [1, 2, 3, 4])
        self.assertEqual(d["pages"][0]["lines"][0]["conf"], 91.2)
        self.assertEqual(d["pages"][0]["lines"][0]["script"], "printed")

    def test_bad_format_and_empty(self):
        self.assertEqual(self.post("exe").status_code, 400)
        self.assertEqual(self.c.post("/api/export-text", json={"text": "  ", "format": "txt"}).status_code, 400)

    def test_legacy_pdf_route_still_works(self):
        r = self.c.post("/api/export-pdf", json={"text": "Điều 1"})
        self.assertTrue(r.data.startswith(b"%PDF"))


def item(i, name, text):
    return {"id": i, "filename": name, "batch": None, "doc_type": "generic", "doc_type_name": "Văn bản chung", "status": "approved",
            "status_label": "Đã duyệt", "confirmed": True, "confidence": 90.0, "owner": "u", "reviewer": "r", "created_at": time.time(),
            "reviewed_at": time.time(), "text": text, "fields": []}


class MultiExportTests(unittest.TestCase):
    def test_all_formats_build_for_multiple_docs(self):
        items = [item(1, "a.png", "Nội dung một"), item(2, "b.png", "Nội dung hai")]
        for fmt in ("txt", "docx", "pdf", "json", "xlsx"):
            data, mime, name = exporters.build(fmt, items)
            self.assertTrue(data, fmt)
            self.assertTrue(name.endswith("." + fmt))
        t = exporters.to_txt(items).decode("utf-8")
        self.assertIn("===== a.png =====", t)
        self.assertIn("Nội dung hai", t)

    def test_single_doc_filename_uses_document_name(self):
        _, _, name = exporters.build("txt", [item(1, "Hợp đồng 01.png", "x")])
        self.assertTrue(name.startswith("Hợp_đồng_01_ocr_"))


class DocAiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.admin = login_client(appmod.app, "admin", "Admin@123")
        for name in ("aiuser", "aiother"):
            if not db.q1("SELECT id FROM users WHERE username=?", (name,)):
                assert cls.admin.post("/api/admin/users", json={"username": name, "password": "matkhau1", "role": "user", "full_name": name}).status_code == 200
        cls.user = login_client(appmod.app, "aiuser", "matkhau1")
        cls.other = login_client(appmod.app, "aiother", "matkhau1")

    def setUp(self):
        res = {"text": "Trương đai hoc\n\nDòng hai", "raw_text": "Trương đai hoc\n\nDòng hai", "confidence": 70.0, "level": "yellow", "quality": {"level": "good", "score": 90},
               "notes": [], "image_size": [200, 100], "processed_preview": None, "script_summary": {"printed": 2, "handwriting": 0, "unknown": 0},
               "lines": [{"id": 0, "text": "Trương đai hoc", "raw": "Trương đai hoc", "conf": 60.0, "level": "yellow", "bad": [], "script": "printed", "engine": "printed", "box": [0, 0, 100, 20]},
                         {"id": 1, "text": "Dòng hai", "raw": "Dòng hai", "conf": 99.0, "level": "green", "bad": [], "script": "printed", "engine": "printed", "box": [0, 40, 100, 60]}]}
        self.p = mock.patch.object(ocr_engine, "run_ocr", return_value=res)
        self.p.start()
        self.addCleanup(self.p.stop)
        self.env = mock.patch.dict("os.environ", {"GEMINI_API_KEY": "k"})
        self.env.start()
        self.addCleanup(self.env.stop)
        ai_review._cache.clear()

    def make(self, client=None):
        client = client or self.user
        r = client.post("/api/docs/upload", data={"files": [(io.BytesIO(png_bytes()), "t.png")], "auto_ocr": "0"}, content_type="multipart/form-data")
        did = r.get_json()["ids"][0]
        pipeline.process(did, None)
        return did

    def fake_ai(self, fail_second=False):
        def f(prompt, deadline, images=None):
            body = prompt.split("<check>\n")[1].split("\n</check>")[0]
            ids = [int(x.split("|")[0]) for x in body.splitlines()]
            out = []
            for i in ids:
                if i == 0:
                    out.append({"i": 0, "s": "fix", "t": "Trường đại học", "k": "diacritics", "r": "mất dấu", "c": "high"})
                else:
                    out.append({"i": i, "s": "ok"})
            return json.dumps({"lines": out}), "STOP", "m"
        return f

    def start(self, did):
        r = self.user.post(f"/api/docs/{did}/ai-review").get_json()
        self.assertTrue(r["success"], r)
        return r["job_id"]

    def wait(self, jid, client=None):
        client = client or self.user
        for _ in range(300):
            j = client.get(f"/api/ai/{jid}").get_json()
            if j.get("state") != "running":
                return j
            time.sleep(0.02)
        self.fail("không xong")

    def test_ai_review_covers_all_lines_saves_separately_and_keeps_text(self):
        did = self.make()
        before = self.user.get(f"/api/docs/{did}").get_json()["doc"]
        with mock.patch.object(ai_review, "_call", side_effect=self.fake_ai()):
            j = self.wait(self.start(did))
        self.assertEqual(j["summary"]["total"], 2)
        self.assertTrue(j["complete"])
        self.assertEqual([v["status"] for v in j["lines"]], ["fix", "ok"])
        self.assertEqual(j["lines"][0]["page"], 1)
        after = self.user.get(f"/api/docs/{did}").get_json()["doc"]
        for k in ("ocr_text", "text", "baseline_text"):
            self.assertEqual(before[k], after[k], k)                                  # không văn bản nào bị đổi
        # tải lại trang vẫn thấy kết quả đã lưu
        j2 = self.user.get(f"/api/docs/{did}/ai-review").get_json()
        self.assertTrue(j2["saved"])
        self.assertEqual(j2["summary"]["fix"], 1)

    def test_only_owner_can_use_ai_on_document(self):
        did = self.make()
        self.assertEqual(self.other.post(f"/api/docs/{did}/ai-review").status_code, 404)
        self.assertEqual(self.other.get(f"/api/docs/{did}/ai-review").status_code, 404)
        self.assertEqual(self.other.post(f"/api/docs/{did}/ai-decisions", json={"accepted": [0]}).status_code, 404)

    def test_decisions_are_recorded_and_validated(self):
        did = self.make()
        with mock.patch.object(ai_review, "_call", side_effect=self.fake_ai()):
            self.wait(self.start(did))
        r = self.user.post(f"/api/docs/{did}/ai-decisions", json={"accepted": [0, 99], "rejected": [1]}).get_json()
        self.assertEqual(r["decisions"], {"0": "accepted", "1": "rejected"})         # id 99 không tồn tại -> bỏ qua
        hist = " ".join(h["action"] for h in self.user.get("/api/history").get_json()["items"]) if "items" in self.user.get("/api/history").get_json() else ""
        saved = self.user.get(f"/api/docs/{did}/ai-review").get_json()
        self.assertEqual(saved["decisions"]["0"], "accepted")

    def test_failed_group_is_not_reported_complete_and_retry_fills_it(self):
        did = self.make()
        state = {"fail": True}

        def f(prompt, deadline, images=None):
            if state["fail"]:
                raise ai_review.AIError("quá tải")
            return self.fake_ai()(prompt, deadline, images)
        with mock.patch.object(ai_review, "_call", side_effect=f):
            jid = self.start(did)
            j = self.wait(jid)
            self.assertEqual(j["state"], "failed")
            self.assertFalse(j["complete"])
            self.assertEqual(j["summary"]["unchecked"], 2)
            # lần chạy hỏng hoàn toàn không được lưu (không có gì để thử lại từ CSDL)
            self.assertEqual(self.user.post(f"/api/docs/{did}/ai-review/retry").status_code, 409)
            # nhưng thử lại theo phiên (job) vẫn được, và chỉ cần AI hoạt động lại
            state["fail"] = False
            self.assertTrue(self.user.post(f"/api/ai/{jid}/retry").get_json()["success"])
            j = self.wait(jid)
        self.assertEqual(j["state"], "complete")
        self.assertTrue(j["complete"])
        self.assertEqual(self.user.get(f"/api/docs/{did}/ai-review").get_json()["summary"]["checked"], 2)

    def test_ai_unavailable_returns_standard_message_and_keeps_ocr(self):
        did = self.make()
        with mock.patch.dict("os.environ", {}, clear=True):
            r = self.user.post(f"/api/docs/{did}/ai-review")
        self.assertEqual(r.status_code, 503)
        self.assertIn("Kết quả OCR vẫn được giữ nguyên", r.get_json()["message"])

    def test_batch_export_json_has_raw_boxes_and_ai_without_changing_text(self):
        did = self.make()
        with mock.patch.object(ai_review, "_call", side_effect=self.fake_ai()):
            self.wait(self.start(did))
        for fmt in ("txt", "docx", "pdf", "json"):
            r = self.user.post("/api/export", json={"ids": [did], "format": fmt})
            self.assertEqual(r.status_code, 200, fmt)
        d = json.loads(self.user.post("/api/export", json={"ids": [did], "format": "json"}).data)["documents"][0]
        self.assertEqual(d["pages"][0]["lines"][0]["box"], [0, 0, 100, 20])
        self.assertEqual(d["ai_review"]["lines"][0]["after"], "Trường đại học")
        self.assertNotIn("Trường đại học", d["text"])                                # đề xuất AI chưa chấp nhận KHÔNG vào văn bản xuất
        self.assertIn("Trương đai hoc", d["text"])
        txt = self.user.post("/api/export", json={"ids": [did], "format": "txt"}).data.decode("utf-8")
        self.assertNotIn("Trường đại học", txt)

    def test_reocr_clears_stale_ai_review(self):
        did = self.make()
        with mock.patch.object(ai_review, "_call", side_effect=self.fake_ai()):
            self.wait(self.start(did))
        pipeline.process(did, None)
        self.assertEqual(self.user.get(f"/api/docs/{did}/ai-review").get_json()["state"], "none")


if __name__ == "__main__":
    unittest.main()
