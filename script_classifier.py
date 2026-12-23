"""
Phân loại NHANH một dòng chữ là chữ in (printed), chữ viết tay (handwriting) hay chưa xác định (unknown),
chỉ bằng đặc điểm hình học của nét chữ (không cần mô hình học sâu, không tải thêm gì):

  1. Độ đều của bề dày nét (hệ số biến thiên): chữ in có nét đều, chữ viết tay dày mỏng thất thường.
  2. Độ lệch đáy các ký tự so với đường kẻ chữ: chữ in thẳng hàng, chữ viết tay lên xuống.
  3. Độ biến thiên chiều cao các ký tự (đã loại dấu thanh/dấu nhỏ).

Đây là PHƯƠNG PHÁP HEURISTIC. Ngưỡng mặc định chưa được hiệu chỉnh trên dữ liệu viết tay thật của bạn:
  - Vùng "unknown" được giữ rộng cố ý: dòng không chắc sẽ được đọc bằng CẢ hai mô hình rồi chọn kết quả hợp lý hơn (ocr_engine.py).
  - Hãy đo tỉ lệ phân loại đúng bằng `python evaluate.py --classify` (xem eval_data/README.md) rồi chỉnh ngưỡng bằng biến môi trường
    SCRIPT_HW_SCORE / SCRIPT_PRINT_SCORE nếu cần.
"""

import os

import cv2
import numpy as np

HW_SCORE = float(os.environ.get("SCRIPT_HW_SCORE", "0.50"))        # điểm >= mức này: chữ viết tay
PRINT_SCORE = float(os.environ.get("SCRIPT_PRINT_SCORE", "0.20"))  # điểm <= mức này: chữ in; ở giữa: chưa xác định
MIN_COMPONENTS = 4                                                  # ít ký tự hơn thế: không đủ dữ liệu -> unknown


def _ink_mask(crop_rgb):
    gray = cv2.cvtColor(crop_rgb, cv2.COLOR_RGB2GRAY) if crop_rgb.ndim == 3 else crop_rgb
    ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    # Chữ sáng trên nền tối: viền sẽ là "mực" -> đảo lại
    h, w = ink.shape
    b = max(1, min(3, h // 8))
    ring = np.concatenate([ink[:b].ravel(), ink[-b:].ravel(), ink[:, :b].ravel(), ink[:, -b:].ravel()])
    if ring.mean() > 127:
        ink = 255 - ink
    return ink


def _stroke_width_cv(ink):
    """Hệ số biến thiên bề dày nét, đo trên các điểm 'sống' (cực đại cục bộ) của bản đồ khoảng cách."""
    dist = cv2.distanceTransform((ink > 0).astype(np.uint8), cv2.DIST_L2, 3)
    ridge = (dist >= cv2.dilate(dist, np.ones((3, 3), np.uint8))) & (dist >= 1.0)
    vals = dist[ridge] * 2.0
    if vals.size < 30:
        return None
    return float(np.std(vals) / max(1e-6, np.mean(vals)))


def _component_stats(ink):
    h = ink.shape[0]
    n, _, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    comps = []
    for i in range(1, n):
        x, y, w, hh, area = stats[i]
        if hh >= 0.25 * h and area >= 6:          # bỏ dấu chấm/dấu thanh/nhiễu nhỏ
            comps.append((x, y, w, hh))
    return comps


def features(crop_rgb):
    """Trả về dict đặc trưng, hoặc None nếu không đủ dữ liệu."""
    if crop_rgb is None or crop_rgb.size == 0 or crop_rgb.shape[0] < 12:
        return None
    ink = _ink_mask(crop_rgb)
    comps = _component_stats(ink)
    if len(comps) < MIN_COMPONENTS:
        return None
    h = ink.shape[0]
    swcv = _stroke_width_cv(ink)
    if swcv is None:
        return None
    xs = np.array([x + w / 2.0 for x, _, w, _ in comps], dtype=np.float32)
    bottoms = np.array([y + hh for _, y, _, hh in comps], dtype=np.float32)
    heights = np.array([hh for _, _, _, hh in comps], dtype=np.float32)
    # Đáy ký tự so với ĐƯỜNG THẲNG khớp nhất (dòng chỉ nghiêng đều thì không bị coi là viết tay); ký tự có đuôi (g, y, p, q) là ngoại lai
    if len(xs) >= 3 and np.ptp(xs) > 1:
        slope, icpt = np.polyfit(xs, bottoms, 1)
        resid = bottoms - (slope * xs + icpt)
    else:
        resid = bottoms - np.median(bottoms)
    dev = np.abs(resid)
    trimmed = np.sort(dev)[: max(3, int(0.8 * len(dev)))]
    baseline_jitter = float(np.mean(trimmed) / h)
    height_cv = float(np.std(heights) / max(1e-6, np.mean(heights)))
    return {"stroke_cv": swcv, "baseline_jitter": baseline_jitter, "height_cv": height_cv, "components": len(comps)}


def _clip01(x):
    return float(min(1.0, max(0.0, x)))


def score(feat):
    """Điểm 0..1: càng cao càng giống chữ viết tay."""
    s_stroke = _clip01((feat["stroke_cv"] - 0.15) / 0.30)
    s_base = _clip01((feat["baseline_jitter"] - 0.01) / 0.07)
    s_height = _clip01((feat["height_cv"] - 0.15) / 0.25)
    return 0.40 * s_stroke + 0.35 * s_base + 0.25 * s_height


def classify(crop_rgb):
    """-> (nhãn 'printed' | 'handwriting' | 'unknown', điểm viết tay 0..1 hoặc None)."""
    try:
        feat = features(crop_rgb)
    except Exception:
        return "unknown", None
    if feat is None:
        return "unknown", None
    sc = score(feat)
    if sc >= HW_SCORE:
        return "handwriting", round(sc, 3)
    if sc <= PRINT_SCORE:
        return "printed", round(sc, 3)
    return "unknown", round(sc, 3)
