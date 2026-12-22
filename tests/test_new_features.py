"""Kiểm thử 3 tính năng mới: hiệu chỉnh ảnh thủ công, PDF ảnh nhiều trang làm đầu vào, Quality trước/sau xử lý."""
import io
import unittest
from unittest import mock

import numpy as np
from PIL import Image

import helpers
from helpers import png_bytes, fake_result, pdf_bytes

import app as appmod
import ocr_engine
import preprocess


def gradient_arr(w=120, h=80):
    row = np.linspace(40, 200, w, dtype=np.uint8)
    return np.dstack([np.tile(row, (h, 1))] * 3)


class AdjustTests(unittest.TestCase):
    def test_parse_defaults_means_none(self):
        self.assertIsNone(preprocess.parse_adjust({}))
        self.assertIsNone(preprocess.parse_adjust({"adj_brightness": "0", "adj_contrast": "0", "adj_bw": "off"}))

    def test_parse_clamps_and_keeps_only_changed(self):
        a = preprocess.parse_adjust({"adj_brightness": "500", "adj_sharpen": "30", "adj_angle": "-99", "adj_invert": "1"})
        self.assertEqual(a, {"brightness": 100, "sharpen": 30, "angle": -15.0, "invert": True})

    def test_parse_bw_modes(self):
        self.assertEqual(preprocess.parse_adjust({"adj_bw": "manual", "adj_threshold": "10"}), {"bw": "manual", "threshold": 40})
        self.assertEqual(preprocess.parse_adjust({"adj_bw": "adaptive"}), {"bw": "adaptive"})
        with self.assertRaises(ValueError):
            preprocess.parse_adjust({"adj_bw": "hack"})
        with self.assertRaises(ValueError):
            preprocess.parse_adjust({"adj_brightness": "abc"})
        with self.assertRaises(ValueError):
            preprocess.parse_adjust({"adj_contrast": "nan"})

    def test_apply_brightness_contrast_invert(self):
        arr = gradient_arr()
        base = arr.mean()
        self.assertGreater(preprocess.apply_adjust(arr, {"brightness": 50}).mean(), base + 30)
        self.assertLess(preprocess.apply_adjust(arr, {"brightness": -50}).mean(), base - 30)
        self.assertGreater(preprocess.apply_adjust(arr, {"contrast": 60}).std(), arr.std() * 1.5)
        self.assertLess(preprocess.apply_adjust(arr, {"contrast": -60}).std(), arr.std() * 0.6)
        np.testing.assert_array_equal(preprocess.apply_adjust(arr, {"invert": True}), 255 - arr)

    def test_apply_bw_gives_two_levels_and_input_untouched(self):
        arr = gradient_arr()
        keep = arr.copy()
        out = preprocess.apply_adjust(arr, {"bw": "manual", "threshold": 120})
        self.assertEqual(set(np.unique(out)), {0, 255})
        np.testing.assert_array_equal(arr, keep)          # ảnh gốc không bị sửa
        self.assertEqual(out.shape, arr.shape)

    def test_apply_sharpen_denoise_angle_keep_valid_image(self):
        arr = gradient_arr()
        for adj in ({"sharpen": 80}, {"denoise": 60}, {"gray": True}, {"angle": 5.0}):
            out = preprocess.apply_adjust(arr, adj)
            self.assertEqual(out.dtype, np.uint8)
            self.assertEqual(out.shape[2], 3)
        self.assertGreater(preprocess.apply_adjust(arr, {"angle": 5.0}).shape[0], arr.shape[0])  # khung mở rộng, không mất chữ

    def test_positive_angle_rotates_clockwise(self):
        arr = np.full((300, 600, 3), 255, np.uint8)
        arr[145:155, 50:550] = 0                                  # thanh ngang
        out = preprocess.apply_adjust(arr, {"angle": 8.0})
        ys, xs = np.where(out[:, :, 0] < 128)
        self.assertGreater(ys[xs >= xs.mean()].mean(), ys[xs < xs.mean()].mean() + 10)   # đầu phải hạ xuống = theo chiều kim đồng hồ

    def test_notes_describe_what_was_done(self):
        notes = []
        preprocess.apply_adjust(gradient_arr(), {"brightness": 10, "invert": True}, notes)
        self.assertTrue(any("độ sáng" in n for n in notes) and any("đảo màu" in n for n in notes))

    def test_prepare_applies_adjust_after_auto(self):
        im = Image.new("RGB", (900, 700), "white")
        out, _, notes = preprocess.prepare(im, enhance="off", adjust={"invert": True})
        self.assertTrue(any("đảo màu" in n for n in notes))
        base, _, _ = preprocess.prepare(im, enhance="off")
        self.assertLess(np.array(out).mean(), np.array(base).mean())


