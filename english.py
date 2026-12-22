"""Nhận diện dòng tiếng Anh bằng mô hình riêng của PaddleOCR (VietOCR được huấn luyện cho tiếng Việt).
Chế độ: vi (chỉ VietOCR) · en (mọi dòng dùng mô hình tiếng Anh) · auto (chỉ dòng trông như tiếng Anh)."""
import logging
import os
import re
import threading
import unicodedata

import vi_check

log = logging.getLogger(__name__)
MODES = ("auto", "vi", "en")
MODEL_NAME = os.environ.get("OCR_EN_MODEL", "en_PP-OCRv5_mobile_rec")
MIN_SCORE = 0.6
_model, _failed, _lock = None, False, threading.Lock()

_COMMON = set("the of and to in is are was were be for on that this with from you your we they it as at by or an not "
              "have has will can all our total date name price amount invoice thank please".split())


def looks_english(text):
    """Thận trọng: có chữ mang dấu tiếng Việt -> không phải. Cần một từ thông dụng và ít nhất 2 từ rõ là tiếng Anh."""
    t = unicodedata.normalize("NFD", text or "")
    if "đ" in t.lower() or any(unicodedata.combining(c) for c in t):
        return False
    words = [w.lower() for w in re.findall(r"[A-Za-z]{2,}", t)]
    strong = sum(1 for w in words if w in _COMMON or set(w) & set("fjwz") or vi_check.valid_syllable(w) is False)
    if not any(w in _COMMON for w in words):   # tiếng Việt mất dấu cũng "sai âm tiết": cần ít nhất một từ tiếng Anh thông dụng
        return False
    return len(words) >= 2 and strong >= 2 and strong >= 0.3 * len(words)


def _load():
    global _model, _failed
    with _lock:
        if _model is None and not _failed:
            try:
                from paddleocr import TextRecognition
                _model = TextRecognition(model_name=MODEL_NAME, engine="onnxruntime")
            except Exception:
                _failed = True
                log.exception("Không tải được mô hình tiếng Anh %s", MODEL_NAME)
    return _model


def read(crops):
    """[ảnh RGB] -> [(chữ, điểm)] hoặc None nếu không dùng được mô hình."""
    model = _load()
    if model is None:
        return None
    try:
        out = model.predict([c[:, :, ::-1].copy() for c in crops], batch_size=8)   # PaddleOCR nhận ảnh BGR
        return [(str(r["rec_text"]).strip(), float(r["rec_score"])) for r in out]
    except Exception:
        log.exception("Đọc tiếng Anh lỗi")
        return None


def apply(mode, scored, crop_of):
    """scored: [(chữ, conf, refined)]; crop_of(i) -> ảnh đoạn i. Trả về (scored mới, tập chỉ số tiếng Anh, ghi chú)."""
    if mode == "vi":
        return scored, set(), None
    want = [i for i, s in enumerate(scored) if mode == "en" or looks_english(s[0])]
    if not want:
        return scored, set(), None
    got = read([crop_of(i) for i in want])
    if got is None:
        return scored, set(want), "Chưa dùng được mô hình tiếng Anh, các dòng được đọc bằng mô hình tiếng Việt."
    out, used = list(scored), set(want)
    for i, (text, score) in zip(want, got):
        if text and score >= MIN_SCORE and (mode == "en" or looks_english(text)):
            out[i] = (text, score, True)
    return out, used, None
