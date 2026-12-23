"""Kiểm tra logic điều phối chữ in / chữ viết tay, giữ văn bản nguyên bản, so sánh ảnh gốc - ảnh xử lý.
Dùng bộ phát hiện + bộ đọc GIẢ (không cần PaddleOCR/VietOCR): chỉ kiểm tra LOGIC của hệ thống, KHÔNG đo chất lượng OCR."""
import random
import unittest
from unittest import mock

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import helpers  # noqa: F401  (đặt OCR_DATA_DIR tạm, sys.path)
import ocr_engine

FONT = helpers.os.path.join(helpers.ROOT, "fonts", "DejaVuSans.ttf")


def _printed_line(draw, xy, text, size=34):
    draw.text(xy, text, font=ImageFont.truetype(FONT, size), fill=20)


def _noisy_line(img, xy, text, size=34, seed=3):
    """Dòng 'giả viết tay': từng ký tự xoay/lệch/dày mỏng ngẫu nhiên (chỉ để thử đường đi của mã)."""
    rnd = random.Random(seed)
    f = ImageFont.truetype(FONT, size)
    x, y0 = xy
    for ch in text:
        g = Image.new("L", (size + 20, size + 30), 255)
        ImageDraw.Draw(g).text((8, 8), ch, font=f, fill=20)
        g = g.rotate(rnd.uniform(-14, 14), fillcolor=255, resample=Image.BICUBIC)
        a = np.array(g)
        k = rnd.choice([0, 1, 2, 3])
        if k == 1:
            a = cv2.erode(a, np.ones((2, 2), np.uint8))
        elif k >= 2:
            a = cv2.dilate(a, np.ones((k, k), np.uint8))
        yy = y0 + rnd.randint(-7, 7)
        box = (int(x), yy, int(x) + a.shape[1], yy + a.shape[0])
        region = np.array(img.crop(box).convert("L"))
        merged = np.minimum(region, a[:region.shape[0], :region.shape[1]])
        img.paste(Image.fromarray(merged).convert("RGB"), box[:2])
        x += f.getlength(ch) * rnd.uniform(0.8, 1.05)


def make_mixed_image():
    img = Image.new("RGB", (1000, 360), "white")
    d = ImageDraw.Draw(img)
    _printed_line(d, (30, 30), "Cộng hòa xã hội chủ nghĩa Việt Nam")
    _noisy_line(img, (30, 150), "Tôi xin trình bày sự việc như sau")
    _printed_line(ImageDraw.Draw(img), (30, 260), "Độc lập - Tự do - Hạnh phúc")
    return img


class FakeDet:
    """Tìm mỗi dải hàng có mực thành một hộp chữ."""
    def predict(self, img, batch_size=1):
        gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
        ink = gray < 128
        rows = np.where(ink.any(axis=1))[0]
        polys, start = [], None
        for i in range(len(rows)):
            if start is None:
                start = rows[i]
            if i == len(rows) - 1 or rows[i + 1] - rows[i] > 24:
                y0, y1 = start, rows[i]
                cols = np.where(ink[y0:y1 + 1].any(axis=0))[0]
                polys.append(np.array([[cols[0], y0], [cols[-1], y0], [cols[-1], y1], [cols[0], y1]], np.float32))
                start = None
        return [{"dt_polys": polys}]


class FakePred:
    def __init__(self, text, conf):
        self.text, self.conf, self.calls = text, conf, 0
        self.config = {"predictor": {"beamsearch": False}}

    def predict_batch(self, crops, return_prob=True):
        self.calls += len(crops)
        return [self.text] * len(crops), [self.conf] * len(crops)

    def predict(self, crop, return_prob=False):
        self.calls += 1
        return (self.text, self.conf) if return_prob else self.text


def run(img, printed, hw=None, **kw):
    kw.setdefault("auto_orient", False)
    kw.setdefault("enhance", "off")
    kw.setdefault("check_resolution", False)
    with mock.patch.object(ocr_engine, "_models", (FakeDet(), printed)), \
         mock.patch.object(ocr_engine, "handwriting_available", return_value=hw is not None), \
         mock.patch.object(ocr_engine, "_hw_predictor", hw), \
         mock.patch.object(ocr_engine, "AB_ENABLED", False):
        return ocr_engine.run_ocr(img, **kw)


