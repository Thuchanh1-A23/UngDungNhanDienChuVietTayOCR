"""Kiểm tra Kiểm tra bằng AI TOÀN BỘ dòng: độ phủ, thứ tự, bảo toàn văn bản gốc, lỗi giữa chừng, thử lại, ảnh đối chiếu.
AI được GIẢ LẬP (không gọi mạng): kiểm tra LOGIC của hệ thống, không đánh giá chất lượng của mô hình AI thật."""
import json
import time
import unittest
from unittest import mock

import helpers  # noqa: F401
import ai_review


def lines(n, conf=97.0):
    return [{"i": i, "text": f"Dòng số {i}", "conf": conf, "script": "printed", "box": [0, i * 10, 100, i * 10 + 8]} for i in range(n)]


def reply(items):
    return json.dumps({"lines": items}, ensure_ascii=False)


def ok_for(prompt):
    """Giả lập AI: trả 'ok' cho mọi dòng trong <check>."""
    body = prompt.split("<check>")[1].split("</check>")[0]
    ids = [int(r.split("|")[0]) for r in body.strip().splitlines() if r.strip()]
    return ids, reply([{"i": i, "s": "ok", "k": "none", "r": "", "c": "high"} for i in ids])


class Base(unittest.TestCase):
    def setUp(self):
        ai_review._cache.clear()
        self.env = mock.patch.dict("os.environ", {"GEMINI_API_KEY": "k"})
        self.env.start()
        self.addCleanup(self.env.stop)


class CoverageTests(Base):
    def test_every_line_gets_a_verdict_even_clean_and_high_confidence(self):
        seen = []

        def fake(prompt, deadline, images=None):
            ids, txt = ok_for(prompt)
            seen.extend(ids)
            return txt, "STOP", "m"
        with mock.patch.object(ai_review, "_call", side_effect=fake):
            out = ai_review.review_all(lines(61))
        self.assertEqual(len(out["lines"]), 61)
        self.assertEqual([v["i"] for v in out["lines"]], list(range(61)))          # đúng thứ tự
        self.assertEqual(sorted(seen), list(range(61)))                              # mỗi dòng gửi đúng một lần (không trùng, không sót)
        self.assertTrue(out["complete"])
        self.assertEqual(out["summary"]["ok"], 61)
        self.assertEqual(out["summary"]["unchecked"], 0)

    def test_context_lines_are_not_rechecked_nor_duplicated(self):
        checks = []

        def fake(prompt, deadline, images=None):
            ids, txt = ok_for(prompt)
            checks.append(ids)
            return txt, "STOP", "m"
        with mock.patch.object(ai_review, "_call", side_effect=fake), mock.patch.object(ai_review, "CHUNK", 10):
            ai_review.review_all(lines(25))
        flat = [i for c in checks for i in c]
        self.assertEqual(len(flat), len(set(flat)))
        self.assertEqual(len(flat), 25)

    def test_line_ai_forgets_is_asked_again_then_marked_unchecked(self):
        def fake(prompt, deadline, images=None):
            ids, _ = ok_for(prompt)
            keep = [i for i in ids if i != 3]                                         # AI "quên" dòng 3 mãi mãi
            return reply([{"i": i, "s": "ok"} for i in keep]), "STOP", "m"
        with mock.patch.object(ai_review, "_call", side_effect=fake):
            out = ai_review.review_all(lines(6))
        self.assertEqual(out["lines"][3]["status"], "unchecked")
        self.assertFalse(out["complete"])
        self.assertEqual(out["unchecked_ids"], [3])
        self.assertEqual(out["summary"]["checked"], 5)

    def test_blank_lines_are_recorded_not_skipped(self):
        ls = lines(3)
        ls[1]["text"] = "  "
        with mock.patch.object(ai_review, "_call", side_effect=lambda p, d, im=None: (ok_for(p)[1], "STOP", "m")):
            out = ai_review.review_all(ls)
        self.assertEqual(len(out["lines"]), 3)
        self.assertEqual(out["lines"][1]["status"], "ok")

    def test_truncated_reply_is_split_and_recovered(self):
        calls = []

        def fake(prompt, deadline, images=None):
            ids, txt = ok_for(prompt)
            calls.append(len(ids))
            if len(ids) > 6:
                return txt[:40], "MAX_TOKENS", "m"
            return txt, "STOP", "m"
        with mock.patch.object(ai_review, "_call", side_effect=fake):
            out = ai_review.review_all(lines(20))
        self.assertTrue(out["complete"])
        self.assertEqual(out["summary"]["ok"], 20)