class AppBase(unittest.TestCase):
    def setUp(self):
        appmod.app.config["TESTING"] = True
        self.c = appmod.app.test_client()
        appmod._cache.clear()
        appmod._pdf_store.clear()
        self.run_ocr = mock.patch.object(ocr_engine, "run_ocr", return_value=fake_result()).start()
        self.addCleanup(mock.patch.stopall)

    def post(self, url, data, filename=None, content=None, field="file"):
        data = dict(data)
        if content is not None:
            data[field] = (io.BytesIO(content), filename)
        return self.c.post(url, data=data, content_type="multipart/form-data")


class AdjustApiTests(AppBase):
    def test_adjust_forwarded_to_engine_and_part_of_cache_key(self):
        png = png_bytes()
        self.post("/api/ocr", {}, "a.png", png)
        self.assertIsNone(self.run_ocr.call_args.kwargs["adjust"])
        self.post("/api/ocr", {"adj_brightness": "20", "adj_bw": "adaptive"}, "a.png", png)
        self.assertEqual(self.run_ocr.call_args.kwargs["adjust"], {"brightness": 20, "bw": "adaptive"})
        self.assertEqual(self.run_ocr.call_count, 2)                      # cùng ảnh nhưng khác hiệu chỉnh -> không dùng lại kết quả cũ
        self.post("/api/ocr", {"adj_brightness": "20", "adj_bw": "adaptive"}, "a.png", png)
        self.assertEqual(self.run_ocr.call_count, 2)                      # y hệt -> dùng bộ nhớ đệm

    def test_bad_adjust_rejected(self):
        r = self.post("/api/ocr", {"adj_brightness": "abc"}, "a.png", png_bytes())
        self.assertEqual(r.status_code, 400)
        self.run_ocr.assert_not_called()

    def test_adjust_preview_returns_jpeg_with_effect(self):
        src = png_bytes(color="white")
        r = self.post("/api/adjust-preview", {"adj_invert": "1"}, "p.png", src, field="image")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "image/jpeg")
        self.assertLess(np.array(Image.open(io.BytesIO(r.data)).convert("L")).mean(), 60)   # nền trắng đã bị đảo thành đen

    def test_adjust_preview_validates(self):
        self.assertEqual(self.post("/api/adjust-preview", {}, None, None).status_code, 400)
        self.assertEqual(self.post("/api/adjust-preview", {}, "p.png", b"junk", field="image").status_code, 400)
        self.assertEqual(self.post("/api/adjust-preview", {"adj_bw": "x"}, "p.png", png_bytes(), field="image").status_code, 400)


