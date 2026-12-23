"""Các tối ưu tốc độ: giới hạn beam search, bỏ thử lật khi chữ đã xuôi, AI chạy song song / có bộ nhớ đệm / tắt thinking."""
import os
import sys
import json
import threading
import time
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai_review  # noqa: E402
import ocr_engine  # noqa: E402
import preprocess  # noqa: E402


class FakePredictor:
    """Giả VietOCR: greedy trả về điểm cố định; đếm số lần gọi beam (predict từng đoạn)."""

    def __init__(self, conf=0.5):
        self.config = {"predictor": {"beamsearch": False}}
        self.conf, self.batch_calls, self.beam_calls = conf, 0, 0

    def predict_batch(self, imgs, return_prob=False):
        self.batch_calls += 1
        return ["xin chào"] * len(imgs), [self.conf] * len(imgs)

    def predict(self, img, return_prob=False):
        if self.config["predictor"]["beamsearch"]:
            self.beam_calls += 1
        return ("xin chào", self.conf) if return_prob else "xin chào"


def quad(x, y, w=300, h=40):
    return np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]], dtype=np.float32)


class OcrSpeedTests(unittest.TestCase):
    def setUp(self):
        self.img = np.full((900, 500, 3), 255, np.uint8)
        self.boxes = [quad(20, 20 + 60 * i) for i in range(14)]

    def test_beam_search_is_capped(self):
        p = FakePredictor(conf=0.4)   # mọi đoạn đều kém chắc chắn -> cần beam, nhưng chỉ làm MAX_BEAM đoạn
        with mock.patch.object(ocr_engine, "MAX_BEAM", 3):
            ocr_engine.recognize_scored(self.img, self.boxes, p)
        self.assertEqual(p.beam_calls, 3)

    def test_beam_search_stops_when_time_budget_is_spent(self):
        p = FakePredictor(conf=0.4)
        with mock.patch.object(ocr_engine, "REFINE_BUDGET_S", -1.0):
            ocr_engine.recognize_scored(self.img, self.boxes, p)
        self.assertEqual(p.beam_calls, 0)

    def test_confident_text_never_uses_beam_search(self):
        p = FakePredictor(conf=0.97)
        ocr_engine.recognize_scored(self.img, self.boxes, p)
        self.assertEqual(p.beam_calls, 0)

    def test_upright_text_skips_the_flip_test(self):
        p = FakePredictor(conf=0.95)   # chữ xuôi, đọc chắc
        boxes = [quad(20, 20 + 60 * i) for i in range(4)]
        _, _, rot = ocr_engine._auto_orient(self.img, boxes, det_model=None, predictor=p)
        self.assertEqual(rot, 0)
        self.assertEqual(p.batch_calls, 1)   # trước đây là 2 (hướng 0° và 180°)

    def test_unsure_text_still_tries_the_flip(self):
        p = FakePredictor(conf=0.3)    # điểm thấp -> vẫn phải thử hướng 180°
        boxes = [quad(20, 20 + 60 * i) for i in range(4)]
        with mock.patch.object(ocr_engine, "_detect", return_value=[]):
            ocr_engine._auto_orient(self.img, boxes, det_model=None, predictor=p)
        self.assertEqual(p.batch_calls, 2)


class AiSpeedTests(unittest.TestCase):
    def lines(self, n):
        return [{"i": i, "text": f"Dòng số {i}", "conf": 70} for i in range(n)]

    def test_chunks_run_in_parallel_and_keep_order(self):
        active, peak, lock = [0], [0], threading.Lock()

        def fake_call(prompt, deadline, images=None):
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            time.sleep(0.15)
            with lock:
                active[0] -= 1
            body = prompt.split("<check>\n")[1].split("\n</check>")[0]
            ids = [int(r.split("|")[0]) for r in body.splitlines()]
            return json.dumps({"lines": [{"i": i, "s": "ok"} for i in ids]}), "STOP", "m"

        with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "k"}), mock.patch.object(ai_review, "CHUNK", 2), \
                mock.patch.object(ai_review, "AI_WORKERS", 3), mock.patch.object(ai_review, "_call", fake_call):
            ai_review._cache.clear()
            t0 = time.perf_counter()
            out = ai_review.review_all(self.lines(6))
            dt = time.perf_counter() - t0
        self.assertGreaterEqual(peak[0], 2)                         # có chạy song song
        self.assertLess(dt, 0.15 * 3 * 0.9)                         # nhanh hơn chạy tuần tự (3 đoạn x 0.15s)
        self.assertEqual([v["i"] for v in out["lines"]], list(range(6)))   # đúng thứ tự dòng
        self.assertTrue(out["complete"])

    def test_same_prompt_is_answered_from_cache(self):
        ai_review._cache.clear()
        calls = []

        def fake_gemini(prompt, deadline, images=None):
            calls.append(1)
            return '{"changes":[],"warnings":[]}', "STOP", "m"

        with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "k"}), mock.patch.object(ai_review, "_call_gemini", fake_gemini):
            a = ai_review._call("P1", 1e12)
            b = ai_review._call("P1", 1e12)
            ai_review._call("P2", 1e12)
        self.assertEqual(a, b)
        self.assertEqual(len(calls), 2)   # P1 chỉ gọi 1 lần

    def test_truncated_answer_is_not_cached(self):
        ai_review._cache.clear()
        with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "k"}), \
                mock.patch.object(ai_review, "_call_gemini", return_value=("{", "MAX_TOKENS", "m")) as g:
            ai_review._call("P", 1e12)
            ai_review._call("P", 1e12)
        self.assertEqual(g.call_count, 2)

    def test_thinking_is_disabled_and_falls_back_when_rejected(self):
        ai_review._THINK_BAD.discard("m-think")
        bodies = []
        ok = {"candidates": [{"content": {"parts": [{"text": "{}"}]}, "finishReason": "STOP"}]}

        def fake_request(url, headers=None, body=None, timeout=0):
            bodies.append(body["generationConfig"].copy())
            if "thinkingConfig" in body["generationConfig"]:
                raise ai_review._ApiError(400, "Thinking config is not supported for this model", body="thinkingConfig")
            return ok

        with mock.patch.object(ai_review, "_request", fake_request):
            text, finish = ai_review._gemini_once("m-think", "k", "p")
            ai_review._gemini_once("m-think", "k", "p")
        self.assertEqual(bodies[0]["thinkingConfig"], {"thinkingBudget": 0})   # lần đầu có tắt thinking
        self.assertNotIn("thinkingConfig", bodies[1])                           # bị từ chối -> thử lại không có
        self.assertEqual(len(bodies), 3)                                        # lần 2 nhớ model này không hỗ trợ: gửi thẳng không thinking
        self.assertEqual((text, finish), ("{}", "STOP"))
        self.assertIn("m-think", ai_review._THINK_BAD)


