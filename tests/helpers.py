"""Tiện ích dùng chung cho test: tạo ảnh/PDF mẫu, engine OCR giả."""
import io
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# CSDL + file tải lên của test nằm trong thư mục tạm (không đụng vào data/ thật). Phải đặt TRƯỚC khi import app/db.
os.environ.setdefault("OCR_DATA_DIR", tempfile.mkdtemp(prefix="ocr_web_test_"))

from PIL import Image, ImageDraw  # noqa: E402
from reportlab.pdfbase import pdfmetrics  # noqa: E402
from reportlab.pdfbase.ttfonts import TTFont  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402
from reportlab.lib.pagesizes import A4  # noqa: E402

VN_LINES = ["Cộng hòa xã hội chủ nghĩa Việt Nam", "Độc lập - Tự do - Hạnh phúc", "Hà Nội, ngày 04 tháng 10 năm 2026"]


def png_bytes(size=(900, 700), color="white", text="Xin chao"):
    im = Image.new("RGB", size, color)
    ImageDraw.Draw(im).text((40, 40), text, fill="black")
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _font():
    try:
        pdfmetrics.getFont("DJ")
    except KeyError:
        pdfmetrics.registerFont(TTFont("DJ", os.path.join(ROOT, "fonts", "DejaVuSans.ttf")))


def pdf_bytes(pages=1, lines=VN_LINES, scanned=False):
    """PDF nhiều trang. scanned=True: mỗi trang là một ảnh phủ kín (giống bản scan)."""
    _font()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    for p in range(pages):
        if scanned:
            c.drawInlineImage(Image.new("RGB", (1240, 1754), "white"), 0, 0, width=595, height=842)
        else:
            c.setFont("DJ", 12)
            for i, t in enumerate(lines):
                c.drawString(60, 780 - 20 * i, f"{t} {p + 1}" if i == 0 else t)
        c.showPage()
    c.save()
    return buf.getvalue()


def fake_result(text="Dòng thử nghiệm", **extra):
    r = {"text": text, "lines": [{"text": text, "conf": 97.0, "level": "green", "bad": [], "refined": False}],
         "confidence": 97.0, "level": "green", "bad_words": 0, "quality": None, "notes": [], "rotation": 0,
         "deskew": 0.0, "processed_preview": None, "elapsed_ms": 10}
    r.update(extra)
    return r


# ----- Đăng nhập tự động cho các test cũ: mọi test_client() mặc định đã đăng nhập bằng tài khoản admin.
# Test về đăng nhập/phân quyền dùng anonymous_client() hoặc login_client() bên dưới.
import flask  # noqa: E402

_orig_test_client = flask.Flask.test_client


def anonymous_client(app):
    """Client CHƯA đăng nhập."""
    return _orig_test_client(app)


def login_client(app, username, password):
    c = _orig_test_client(app)
    r = c.post("/api/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.get_json()
    return c


def _auto_admin_client(self, *args, **kwargs):
    c = _orig_test_client(self, *args, **kwargs)
    import db
    row = db.q1("SELECT id FROM users WHERE username='admin'")
    if row:
        with c.session_transaction() as sess:
            sess["uid"] = row["id"]
    return c


flask.Flask.test_client = _auto_admin_client
