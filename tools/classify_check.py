"""
Đo độ đúng của bộ phân loại chữ in / chữ viết tay (script_classifier.py) trên DỮ LIỆU CỦA BẠN.

    python tools/classify_check.py --printed thu_muc_anh_chu_in --handwriting thu_muc_anh_viet_tay

Mỗi thư mục chứa ảnh (png/jpg) của các dòng hoặc cả trang chữ chỉ có MỘT loại chữ. Ảnh cả trang được tách thành các dòng bằng chiếu ngang
(đơn giản hơn bộ phát hiện chữ thật của hệ thống, nên chỉ để ước lượng). Kết quả là ma trận nhầm lẫn và gợi ý chỉnh ngưỡng
(biến môi trường SCRIPT_HW_SCORE, SCRIPT_PRINT_SCORE). Dòng 'unknown' không phải lỗi: hệ thống sẽ đọc dòng đó bằng CẢ hai mô hình.
Chỉ có thư mục chữ in? Vẫn chạy được (chỉ báo tỉ lệ chữ in bị nhận nhầm là viết tay). KHÔNG có số liệu nào được tự tạo.
"""
import argparse
import glob
import os
import sys

import cv2
import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import script_classifier as sc  # noqa: E402


def line_crops(img):
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1] > 0
    rows = np.where(ink.any(axis=1))[0]
    out, start = [], None
    for i, r in enumerate(rows):
        start = r if start is None else start
        if i == len(rows) - 1 or rows[i + 1] - r > max(10, gray.shape[0] // 40):
            if r - start >= 12:
                cols = np.where(ink[start:r + 1].any(axis=0))[0]
                out.append(img[max(0, start - 3):r + 4, max(0, cols[0] - 3):cols[-1] + 4])
            start = None
    return out


def run(folder):
    counts = {"printed": 0, "handwriting": 0, "unknown": 0}
    for p in sorted(glob.glob(os.path.join(folder, "**", "*.*"), recursive=True)):
        if not p.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            continue
        img = np.array(Image.open(p).convert("RGB"))
        crops = [img] if img.shape[0] < 120 else line_crops(img)
        for c in crops:
            counts[sc.classify(c)[0]] += 1
    return counts


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--printed")
    ap.add_argument("--handwriting")
    a = ap.parse_args()
    if not (a.printed or a.handwriting):
        ap.error("cần ít nhất một trong --printed / --handwriting")
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    for name, folder, truth in (("CHỮ IN", a.printed, "printed"), ("CHỮ VIẾT TAY", a.handwriting, "handwriting")):
        if not folder:
            continue
        c = run(folder)
        n = sum(c.values()) or 1
        print(f"\n{name} ({sum(c.values())} dòng) -> in: {c['printed']} ({c['printed'] / n:.0%}) · viết tay: {c['handwriting']} ({c['handwriting'] / n:.0%}) · chưa rõ: {c['unknown']} ({c['unknown'] / n:.0%})")
        wrong = c["handwriting" if truth == "printed" else "printed"]
        print(f"  nhận NHẦM loại ngược lại: {wrong} dòng ({wrong / n:.1%})  — 'chưa rõ' được đọc bằng cả hai mô hình nên không mất kết quả")


if __name__ == "__main__":
    main()