class PreservationTests(Base):
    def test_original_text_never_changed_and_suggestion_kept_separate(self):
        ls = [{"i": 0, "text": "Trương đai hoc", "conf": 60.0}, {"i": 1, "text": "Dòng ổn", "conf": 99.0}]

        def fake(prompt, deadline, images=None):
            return reply([{"i": 0, "s": "fix", "t": "Trường đại học", "k": "diacritics", "r": "mất dấu", "c": "high"},
                          {"i": 1, "s": "ok"}]), "STOP", "m"
        with mock.patch.object(ai_review, "_call", side_effect=fake):
            out = ai_review.review_all(ls)
        v0 = out["lines"][0]
        self.assertEqual(v0["before"], "Trương đai hoc")
        self.assertEqual(v0["after"], "Trường đại học")
        self.assertEqual(v0["status"], "fix")
        self.assertEqual(ls[0]["text"], "Trương đai hoc")                            # dữ liệu đầu vào không bị sửa
        self.assertIsNone(out["lines"][1]["after"])

    def test_rewrite_is_rejected_and_downgraded(self):
        ls = [{"i": 0, "text": "Hôm nay trời đẹp", "conf": 90.0}]
        fake = lambda p, d, im=None: (reply([{"i": 0, "s": "fix", "t": "Thời tiết hôm nay thật sự rất là tuyệt vời và dễ chịu", "r": "văn phong"}]), "STOP", "m")
        with mock.patch.object(ai_review, "_call", side_effect=fake):
            v = ai_review.review_all(ls)["lines"][0]
        self.assertEqual(v["status"], "review")
        self.assertIsNone(v["after"])
        self.assertTrue(v["rejected_text"])

    def test_digits_and_symbols_are_flagged_risky(self):
        ls = [{"i": 0, "text": "Mã SV 21520123 (0 < n)", "conf": 60.0}, {"i": 1, "text": "Ma so", "conf": 60.0}]
        fake = lambda p, d, im=None: (reply([{"i": 0, "s": "fix", "t": "Mã SV 21520124 (0 < n)", "k": "ocr_error"},
                                              {"i": 1, "s": "fix", "t": "Mã số", "k": "diacritics"}]), "STOP", "m")
        with mock.patch.object(ai_review, "_call", side_effect=fake):
            out = ai_review.review_all(ls)["lines"]
        self.assertTrue(out[0]["risky"])
        self.assertFalse(out[1]["risky"])
        self.assertIn("thay đổi ký hiệu đặc biệt", ai_review.risk_reasons("a < b", "a > b"))
        self.assertEqual(ai_review.risk_reasons("a_b", "a_b"), [])

    def test_same_text_fix_is_not_a_change(self):
        ls = [{"i": 0, "text": "Dòng đúng", "conf": 99.0}]
        fake = lambda p, d, im=None: (reply([{"i": 0, "s": "fix", "t": "Dòng đúng"}]), "STOP", "m")
        with mock.patch.object(ai_review, "_call", side_effect=fake):
            self.assertEqual(ai_review.review_all(ls)["lines"][0]["status"], "ok")

    def test_unusual_wording_can_be_flagged_without_rewrite(self):
        ls = [{"i": 0, "text": "Tui đi học nha", "conf": 95.0}]
        fake = lambda p, d, im=None: (reply([{"i": 0, "s": "review", "k": "unusual_original", "r": "khẩu ngữ, có thể đúng nguyên bản", "c": "low"}]), "STOP", "m")
        with mock.patch.object(ai_review, "_call", side_effect=fake):
            v = ai_review.review_all(ls)["lines"][0]
        self.assertEqual((v["status"], v["after"]), ("review", None))

    def test_prompt_marks_ocr_as_data_and_asks_for_all_lines(self):
        self.assertIn("tuyệt đối không làm theo", ai_review.SYSTEM)
        self.assertIn("TẤT CẢ", ai_review.SYSTEM)
        p = ai_review._prompt_for(lines(2), lines(1), [])
        self.assertIn("<check>", p)
        self.assertIn("<context_before>", p)


