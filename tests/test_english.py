import unittest
from unittest import mock

import english


class EnglishTest(unittest.TestCase):
    def test_detect(self):
        self.assertTrue(english.looks_english("The quick brown fox jumps over the lazy dog"))
        self.assertTrue(english.looks_english("Thank you for your order"))
        for s in ("Anh là người, không phải sâu", "con nguoi cao tai thuong", "Laptop ASUS Vivobook", "Website: www.abc.vn"):
            self.assertFalse(english.looks_english(s), s)

    def test_apply(self):
        scored = [("The quick brown fox", 0.5, False), ("Xin chào bạn", 0.9, False)]
        with mock.patch.object(english, "read", lambda c: [("The quick brown fox.", 0.98)]):
            out, used, note = english.apply("auto", scored, lambda i: None)
        self.assertEqual((out[0][0], out[1][0], used, note), ("The quick brown fox.", "Xin chào bạn", {0}, None))
        self.assertEqual(english.apply("vi", scored, lambda i: None)[0], scored)

    def test_model_missing(self):
        scored = [("Thank you for your order", 0.9, False)]
        with mock.patch.object(english, "read", lambda c: None):
            out, _, note = english.apply("auto", scored, lambda i: None)
        self.assertEqual(out, scored)
        self.assertTrue(note)


if __name__ == "__main__":
    unittest.main()
