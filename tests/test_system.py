"""Kiểm thử các module hệ thống: đăng nhập/phân quyền, tài liệu & lô, trích xuất trường, duyệt, xuất file, lịch sử, đánh giá."""
import base64
import io
import json
import time
import unittest
from unittest import mock

import helpers
from helpers import anonymous_client, login_client, png_bytes, pdf_bytes

import app as appmod
import db
import exporters
import extract
import ocr_engine
import pipeline

INVOICE_LINES = [
    "HÓA ĐƠN GIÁ TRỊ GIA TĂNG",
    "Ký hiệu: 1C24TAA",
    "Số: 0000123",
    "Ngày 05 tháng 03 năm 2024",
    "Đơn vị bán hàng: CÔNG TY TNHH ABC VIỆT NAM",
    "Mã số thuế: 0101234567",
    "Địa chỉ: 12 Lê Lợi, Quận 1, TP Hồ Chí Minh",
    "Họ tên người mua hàng: Nguyễn Văn An",
    "Tên đơn vị: CÔNG TY CỔ PHẦN XYZ",
    "Mã số thuế: 0309876543-001",
    "Cộng tiền hàng: 10.000.000",
    "Thuế suất GTGT: 10%  Tiền thuế GTGT: 1.000.000",
    "Tổng cộng tiền thanh toán: 11.000.000",
    "Số tiền viết bằng chữ: Mười một triệu đồng chẵn.",
]


