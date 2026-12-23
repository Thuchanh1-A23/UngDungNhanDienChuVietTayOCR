"""
Nhận ra BỐ CỤC của trang từ toạ độ các dòng chữ: tiêu đề căn giữa, dòng thụt đầu dòng, dòng căn phải (tên tác giả, ngày tháng, chữ ký),
chỗ cách đoạn. Dùng để hiển thị kết quả đúng như trong ảnh (chữ viết tay trên bảng, vở, thư, bài thơ...).

Đầu vào: lines = [{"text", "box": [x0, y0, x1, y1]}] theo thứ tự đọc (trên xuống dưới).
Mỗi dòng được thêm các khoá:
  align   "left" | "center" | "right"
  indent  số mức thụt đầu dòng so với lề trái của đoạn chữ (0, 1, 2...), chỉ áp dụng cho dòng căn trái
  big     True nếu chữ to hơn hẳn chữ thường (tiêu đề)
  gap     True nếu cách dòng trước một khoảng trống rõ rệt (sang đoạn / mục mới)

Chỉ dùng hình học (không đoán nội dung) và thận trọng: không chắc thì để căn trái, không thụt.
"""

BODY_LO, BODY_HI = 0.7, 1.35     # dòng có chiều cao trong khoảng này (x chiều cao trung vị) được coi là chữ thường
BIG = 1.8                        # dòng cao hơn mức này (x chiều cao trung vị) là chữ to (tiêu đề)
INDENT_MIN = 0.8                 # cách lề trái tối thiểu (x chiều cao dòng) mới tính là thụt đầu dòng
CENTER_MARGIN = 0.10             # dòng căn giữa phải cách cả hai lề ít nhất tỉ lệ này của bề rộng khối chữ
CENTER_TOL = 0.25                # ... và hai bên lệch nhau không quá tỉ lệ này
RIGHT_EDGE = 0.10                # dòng căn phải: cách lề phải không quá tỉ lệ này của bề rộng khối chữ
RIGHT_START = 0.40               # ... và bắt đầu từ ít nhất tỉ lệ này tính từ lề trái
GAP = 1.0                        # khoảng hở giữa hai dòng (x chiều cao dòng) từ mức này trở lên: sang đoạn mới
MIN_SPAN = 6.0                   # khối chữ hẹp hơn mức này (x chiều cao dòng): không đủ dữ liệu để suy ra căn lề


def _pct(vals, q):
    vals = sorted(vals)
    return vals[min(len(vals) - 1, max(0, int(round(q * (len(vals) - 1)))))]


def analyze(lines):
    """Thêm align / indent / big / gap vào từng dòng (sửa tại chỗ) và trả về chính danh sách đó."""
    for ln in lines:
        ln.update(align="left", indent=0, big=False, gap=False)
    if not lines or any(not ln.get("box") for ln in lines):
        return lines

    heights = [max(1.0, ln["box"][3] - ln["box"][1]) for ln in lines]
    med_h = _pct(heights, 0.5)
    for ln, h in zip(lines, heights):
        ln["big"] = h > BIG * med_h and len(lines) > 2

    body = [ln for ln, h in zip(lines, heights) if BODY_LO * med_h <= h <= BODY_HI * med_h] or lines
    left = _pct([ln["box"][0] for ln in body], 0.1)
    right = _pct([ln["box"][2] for ln in body], 0.9)
    span = right - left
    body_h = _pct([max(1.0, ln["box"][3] - ln["box"][1]) for ln in body], 0.5)

    if span >= MIN_SPAN * body_h:
        for ln in lines:
            x0, _, x1, _ = ln["box"]
            w = x1 - x0
            left_off, right_off = x0 - left, right - x1
            if w < 0.85 * span:
                if (left_off > CENTER_MARGIN * span and right_off > CENTER_MARGIN * span
                        and abs(left_off - right_off) < CENTER_TOL * span):
                    ln["align"] = "center"
                    continue
                if right_off < RIGHT_EDGE * span and left_off > RIGHT_START * span:
                    ln["align"] = "right"
                    continue
            if left_off >= INDENT_MIN * body_h:
                ln["indent"] = min(3, int(round(left_off / body_h)))

    gaps = []
    for a, b in zip(lines, lines[1:]):
        ha = max(1.0, a["box"][3] - a["box"][1])
        gaps.append((b["box"][1] - a["box"][3]) / max(1.0, min(ha, max(1.0, b["box"][3] - b["box"][1]))))
    for ln, g in zip(lines[1:], gaps):
        ln["gap"] = g >= GAP
    return lines


def join_text(lines):
    """Ghép văn bản cuối: mỗi dòng một hàng; chỗ có khoảng hở lớn thêm một dòng trống (giống bản gốc)."""
    out = []
    for ln in lines:
        if out and ln.get("gap"):
            out.append("")
        out.append(ln["text"])
    return "\n".join(out)
