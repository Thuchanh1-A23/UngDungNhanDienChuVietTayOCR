"""Khôi phục dấu câu chữ IN mà VietOCR không đọc được: bộ ký tự của model không có “ ” … nên hay ra "?" hoặc bỏ mất.
Nhìn hình dạng mực ở ĐẦU dòng, SAU dấu hai chấm và CUỐI dòng rồi mới sửa; không thấy rõ thì giữ nguyên."""
import re

import cv2
import numpy as np

QUOTES = "\"'“”‘’"


def widen(box, ratio=0.6):
    """Nới khung theo chiều ngang để không cắt mất dấu nháy / dấu chấm ở hai đầu dòng."""
    b = np.array(box, dtype=np.float32)
    u = b[1] - b[0]
    u = u / max(1.0, float(np.linalg.norm(u)))
    e = u * ratio * float(np.linalg.norm(b[3] - b[0]))
    return b + np.array([-e, e, e, -e], dtype=np.float32)


def _groups(crop):
    """Các cụm mực chồng nhau theo cột, kèm loại: dot / quote / colon / other. Trả về (cụm, chiều cao chữ thường)."""
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY) if crop.ndim == 3 else crop
    ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    n, _, st, _ = cv2.connectedComponentsWithStats(ink, 8)
    H = gray.shape[0]
    comps = [(x, y, x + w, y + h) for x, y, w, h, a in st[1:n] if a >= 4]
    big = [c for c in comps if 0.2 * H <= c[3] - c[1] <= 0.9 * H]
    if len(big) < 4:
        return [], 0
    xh = float(np.median([c[3] - c[1] for c in big]))
    pts = np.array([((c[0] + c[2]) / 2, c[3]) for c in big])
    line = np.polyfit(pts[:, 0], pts[:, 1], 1)          # đường chân chữ (cho phép hơi nghiêng)
    keep = np.abs(pts[:, 1] - np.polyval(line, pts[:, 0])) < 0.25 * xh
    if keep.sum() >= 4:
        line = np.polyfit(pts[keep, 0], pts[keep, 1], 1)
    cols = []
    for c in sorted(comps):
        base = np.polyval(line, (c[0] + c[2]) / 2)
        if c[3] < base - 2.2 * xh or c[1] > base + 0.5 * xh:    # mực của dòng trên / dưới
            continue
        if cols and c[0] < cols[-1]["x1"]:
            cols[-1]["x1"] = max(cols[-1]["x1"], c[2]); cols[-1]["c"].append(c)
        else:
            cols.append({"x0": c[0], "x1": c[2], "c": [c]})
    for g in cols:
        base = np.polyval(line, (g["x0"] + g["x1"]) / 2)
        small = [c[3] - c[1] <= 0.45 * xh and c[2] - c[0] <= 0.55 * xh for c in g["c"]]
        low = [abs(c[3] - base) <= 0.2 * xh for c in g["c"]]
        if all(c[3] < base - 0.6 * xh and c[3] - c[1] < 0.85 * xh and c[2] - c[0] < 0.9 * xh for c in g["c"]):
            g["kind"] = "quote"
        elif len(g["c"]) == 1 and small[0] and low[0]:
            g["kind"] = "dot"
        elif len(g["c"]) == 2 and all(small) and any(low):
            g["kind"] = "colon"
        else:
            g["kind"] = "other"
    return cols, xh


def analyze(crop):
    """{'open': nháy đầu dòng, 'after_colon': (nháy, số chấm), 'close': nháy cuối dòng, 'dots': số chấm cuối dòng}."""
    cols, xh = _groups(crop)
    info = {"open": False, "after_colon": (False, 0), "close": False, "dots": 0}
    if not cols:
        return info
    info["open"] = cols[0]["kind"] == "quote"
    for i, g in enumerate(cols):
        if g["kind"] == "colon" and i + 1 < len(cols) and cols[i + 1]["kind"] == "quote":
            j = i + 1
            while j < len(cols) and cols[j]["kind"] == "quote":
                j += 1
            k = j
            while k < len(cols) and cols[k]["kind"] == "dot" and cols[k]["x0"] - cols[k - 1]["x1"] < 0.9 * xh:
                k += 1
            info["after_colon"] = (True, k - j)
            break
    i = len(cols) - 1
    while i >= 0 and cols[i]["kind"] == "quote":
        info["close"], i = True, i - 1
    while i >= 0 and cols[i]["kind"] == "dot" and (i == len(cols) - 1 or cols[i + 1]["x0"] - cols[i]["x1"] < 0.9 * xh):
        info["dots"], i = info["dots"] + 1, i - 1
    return info


def apply(text, info):
    t = text.strip()
    if not t:
        return text
    if info["open"]:
        t = "“" + t.lstrip(QUOTES + "? ")
    quoted, dots = info["after_colon"]
    if quoted and ":" in t:
        head, rest = t.split(":", 1)
        rest = re.sub(r"^[\s?\-–—" + QUOTES + r"]+", "", rest)
        if dots >= 3:
            rest = "… " + rest.lstrip(".…- ")
        t = f"{head}: “{rest}"
    if info["close"] or info["dots"] >= 3:
        m = re.search(r"[\s.?!…\-" + QUOTES + r"]*$", t)
        body, tail = t[:m.start()], m.group(0)
        if info["dots"] >= 3:
            end = "…"
        elif info["dots"] == 1:
            end = "."
        else:   # ? và ! có nét đứng trên dấu chấm: giữ đúng dấu model đã đọc
            end = next((c for c in tail if c in "?!"), "")
        t = body + end + ("”" if info["close"] else "")
    if info["dots"] == 1 and t[-1:].isalnum():
        t += "."
    return t
