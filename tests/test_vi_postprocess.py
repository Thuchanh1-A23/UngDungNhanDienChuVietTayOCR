import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from vi_postprocess import Lexicon, base_form  # noqa: E402

CORPUS = ["tôi đi học ở trường", "trường học rất đẹp", "tôi học bài", "học sinh đi học", "Hà Nội rất đẹp"] * 3


class PostprocessTest(unittest.TestCase):
    def setUp(self):
        self.lex = Lexicon.build(CORPUS)

    def test_base(self):
        self.assertEqual(base_form("Đường"), "duong")

    def test_fix_structurally_invalid(self):
        # "hoc" thiếu dấu nặng -> cấu trúc sai (đóng bằng c cần sắc/nặng) -> sửa thành "học"
        self.assertEqual(self.lex.correct_line("tôi đi hoc", min_count=1), "tôi đi học")

    def test_keeps_valid_words(self):
        self.assertEqual(self.lex.correct_line("tôi đi học ở trương", min_count=1), "tôi đi học ở trương")

    def test_loose_fixes_unknown(self):
        self.assertEqual(self.lex.correct_line("tôi đi học ở trương", mode="loose", min_count=1), "tôi đi học ở trường")

    def test_case_and_punct(self):
        self.assertEqual(self.lex.correct_line("Hoc sinh, đi hoc.", min_count=1), "Học sinh, đi học.")

    def test_unknown_word_without_candidate_untouched(self):
        self.assertEqual(self.lex.correct_line("zxcv qwrt", mode="loose", min_count=1), "zxcv qwrt")

    def test_off(self):
        self.assertEqual(self.lex.correct_line("tôi đi hoc", mode="off"), "tôi đi hoc")

    def test_roundtrip(self):
        import tempfile
        p = os.path.join(tempfile.mkdtemp(), "l.json")
        self.lex.save(p)
        self.assertEqual(Lexicon.load(p).uni, self.lex.uni)


if __name__ == "__main__":
    unittest.main()
