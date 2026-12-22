import unittest

import helpers  # noqa: F401  (thêm thư mục gốc vào sys.path)
import layout


def L(text, x0, y0, x1, y1):
    return {"text": text, "box": [x0, y0, x1, y1]}


class LayoutTests(unittest.TestCase):
    def board(self):
        # Bảng đen: tiêu đề căn giữa (chữ to), dòng đầu thụt vào, các dòng sau sát lề, tên tác giả căn phải
        return [
            L("Tiếng hò trên sông", 167, 198, 412, 267),
            L("Điệu hò chèo thuyền của chị Gái vang lên.", 125, 274, 525, 302),
            L("có con gió chiều thổi nhè nhẹ qua đồng", 97, 306, 541, 333),
            L("thần tiên như nâng tôi bay lơ lửng", 97, 335, 541, 363),
            L("xa lạ. Trước mắt, tôi, vừa hiện ra", 97, 365, 530, 394),
            L("Chu Bồn từ ngang trời chảy lại.", 97, 395, 337, 423),
            L("Võ Quảng", 411, 412, 505, 453),
        ]

    def test_title_indent_and_signature(self):
        lines = layout.analyze(self.board())
        self.assertEqual([l["align"] for l in lines], ["center", "left", "left", "left", "left", "left", "right"])
        self.assertTrue(lines[0]["big"])
        self.assertEqual(lines[1]["indent"], 1)
        self.assertEqual([l["indent"] for l in lines[2:6]], [0, 0, 0, 0])
        self.assertFalse(lines[-1]["big"])          # chữ ký không bị coi là tiêu đề

    def test_reading_order_kept_one_line_per_row(self):
        text = layout.join_text(layout.analyze(self.board()))
        self.assertEqual(text.split("\n")[0], "Tiếng hò trên sông")
        self.assertEqual(len(text.split("\n")), 7)

    def test_paragraph_gap_adds_blank_line(self):
        lines = [L("Đoạn một dòng một", 10, 10, 300, 30), L("dòng hai", 10, 32, 300, 52), L("Đoạn hai", 10, 100, 300, 120)]
        text = layout.join_text(layout.analyze(lines))
        self.assertEqual(text, "Đoạn một dòng một\ndòng hai\n\nĐoạn hai")

    def test_no_boxes_or_tiny_page_stays_left(self):
        for lines in ([{"text": "a"}], [L("x", 0, 0, 20, 10)], []):
            for l in layout.analyze(lines):
                self.assertEqual((l["align"], l["indent"]), ("left", 0))


if __name__ == "__main__":
    unittest.main()
