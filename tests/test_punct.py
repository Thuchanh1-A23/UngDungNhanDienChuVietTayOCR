import os
import unittest

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import punct

FONTS = [p for p in ("/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
                     "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf", "C:/Windows/Fonts/times.ttf") if os.path.isfile(p)]


def render(text, font):
    f = ImageFont.truetype(font, 34)
    img = Image.new("RGB", (int(f.getlength(text)) + 30, 56), "white")
    ImageDraw.Draw(img).text((15, 6), text, font=f, fill="black")
    return np.array(img)


def fix(shown, read, font):
    return punct.apply(read, punct.analyze(render(shown, font)))


@unittest.skipUnless(FONTS, "không có font để vẽ")
class PunctTest(unittest.TestCase):
    def test_restore(self):
        cases = [
            ("con người cao cao tại thượng.”", "con người cao cao tại thượng.?"),
            ("biển không quá xa…”", "biển không quá xa"),
            ("Anh: “Không, tôi không muốn.”", "Anh: Không, tôi không muốn"),
            ("Anh: “Một con sâu hỏi một con sâu", "Anh: ?Một con sâu hỏi một con sâu"),
            ("Tôi: “… Quay lại với thế giới", "Tôi: - Quay lại với thế giới"),
            ("ng minh sự tồn tại của đại dương?”", "ng minh sự tồn tại của đại dương?"),
        ]
        for font in FONTS:
            for shown, read in cases:
                self.assertEqual(fix(shown, read, font), shown, (font, shown))

    def test_plain_text_untouched(self):
        for font in FONTS:
            for s in ("hiểu rồi, tên xảo quyệt này đang lợi dụng tôi", "Tổng cộng: 19.016.800", "Đường đời ở Huế, thế à?",
                      "của hắn.", "Cần gấp: ổn định!"):
                self.assertEqual(fix(s, s, font), s, (font, s))


if __name__ == "__main__":
    unittest.main()
