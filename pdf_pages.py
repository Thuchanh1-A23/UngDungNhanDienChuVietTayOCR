"""
Đọc PDF nhiều trang làm ĐẦU VÀO OCR: mỗi trang được vẽ (render) thành ảnh rồi đi qua đúng quy trình OCR như ảnh thường.
Dùng cho PDF scan, tức mỗi trang là một tấm ảnh. (PDF "số" có sẵn lớp chữ vẫn nhận được: trang được vẽ thành ảnh rồi OCR.)

Module này KHÔNG tự khóa: pdfium không an toàn khi nhiều luồng dùng cùng lúc, nên app.py gọi các hàm ở đây
bên trong _pdfium_lock (dùng chung với phần lấy Ground Truth).
"""

from PIL import Image

RENDER_DPI = 200          # đủ nét cho chữ in cỡ nhỏ; trang lớn hơn bị giới hạn bởi max_side
MAX_RENDER_SIDE = 2400    # cạnh dài tối đa của ảnh vẽ ra (khớp preprocess.MAX_SIDE)
PREVIEW_SIDE = 1100       # cạnh dài của ảnh xem trước


def page_count(pdf):
    return len(pdf)


def render_page(pdf, index, max_side=MAX_RENDER_SIDE, dpi=RENDER_DPI):
    """Vẽ trang `index` (đánh số từ 0) thành ảnh PIL RGB. Trang có độ trong suốt được ghép lên nền trắng."""
    page = pdf[index]
    try:
        w, h = page.get_size()                       # đơn vị: point (1/72 inch)
        if w <= 0 or h <= 0:
            raise ValueError("Kích thước trang không hợp lệ.")
        scale = min(dpi / 72.0, max_side / max(w, h))
        bitmap = page.render(scale=scale, may_draw_forms=False)
        img = bitmap.to_pil()
        if img.mode != "RGB":
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.getchannel("A") if "A" in img.getbands() else None)
            img = bg
        return img
    finally:
        page.close()


def thumbnail(img, side=PREVIEW_SIDE):
    """Thu nhỏ ảnh (giữ tỉ lệ) để xem trước nhanh."""
    k = side / float(max(img.size))
    if k >= 1:
        return img
    return img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.LANCZOS)
