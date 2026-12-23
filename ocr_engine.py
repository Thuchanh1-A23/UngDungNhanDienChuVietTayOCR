"""
OCR engine: PaddleOCR (phát hiện vùng chữ) + VietOCR (đọc chữ in) + VietHTR tinh chỉnh (đọc chữ viết tay, nếu có trọng số).

Tự nhận diện chữ in / chữ viết tay theo từng dòng (script_classifier.py + recognize_routed). Quy trình:
  1. Tiền xử lý ảnh (preprocess.py): cắt tờ giấy, cân sáng, khử nhiễu, tăng tương phản, làm nét...
  2. Phát hiện dòng chữ.
  3. Tự xoay đúng chiều (0/90/180/270) bằng cách cho VietOCR đọc thử các hướng và so điểm tin cậy.
  4. Chỉnh nghiêng nhỏ dựa trên góc của các dòng chữ.
  5. Gom các hộp chữ thành dòng theo thứ tự đọc.
  6. Cắt từng dòng, chuẩn hóa (đảo màu nếu chữ sáng nền tối, kéo giãn tương phản), chia dòng quá dài
     (VietOCR chỉ nhận tối đa ~512px chiều ngang) rồi đọc theo lô; dòng kém chắc chắn được đọc lại.
"""

import base64
import logging
import math
import os
import re
import threading
import time
from collections import defaultdict

import cv2
import numpy as np
from PIL import Image
import yaml

import input_advisor
import layout as layout_mod
import line_recovery
import tables as tables_mod
import punct
import english
import preprocess
import quality
import reflow as reflow_mod
import script_classifier
import symbols
import vi_check

# paddleocr / vietocr / torch rất nặng: chỉ nạp khi thật sự cần (trong load_models) để
# ứng dụng khởi động nhanh, báo lỗi thiếu thư viện rõ ràng và các phần còn lại test được độc lập.

log = logging.getLogger(__name__)
FIX_SENTENCE_CASE = os.environ.get("OCR_FIX_SENTENCE_CASE", "0") == "1"   # mặc định TẮT: không tự đổi chữ hoa/thường của văn bản OCR
AB_ENABLED = os.environ.get("OCR_AB_PREPROCESS", "1") != "0"             # so sánh ảnh đã xử lý với ảnh gốc khi kết quả kém chắc chắn
AB_THRESHOLD = float(os.environ.get("OCR_AB_THRESHOLD", "88"))           # độ tin cậy chung (%) dưới mức này mới thử thêm bản ảnh gốc
AB_MARGIN = float(os.environ.get("OCR_AB_MARGIN", "0.02"))               # ảnh gốc phải hơn ít nhất ngần này (điểm 0-1) mới được chọn
_models = None
_models_lock = threading.Lock()


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CFG_DIR = os.path.join(BASE_DIR, "models", "config")


def _load_cfg():
    """Đọc config VietOCR từ file local (models/config) thay vì tải từ vocr.vn."""
    from vietocr.tool.config import Cfg

    def read(name):
        with open(os.path.join(CFG_DIR, name), encoding="utf-8") as f:
            return yaml.safe_load(f)
    cfg = read("base.yml")
    cfg.update(read("vgg-transformer.yml"))
    return Cfg(cfg)


class NoTextFound(Exception):
    """Không phát hiện được vùng chữ nào trong ảnh."""


def _pick_device():
    """OCR_DEVICE=cpu|cuda|cuda:0 để ép thiết bị; mặc định tự dùng GPU NVIDIA nếu có, không thì CPU."""
    forced = os.environ.get("OCR_DEVICE", "").strip().lower()
    if forced:
        return forced
    try:
        import torch
        return "cuda:0" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def models_loaded():
    return _models is not None


# ----- Load model 1 lần duy nhất -----
def load_models():
    global _models
    with _models_lock:
        if _models is None:
            try:
                from paddleocr import TextDetection
                from vietocr.tool.predictor import Predictor
            except ImportError as e:
                raise RuntimeError(f"Thiếu thư viện ({e.name}). Hãy chạy: pip install -r requirements.txt") from e

            # OCR_DET_MODEL=PP-OCRv5_mobile_det: bản nhẹ, phát hiện chữ nhanh hơn nhiều lần (đổi lại có thể sót chữ nhỏ/mờ)
            det_name = os.environ.get("OCR_DET_MODEL", "PP-OCRv5_server_det").strip() or "PP-OCRv5_server_det"
            det_model = TextDetection(model_name=det_name, engine="onnxruntime")

            config = _load_cfg()
            local_w = os.path.join(BASE_DIR, "models", "vgg_transformer.pth")
            if os.path.isfile(local_w):
                config['weights'] = local_w
            print("Model văn bản in:", config['weights'])
            config['cnn']['pretrained'] = False
            config['device'] = _pick_device()
            print("Thiết bị chạy VietOCR:", config['device'])
            config['predictor']['beamsearch'] = False  # greedy: nhanh hơn và cho điểm tin cậy
            try:
                vietocr_detector = Predictor(config)
            except Exception:
                if config['device'] == 'cpu':
                    raise
                print("Không dùng được GPU, chuyển sang CPU.")
                config['device'] = 'cpu'
                vietocr_detector = Predictor(config)
            _warm_up(det_model, vietocr_detector)

            _models = (det_model, vietocr_detector)
    return _models


# ----- Model chữ VIẾT TAY (tinh chỉnh từ VietHTR-Line, xem train_handwriting.py) -----
_hw_predictor = None
HW_WEIGHTS = os.path.join(BASE_DIR, "models", "viethtr.pth")


def handwriting_available():
    return os.path.isfile(HW_WEIGHTS)


def load_handwriting_model(weights=None):
    """Nạp (1 lần) bộ đọc chữ viết tay. Dùng chung phần phát hiện chữ với model in. Ném FileNotFoundError nếu chưa huấn luyện."""
    global _hw_predictor
    with _models_lock:
        if _hw_predictor is None or weights:
            from vietocr.tool.predictor import Predictor
            w = weights or HW_WEIGHTS
            if not os.path.isfile(w):
                raise FileNotFoundError(f"Chưa có trọng số chữ viết tay: {w}. Chạy train_handwriting.py trước.")
            with open(os.path.join(CFG_DIR, "handwriting.yml"), encoding="utf-8") as f:
                over = yaml.safe_load(f)
            cfg = _load_cfg()
            cfg["dataset"].update(over["dataset"])          # kích thước ảnh phải TRÙNG lúc huấn luyện
            cfg["weights"] = w
            cfg["cnn"]["pretrained"] = False
            cfg["device"] = _pick_device()
            cfg["predictor"]["beamsearch"] = False
            try:
                pred = Predictor(cfg)
            except Exception:
                if cfg["device"] == "cpu":
                    raise
                cfg["device"] = "cpu"
                pred = Predictor(cfg)
            if weights:
                return pred
            _hw_predictor = pred
    return _hw_predictor


