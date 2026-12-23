"""
Tạo bộ ảnh kiểm thử TỔNG HỢP có Ground Truth CHÍNH XÁC (ảnh được vẽ từ chính văn bản đã biết) để đo CER/WER và kiểm tra hồi quy tiền xử lý.

    python tools/make_synthetic_eval.py                 # ghi vào eval_data/ (>= 60 ảnh, 10 nhóm)
    python tools/make_synthetic_eval.py --data thu_muc  # ghi ra nơi khác

GIỚI HẠN (đọc kỹ):
  - Đây là chữ IN render bằng font máy tính + làm xấu nhân tạo. Nó KHÔNG thay được ảnh chụp/scan thật và HOÀN TOÀN KHÔNG đại diện cho chữ viết tay.
  - Các nhóm "chu_viet_tay", "chu_viet_tay_kho_doc", "hon_hop_in_va_viet_tay" cố ý KHÔNG được tạo: chữ viết tay giả không cho số đo có ý nghĩa.
    Hãy chụp/scan mẫu viết tay thật + gõ Ground Truth (xem eval_data/README.md) và bỏ vào đúng thư mục nhóm đó.
  - Bảng biểu: chỉ là lưới có kẻ ô; Ground Truth là văn bản theo thứ tự đọc từng hàng (OCR hiện không dựng lại cấu trúc bảng).
Mọi ảnh được ghi chú "tổng hợp" trong manifest.csv để báo cáo phân biệt được ảnh thật và ảnh mô phỏng. Seed cố định: lần nào cũng ra cùng bộ ảnh.
"""
import argparse
import csv
import os
import sys

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import degrade  # noqa: E402

FONT = os.path.join(ROOT, "fonts", "DejaVuSans.ttf")

# Nội dung mẫu (tự soạn, không trích từ tài liệu có bản quyền)
PARAS = {
    "van_ban": ["CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM", "Độc lập - Tự do - Hạnh phúc", "", "Hà Nội, ngày 15 tháng 03 năm 2026",
                "Kính gửi: Ban giám hiệu nhà trường", "Tôi tên là Nguyễn Văn An, học sinh lớp 10A3.", "Tôi viết đơn này để xin phép nghỉ học hai ngày."],
    "dau": ["Trường Đại học Bách khoa thành phố Hồ Chí Minh", "Người nuôi ngựa nuôi muốn khuyên nhủ: quyết tâm vượt khó.",
            "Những buổi chiều mưa, ánh đèn vàng ấm áp hắt qua ô cửa.", "Ướt át, huyền diệu, xuất sắc, nghiêng ngả, khuyến khích."],
    "dau_cau": ["Điều 5. Quyền và nghĩa vụ (xem khoản 2, mục [3]).", "Tỉ lệ đạt: 85% > 80%; điểm trung bình = 7,5.",
                "Địa chỉ: 12/3A, đường Lê Lợi - quận 1; email: ten_nguoi@example.com", "\"Học, học nữa, học mãi!\" - ai nói? (không rõ); 3 + 4 = 7.",
                "Giá: 1.250.000đ/tháng, giảm 10%.", "Tệp: C:\\du_lieu\\bao_cao_2026.docx"],
    "so": ["Mã số: 0123456789 - Ngày 05/11/2025", "Tổng cộng: 12.345.678 đồng", "Số điện thoại: 0912 345 678", "Hóa đơn số 000123, ký hiệu AB/26E"],
    "danh_sach": ["Danh sách việc cần làm:", "1. Chuẩn bị tài liệu họp", "2. Gửi thư mời cho các thành viên", "3. Đặt phòng họp tầng 5", "- Ghi chú: mang theo máy tính"],
}
COLS = ["Phần mở đầu của báo cáo trình bày bối cảnh.", "Phần hai nêu các kết quả chính đạt được.", "Phần ba đề xuất kế hoạch tiếp theo.",
        "Phần bốn tổng hợp các ý kiến góp ý.", "Phần năm kết luận và kiến nghị."]
TABLE = [["STT", "Họ và tên", "Điểm"], ["1", "Trần Thị Bình", "8,5"], ["2", "Lê Văn Cường", "7,0"], ["3", "Phạm Thu Hà", "9,0"]]


def render_lines(lines, size=30, width=1100, pad=40):
    f = ImageFont.truetype(FONT, size)
    h = pad * 2 + int(len(lines) * size * 1.7)
    im = Image.new("RGB", (width, h), "white")
    d = ImageDraw.Draw(im)
    y = pad
    for ln in lines:
        if ln:
            d.text((pad, y), ln, font=f, fill=(15, 15, 15))
        y += int(size * 1.7)
    return np.array(im)


def render_two_columns(texts, size=26):
    f = ImageFont.truetype(FONT, size)
    im = Image.new("RGB", (1200, 420), "white")
    d = ImageDraw.Draw(im)
    left, right = texts[:3], texts[3:]
    for k, t in enumerate(left):
        d.text((40, 40 + k * 90), t, font=f, fill=(15, 15, 15))
    for k, t in enumerate(right):
        d.text((640, 40 + k * 90), t, font=f, fill=(15, 15, 15))
    d.line((620, 20, 620, 400), fill=(160, 160, 160), width=2)
    # Ground truth: đọc hết cột trái rồi tới cột phải
    return np.array(im), "\n".join(left + right)