def tiny_jpeg_data_url():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (200, 300), "white").save(buf, "JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def ocr_stub(lines=INVOICE_LINES):
    def run(image, **kw):
        ls = [{"text": t, "conf": 96.0 if i % 5 else 70.0, "level": "green" if i % 5 else "yellow", "bad": [], "refined": False,
               "box": [10, 10 + i * 20, 180, 26 + i * 20]} for i, t in enumerate(lines)]
        return {"text": "\n".join(lines), "lines": ls, "confidence": 92.5, "level": "green", "bad_words": 0, "quality": None,
                "notes": [], "rotation": 0, "deskew": 0.0, "processed_preview": tiny_jpeg_data_url(),
                "image_size": [200, 300], "elapsed_ms": 5}
    return run


class ExtractTests(unittest.TestCase):
    def setUp(self):
        self.lines = extract.lines_from_text("\n".join(INVOICE_LINES))
        self.tpl, err = extract.validate_template(extract.INVOICE)
        self.assertIsNone(err)

    def get(self):
        return {f["key"]: f["value"] for f in extract.extract_fields(self.tpl, self.lines)}

    def test_invoice_fields(self):
        v = self.get()
        self.assertEqual(v["invoice_series"], "1C24TAA")
        self.assertEqual(v["invoice_no"], "0000123")
        self.assertEqual(v["invoice_date"], "05/03/2024")
        self.assertEqual(v["seller_name"], "CÔNG TY TNHH ABC VIỆT NAM")
        self.assertEqual(v["seller_tax_code"], "0101234567")
        self.assertEqual(v["buyer_tax_code"], "0309876543-001")
        self.assertEqual(v["buyer_name"], "Nguyễn Văn An")
        self.assertEqual(v["subtotal"], "10.000.000")
        self.assertEqual(v["vat_rate"], "10%")
        self.assertEqual(v["vat_amount"], "1.000.000")
        self.assertEqual(v["total"], "11.000.000")
        self.assertIn("Mười một triệu", v["total_words"])

    def test_missing_field_is_empty_not_guessed(self):
        lines = extract.lines_from_text("Hóa đơn\nSố: 12\n")
        v = {f["key"]: f["value"] for f in extract.extract_fields(self.tpl, lines)}
        self.assertEqual(v["total"], "")
        self.assertEqual(v["buyer_tax_code"], "")

    def test_ocr_without_diacritics_still_matches(self):
        lines = extract.lines_from_text("Tong cong tien thanh toan: 5.500.000\nMa so thue: 0101234567")
        v = {f["key"]: f["value"] for f in extract.extract_fields(self.tpl, lines)}
        self.assertEqual(v["total"], "5.500.000")
        self.assertEqual(v["seller_tax_code"], "0101234567")

    def test_money_and_date_and_tax_normalizers(self):
        self.assertEqual(extract.coerce("money", "1.234.567,00 đ"), "1.234.567")
        self.assertEqual(extract.coerce("money", "VND 12 500 000"), "12.500.000")
        self.assertEqual(extract.coerce("date", "ngày 5/3/2024"), "05/03/2024")
        self.assertIsNone(extract.coerce("date", "ngày 45/13/2024"))
        self.assertEqual(extract.coerce("tax_code", "MST: 0 1 0 1234567"), "0101234567")
        self.assertIsNone(extract.coerce("tax_code", "12345"))

    def test_detect_type(self):
        tpls = {"invoice": extract.INVOICE}
        self.assertEqual(extract.detect_type(tpls, self.lines), "invoice")
        self.assertEqual(extract.detect_type(tpls, extract.lines_from_text("Công văn số 12\nV/v xin nghỉ")), "generic")

    def test_page_marks_ignored_and_page_tracked(self):
        ls = extract.lines_from_text("=== Trang 1 ===\nA\n=== Trang 2 ===\nB")
        self.assertEqual([(l["text"], l["page"]) for l in ls], [("A", 1), ("B", 2)])

    def test_validate_template_rejects_bad_input(self):
        for bad in (None, {}, {"fields": []}, {"fields": [{"key": "Bad Key", "rules": []}]},
                    {"fields": [{"key": "a", "type": "x", "rules": [{"kind": "label", "labels": ["a"]}]}]},
                    {"fields": [{"key": "a", "rules": [{"kind": "regex", "pattern": "("}]}]},
                    {"fields": [{"key": "a", "rules": [{"kind": "regex", "pattern": "a", "occurrence": 0}]}]}):
            self.assertIsNotNone(extract.validate_template(bad)[1], bad)


class SystemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        appmod.app.config["TESTING"] = True
        cls.admin = login_client(appmod.app, "admin", "Admin@123")
        for name, role in (("annv", "user"), ("binhtt", "user"), ("duyet", "reviewer")):
            if not db.q1("SELECT id FROM users WHERE username=?", (name,)):
                r = cls.admin.post("/api/admin/users", json={"username": name, "password": "matkhau1", "role": role, "full_name": name})
                assert r.status_code == 200, r.get_json()
        cls.user = login_client(appmod.app, "annv", "matkhau1")
        cls.other = login_client(appmod.app, "binhtt", "matkhau1")
        cls.rev = login_client(appmod.app, "duyet", "matkhau1")

    def setUp(self):
        self.patch = mock.patch.object(ocr_engine, "run_ocr", side_effect=ocr_stub())
        self.patch.start()
        self.addCleanup(self.patch.stop)

    # ---------- helpers
    def upload(self, client, files, **form):
        data = {"files": [(io.BytesIO(c), n) for n, c in files], "auto_ocr": "0"}
        data.update(form)
        return client.post("/api/docs/upload", data=data, content_type="multipart/form-data")

    def make_doc(self, client=None, ocr=True, name="hd1.png", **form):
        client = client or self.user
        form.setdefault("doc_type", "auto")     # các test này kiểm tra cơ chế tự nhận loại; mặc định của hệ thống là 'generic'
        r = self.upload(client, [(name, png_bytes())], **form)
        self.assertEqual(r.status_code, 200, r.get_json())
        did = r.get_json()["ids"][0]
        if ocr:
            pipeline.process(did, None)
        return did

    def detail(self, client, did):
        return client.get(f"/api/docs/{did}").get_json()["doc"]

    # ---------- đăng nhập & phân quyền
    def test_login_required_everywhere(self):
        c = anonymous_client(appmod.app)
        for url in ("/", "/documents", "/history", "/review/1"):
            r = c.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/login", r.headers["Location"])
        for url in ("/api/docs", "/api/ocr", "/api/history", "/api/me"):
            self.assertEqual(c.get(url).status_code if url != "/api/ocr" else c.post(url).status_code, 401, url)
        self.assertEqual(c.get("/login").status_code, 200)
        self.assertEqual(c.get("/api/health").status_code, 200)

    def test_wrong_password_and_lockout(self):
        c = anonymous_client(appmod.app)
        r = c.post("/api/login", json={"username": "admin", "password": "sai"})
        self.assertEqual(r.status_code, 401)
        for _ in range(6):
            r = c.post("/api/login", json={"username": "ghost", "password": "x"})
        self.assertEqual(r.status_code, 429)

    def test_cross_origin_post_rejected(self):
        r = self.user.post("/api/docs/delete", json={"ids": [1]}, headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status_code, 403)

    def test_role_pages_and_admin_api(self):
        self.assertEqual(self.user.get("/admin").status_code, 403)
        self.assertEqual(self.user.get("/evaluation").status_code, 403)
        self.assertEqual(self.user.get("/api/admin/users").status_code, 403)
        self.assertEqual(self.rev.get("/admin").status_code, 403)
        self.assertEqual(self.rev.get("/evaluation").status_code, 200)
        self.assertEqual(self.admin.get("/admin").status_code, 200)
        self.assertEqual(self.rev.post("/api/docs/upload", data={}).status_code, 403)   # người duyệt không tải lên

    def test_admin_cannot_lock_or_demote_self(self):
        me = db.q1("SELECT id FROM users WHERE username='admin'")["id"]
        self.assertEqual(self.admin.patch(f"/api/admin/users/{me}", json={"active": False}).status_code, 400)
        self.assertEqual(self.admin.patch(f"/api/admin/users/{me}", json={"role": "user"}).status_code, 400)

    def test_change_password(self):
        r = self.user.post("/api/me/password", json={"old_password": "nope", "new_password": "abcdef"})
        self.assertEqual(r.status_code, 400)
        r = self.user.post("/api/me/password", json={"old_password": "matkhau1", "new_password": "12"})
        self.assertEqual(r.status_code, 400)

    def test_duplicate_and_invalid_user(self):
        self.assertEqual(self.admin.post("/api/admin/users", json={"username": "annv", "password": "matkhau1", "role": "user"}).status_code, 409)
        self.assertEqual(self.admin.post("/api/admin/users", json={"username": "x y", "password": "matkhau1", "role": "user"}).status_code, 400)
        self.assertEqual(self.admin.post("/api/admin/users", json={"username": "zed", "password": "matkhau1", "role": "boss"}).status_code, 400)

    # ---------- tài liệu & lô
    def test_batch_upload_and_validation(self):
        r = self.upload(self.user, [("a.png", png_bytes()), ("b.pdf", pdf_bytes(2)), ("c.exe", b"MZ"), ("d.png", b"not an image")],
                        batch_name="Lô thử")
        d = r.get_json()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(d["ids"]), 2)
        self.assertEqual(len(d["rejected"]), 2)
        self.assertTrue(d["batch_id"])
        docs = {x["filename"]: x for x in self.user.get(f"/api/docs?batch_id={d['batch_id']}").get_json()["docs"]}
        self.assertEqual(docs["b.pdf"]["pages"], 2)
        self.assertEqual(docs["a.png"]["status"], "uploaded")
        b = [x for x in self.user.get("/api/batches").get_json()["batches"] if x["id"] == d["batch_id"]][0]
        self.assertEqual((b["name"], b["total"]), ("Lô thử", 2))

    def test_default_type_is_generic_not_invoice(self):
        """OCR tổng quát: không tự suy luận hóa đơn/trích trường chuyên biệt nếu người dùng không chọn."""
        r = self.upload(self.user, [("a.png", png_bytes())])
        did = r.get_json()["ids"][0]
        self.assertEqual(self.detail(self.user, did)["doc_type"], "generic")

    def test_upload_nothing_and_bad_type(self):
        self.assertEqual(self.user.post("/api/docs/upload", data={}).status_code, 400)
        r = self.upload(self.user, [("a.png", png_bytes())], doc_type="khong_co")
        self.assertEqual(r.status_code, 400)

    def test_users_only_see_own_documents(self):
        did = self.make_doc(self.user)
        self.assertEqual(self.other.get(f"/api/docs/{did}").status_code, 404)
        self.assertNotIn(did, [d["id"] for d in self.other.get("/api/docs").get_json()["docs"]])
        self.assertEqual(self.other.put(f"/api/docs/{did}", json={"text": "x"}).status_code, 404)
        self.assertEqual(self.other.delete(f"/api/docs/{did}").status_code, 404)
        self.assertEqual(self.other.get(f"/api/docs/{did}/image").status_code, 404)
        self.assertIn(did, [d["id"] for d in self.rev.get("/api/docs").get_json()["docs"]])      # người duyệt thấy tất cả
        self.assertEqual(self.rev.get(f"/api/docs/{did}").status_code, 200)

    def test_pipeline_ocr_and_extraction(self):
        did = self.make_doc()
        d = self.detail(self.user, did)
        self.assertEqual(d["status"], "ocr_done")
        self.assertEqual(d["doc_type"], "invoice")                   # tự nhận ra loại tài liệu
        vals = {f["key"]: f["value"] for f in d["fields"]}
        self.assertEqual(vals["total"], "11.000.000")
        self.assertEqual(d["confidence"], 91.7)   # tính từ các dòng (cùng công thức với Nhận diện nhanh), không lấy số 92.5 gán cứng của bộ giả
        self.assertEqual(d["pages_info"][0]["image_size"], [200, 300])
        img = self.user.get(f"/api/docs/{did}/image?page=1&kind=processed")
        self.assertEqual((img.status_code, img.mimetype), (200, "image/jpeg"))
        self.assertEqual(self.user.get(f"/api/docs/{did}/image?page=1&kind=original").status_code, 200)
        self.assertEqual(self.user.get(f"/api/docs/{did}/image?page=9").status_code, 404)

    def test_pdf_multipage_pipeline(self):
        r = self.upload(self.user, [("multi.pdf", pdf_bytes(3))])
        did = r.get_json()["ids"][0]
        pipeline.process(did, None)
        d = self.detail(self.user, did)
        self.assertEqual(d["status"], "ocr_done")
        self.assertEqual(len(d["pages_info"]), 3)
        self.assertIn("=== Trang 3 ===", d["ocr_text"])

    def test_queue_worker_runs_in_background(self):
        r = self.upload(self.user, [("q1.png", png_bytes()), ("q2.png", png_bytes())], auto_ocr="1")
        ids = r.get_json()["ids"]
        self.assertEqual(r.get_json()["queued"], 2)
        deadline = time.time() + 20
        while time.time() < deadline:
            if all(self.detail(self.user, i)["status"] == "ocr_done" for i in ids):
                break
            time.sleep(0.2)
        self.assertTrue(all(self.detail(self.user, i)["status"] == "ocr_done" for i in ids))

    def test_ocr_error_marks_document(self):
        did = self.make_doc(ocr=False)
        with mock.patch.object(ocr_engine, "run_ocr", side_effect=RuntimeError("hỏng")):
            pipeline.process(did, None)
        d = self.detail(self.user, did)
        self.assertEqual(d["status"], "error")
        self.assertIn("hỏng", d["error"])

    def test_no_text_page_is_not_fatal(self):
        did = self.make_doc(ocr=False)
        with mock.patch.object(ocr_engine, "run_ocr", side_effect=ocr_engine.NoTextFound()):
            pipeline.process(did, None)
        self.assertEqual(self.detail(self.user, did)["status"], "ocr_done")

    # ---------- sửa, duyệt
    def test_edit_submit_approve_flow(self):
        did = self.make_doc()
        d = self.detail(self.user, did)
        fields = [{"key": f["key"], "value": ("12.000.000" if f["key"] == "total" else f["value"])} for f in d["fields"]]
        r = self.user.put(f"/api/docs/{did}", json={"text": "Văn bản đã sửa", "fields": fields})
        self.assertEqual(r.status_code, 200)
        d = self.detail(self.user, did)
        self.assertEqual(d["text"], "Văn bản đã sửa")
        self.assertEqual(d["ocr_text"].splitlines()[0], INVOICE_LINES[0])        # bản máy đọc KHÔNG bị ghi đè
        self.assertEqual({f["key"]: f["value"] for f in d["fields"]}["total"], "12.000.000")
        self.assertEqual(self.user.post(f"/api/docs/{did}/approve", json={}).status_code, 403)     # user không duyệt được
        self.assertEqual(self.rev.post(f"/api/docs/{did}/approve", json={}).status_code, 400)       # chưa gửi duyệt
        self.assertEqual(self.other.post(f"/api/docs/{did}/submit").status_code, 404)
        self.assertEqual(self.user.post(f"/api/docs/{did}/submit").status_code, 200)
        self.assertEqual(self.detail(self.user, did)["status"], "pending_review")
        self.assertFalse(self.detail(self.user, did)["can_edit"])                                  # đã gửi: người dùng hết sửa được
        self.assertEqual(self.user.put(f"/api/docs/{did}", json={"text": "x"}).status_code, 403)
        self.assertEqual(self.user.delete(f"/api/docs/{did}").status_code, 403)                    # đang chờ duyệt: không xóa
        self.assertEqual(self.rev.post(f"/api/docs/{did}/reject", json={}).status_code, 400)       # từ chối phải có lý do
        self.assertEqual(self.rev.put(f"/api/docs/{did}", json={"text": "Người duyệt sửa"}).status_code, 200)
        r = self.rev.post(f"/api/docs/{did}/approve", json={"note": "OK"})
        self.assertEqual(r.status_code, 200)
        d = self.detail(self.rev, did)
        self.assertEqual((d["status"], d["text"], d["reviewer"]), ("approved", "Người duyệt sửa", "duyet"))
        self.assertFalse(self.detail(self.user, did)["can_edit"])
        self.assertEqual(self.user.delete(f"/api/docs/{did}").status_code, 403)                    # đã duyệt: người dùng không xóa
        self.assertEqual(self.user.put(f"/api/docs/{did}", json={"text": "hack"}).status_code, 403)
        # mở lại -> bản xác nhận bị bỏ
        self.assertEqual(self.rev.post(f"/api/docs/{did}/reopen").status_code, 200)
        self.assertEqual(self.detail(self.rev, did)["status"], "ocr_done")

    def test_reject_then_resubmit(self):
        did = self.make_doc()
        self.user.post(f"/api/docs/{did}/submit")
        r = self.rev.post(f"/api/docs/{did}/reject", json={"note": "Sai tổng tiền"})
        self.assertEqual(r.status_code, 200)
        d = self.detail(self.user, did)
        self.assertEqual((d["status"], d["review_note"]), ("rejected", "Sai tổng tiền"))
        self.assertTrue(d["can_edit"] and d["can_submit"])
        self.assertEqual(self.user.post(f"/api/docs/{did}/submit").status_code, 200)

    def test_restore_and_reextract(self):
        did = self.make_doc()
        self.user.put(f"/api/docs/{did}", json={"text": "Tổng cộng tiền thanh toán: 99.000"})
        r = self.user.post(f"/api/docs/{did}/re-extract", json={"text": "Tổng cộng tiền thanh toán: 99.000", "doc_type": "invoice"})
        self.assertEqual({f["key"]: f["value"] for f in r.get_json()["doc"]["fields"]}["total"], "99.000")
        r = self.user.post(f"/api/docs/{did}/restore")
        d = r.get_json()["doc"]
        self.assertEqual(d["text"], d["ocr_text"])
        self.assertEqual({f["key"]: f["value"] for f in d["fields"]}["total"], "11.000.000")

    def test_change_doc_type_reextracts(self):
        did = self.make_doc()
        r = self.user.put(f"/api/docs/{did}", json={"doc_type": "generic"})
        self.assertEqual(r.status_code, 200)
        d = self.detail(self.user, did)
        self.assertEqual(d["doc_type"], "generic")
        self.assertIn("doc_number", [f["key"] for f in d["fields"]])

    def test_bulk_ocr_skips_locked(self):
        a, b = self.make_doc(), self.make_doc()
        self.user.post(f"/api/docs/{b}/submit")
        r = self.user.post("/api/docs/ocr", json={"ids": [a, b, 999999]}).get_json()
        self.assertEqual(r["queued"], 1)
        self.assertEqual(len(r["skipped"]), 2)
        time.sleep(1.0)

    def test_bulk_delete_and_files_removed(self):
        import os
        did = self.make_doc()
        folder = pipeline.doc_dir(did)
        self.assertTrue(os.path.isdir(folder))
        r = self.user.post("/api/docs/delete", json={"ids": [did]}).get_json()
        self.assertEqual(r["deleted"], 1)
        self.assertFalse(os.path.exists(folder))

    # ---------- xuất kết quả
    def export(self, client, ids, fmt, **kw):
        return client.post("/api/export", json=dict({"ids": ids, "format": fmt}, **kw))

    def test_export_docx_xlsx_json(self):
        a, b = self.make_doc(), self.make_doc()
        r = self.export(self.user, [a, b], "json")
        self.assertEqual(r.status_code, 200)
        data = json.loads(r.data.decode("utf-8"))
        self.assertEqual(data["count"], 2)
        self.assertEqual(data["documents"][0]["fields"]["total"], "11.000.000")
        self.assertFalse(data["documents"][0]["confirmed"])

        r = self.export(self.user, [a, b], "docx")
        self.assertEqual(r.status_code, 200)
        from docx import Document
        doc = Document(io.BytesIO(r.data))
        text = "\n".join(p.text for p in doc.paragraphs)
        self.assertIn("Mười một triệu", " ".join(c.text for t in doc.tables for row in t.rows for c in row.cells) + text)
        self.assertIn("CHƯA xác nhận", " ".join(c.text for t in doc.tables for row in t.rows for c in row.cells))

        r = self.export(self.user, [a, b], "xlsx")
        self.assertEqual(r.status_code, 200)
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(r.data))
        ws = wb["Tổng hợp"]
        heads = [c.value for c in ws[1]]
        self.assertIn("Tổng tiền thanh toán", heads)
        self.assertEqual(ws.cell(row=2, column=heads.index("Tổng tiền thanh toán") + 1).value, "11.000.000")
        self.assertEqual(ws.max_row, 3)
        self.assertIn("Văn bản", wb.sheetnames)

    def test_export_only_approved_and_permissions(self):
        did = self.make_doc()
        r = self.export(self.user, [did], "json", only_approved=True)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.export(self.other, [did], "json").status_code, 400)      # không xuất được tài liệu người khác
        self.user.post(f"/api/docs/{did}/submit")
        self.rev.post(f"/api/docs/{did}/approve", json={})
        r = self.export(self.user, [did], "json", only_approved=True)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(json.loads(r.data)["documents"][0]["confirmed"])
        self.assertEqual(self.export(self.user, [did], "csv").status_code, 400)
        self.assertEqual(self.export(self.user, [], "json").status_code, 400)

    def test_export_not_ocrd_skipped(self):
        did = self.make_doc(ocr=False)
        self.assertEqual(self.export(self.user, [did], "json").status_code, 400)

    def test_xlsx_formula_injection_neutralized(self):
        items = [{"id": 1, "filename": "=HYPERLINK(\"http://x\")", "doc_type": "generic", "status": "ocr_done", "status_label": "Đã nhận dạng",
                  "confirmed": False, "fields": [{"key": "a", "label": "A", "value": "=1+1"}], "text": "=SUM(A1)\x07"}]
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(exporters.to_xlsx(items)))
        self.assertEqual(wb["Tổng hợp"]["B2"].data_type, "s")
        self.assertEqual(wb["Tổng hợp"]["H2"].data_type, "s")
        self.assertEqual(wb["Văn bản"]["D2"].value, "=SUM(A1)")

    # ---------- lịch sử
    def test_history_records_actions_and_scopes(self):
        did = self.make_doc()
        self.export(self.user, [did], "json")
        acts = [h["action"] for h in self.user.get(f"/api/history?doc_id={did}").get_json()["history"]]
        for a in ("upload", "ocr", "export"):
            self.assertIn(a, acts)
        mine = self.other.get("/api/history?limit=500").get_json()["history"]
        self.assertNotIn(did, [h["doc_id"] for h in mine])             # người dùng khác không thấy lịch sử tài liệu của mình
        self.assertIn(did, [h["doc_id"] for h in self.admin.get("/api/history?limit=500").get_json()["history"]])
        self.assertEqual(self.user.get("/api/history?limit=abc").status_code, 400)

    # ---------- mẫu trích xuất
    def test_template_crud_and_test_endpoint(self):
        tpl = {"name": "Phiếu thu", "detect": ["phieu thu"], "fields": [
            {"key": "so_phieu", "label": "Số phiếu", "type": "text", "rules": [{"kind": "label", "labels": ["so phieu"]}]}]}
        self.assertEqual(self.user.put("/api/templates/phieu_thu", json={"definition": tpl}).status_code, 403)
        self.assertEqual(self.admin.put("/api/templates/phieu_thu", json={"definition": tpl}).status_code, 200)
        r = self.admin.post("/api/templates/test", json={"definition": tpl, "text": "PHIẾU THU\nSố phiếu: PT-001"})
        self.assertEqual(r.get_json()["fields"][0]["value"], "PT-001")
        self.assertIn("phieu_thu", [t["key"] for t in self.user.get("/api/doc-types").get_json()["types"]])
        did = self.make_doc(doc_type="phieu_thu", name="pt.png")
        self.assertEqual(self.admin.delete("/api/templates/phieu_thu").status_code, 400)           # đang được dùng
        self.assertEqual(self.admin.delete("/api/templates/invoice").status_code, 400)             # mẫu có sẵn
        self.assertEqual(self.admin.put("/api/templates/phieu_thu", json={"definition": {"fields": []}}).status_code, 400)
        self.admin.delete(f"/api/docs/{did}")
        self.assertEqual(self.admin.delete("/api/templates/phieu_thu").status_code, 200)

    # ---------- đánh giá
    def test_evaluation_uses_approved_documents(self):
        did = self.make_doc()
        self.user.put(f"/api/docs/{did}", json={"text": INVOICE_LINES[0] + "\nĐã sửa"})
        self.user.post(f"/api/docs/{did}/submit")
        self.rev.post(f"/api/docs/{did}/approve", json={})
        self.assertEqual(self.user.get("/api/evaluation").status_code, 403)
        d = self.rev.get("/api/evaluation").get_json()
        self.assertTrue(d["aggregate"]["evaluated"])
        self.assertGreater(d["aggregate"]["cer_micro"], 0)
        row = [r for r in d["per_doc"] if r["id"] == did][0]
        self.assertTrue(row["edited"])
        self.assertIsNotNone(d["fields"]["accuracy"])

    def test_pages_render(self):
        for url in ("/documents", "/history"):
            self.assertEqual(self.user.get(url).status_code, 200)
        did = self.make_doc()
        r = self.user.get(f"/review/{did}")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"review.js", r.data)
        self.assertNotIn(b"<script>", r.data)          # CSP: không có script nội tuyến


if __name__ == "__main__":
    unittest.main()