class PdfInputTests(AppBase):
    def open_pdf(self, pages=3, **kw):
        r = self.post("/api/pdf-open", {}, "scan.pdf", pdf_bytes(pages, **kw))
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        return r.get_json()

    def test_open_scanned_multipage_pdf(self):
        j = self.open_pdf(3, scanned=True)
        self.assertTrue(j["success"])
        self.assertEqual(j["pages"], 3)
        self.assertTrue(j["doc_id"])

    def test_open_rejects_bad_pdf(self):
        self.assertEqual(self.post("/api/pdf-open", {}, "a.png", png_bytes()).status_code, 400)
        self.assertEqual(self.post("/api/pdf-open", {}, "a.pdf", b"not a pdf").status_code, 400)
        self.assertEqual(self.post("/api/pdf-open", {}, "a.pdf", b"%PDF-1.4 broken beyond repair").status_code, 400)
        self.assertEqual(self.post("/api/pdf-open", {}, "a.pdf", b"").status_code, 400)
        self.assertEqual(self.post("/api/pdf-open", {}, None, None).status_code, 400)

    def test_open_page_limit(self):
        with mock.patch.object(appmod, "MAX_OCR_PDF_PAGES", 2):
            r = self.post("/api/pdf-open", {}, "a.pdf", pdf_bytes(3))
        self.assertEqual(r.status_code, 400)
        self.assertIn("3 trang", r.get_json()["message"])

    def test_page_preview_is_jpeg(self):
        j = self.open_pdf(2, scanned=True)
        r = self.c.get(f"/api/pdf-page?doc_id={j['doc_id']}&page=2")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "image/jpeg")
        self.assertLessEqual(max(Image.open(io.BytesIO(r.data)).size), 1100)

    def test_page_preview_validates(self):
        j = self.open_pdf(2)
        for q in (f"doc_id={j['doc_id']}&page=3", f"doc_id={j['doc_id']}&page=0", f"doc_id={j['doc_id']}&page=x"):
            self.assertEqual(self.c.get("/api/pdf-page?" + q).status_code, 400, q)
        self.assertEqual(self.c.get("/api/pdf-page?doc_id=khong-co&page=1").status_code, 410)

    def test_ocr_each_page_separately_with_own_cache(self):
        j = self.open_pdf(3, scanned=True)
        seen = []
        for page in (1, 2, 3):
            r = self.post("/api/ocr", {"doc_id": j["doc_id"], "page": str(page)})
            self.assertTrue(r.get_json()["success"])
            img = self.run_ocr.call_args.args[0]
            seen.append(img.size)
            self.assertFalse(self.run_ocr.call_args.kwargs["check_resolution"])   # trang PDF: đã vẽ sạch, không coi là ảnh chụp
        self.assertEqual(self.run_ocr.call_count, 3)
        self.assertTrue(all(max(s) <= 2400 and min(s) > 500 for s in seen), seen)
        again = self.post("/api/ocr", {"doc_id": j["doc_id"], "page": "2"})
        self.assertTrue(again.get_json()["cached"])
        self.assertEqual(self.run_ocr.call_count, 3)

    def test_ocr_pdf_page_errors(self):
        j = self.open_pdf(2)
        self.assertEqual(self.post("/api/ocr", {"doc_id": j["doc_id"], "page": "9"}).status_code, 400)
        self.assertEqual(self.post("/api/ocr", {"doc_id": "het-han", "page": "1"}).status_code, 410)
        self.run_ocr.assert_not_called()

    def test_adjust_applies_to_pdf_pages_too(self):
        j = self.open_pdf(1, scanned=True)
        self.post("/api/ocr", {"doc_id": j["doc_id"], "page": "1", "adj_contrast": "30"})
        self.assertEqual(self.run_ocr.call_args.kwargs["adjust"], {"contrast": 30})

    def test_quality_of_pdf_page(self):
        j = self.open_pdf(2, scanned=True)
        r = self.post("/api/quality", {"doc_id": j["doc_id"], "page": "2"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("level", r.get_json()["quality"])

    def test_pdf_still_rejected_as_plain_image_input(self):
        for url in ("/api/ocr", "/api/quality"):
            r = self.post(url, {}, "a.pdf", b"%PDF-1.4 fake")
            self.assertEqual(r.status_code, 400, url)

    def test_store_keeps_only_recent_documents(self):
        ids = []
        with mock.patch.object(appmod, "_PDF_STORE_MAX", 2):
            for n in (1, 2, 3):
                ids.append(self.open_pdf(1, lines=[f"Tài liệu số {n}"])["doc_id"])
        self.assertEqual(self.c.get(f"/api/pdf-page?doc_id={ids[0]}&page=1").status_code, 410)
        self.assertEqual(self.c.get(f"/api/pdf-page?doc_id={ids[2]}&page=1").status_code, 200)


class EngineTests(unittest.TestCase):
    """Chạy run_ocr thật (tiền xử lý, chấm chất lượng) với phần phát hiện/đọc chữ giả."""

    def run_engine(self, **kw):
        img = Image.new("RGB", (1200, 700), "white")
        boxes = [np.array([[100, 60 + i * 50], [900, 60 + i * 50], [900, 90 + i * 50], [100, 90 + i * 50]], np.float32) for i in range(3)]
        scored = [(f"Dòng số {i}", 0.95, False) for i in range(3)]
        with mock.patch.object(ocr_engine, "load_models", return_value=(None, None)), mock.patch.object(ocr_engine, "_detect", return_value=boxes), \
                mock.patch.object(ocr_engine, "recognize_scored", return_value=scored):
            return ocr_engine.run_ocr(img, auto_orient=False, enhance="off", **kw)

    def test_reports_quality_before_and_after(self):
        r = self.run_engine()
        self.assertIn(r["quality"]["level"], ("green", "yellow", "red"))
        self.assertIn(r["quality_after"]["level"], ("green", "yellow", "red"))
        self.assertTrue(0 <= r["quality_after"]["score"] <= 100)

    def test_adjust_reaches_pipeline_and_is_reported(self):
        r = self.run_engine(adjust={"invert": True, "contrast": 20})
        self.assertTrue(any("đảo màu" in n for n in r["notes"]), r["notes"])


if __name__ == "__main__":
    unittest.main()