class FakeDet:
    """Giả bộ phát hiện chữ: ghi lại kích thước ảnh nhận được, trả về các hộp cố định (tọa độ theo ảnh nhận được)."""

    def __init__(self, polys_fn):
        self.polys_fn, self.sizes = polys_fn, []

    def predict(self, img, batch_size=1):
        self.sizes.append(img.shape[:2])
        return [{"dt_polys": self.polys_fn(img.shape[1], img.shape[0])}]


class DetectSpeedTests(unittest.TestCase):
    def test_large_image_is_downscaled_and_boxes_scaled_back(self):
        img = np.full((2200, 1600, 3), 255, np.uint8)
        det = FakeDet(lambda w, h: [quad(w * 0.1, h * 0.1, w * 0.5, 40)])   # hộp cao 40px ở ảnh nhỏ: không phải chữ nhỏ
        with mock.patch.object(ocr_engine, "DET_MAX_SIDE", 1100):
            boxes = ocr_engine._detect(img, det)
        self.assertEqual(det.sizes, [(1100, 800)])                          # chỉ 1 lượt, trên ảnh đã thu nhỏ
        self.assertAlmostEqual(float(boxes[0][0][0]), 160, delta=2)         # 0.1 * 1600
        self.assertAlmostEqual(float(boxes[0][0][1]), 220, delta=2)         # 0.1 * 2200

    def test_small_image_is_not_resized(self):
        img = np.full((600, 800, 3), 255, np.uint8)
        det = FakeDet(lambda w, h: [quad(10, 10, 300, 30)])
        ocr_engine._detect(img, det)
        self.assertEqual(det.sizes, [(600, 800)])

    def test_tiny_text_falls_back_to_full_resolution(self):
        img = np.full((2200, 1600, 3), 255, np.uint8)
        det = FakeDet(lambda w, h: [quad(10, 10, 200, 8)])                  # chữ cao 8px sau khi thu nhỏ -> dễ sót
        with mock.patch.object(ocr_engine, "DET_MAX_SIDE", 1100):
            ocr_engine._detect(img, det)
        self.assertEqual(det.sizes, [(1100, 800), (2200, 1600)])

    def test_deskew_rotates_boxes_without_running_detection_again(self):
        import math
        img = np.full((800, 1200, 3), 255, np.uint8)
        ang = math.radians(3.0)
        boxes = []
        for i in range(5):                                                   # 5 dòng nghiêng 3° (dốc xuống về bên phải)
            x, y, w, h = 100, 100 + i * 80, 800, 40
            c, sn = math.cos(ang), math.sin(ang)
            pts = np.array([[0, 0], [w, 0], [w, h], [0, h]], np.float32)
            boxes.append(np.array([[x + px * c - py * sn, y + px * sn + py * c] for px, py in pts], np.float32))
        det = FakeDet(lambda w, h: [])
        out_img, out_boxes, a = ocr_engine._deskew(img, boxes, det)
        self.assertEqual(det.sizes, [])                                      # không gọi bộ phát hiện
        self.assertNotEqual(a, 0.0)
        self.assertLess(abs(preprocess.estimate_skew(out_boxes)), 0.3)       # sau khi xoay hộp, dòng đã thẳng
        self.assertEqual(len(out_boxes), 5)
        self.assertGreaterEqual(out_img.shape[1], 1200)


if __name__ == "__main__":
    unittest.main()