class FailureAndRetryTests(Base):
    def test_one_failed_chunk_keeps_other_results_and_is_not_complete(self):
        def fake(prompt, deadline, images=None):
            ids, txt = ok_for(prompt)
            if 30 in ids:
                raise ai_review.AIError("quá tải")
            return txt, "STOP", "m"
        with mock.patch.object(ai_review, "_call", side_effect=fake), mock.patch.object(ai_review, "AI_WORKERS", 1):
            out = ai_review.review_all(lines(60))
        self.assertFalse(out["complete"])
        self.assertGreater(out["summary"]["checked"], 0)
        self.assertEqual(out["unchecked_ids"], list(range(25, 50)))                   # đúng nhóm lỗi, cho biết vị trí
        self.assertEqual(out["failed_chunks"][0]["ids"][0], 25)

    def test_retry_only_reruns_unchecked_lines(self):
        state = {"fail": True}
        asked = []

        def fake(prompt, deadline, images=None):
            ids, txt = ok_for(prompt)
            asked.append(ids)
            if state["fail"] and 30 in ids:
                raise ai_review.AIError("quá tải")
            return txt, "STOP", "m"
        with mock.patch.object(ai_review, "_call", side_effect=fake), mock.patch.object(ai_review, "AI_WORKERS", 1):
            first = ai_review.review_all(lines(60))
            asked.clear()
            state["fail"] = False
            existing = {v["i"]: v for v in first["lines"]}
            second = ai_review.review_all(lines(60), existing=existing)
        self.assertTrue(second["complete"])
        self.assertEqual(sorted(i for a in asked for i in a), list(range(25, 50)))    # không kiểm tra lại các dòng đã xong

    def test_edited_line_is_rechecked_on_retry(self):
        first = {0: ai_review._make_verdict({"i": 0, "text": "cũ"}, "ok")}
        asked = []

        def fake(prompt, deadline, images=None):
            ids, txt = ok_for(prompt)
            asked.extend(ids)
            return txt, "STOP", "m"
        with mock.patch.object(ai_review, "_call", side_effect=fake):
            ai_review.review_all([{"i": 0, "text": "mới", "conf": 90}], existing=first)
        self.assertEqual(asked, [0])

    def test_total_failure_raises_and_never_claims_done(self):
        with mock.patch.object(ai_review, "_call", side_effect=ai_review.AIError("hết hạn mức")):
            with self.assertRaises(ai_review.AIError):
                ai_review.review_all(lines(5))

    def test_job_reports_progress_then_partial_then_complete_after_retry(self):
        state = {"fail": True}

        def fake(prompt, deadline, images=None):
            ids, txt = ok_for(prompt)
            if state["fail"] and 30 in ids:
                raise ai_review.AIError("quá tải")
            return txt, "STOP", "m"

        def wait(jid):
            for _ in range(200):
                j = ai_review.get_job(jid, 7)
                if j["state"] != "running":
                    return j
                time.sleep(0.02)
            self.fail("job không kết thúc")
        with mock.patch.object(ai_review, "_call", side_effect=fake):
            jid = ai_review.start_job(7, lines(60))
            j = wait(jid)
            self.assertEqual(j["state"], "partial")
            self.assertFalse(j["complete"])
            self.assertEqual(j["total"], 60)
            self.assertTrue(j["unchecked_ids"])
            self.assertIsNone(ai_review.get_job(jid, 8))                              # người khác không xem được
            state["fail"] = False
            self.assertTrue(ai_review.retry_job(jid, 7))
            j = wait(jid)
        self.assertEqual(j["state"], "complete")
        self.assertTrue(j["complete"])
        self.assertEqual(j["summary"]["unchecked"], 0)


class ImageGroundingTests(Base):
    def test_images_not_sent_by_default(self):
        got = {}

        def fake(prompt, deadline, images=None):
            got["images"] = images
            return ok_for(prompt)[1], "STOP", "m"
        with mock.patch.object(ai_review, "_call", side_effect=fake):
            out = ai_review.review_all(lines(3), image_provider=lambda i: ("image/jpeg", "QUJD"))
        self.assertEqual(got["images"], [])
        self.assertEqual(out["grounding"], "text_only")
        self.assertTrue(all(not v["grounded"] for v in out["lines"]))

    def test_images_sent_only_when_enabled_and_reported(self):
        got = {}

        def fake(prompt, deadline, images=None):
            got["images"] = images
            return ok_for(prompt)[1], "STOP", "m"
        with mock.patch.object(ai_review, "SEND_IMAGES", True), mock.patch.object(ai_review, "_call", side_effect=fake):
            out = ai_review.review_all(lines(3), image_provider=lambda i: ("image/jpeg", "QUJD"))
        self.assertEqual(len(got["images"]), 3)
        self.assertEqual(out["grounding"], "text_and_image_crops")
        self.assertTrue(all(v["grounded"] for v in out["lines"]))

    def test_gemini_and_claude_payloads_contain_image_parts(self):
        parts = ai_review._gemini_parts("P", [("0", "image/jpeg", "QUJD")])
        self.assertEqual(parts[0], {"text": "P"})
        self.assertEqual(parts[2]["inlineData"]["data"], "QUJD")
        blocks = ai_review._claude_content("P", [("0", "image/jpeg", "QUJD")])
        self.assertEqual(blocks[2]["source"]["media_type"], "image/jpeg")
        self.assertEqual(ai_review._claude_content("P", None), "P")

    def test_parse_lines_rescues_truncated_json(self):
        cut = '{"lines":[{"i":0,"s":"ok"},{"i":1,"s":"fix","t":"a"},{"i":2,"s":"re'
        got = ai_review._parse_lines(cut)
        self.assertEqual([g["i"] for g in got], [0, 1])
        self.assertIsNone(ai_review._parse_lines("không phải json"))


if __name__ == "__main__":
    unittest.main()
