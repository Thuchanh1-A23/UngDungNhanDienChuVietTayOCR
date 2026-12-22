"""
Nhận diện nhanh (/api/ocr) và Xử lý hàng loạt (/api/docs/upload + pipeline) phải cho KẾT QUẢ NHƯ NHAU với cùng ảnh/PDF và cấu hình mặc định.
Chạy MÃ OCR THẬT của dự án (tiền xử lý, phát hiện hộp, định tuyến, bố cục, ghép văn bản), chỉ thay bộ phát hiện chữ và bộ đọc chữ bằng bản giả có
kết quả PHỤ THUỘC NỘI DUNG ẢNH: nếu hai luồng đưa ảnh hoặc tham số khác nhau thì văn bản sẽ khác. Không đo chất lượng của mô hình thật.
"""
import io
import time
import unittest
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import helpers
from helpers import login_client
import app as appmod
import db
import ocr_engine
import pipeline
import test_routing as tr

FONT = tr.FONT


class ContentPred:
    """Bộ đọc giả: chữ + độ tin cậy là hàm của NỘI DUNG ảnh dòng (cùng ảnh -> cùng kết quả; khác ảnh -> khác kết quả)."""
    config = {"predictor": {"beamsearch": False}}

    def _one(self, crop):
        v = int(np.asarray(crop, dtype=np.uint8).sum()) % 9973
        return "dòng " + str(v) + " " + "chữ " * (v % 9), 0.55 + (v % 41) / 100.0     # độ dài chữ và độ tin cậy thay đổi theo dòng

    def predict_batch(self, crops, return_prob=True):
        out = [self._one(c) for c in crops]
        return [t for t, _ in out], [c for _, c in out]

    def predict(self, crop, return_prob=False):
        t, c = self._one(crop)
        return (t, c) if return_prob else t


def page_image(seed, lines=4, size=(1000, 520), skew=0.0):
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(FONT, 30)
    for i in range(lines):
        d.text((40 + 7 * seed, 40 + 100 * i), f"Trang {seed} dòng số {i} Việt Nam", font=f, fill=(20, 20, 20))
    return img.rotate(skew, fillcolor="white", resample=Image.BICUBIC) if skew else img


def png(img):
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


def pdf_bytes(imgs):
    b = io.BytesIO()
    imgs[0].save(b, "PDF", save_all=True, append_images=imgs[1:], resolution=100)
    return b.getvalue()


def quick_confof(lines):
    """Đúng công thức của script.js (confOf): trung bình có trọng số theo số ký tự, làm tròn 0,1."""
    num = den = 0.0
    for l in lines:
        if l["conf"] is not None:
            n = max(1, len(l["text"]))
            num += l["conf"] * n
            den += n
    return round(num / den * 10) / 10 if False else (round((num / den) * 10) / 10 if den else None)


def view(ln):
    return {k: ln.get(k) for k in ("id", "text", "raw", "conf", "level", "bad", "script", "engine", "box")}


class EquivalenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.user = login_client(appmod.app, "admin", "Admin@123")

    def setUp(self):
        p = mock.patch.object(ocr_engine, "_models", (tr.FakeDet(), ContentPred()))
        p.start()
        self.addCleanup(p.stop)
        p2 = mock.patch.object(ocr_engine, "AB_ENABLED", True)
        p2.start()
        self.addCleanup(p2.stop)
        appmod._cache.clear()

    # ---- hai luồng
    def quick_image(self, data, name="a.png"):
        r = self.user.post("/api/ocr", data={"file": (io.BytesIO(data), name)}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 200, r.get_json())
        return r.get_json()

    def batch_doc(self, data, name="a.png"):
        r = self.user.post("/api/docs/upload", data={"files": [(io.BytesIO(data), name)], "auto_ocr": "0"}, content_type="multipart/form-data")
        self.assertTrue(r.get_json()["success"], r.get_json())
        did = r.get_json()["ids"][0]
        pipeline.process(did, None)
        return self.user.get(f"/api/docs/{did}").get_json()["doc"], db.q1("SELECT * FROM documents WHERE id=?", (did,))

    def assert_same_page(self, q, pg, ctx=""):
        self.assertEqual([view(l) for l in q["lines"]], [view(l) for l in pg["lines"]], ctx + " lines")
        self.assertEqual(q.get("confidence"), pg.get("confidence"), ctx + " confidence")
        self.assertEqual(q.get("image_size"), pg.get("image_size"), ctx + " image_size")
        self.assertEqual(q.get("script_summary"), pg.get("script_summary"), ctx + " script_summary")
        self.assertEqual(q.get("preprocess_choice"), pg.get("preprocess_choice"), ctx + " preprocess_choice")

    # ---- ảnh
    def test_single_image_same_text_lines_confidence(self):
        for name, img in (("sạch", page_image(1)), ("nghiêng", page_image(2, skew=3.0)), ("nhiều dòng", page_image(3, lines=5, size=(1000, 640)))):
            data = png(img)
            q = self.quick_image(data)
            doc, row = self.batch_doc(data)
            pages = db.jloads(row["ocr_pages"])
            self.assertEqual(len(pages), 1)
            self.assertEqual(q["text"], doc["baseline_text"], name + ": text")
            self.assertEqual(q["raw_text"], row["ocr_text"], name + ": raw_text")
            self.assertEqual(q["text"], doc["text"], name + ": draft = kết quả OCR")
            self.assert_same_page(q, pages[0], name)
            self.assertEqual(q["confidence"], doc["confidence"], name + ": độ tin cậy chung")

    def test_same_image_twice_in_batch_is_deterministic(self):
        data = png(page_image(4))
        d1, _ = self.batch_doc(data, "x.png")
        d2, _ = self.batch_doc(data, "y.png")
        self.assertEqual(d1["baseline_text"], d2["baseline_text"])

    # ---- PDF nhiều trang
    def quick_pdf(self, data):
        r = self.user.post("/api/pdf-open", data={"file": (io.BytesIO(data), "t.pdf")}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 200, r.get_json())
        j = r.get_json()
        pages = []
        for p in range(1, j["pages"] + 1):
            rr = self.user.post("/api/ocr", data={"doc_id": j["doc_id"], "page": str(p)})
            self.assertEqual(rr.status_code, 200, rr.get_json())
            pages.append(rr.get_json())
        return pages

    def test_multipage_pdf_same_pages_text_and_overall_confidence(self):
        data = pdf_bytes([page_image(1), page_image(2, lines=3), page_image(3, lines=5, size=(1000, 640))])
        qp = self.quick_pdf(data)
        doc, row = self.batch_doc(data, "t.pdf")
        bp = db.jloads(row["ocr_pages"])
        self.assertEqual(len(qp), len(bp))
        for i, (q, pg) in enumerate(zip(qp, bp), 1):
            self.assert_same_page(q, pg, f"trang {i}")
        # ghép văn bản đúng như script.js (multi -> '=== Trang N ===' cách nhau bằng dòng trống)
        quick_text = "\n\n".join(f"=== Trang {i} ===\n{q['text']}" for i, q in enumerate(qp, 1))
        self.assertEqual(quick_text, doc["baseline_text"])
        quick_raw = "\n\n".join(f"=== Trang {i} ===\n{q['raw_text']}" for i, q in enumerate(qp, 1))
        self.assertEqual(quick_raw, row["ocr_text"])
        # độ tin cậy chung: cùng công thức như màn hình Nhận diện nhanh (toàn bộ dòng, trọng số theo số ký tự)
        all_lines = [l for q in qp for l in q["lines"]]
        self.assertEqual(quick_confof(all_lines), doc["confidence"])

    def test_pdf_page_uses_no_photo_checks_in_both_modes(self):
        """Trang PDF được vẽ sạch: không cảnh báo độ phân giải/tìm tờ giấy ở cả hai chế độ (is_photo=False)."""
        seen = []
        real = ocr_engine.run_ocr

        def spy(image, **kw):
            seen.append(kw.get("check_resolution"))
            return real(image, **kw)
        data = pdf_bytes([page_image(1)])
        with mock.patch.object(ocr_engine, "run_ocr", side_effect=spy):
            self.quick_pdf(data)
            self.batch_doc(data, "t.pdf")
        self.assertEqual(seen, [False, False])

    def test_both_modes_use_identical_engine_arguments_for_images(self):
        seen = []
        real = ocr_engine.run_ocr

        def spy(image, **kw):
            seen.append({k: kw[k] for k in sorted(kw) if k != "want_preview"})
            return real(image, **kw)
        data = png(page_image(5))
        with mock.patch.object(ocr_engine, "run_ocr", side_effect=spy):
            self.quick_image(data)
            self.batch_doc(data)
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0], seen[1])


if __name__ == "__main__":
    unittest.main()