_lexicon = None
_lexicon_loaded = False
HW_LEXICON = os.path.join(BASE_DIR, "models", "vi_lexicon.json")


def load_lexicon():
    """Từ điển âm tiết (tùy chọn). Chế độ qua biến môi trường HW_POSTPROCESS = off (mặc định: không tự sửa chữ) | strict | loose."""
    global _lexicon, _lexicon_loaded
    if os.environ.get("HW_POSTPROCESS", "off").lower() == "off":
        return None
    if not _lexicon_loaded:
        _lexicon_loaded = True
        if os.path.isfile(HW_LEXICON):
            try:
                import vi_postprocess
                _lexicon = vi_postprocess.Lexicon.load(HW_LEXICON)
            except Exception:
                log.exception("Không nạp được từ điển âm tiết %s", HW_LEXICON)
    return _lexicon


# ----------------------------------------------------------------- Phát hiện & cắt vùng chữ
def crop_by_polygon(img_np, box, padding=6):
    box = np.array(box, dtype=np.float32)
    center = box.mean(axis=0)
    directions = box - center
    norms = np.linalg.norm(directions, axis=1, keepdims=True)
    norms[norms == 0] = 1
    box = box + (directions / norms) * padding

    width = max(2, int(max(np.linalg.norm(box[0] - box[1]), np.linalg.norm(box[2] - box[3]))))
    height = max(2, int(max(np.linalg.norm(box[0] - box[3]), np.linalg.norm(box[1] - box[2]))))
    dst_rect = np.array([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]], dtype=np.float32)
    matrix = cv2.getPerspectiveTransform(box, dst_rect)
    return cv2.warpPerspective(img_np, matrix, (width, height), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


DET_MAX_SIDE = int(os.environ.get("OCR_DET_MAX_SIDE", "1280"))   # phát hiện chữ trên ảnh có cạnh dài tối đa ngần này (0 = giữ nguyên cỡ ảnh)
DET_SMALL_TEXT = 14    # sau khi thu nhỏ mà dòng chữ cao dưới ngần này px (chữ nhỏ) -> phát hiện lại ở cỡ gốc để khỏi sót


def _detect_raw(img_np, det_model, **params):
    boxes = []
    for res in det_model.predict(img_np, batch_size=1, **params):
        polys = res.get('dt_polys', [])
        if polys is None:
            continue
        for p in polys:
            b = preprocess.order_points(p)
            w, h = preprocess.box_size(b)
            if min(w, h) >= 4 and max(w, h) >= 8:
                boxes.append(b)
    return boxes


def _detect(img_np, det_model):
    """Phát hiện chữ; nếu còn sót nhiều nét mực thì dò lại (line_recovery.py)."""
    boxes = _detect_once(img_np, det_model)
    return line_recovery.recover(img_np, boxes, det_model, _detect_raw)


def _detect_once(img_np, det_model):
    """
    Trả về danh sách hộp (4 điểm đã sắp trên-trái, trên-phải, dưới-phải, dưới-trái), bỏ hộp quá nhỏ.
    Bộ phát hiện chạy trên CPU rất tốn thời gian theo số điểm ảnh: ảnh lớn được thu nhỏ (DET_MAX_SIDE) trước khi phát hiện,
    rồi tọa độ hộp được phóng lại về cỡ gốc. Nếu chữ quá nhỏ sau khi thu nhỏ thì phát hiện lại ở cỡ gốc.
    """
    h, w = img_np.shape[:2]
    k = DET_MAX_SIDE / max(h, w) if DET_MAX_SIDE > 0 else 1.0
    if k >= 1.0:
        return _detect_raw(img_np, det_model)
    small = cv2.resize(img_np, (max(1, int(w * k)), max(1, int(h * k))), interpolation=cv2.INTER_AREA)
    boxes = _detect_raw(small, det_model)
    if boxes and float(np.median([min(preprocess.box_size(b)) for b in boxes])) < DET_SMALL_TEXT:
        return _detect_raw(img_np, det_model)             # chữ nhỏ: thu nhỏ sẽ làm sót chữ -> chấp nhận chậm hơn để đủ chữ
    return [(b / k).astype(np.float32) for b in boxes]


def group_rows(boxes):
    """
    Gom hộp chữ thành các dòng theo thứ tự đọc (trên xuống, trái sang phải).
    Hai hộp thuộc CÙNG MỘT DÒNG khi tâm của chúng lệch nhau theo chiều dọc ít hơn nửa chiều cao thật của hộp
    (đo theo cạnh của khung chữ, không đo theo khung chữ nhật bao ngoài: dòng chữ hơi nghiêng có khung bao rất cao,
    chồng lấn sang dòng kế bên và làm hai dòng dính thành một).
    Các hộp cùng hàng và sát nhau (khoảng cách < 1,2 chiều cao dòng) được ghép thành MỘT dòng;
    hộp cách xa (cột khác, ô bảng khác) vẫn là dòng riêng. Trả về list các nhóm chỉ số hộp.
    """
    info = []
    for i, b in enumerate(boxes):
        (x0, y0), (x1, y1) = b.min(axis=0), b.max(axis=0)
        h = max(1.0, preprocess.box_size(b)[1])                  # chiều cao thật của dòng chữ
        info.append((i, float(x0), float(y0), float(x1), float(y1), (float(y0) + float(y1)) / 2, h))
    info.sort(key=lambda t: t[5])

    rows = []
    for it in info:
        cy, h = it[5], it[6]
        for row in reversed(rows[-3:]):
            if abs(cy - row["cy"]) < 0.5 * min(h, row["h"]):
                row["items"].append(it)
                n = len(row["items"])
                row["cy"] += (cy - row["cy"]) / n
                row["h"] += (h - row["h"]) / n
                break
        else:
            rows.append({"items": [it], "cy": cy, "h": h})
    rows.sort(key=lambda r: r["cy"])

    groups = []
    for row in rows:
        items = sorted(row["items"], key=lambda t: t[1])
        rh = max(1.0, row["h"])
        cur = [items[0]]
        for it in items[1:]:
            if it[1] - cur[-1][3] < 1.2 * rh:
                cur.append(it)
            else:
                groups.append([c[0] for c in cur])
                cur = [it]
        groups.append([c[0] for c in cur])
    return groups


# ----------------------------------------------------------------- Chuẩn bị ảnh từng dòng
MAX_ASPECT = 15.0      # VietOCR đưa dòng về cao 32px, rộng tối đa 512px -> dòng dài hơn ~16:1 bị nén, đọc sai


def _normalize_crop(crop):
    """Chữ sáng trên nền tối -> đảo thành chữ tối nền sáng; ảnh nhạt -> kéo giãn tương phản."""
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    h = gray.shape[0]
    lo, hi = np.percentile(gray, (1, 99))
    if hi - lo < 25:  # gần như trống: không có gì để chuẩn hóa
        return crop
    b = max(1, min(3, h // 8))
    ring = np.concatenate([gray[:b].ravel(), gray[-b:].ravel(), gray[:, :b].ravel(), gray[:, -b:].ravel()])
    thr = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[0]
    if np.median(ring) <= thr:  # viền (nền) không sáng hơn ngưỡng -> chữ sáng nền tối ('<=': ảnh phẳng 2 màu có ngưỡng đúng bằng màu nền)
        crop = 255 - crop
        lo, hi = 255 - hi, 255 - lo
    if hi - lo < 150:
        crop = np.clip((crop.astype(np.float32) - lo) * 255.0 / max(1.0, hi - lo), 0, 255).astype(np.uint8)
    return crop


def _segments(crop):
    """Chia dòng quá dài thành các đoạn <= MAX_ASPECT, cắt tại khoảng trắng giữa các từ."""
    h, w = crop.shape[:2]
    maxw = int(MAX_ASPECT * h)
    if w <= maxw:
        return [crop]
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    col = np.convolve(ink.sum(axis=0) / 255.0, np.ones(3) / 3, mode="same")
    empty = col <= max(0.5, 0.04 * h)

    min_gap, gaps, i = max(3, int(0.22 * h)), [], 0
    while i < w:
        if empty[i]:
            j = i
            while j < w and empty[j]:
                j += 1
            if j - i >= min_gap and i > 0 and j < w:
                gaps.append((i, j))
            i = j
        else:
            i += 1

    cuts, start = [], 0
    while w - start > maxw:
        hi = min(start + maxw, w - int(3 * h))
        lo = start + int(0.4 * maxw)
        if hi <= lo:
            hi = start + maxw
        cand = [(e - s, (s + e) // 2) for s, e in gaps if lo <= (s + e) // 2 <= hi]
        if cand:
            right = [c for c in cand if c[1] >= start + 0.6 * maxw]
            cut = max(right)[1] if right else max(cand, key=lambda c: c[1])[1]
        else:  # không có khoảng trắng: cắt tại cột ít mực nhất
            cut = lo + int(np.argmin(col[lo:hi + 1]))
        cuts.append(cut)
        start = cut
    edges = [0] + cuts + [w]
    return [crop[:, a:b] for a, b in zip(edges[:-1], edges[1:]) if b - a >= 4]


def _binarized_variant(crop):
    """Bản nhị phân hóa (Otsu) làm mịn nhẹ - dùng làm 'ý kiến thứ hai' cho dòng kém chắc chắn."""
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    return cv2.cvtColor(cv2.GaussianBlur(bw, (0, 0), 0.8), cv2.COLOR_GRAY2RGB)


# ----------------------------------------------------------------- Đọc chữ nhanh + điểm tin cậy
LOW_CONF = 0.90        # dưới mức này: đọc lại (bản nhị phân + beam search) để chính xác hơn
RED_CONF = 0.75
MAX_REFINE = 40        # tối đa số đoạn đọc lại bằng bản nhị phân / ảnh (đọc theo lô nên khá nhẹ)
MAX_BEAM = int(os.environ.get("OCR_MAX_BEAM", "10"))               # beam search đọc TỪNG đoạn một (chậm nhất): chỉ làm cho tối đa ngần này đoạn kém chắc chắn nhất
REFINE_BUDGET_S = float(os.environ.get("OCR_REFINE_BUDGET", "8"))  # tổng thời gian tối đa (giây) cho bước đọc lại / ảnh; hết giờ thì bỏ qua phần còn lại
BATCH = 32


def _set_beam(predictor, on):
    cfg = getattr(predictor, "config", None)
    if isinstance(cfg, dict):
        cfg["predictor"]["beamsearch"] = on
        return True
    return False


def _conf(p):
    try:
        p = float(p)
    except (TypeError, ValueError):
        return None
    return min(1.0, max(0.0, p)) if math.isfinite(p) else None


def _predict_greedy(crops, predictor):
    """Đọc theo lô (nhanh hơn từng dòng). Trả về [(text, conf 0-1 hoặc None)]."""
    _set_beam(predictor, False)
    out = []
    for i in range(0, len(crops), BATCH):
        chunk = crops[i:i + BATCH]
        try:
            texts, probs = predictor.predict_batch(chunk, return_prob=True)
        except Exception:  # bản VietOCR cũ không có predict_batch -> đọc từng dòng
            texts, probs = [], []
            for im in chunk:
                t, p = predictor.predict(im, return_prob=True)
                texts.append(t)
                probs.append(p)
        out.extend((t, _conf(p)) for t, p in zip(texts, probs))
    return out


def _merge_conf(parts):
    """Độ tin cậy trung bình theo số ký tự; None nếu không đoạn nào có điểm."""
    num = den = 0.0
    for text, conf in parts:
        if conf is not None:
            n = max(1, len(text))
            num += conf * n
            den += n
    return num / den if den else None


def recognize_scored(img_np, boxes, predictor):
    """Trả về [(text, conf, refined)] theo thứ tự boxes."""
    units = []  # (chỉ số hộp, ảnh đoạn)
    for bi, b in enumerate(boxes):
        crop = _normalize_crop(crop_by_polygon(img_np, b))
        units.extend((bi, Image.fromarray(seg)) for seg in _segments(crop))

    crops = [c for _, c in units]
    res = [[t, c, False] for t, c in _predict_greedy(crops, predictor)]
    t_refine = time.perf_counter()

    def low_list():
        idx = [i for i, (t, c, _) in enumerate(res) if t.strip() and (c is None or c < LOW_CONF)]
        idx.sort(key=lambda i: -1 if res[i][1] is None else res[i][1])
        return idx[:MAX_REFINE]

    # Lượt 1: đọc lại bằng bản nhị phân hóa, lấy kết quả chắc chắn hơn
    low = low_list()
    if low:
        variants = [Image.fromarray(_binarized_variant(np.array(crops[i]))) for i in low]
        for i, v, (t, c) in zip(low, variants, _predict_greedy(variants, predictor)):
            if t.strip() and c is not None and (res[i][1] is None or c > res[i][1] + 0.02):
                res[i][2] = t != res[i][0]
                res[i][0], res[i][1], crops[i] = t, c, v

    # Lượt 2: beam search cho các đoạn vẫn còn kém chắc chắn. Beam search đọc từng đoạn một nên chậm:
    # chỉ làm cho vài đoạn kém chắc chắn nhất và dừng khi hết ngân sách thời gian.
    low = low_list()[:MAX_BEAM]
    if low and _set_beam(predictor, True):
        try:
            for i in low:
                if time.perf_counter() - t_refine > REFINE_BUDGET_S:
                    break
                try:
                    t = predictor.predict(crops[i])
                except Exception:
                    continue
                if t and t.strip():
                    res[i][2] = res[i][2] or t != res[i][0]
                    res[i][0] = t
        finally:
            _set_beam(predictor, False)

    by_box = defaultdict(list)
    for (bi, _), (t, c, r) in zip(units, res):
        if t.strip():
            by_box[bi].append((t.strip(), c, r))
    out = []
    for bi in range(len(boxes)):
        segs = by_box.get(bi, [])
        out.append((" ".join(s[0] for s in segs), _merge_conf([(s[0], s[1]) for s in segs]), any(s[2] for s in segs)))
    return out


_ABBREV = {"vd", "tp", "tr", "tt", "st", "ts", "gs", "pgs", "ths", "ks", "bs", "nxb", "stt", "sdt", "đt", "etc", "vs", "ví"}


def fix_sentence_case(text):
    """VietOCR hay đọc chữ cái đầu câu mới thành chữ thường ("tính. viết các"): viết hoa lại chữ đứng sau dấu chấm/!/? trong cùng dòng."""
    def sub(m):
        word = m.group(1).rstrip(".!?\u2026 \t").lower()
        ch = m.group(3)
        if word in _ABBREV or not ch.islower():
            return m.group(0)
        return m.group(1) + m.group(2) + ch.upper()
    return re.sub(r"(\b[^\W\d_]{2,}[.!?])(\s+)([^\W\d_])", sub, text)


def _warm_up(det_model, predictor):
    """Chạy thử 1 lần khi khởi động để yêu cầu OCR đầu tiên không bị chậm (cả phát hiện chữ lẫn đọc chữ)."""
    try:
        list(det_model.predict(np.full((320, 320, 3), 255, np.uint8), batch_size=1))
    except Exception:
        pass
    try:
        predictor.predict_batch([Image.new("RGB", (160, 32), "white")], return_prob=True)
    except Exception:
        try:
            predictor.predict(Image.new("RGB", (160, 32), "white"))
        except Exception:
            pass



# ----------------------------------------------------------------- Nhận lại ký hiệu so sánh < > = <= >=
def _read_crop(crop, predictor):
    """Đọc một ảnh dòng (đã chuẩn hóa): chia đoạn, đọc nhanh, đoạn kém chắc chắn thì thử thêm bản nhị phân. Trả về (text, conf 0-1)."""
    segs = [Image.fromarray(s) for s in _segments(crop)]
    res = [list(r) for r in _predict_greedy(segs, predictor)]
    low = [i for i, (t, c) in enumerate(res) if c is None or c < LOW_CONF]
    if low:
        alt = [Image.fromarray(_binarized_variant(np.array(segs[i]))) for i in low]
        for i, (t, c) in zip(low, _predict_greedy(alt, predictor)):
            if t.strip() and c is not None and (res[i][1] is None or c > res[i][1] + 0.02):
                res[i] = [t, c]
    parts = [(t.strip(), c) for t, c in res if t.strip()]
    return " ".join(t for t, _ in parts), _merge_conf(parts)


def _read_by_pieces(crop, blobs, predictor):
    """Đọc riêng từng đoạn chữ nằm giữa các ký hiệu rồi nối lại. Trả về (text, conf) hoặc (None, None) nếu có đoạn đọc không ra."""
    parts, confs = [], []
    for kind, val in symbols.pieces(crop, blobs):
        if kind == "op":
            parts.append(val)
            continue
        t, c = _read_crop(val, predictor)
        if not t.strip():
            return None, None
        parts.append(t.strip())
        confs.append((t.strip(), c))
    return " ".join(parts), _merge_conf(confs)


def recover_symbols(img_np, boxes, scored, predictor):
    """
    VietOCR hay đọc sai ký hiệu so sánh (vd "(0 < n < 100)" thành "(0 Sn 5 100)").
    Với các dòng có cụm giống < > = <= >= (nhận bằng hình dạng, xem symbols.py): xóa ký hiệu khỏi ảnh dòng, đọc lại phần chữ,
    rồi chèn ký hiệu về đúng chỗ. Lỗi ở bước này không bao giờ làm hỏng kết quả OCR gốc.
    Trả về (scored mới, số ký hiệu đã nhận lại).
    """
    out, total = list(scored), 0
    for bi, box in enumerate(boxes):
        try:
            crop = _normalize_crop(crop_by_polygon(img_np, box))
            if crop.shape[0] < 12 or crop.shape[1] < 3 * crop.shape[0]:
                continue
            blobs, ops = symbols.analyze(crop)
            if not ops:
                continue
            text, conf = _read_crop(symbols.erase(crop, blobs), predictor)
            if not text.strip():
                continue
            if len(text.split()) == symbols.word_count(blobs):
                final = symbols.splice(text, blobs)             # số từ khớp: ghép theo thứ tự từ (chính xác)
            else:
                # Model đọc dính/tách từ (vd "p n" -> "p.n") nên không ghép theo thứ tự được: đọc riêng từng đoạn giữa các ký hiệu
                final, conf2 = _read_by_pieces(crop, blobs, predictor)
                if final is None:
                    final = symbols.splice(text, blobs)
                else:
                    conf = conf2 if conf2 is not None else conf
            if symbols.has_leading_dash(blobs) and not final.lstrip()[:1] in ("-", "–", "—", "•", "·", "*", "~"):
                final = "- " + final.lstrip()                   # model chữ làm rơi gạch đầu dòng
            out[bi] = (final, conf, True)
            total += len(ops)
        except Exception:  # giữ nguyên kết quả đọc gốc của dòng này
            continue
    return out, total


# ----------------------------------------------------------------- Tự xoay đúng chiều & chỉnh nghiêng
ORIENT_SAMPLES = 10    # số dòng dài nhất dùng để "đọc thử" các hướng
UPRIGHT_OK = 0.80      # điểm hướng gốc từ mức này trở lên (chữ xuôi, đọc chắc) -> bỏ qua việc thử lật 180°
FLIP_MARGIN = 0.05     # hướng 180° phải hơn hướng gốc ít nhất mức này mới đổi (ưu tiên giữ nguyên)
SKEW_MIN, SKEW_MAX = 1.0, 20.0


def _orientation_score(crops, predictor):
    """Điểm 0-1 cho một hướng: độ tin cậy của VietOCR, trừ điểm nếu nhiều từ không phải âm tiết tiếng Việt."""
    num = den = 0.0
    for text, conf in _predict_greedy([Image.fromarray(c) for c in crops], predictor):
        text = text.strip()
        if not text:
            continue
        bad, checked = vi_check.check_line(text)
        ratio = len(bad) / checked if checked else 0.5
        n = min(len(text), 25)
        num += (0.5 if conf is None else conf) * (1 - 0.6 * ratio) * n
        den += n
    return num / den if den else 0.0


def _auto_orient(img_np, boxes, det_model, predictor):
    """Trả về (ảnh, hộp, góc đã xoay theo chiều kim đồng hồ: 0/90/180/270)."""
    horiz = vert = 0.0
    for b in boxes:
        w, h = preprocess.box_size(b)
        if w >= 1.5 * h:
            horiz += w * h
        elif h >= 1.5 * w:
            vert += w * h
    if horiz + vert == 0:
        return img_np, boxes, 0
    vertical = vert > 1.2 * horiz
    cands = (0, 90, 270) if vertical else (0, 180)

    ranked = sorted(boxes, key=lambda b: -max(preprocess.box_size(b)))
    samples = []
    for b in ranked:
        w, h = preprocess.box_size(b)
        if max(w, h) >= 40 and max(w, h) / max(1.0, min(w, h)) >= 1.5:
            samples.append(crop_by_polygon(img_np, b))
        if len(samples) >= ORIENT_SAMPLES:
            break
    if len(samples) < 2:  # quá ít chữ để kết luận
        return img_np, boxes, 0

    def prep(c, rot):
        return _segments(_normalize_crop(preprocess.rotate_np_cw(c, rot)))[0]

    scores = {0: _orientation_score([prep(c, 0) for c in samples], predictor)}
    if not vertical and scores[0] >= UPRIGHT_OK:
        return img_np, boxes, 0          # chữ đã xuôi và đọc rất chắc: không cần thử thêm hướng 180° (tiết kiệm một lượt đọc)
    for rot in cands:
        if rot != 0:
            scores[rot] = _orientation_score([prep(c, rot) for c in samples], predictor)
    if vertical:
        best = max(scores, key=scores.get)
        if best != 0 and scores[best] < scores[0] + 0.10:
            best = 0
    else:
        best = 180 if scores[180] > scores[0] + FLIP_MARGIN else 0
    if best == 0:
        return img_np, boxes, 0

    rotated = preprocess.rotate_np_cw(img_np, best)
    new_boxes = _detect(rotated, det_model)
    if not new_boxes:
        return img_np, boxes, 0
    return rotated, new_boxes, best


def _deskew(img_np, boxes, det_model=None):
    """
    Trả về (ảnh, hộp, góc đã chỉnh). Xoay ảnh rồi xoay luôn tọa độ các hộp bằng đúng ma trận đó
    (không phát hiện chữ lại: tiết kiệm cả một lượt phát hiện, là bước chậm nhất trên CPU).
    """
    a = preprocess.estimate_skew(boxes)
    if a is None or not SKEW_MIN <= abs(a) <= SKEW_MAX:
        return img_np, boxes, 0.0
    m, _, _ = preprocess.rotate_free_matrix(img_np.shape, a)
    rotated = preprocess.rotate_free(img_np, a)
    new_boxes = [preprocess.order_points(preprocess.rotate_points(b, m)) for b in boxes]
    a2 = preprocess.estimate_skew(new_boxes)
    if a2 is not None and abs(a2) >= abs(a):
        return img_np, boxes, 0.0
    return rotated, new_boxes, a


# ----------------------------------------------------------------- Kết quả
def _level(conf, bad_ratio):
    lvl = 1  # 0 xanh, 1 vàng, 2 đỏ (không có điểm tin cậy -> mặc định vàng)
    if conf is not None:
        lvl = 2 if conf < RED_CONF else 1 if conf < LOW_CONF else 0
    if bad_ratio >= 0.34:
        lvl = 2
    elif bad_ratio > 0:
        lvl = max(lvl, 1)
    return ("green", "yellow", "red")[lvl]


def _overall(lines):
    """Độ tin cậy chung = trung bình có trọng số theo số ký tự (%), bỏ qua dòng không có điểm."""
    num = den = 0.0
    for ln in lines:
        if ln["conf"] is not None:
            n = max(1, len(ln["text"]))
            num += ln["conf"] * n
            den += n
    return round(num / den, 1) if den else None


overall_confidence = _overall   # công thức DUY NHẤT của độ tin cậy chung (dùng cho cả Nhận diện nhanh lẫn tài liệu nhiều trang ở Xử lý hàng loạt)


def _preview(img_np, max_side=1400):
    h, w = img_np.shape[:2]
    k = min(1.0, max_side / max(h, w))
    if k < 1:
        img_np = cv2.resize(img_np, (max(1, int(w * k)), max(1, int(h * k))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", cv2.cvtColor(img_np, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 82])
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode() if ok else None


# ----------------------------------------------------------------- Điều phối chữ in / chữ viết tay theo từng dòng
def _cand_score(text, conf):
    """Điểm 0-1 để chọn giữa hai cách đọc của CÙNG một dòng: độ tin cậy, trừ điểm khi có nhiều âm tiết không thể là tiếng Việt.
    Lưu ý: độ tin cậy của hai mô hình khác nhau không so sánh trực tiếp được, nên điểm này chỉ dùng để chọn trong nội bộ một dòng
    (kèm hệ số thiên vị theo kết quả phân loại hình dạng nét chữ), không được hiểu là độ chính xác."""
    text = (text or "").strip()
    if not text:
        return 0.0
    bad, checked = vi_check.check_line(text)
    ratio = len(bad) / checked if checked else 0.5
    return (0.5 if conf is None else conf) * (1 - 0.6 * ratio)


LEAN_BIAS = 0.03        # thiên vị nhẹ về phía loại chữ mà bộ phân loại nghiêng về khi hai mô hình cho điểm gần nhau


def recognize_routed(img_np, boxes, printed_pred, hw_pred, script="auto"):
    """
    Đọc từng vùng chữ bằng mô hình phù hợp:
      - phân loại hình dạng nét chữ -> 'printed' / 'handwriting' / 'unknown' (script_classifier.py);
      - có mô hình chữ viết tay: dòng viết tay đọc bằng mô hình viết tay, dòng chữ in bằng mô hình in,
        dòng 'unknown' đọc bằng CẢ HAI rồi chọn kết quả hợp lý hơn (không chạy cả hai cho mọi dòng, tiết kiệm tài nguyên);
      - chưa có mô hình chữ viết tay: mọi dòng đọc bằng mô hình in, nhưng vẫn ghi nhãn để giao diện cảnh báo.
    Trả về list dict theo thứ tự boxes: text, conf (0-1), refined, script (nhãn cuối), engine ('printed'|'handwriting'), basis, hw_score.
    """
    n = len(boxes)
    labels, hw_scores = [], []
    for b in boxes:
        if script in ("printed", "handwriting"):
            labels.append(script)
            hw_scores.append(None)
        else:
            try:
                lab, sc = script_classifier.classify(_normalize_crop(crop_by_polygon(img_np, b)))
            except Exception:
                lab, sc = "unknown", None
            labels.append(lab)
            hw_scores.append(sc)

    def read(idx, pred):
        if not idx:
            return {}
        return dict(zip(idx, recognize_scored(img_np, [boxes[i] for i in idx], pred)))

    out = [None] * n
    if hw_pred is None:
        r = read(list(range(n)), printed_pred)
        for i in range(n):
            t, c, rf = r[i]
            out[i] = {"text": t, "conf": c, "refined": rf, "script": labels[i], "engine": "printed",
                      "basis": "forced" if script != "auto" else "classifier", "hw_score": hw_scores[i]}
        return out

    p_idx = [i for i in range(n) if labels[i] in ("printed", "unknown")]
    h_idx = [i for i in range(n) if labels[i] in ("handwriting", "unknown")]
    rp, rh = read(p_idx, printed_pred), read(h_idx, hw_pred)
    for i in range(n):
        if labels[i] == "printed":
            t, c, rf = rp[i]
            eng, basis = "printed", "classifier"
        elif labels[i] == "handwriting":
            t, c, rf = rh[i]
            eng, basis = "handwriting", "classifier" if script == "auto" else "forced"
        else:
            sp = _cand_score(rp[i][0], rp[i][1])
            sh = _cand_score(rh[i][0], rh[i][1])
            lean_hw = (hw_scores[i] is not None and hw_scores[i] >= 0.35)
            sp += 0 if lean_hw else LEAN_BIAS
            sh += LEAN_BIAS if lean_hw else 0
            eng, basis = ("handwriting", "compare") if sh > sp else ("printed", "compare")
            t, c, rf = rh[i] if eng == "handwriting" else rp[i]
        out[i] = {"text": t, "conf": c, "refined": rf, "script": eng if labels[i] == "unknown" else labels[i],
                  "engine": eng, "basis": basis, "hw_score": hw_scores[i]}
    return out


def _hw_predictor_or_none(script, notes):
    """Nạp mô hình chữ viết tay nếu có. script='handwriting' mà thiếu trọng số -> báo lỗi rõ ràng; 'auto' -> chạy tiếp chỉ với mô hình in."""
    if not handwriting_available():
        if script == "handwriting":
            raise FileNotFoundError(f"Chưa có trọng số chữ viết tay: {HW_WEIGHTS}. Chạy train_handwriting.py hoặc chép viethtr.pth vào models/.")
        return None
    try:
        return load_handwriting_model()
    except Exception:
        log.exception("Không nạp được mô hình chữ viết tay")
        if script == "handwriting":
            raise
        notes.append("Không nạp được mô hình chữ viết tay; toàn bộ chữ được đọc bằng mô hình chữ in.")
        return None


# ----- Điểm vào cho Flask -----
def _page_score(res):
    """Điểm 0-1 của một lượt OCR (trung bình theo số ký tự của độ tin cậy, trừ điểm cho từ vô nghĩa) - dùng để so hai cách xử lý ảnh."""
    num = den = 0.0
    for ln in res.get("lines", []):
        n = max(1, len(ln["text"]))
        words = max(1, len(ln["text"].split()))
        s = (0.5 if ln["conf"] is None else ln["conf"] / 100.0) * (1 - 0.6 * min(1.0, len(ln.get("bad", [])) / words))
        num += s * n
        den += n
    return num / den if den else 0.0


def run_ocr(image, mode="paragraph", check_resolution=True, rotation=0, auto_orient=True,
            enhance="auto", want_preview=False, reflow=False, adjust=None, handwriting=None, script=None, lang="auto"):
    """
    Điểm vào DUY NHẤT của OCR: nhận diện nhanh (/api/ocr) và xử lý hàng loạt (pipeline.py) đều gọi hàm này.
    script: 'auto' (mặc định: tự nhận diện chữ in / chữ viết tay theo từng dòng) | 'printed' | 'handwriting' (chỉ để đánh giá/gỡ lỗi).
    `handwriting` (bool) giữ lại để tương thích cũ: True = 'handwriting'.
    enhance='auto' mà kết quả kém chắc chắn thì thử thêm bản ÍT XỬ LÝ NHẤT (ảnh gốc) và chọn bản đáng tin hơn; kết quả ghi ở "preprocess_choice".
    """
    if script is None:
        script = "handwriting" if handwriting else "auto"
    if script not in ("auto", "printed", "handwriting"):
        script = "auto"
    kw = dict(mode=mode, check_resolution=check_resolution, rotation=rotation, auto_orient=auto_orient,
              want_preview=want_preview, reflow=reflow, adjust=adjust, script=script, lang=lang)
    t0 = time.perf_counter()
    res = _run_ocr_once(image, enhance=enhance, **kw)
    res["preprocess_choice"] = {"used": enhance, "compared": False}
    conf = res.get("confidence")
    if AB_ENABLED and enhance == "auto" and not adjust and (conf is None or conf < AB_THRESHOLD):
        try:
            alt = _run_ocr_once(image, enhance="off", **kw)
        except NoTextFound:
            alt = None
        except Exception:
            log.exception("Không chạy được lượt so sánh ảnh gốc")
            alt = None
        if alt is not None:
            s1, s2 = _page_score(res), _page_score(alt)
            use_alt = s2 > s1 + AB_MARGIN
            choice = {"used": "off" if use_alt else "auto", "compared": True,
                      "score_processed": round(s1, 3), "score_original": round(s2, 3)}
            if use_alt:
                alt["notes"].insert(0, "Ảnh ít xử lý (gần với ảnh gốc) cho kết quả đáng tin hơn ảnh đã xử lý tự động nên được dùng.")
                res = alt
            else:
                res["notes"].append("Đã so sánh với ảnh gốc: ảnh đã xử lý cho kết quả tốt hơn hoặc tương đương nên được giữ.")
            res["preprocess_choice"] = choice
    res["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
    return res


DEFAULT_OPTIONS = {"rotation": 0, "auto_orient": True, "enhance": "auto", "want_preview": False, "reflow": False, "adjust": None, "script": "auto",
                   "lang": os.environ.get("OCR_LANG", "auto")}


def recognize_page(image, is_photo, options=None):
    """
    MỘT quy trình OCR cho cả hai chế độ (nhận diện nhanh và xử lý hàng loạt): cùng tiền xử lý, cùng điều phối chữ in/viết tay,
    cùng hậu xử lý, cùng cấu trúc kết quả. Hai chế độ chỉ khác nhau ở cách quản lý tài liệu, không khác ở OCR.
    is_photo: ảnh tải lên/ảnh chụp (True) hay trang PDF đã vẽ sạch (False).
    """
    opts = dict(DEFAULT_OPTIONS)
    opts.update({k: v for k, v in (options or {}).items() if k in DEFAULT_OPTIONS})
    return run_ocr(image, check_resolution=is_photo, **opts)


def _run_ocr_once(image, mode="paragraph", check_resolution=True, rotation=0, auto_orient=True,
                  enhance="auto", want_preview=False, reflow=False, adjust=None, script="auto", lang="auto"):
    """
    image:        PIL.Image
    rotation:     xoay thủ công theo chiều kim đồng hồ (0/90/180/270) trước khi xử lý.
    auto_orient:  tự nhận biết và xoay đúng chiều chữ + chỉnh nghiêng.
    enhance:      'auto' | 'off' | 'strong' (xem preprocess.prepare).
    want_preview: kèm ảnh sau xử lý (data URL) để người dùng xem máy đã "nhìn" thấy gì.
    adjust:       hiệu chỉnh ảnh thủ công của người dùng (preprocess.parse_adjust), áp dụng sau các bước tự động.
    reflow:       True = nối các dòng cùng một đoạn thành đoạn văn (reflow.py); False (mặc định) = mỗi dòng trong ảnh đúng một hàng.
    Trả về dict: text (sau hậu xử lý), raw_text (nguyên bản máy đọc), lines [{id, text, raw, conf %, level, bad, refined, script, engine, box}],
                 confidence %, level, quality, quality_after, input_advice, notes, script_summary, rotation, deskew, elapsed_ms.
    Ném NoTextFound (kèm .quality) nếu không có vùng chữ nào.
    """
    t0 = time.perf_counter()
    tm, tick = {}, [time.perf_counter()]

    def lap(name):
        now = time.perf_counter()
        tm[name] = int((now - tick[0]) * 1000)
        tick[0] = now

    image, q, notes = preprocess.prepare(image, check_resolution=check_resolution, rotation=rotation,
                                         enhance=enhance, is_photo=check_resolution, adjust=adjust)

    def no_text():
        err = NoTextFound()
        err.quality = input_advisor.no_text_issue(q)   # kèm cảnh báo "không thấy vùng chữ" để giao diện giải thích
        return err

    lap("tien_xu_ly")
    det_model, vietocr_detector = load_models()
    hw_pred = _hw_predictor_or_none(script, notes)
    img_np = np.ascontiguousarray(np.array(image))
    boxes = _detect(img_np, det_model)
    lap("phat_hien_chu")
    if not boxes:
        raise no_text()

    auto_rot, skew = 0, 0.0
    if auto_orient:
        img_np, boxes, auto_rot = _auto_orient(img_np, boxes, det_model, vietocr_detector)
        lap("tu_xoay_chieu")
        img_np, boxes, skew = _deskew(img_np, boxes, det_model)
        lap("chinh_nghieng")
        if auto_rot:
            notes.append(f"Đã tự xoay ảnh {auto_rot}° cho đúng chiều chữ.")
        if skew:
            notes.append(f"Đã chỉnh ảnh nghiêng {abs(skew):.1f}°.")

    # Chữ quá nhỏ (đo theo chiều cao dòng chữ trong ảnh ĐÃ xử lý) -> bổ sung cảnh báo chất lượng đầu vào
    heights = [min(preprocess.box_size(b)) for b in boxes]
    q = input_advisor.text_size_issue(q, float(np.median(heights)) if heights else None)

    q_after = None   # Quality Score của ảnh SAU xử lý: cho thấy xử lý có thật sự giúp ảnh dễ đọc hơn không
    try:
        qa = quality.assess(Image.fromarray(img_np), check_resolution)
        q_after = {"level": qa["level"], "score": qa["score"]}
    except Exception:
        pass

    lap("danh_gia_chat_luong")
    groups = group_rows(boxes)
    ordered = [boxes[i] for g in groups for i in g]
    routed = recognize_routed(img_np, ordered, vietocr_detector, hw_pred, script)
    scored = [(r["text"], r["conf"], r["refined"]) for r in routed]
    lap("doc_chu")
    raw_scored = list(scored)                       # nguyên bản máy đọc, TRƯỚC mọi hậu xử lý

    lex = load_lexicon() if hw_pred is not None else None
    if lex is not None:
        pp_mode = os.environ.get("HW_POSTPROCESS", "off").lower()
        fixed = []
        for r, sc_ in zip(routed, scored):
            fixed.append((lex.correct_line(sc_[0], mode=pp_mode),) + tuple(sc_[1:]) if r["engine"] == "handwriting" else sc_)
        n_fix = sum(a[0] != b[0] for a, b in zip(scored, fixed))
        scored = fixed
        if n_fix:
            notes.append(f"Đã tự sửa dấu/ký tự ở {n_fix} đoạn chữ viết tay bằng từ điển âm tiết (HW_POSTPROCESS bật); hãy soát lại vì có thể sửa nhầm.")

    # Nhận lại ký hiệu < > = bằng mẫu hình dạng chỉ hợp với chữ in: chỉ áp dụng cho vùng được đọc bằng mô hình chữ in và không bị phân loại là viết tay
    sym_idx = [i for i, r in enumerate(routed) if r["engine"] == "printed" and r["script"] != "handwriting"]
    n_symbols = 0
    if sym_idx:
        sub, n_symbols = recover_symbols(img_np, [ordered[i] for i in sym_idx], [scored[i] for i in sym_idx], vietocr_detector)
        scored = list(scored)
        for i, v in zip(sym_idx, sub):
            scored[i] = v
    lap("nhan_lai_ky_hieu")
    # Dòng tiếng Anh: đọc bằng mô hình tiếng Anh, không soát chính tả theo âm tiết tiếng Việt
    scored, en_idx, en_note = english.apply(lang if lang in english.MODES else "auto", list(scored),
                                            lambda i: _normalize_crop(crop_by_polygon(img_np, ordered[i])))
    if en_note:
        notes.append(en_note)
    if os.environ.get("OCR_FIX_PUNCT", "1") != "0":      # nháy “ ”, dấu … mà model chữ in không đọc được
        scored = list(scored)
        for i in sym_idx:
            try:
                info = punct.analyze(crop_by_polygon(img_np, punct.widen(ordered[i])))
                fixed_text = punct.apply(scored[i][0], info) if scored[i][0].strip() else scored[i][0]
                scored[i] = (fixed_text,) + tuple(scored[i][1:])
            except Exception:                            # lỗi ở bước này không được làm hỏng kết quả OCR
                log.exception("Khôi phục dấu câu lỗi")
    if n_symbols:
        notes.append(f"Đã nhận lại {n_symbols} ký hiệu so sánh (<, >, =, <=, >=) bằng nhận dạng hình dạng vì model chữ hay đọc sai các ký hiệu này.")

    n_hw_unread = sum(1 for r in routed if r["script"] == "handwriting" and r["engine"] == "printed")
    if n_hw_unread:
        notes.append(f"Có {n_hw_unread} dòng giống chữ viết tay nhưng chưa có mô hình chữ viết tay (models/viethtr.pth) nên được đọc bằng mô hình chữ in: "
                     "độ chính xác thấp, hãy kiểm tra kỹ các dòng này.")

    lines, bad_total, pos = [], 0, 0
    for g in groups:
        sl = slice(pos, pos + len(g))
        idxs = [k for k in range(sl.start, sl.stop) if scored[k][0].strip()]
        pts = np.concatenate(ordered[sl])   # khung bao của cả dòng (dùng để nhận ra đoạn văn)
        pos += len(g)
        if not idxs:
            continue
        raw = " ".join(raw_scored[k][0].strip() for k in idxs)
        text = " ".join(scored[k][0].strip() for k in idxs)
        if FIX_SENTENCE_CASE:
            text = fix_sentence_case(text)
        conf = _merge_conf([(scored[k][0], scored[k][1]) for k in idxs])
        is_en = bool(idxs) and all(k in en_idx for k in idxs)
        bad, checked = ([], 0) if is_en else vi_check.check_line(text)
        bad_total += len(bad)
        scripts = {routed[k]["script"] for k in idxs}
        line_script = "handwriting" if "handwriting" in scripts else "printed" if scripts == {"printed"} else "unknown"
        line_engine = "handwriting" if any(routed[k]["engine"] == "handwriting" for k in idxs) else "printed"
        level = _level(conf, len(bad) / checked if checked else 0)
        if line_script == "handwriting" and line_engine == "printed" and level == "green":
            level = "yellow"                # chữ viết tay đọc bằng mô hình chữ in: không được báo "tốt"
        lines.append({
            "id": len(lines),
            "text": text,
            "raw": raw,
            "postprocessed": text != raw,
            "conf": None if conf is None else round(conf * 100, 1),
            "level": level,
            "bad": bad,
            "refined": any(scored[k][2] for k in idxs),
            "script": line_script,
            "engine": line_engine,
            "box": [round(float(pts[:, 0].min()), 1), round(float(pts[:, 1].min()), 1),
                    round(float(pts[:, 0].max()), 1), round(float(pts[:, 1].max()), 1)],
        })

    if not lines:
        raise no_text()

    overall = _overall(lines)
    tm["tong"] = int((time.perf_counter() - t0) * 1000)
    log.info("OCR %dx%d, %d hộp chữ, %d dòng - thời gian (ms): %s", img_np.shape[1], img_np.shape[0], len(boxes), len(lines),
             ", ".join(f"{k}={v}" for k, v in tm.items()))
    lines = tables_mod.merge_table_rows(lines)   # bảng hàng hóa: gộp các ô cùng hàng
    lines = tables_mod.capitalize_names(tables_mod.order_columns(lines))
    layout_mod.analyze(lines)   # căn giữa / căn phải / thụt đầu dòng / cách đoạn của từng dòng, để hiển thị đúng bố cục trong ảnh
    raw_text = layout_mod.join_text([dict(ln, text=ln["raw"]) for ln in lines])
    if reflow:
        paragraphs = reflow_mod.paragraphs_from_geometry(lines)
        text = reflow_mod.join_paragraphs(paragraphs)
    else:
        paragraphs = [{"text": ln["text"], "conf": ln["conf"], "lines": [k]} for k, ln in enumerate(lines)]
        text = layout_mod.join_text(lines)   # mỗi dòng trong ảnh đúng một hàng; chỗ cách đoạn lớn có thêm một dòng trống
    summary = {"printed": 0, "handwriting": 0, "unknown": 0}
    for ln in lines:
        summary[ln["script"]] += 1
    return {
        "text": text,
        "raw_text": raw_text,
        "paragraphs": [{"text": p["text"], "conf": p["conf"]} for p in paragraphs],
        "lines": lines,
        "confidence": overall,
        "level": None if overall is None else "green" if overall >= LOW_CONF * 100 else "yellow" if overall >= RED_CONF * 100 else "red",
        "confidence_note": "Độ tin cậy do mô hình OCR tự chấm, KHÔNG phải độ chính xác thật (chỉ đo được khi có văn bản chuẩn).",
        "bad_words": bad_total,
        "quality": q,
        "quality_after": q_after,
        "input_advice": input_advisor.build(q, enhance, auto_orient, check_resolution),
        "notes": notes,
        "script_mode": script,
        "script_summary": summary,
        "handwriting_model": hw_pred is not None,
        "rotation": auto_rot,
        "deskew": round(skew, 1),
        "processed_preview": _preview(img_np) if want_preview else None,
        "image_size": [int(img_np.shape[1]), int(img_np.shape[0])],   # kích thước ảnh mà các "box" của lines tham chiếu tới (để vẽ khung lên ảnh)
        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
        "timings_ms": tm,                                  # thời gian từng bước (ms) để biết bước nào chậm
    }