class RoutingTests(unittest.TestCase):
    def test_printed_lines_use_printed_model_only(self):
        pr, hw = FakePred("Dòng in", 0.97), FakePred("VIẾT TAY", 0.99)
        img = Image.new("RGB", (900, 200), "white")
        _printed_line(ImageDraw.Draw(img), (30, 30), "Cộng hòa xã hội")
        r = run(img, pr, hw)
        self.assertEqual([l["script"] for l in r["lines"]], ["printed"])
        self.assertEqual(hw.calls, 0, "dòng chữ in không được tốn lượt chạy mô hình chữ viết tay")
        self.assertEqual(r["text"], "Dòng in")

    def test_mixed_document_has_ids_scripts_and_boxes(self):
        r = run(make_mixed_image(), FakePred("Dòng in", 0.97), None)
        self.assertEqual(len(r["lines"]), 3)
        self.assertEqual([l["id"] for l in r["lines"]], [0, 1, 2])
        self.assertTrue(all(len(l["box"]) == 4 for l in r["lines"]))
        self.assertEqual(r["lines"][0]["script"], "printed")
        self.assertEqual(r["lines"][2]["script"], "printed")
        self.assertIn(r["lines"][1]["script"], ("unknown", "handwriting"))
        self.assertEqual(sum(r["script_summary"].values()), 3)
        self.assertFalse(r["handwriting_model"])

    def test_uncertain_line_goes_to_best_of_both_models(self):
        pr, hw = FakePred("Dòng in", 0.55), FakePred("Dòng viết tay", 0.93)
        r = run(make_mixed_image(), pr, hw)
        mid = r["lines"][1]
        self.assertEqual(mid["engine"], "handwriting")
        self.assertEqual(mid["text"], "Dòng viết tay")
        self.assertEqual(r["lines"][0]["engine"], "printed")        # chữ in vẫn dùng mô hình in
        self.assertTrue(r["handwriting_model"])

    def test_uncertain_line_keeps_printed_when_it_reads_better(self):
        pr, hw = FakePred("Dòng in", 0.95), FakePred("xyz", 0.40)
        mid = run(make_mixed_image(), pr, hw)["lines"][1]
        self.assertEqual(mid["engine"], "printed")

    def test_forced_handwriting_without_weights_fails_clearly(self):
        with self.assertRaises(FileNotFoundError):
            run(make_mixed_image(), FakePred("x", 0.9), None, script="handwriting")

    def test_forced_handwriting_line_never_reported_green_with_printed_model(self):
        r = run(make_mixed_image(), FakePred("Dòng in", 0.99), None, script="handwriting") if False else None
        # script bị ép 'handwriting' nhưng không có mô hình -> lỗi (kiểm tra ở test trên); ở đây kiểm tra cảnh báo nhãn viết tay
        pr = FakePred("Dòng in", 0.99)
        with mock.patch.object(ocr_engine.script_classifier, "classify", return_value=("handwriting", 0.9)):
            r = run(make_mixed_image(), pr, None)
        self.assertTrue(all(l["level"] != "green" for l in r["lines"]))
        self.assertTrue(any("chưa có mô hình chữ viết tay" in n for n in r["notes"]))


class RawTextTests(unittest.TestCase):
    def test_no_silent_case_or_char_changes(self):
        pr = FakePred("xong. rồi O0 I1l _a-", 0.97)
        img = Image.new("RGB", (900, 200), "white")
        _printed_line(ImageDraw.Draw(img), (30, 30), "Cộng hòa xã hội")
        r = run(img, pr)
        self.assertEqual(r["text"], "xong. rồi O0 I1l _a-")           # không đổi hoa/thường, không đổi O/0, I/l/1, gạch dưới
        self.assertEqual(r["raw_text"], r["text"])
        self.assertFalse(r["lines"][0]["postprocessed"])

    def test_sentence_case_option_keeps_raw(self):
        pr = FakePred("xong. rồi", 0.97)
        img = Image.new("RGB", (900, 200), "white")
        _printed_line(ImageDraw.Draw(img), (30, 30), "Cộng hòa xã hội")
        with mock.patch.object(ocr_engine, "FIX_SENTENCE_CASE", True):
            r = run(img, pr)
        self.assertEqual(r["text"], "xong. Rồi")
        self.assertEqual(r["raw_text"], "xong. rồi")
        self.assertTrue(r["lines"][0]["postprocessed"])


class PreprocessChoiceTests(unittest.TestCase):
    def _res(self, conf):
        return {"lines": [{"text": "một hai ba", "conf": conf, "bad": []}], "confidence": conf, "notes": []}

    def _run(self, c_auto, c_off):
        def once(image, enhance="auto", **kw):
            return self._res(c_auto if enhance == "auto" else c_off)
        with mock.patch.object(ocr_engine, "_run_ocr_once", side_effect=once) as m, \
             mock.patch.object(ocr_engine, "AB_ENABLED", True):
            r = ocr_engine.run_ocr(Image.new("RGB", (10, 10)))
        return r, m.call_count

    def test_original_wins_when_clearly_better(self):
        r, calls = self._run(60.0, 85.0)
        self.assertEqual(calls, 2)
        self.assertEqual(r["preprocess_choice"]["used"], "off")
        self.assertTrue(r["preprocess_choice"]["compared"])

    def test_processed_kept_when_equal_or_better(self):
        r, _ = self._run(80.0, 79.0)
        self.assertEqual(r["preprocess_choice"]["used"], "auto")

    def test_confident_result_does_not_pay_for_second_pass(self):
        r, calls = self._run(96.0, 99.0)
        self.assertEqual(calls, 1)
        self.assertFalse(r["preprocess_choice"]["compared"])

    def test_manual_adjust_is_never_overridden(self):
        with mock.patch.object(ocr_engine, "_run_ocr_once", return_value=self._res(50.0)) as m, \
             mock.patch.object(ocr_engine, "AB_ENABLED", True):
            ocr_engine.run_ocr(Image.new("RGB", (10, 10)), adjust={"brightness": 10})
        self.assertEqual(m.call_count, 1)


if __name__ == "__main__":
    unittest.main()
