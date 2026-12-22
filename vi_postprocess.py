"""
Sửa lỗi dấu/ký tự sau OCR chữ viết tay bằng từ điển âm tiết dựng từ chính văn bản huấn luyện.

Cách làm (cố tình thận trọng để không "sửa" nhầm từ đúng):
  - Chỉ động vào âm tiết bị nghi sai. Chế độ "strict" (mặc định): âm tiết sai quy tắc ngữ âm tiếng Việt
    (vi_check.valid_syllable == False). Chế độ "loose": thêm cả âm tiết không có trong từ điển.
  - Ứng viên thay thế: âm tiết trong từ điển có CÙNG chữ cái gốc (bỏ dấu) và khác nhau tối đa `max_dist`
    dấu/thanh; chọn theo tần suất + ngữ cảnh (cặp từ liền trước/sau).
Hạn chế: không sửa được từ đúng cấu trúc nhưng sai dấu (vd "ông" đọc thành "ống") và không biết nghĩa của câu.
Hãy đo bằng `evaluate_handwriting.py --lexicon ...` xem có thật sự giảm CER trên dữ liệu của bạn rồi mới bật.
"""
import json
import math
import re
import unicodedata
from collections import Counter, defaultdict

import vi_check

_MARKS = re.compile(r"[\u0300-\u036f]")
_SPLIT = re.compile(r"^(\W*)(.*?)(\W*)$", re.S)


def _nfc(s):
    return unicodedata.normalize("NFC", s)


def base_form(s):
    """Bỏ dấu và thanh: 'trường' -> 'truong', 'đi' -> 'di'."""
    s = unicodedata.normalize("NFD", s.lower()).replace("đ", "d")
    return _MARKS.sub("", s)


def _edit(a, b):
    a, b = unicodedata.normalize("NFD", a), unicodedata.normalize("NFD", b)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _restore_case(orig, new):
    if len(orig) > 1 and orig.isupper():
        return new.upper()
    if orig[:1].isupper():
        return new[:1].upper() + new[1:]
    return new


def _syllables(line):
    """Danh sách âm tiết (chữ thường) của một dòng; None ở chỗ không phải chữ (số, dấu...) để ngắt cặp từ."""
    out = []
    for tok in _nfc(line).split():
        core = _SPLIT.match(tok).group(2)
        out.append(core.lower() if core and core.isalpha() else None)
    return out


class Lexicon:
    def __init__(self, uni, bi):
        self.uni = dict(uni)
        self.bi = dict(bi)
        self.by_base = defaultdict(list)
        for w in self.uni:
            self.by_base[base_form(w)].append(w)

    @classmethod
    def build(cls, lines, min_bigram=2):
        uni, bi = Counter(), Counter()
        for line in lines:
            prev = None
            for s in _syllables(line):
                if s is not None:
                    uni[s] += 1
                    if prev is not None:
                        bi[prev + " " + s] += 1
                prev = s
        return cls(uni, {k: v for k, v in bi.items() if v >= min_bigram})

    def save(self, path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"uni": self.uni, "bi": self.bi}, f, ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return cls(d["uni"], d["bi"])

    def correct_line(self, text, mode="strict", min_count=3, max_dist=2, lam=0.5):
        """Trả về dòng đã sửa (giữ nguyên dấu câu, khoảng trắng và kiểu hoa/thường)."""
        if mode == "off" or not text:
            return text
        toks = _nfc(text).split(" ")
        parts = [_SPLIT.match(t).groups() for t in toks]
        cur = [(p[1].lower() if p[1] and p[1].isalpha() else None) for p in parts]
        for i, (pre, core, post) in enumerate(parts):
            w = cur[i]
            if w is None or len(w) < 2:
                continue
            if mode == "strict":
                if vi_check.valid_syllable(w) is not False:
                    continue
            elif w in self.uni:       # loose: chỉ bỏ qua từ đã có trong từ điển
                continue
            best, best_s = None, -1e9
            for c in self.by_base.get(base_form(w), ()):
                n = self.uni[c]
                d = _edit(w, c)
                if n < min_count or d == 0 or d > max_dist:
                    continue
                s = math.log(n) - d
                if i > 0 and cur[i - 1]:
                    s += lam * math.log1p(self.bi.get(cur[i - 1] + " " + c, 0))
                if i + 1 < len(cur) and cur[i + 1]:
                    s += lam * math.log1p(self.bi.get(c + " " + cur[i + 1], 0))
                if s > best_s:
                    best, best_s = c, s
            if best:
                cur[i] = best
                toks[i] = pre + _restore_case(core, best) + post
        return " ".join(toks)