def render_table(rows, size=28):
    f = ImageFont.truetype(FONT, size)
    cw, rh = [120, 420, 160], 60
    im = Image.new("RGB", (sum(cw) + 80, rh * len(rows) + 80), "white")
    d = ImageDraw.Draw(im)
    y = 40
    for r in rows:
        x = 40
        for c, w in zip(r, cw):
            d.rectangle((x, y, x + w, y + rh), outline=(60, 60, 60), width=2)
            d.text((x + 12, y + 12), c, font=f, fill=(15, 15, 15))
            x += w
        y += rh
    return np.array(im), "\n".join(" ".join(r) for r in rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default=os.path.join(ROOT, "eval_data"))
    args = ap.parse_args(argv)
    rng = np.random.default_rng(2026)
    manifest, count = [], {}

    def save(img, gt, category, name):
        di, dg = os.path.join(args.data, "images", category), os.path.join(args.data, "ground_truth", category)
        os.makedirs(di, exist_ok=True)
        os.makedirs(dg, exist_ok=True)
        Image.fromarray(img).save(os.path.join(di, name + ".png"))
        with open(os.path.join(dg, name + ".txt"), "w", encoding="utf-8") as f:
            f.write(gt.strip("\n") + "\n")
        manifest.append([f"{category}/{name}.png", category, "tổng hợp: chữ in render bằng font + làm xấu nhân tạo (make_synthetic_eval.py)"])
        count[category] = count.get(category, 0) + 1

    def gt_of(lines):
        return "\n".join(l for l in lines if l)

    # 1) ảnh chữ in rõ nét (5 cỡ chữ/bố cục khác nhau)
    for k, (key, size) in enumerate([("van_ban", 30), ("van_ban", 36), ("danh_sach", 30), ("so", 34), ("dau", 28), ("dau_cau", 28)]):
        save(render_lines(PARAS[key], size), gt_of(PARAS[key]), "anh_ro_net", f"ro_net_{k + 1:02d}")
    # 2..7) các kiểu làm xấu trên 3 trang gốc khác nhau
    bases = [("van_ban", 30), ("danh_sach", 30), ("so", 32), ("dau", 28), ("dau_cau", 28)]
    for variant in ("nghieng", "thieu_sang", "nhieu", "do_phan_giai_thap", "mo_nhe", "co_bong"):
        for k, (key, size) in enumerate(bases):
            img = degrade.VARIANTS[variant](render_lines(PARAS[key], size), rng)
            save(img, gt_of(PARAS[key]), variant, f"{variant}_{k + 1:02d}")
    # 8) nhiều dấu tiếng Việt
    for k, size in enumerate((26, 30, 34, 40)):
        save(render_lines(PARAS["dau"], size), gt_of(PARAS["dau"]), "tieng_viet_day_du_dau", f"dau_{k + 1:02d}")
    # 9) nhiều dấu câu và ký tự đặc biệt
    for k, size in enumerate((26, 30, 34, 40)):
        save(render_lines(PARAS["dau_cau"], size), gt_of(PARAS["dau_cau"]), "dau_cau_ky_tu_dac_biet", f"dau_cau_{k + 1:02d}")
    # 10) bố cục phức tạp (2 cột) và bảng biểu
    for k in range(4):
        texts = COLS[k % 2: k % 2 + 5] if k % 2 == 0 else COLS[:5]
        img, gt = render_two_columns(texts)
        save(img, gt, "bo_cuc_nhieu_cot", f"hai_cot_{k + 1:02d}")
    for k in range(4):
        img, gt = render_table(TABLE[: 3 + (k % 2)])
        if k >= 2:
            img = degrade.VARIANTS["nghieng"](img, rng)
        save(img, gt, "bang_bieu", f"bang_{k + 1:02d}")
    # nhiều dòng (văn bản dài) cho kiểm thử đọc/thứ tự
    long_lines = PARAS["van_ban"] + PARAS["so"] + PARAS["danh_sach"]
    for k, size in enumerate((24, 28)):
        save(render_lines(long_lines, size), gt_of(long_lines), "nhieu_dong", f"nhieu_dong_{k + 1:02d}")
    # kết hợp làm xấu nặng hơn (khó)
    for k in range(3):
        img = degrade.VARIANTS["nhieu"](degrade.VARIANTS["nghieng"](degrade.VARIANTS["mo_nhe"](render_lines(PARAS["van_ban"], 30), rng), rng), rng)
        save(img, gt_of(PARAS["van_ban"]), "kho_ket_hop", f"kho_{k + 1:02d}")

    path = os.path.join(args.data, "manifest.csv")
    new = not os.path.isfile(path)
    existing = set()
    if not new:
        with open(path, encoding="utf-8-sig", newline="") as f:
            existing = {r["file"] for r in csv.DictReader(f)}
    with open(path, "a", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["file", "category", "note"])
        w.writerows([r for r in manifest if r[0] not in existing])
    total = sum(count.values())
    print(f"Đã tạo {total} ảnh tổng hợp có Ground Truth trong {args.data}:")
    for c, n in sorted(count.items()):
        print(f"  {c}: {n}")
    print("\nCHƯA có (cần ảnh THẬT do bạn cung cấp): chu_viet_tay, chu_viet_tay_kho_doc, hon_hop_in_va_viet_tay, và ảnh chụp/scan thực tế.")
    print("Chạy đánh giá: python evaluate.py --only-gt")


if __name__ == "__main__":
    main()
