"""
Flask backend cho website OCR tiếng Việt (văn bản in / đánh máy).
Cách chạy: python app.py  ->  http://127.0.0.1:5000

Thư viện cần có: xem requirements.txt  (pip install -r requirements.txt)
Biến môi trường (tùy chọn): OCR_HOST, OCR_PORT, OCR_DEVICE (cpu | cuda), GEMINI_API_KEY, ANTHROPIC_API_KEY.
"""

import hashlib
import io
import logging
import os
import threading
from collections import OrderedDict

import numpy as np
from flask import Flask, jsonify, render_template, request, send_file
from PIL import Image, UnidentifiedImageError

import ai_review
import api_docs
import auth
import db
import extract
import input_advisor
import ocr_engine
import exporters
import pdf_export
import pdf_pages
import pipeline
import preprocess
import quality

IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
IMAGE_FORMATS = {"PNG", "JPEG", "WEBP"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024   # ảnh: tối đa 10 MB
MAX_OCR_PDF_BYTES = 20 * 1024 * 1024  # PDF dùng làm đầu vào OCR: tối đa 20 MB
MAX_OCR_PDF_PAGES = 50               # ... và tối đa 50 trang (model chạy CPU, mỗi trang vài giây)
MAX_ADJUST_PREVIEW_BYTES = 4 * 1024 * 1024  # ảnh xem trước hiệu chỉnh (client đã thu nhỏ)
_PDF_STORE_MAX = 4                   # số PDF giữ trong bộ nhớ để OCR từng trang mà không phải tải lại
MAX_IMAGE_PIXELS = preprocess.MAX_PIXELS  # chặn ảnh có quá nhiều điểm ảnh (tránh tốn RAM)
BUSY_WAIT = 90                       # giây tối đa một yêu cầu chờ đến lượt xử lý (model chỉ chạy được 1 ảnh/lần)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

MAX_BATCH_UPLOAD_BYTES = 300 * 1024 * 1024   # tải lên nhiều file một lúc (từng file vẫn bị giới hạn: ảnh 10 MB, PDF 20 MB)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_BATCH_UPLOAD_BYTES
log = logging.getLogger("ocr")

MAX_EXPORT_CHARS = 2_000_000         # xuất PDF: giới hạn độ dài văn bản (tránh treo máy chủ)
AI_DOWN = "AI kiểm tra hiện không khả dụng. Kết quả OCR vẫn được giữ nguyên."

# pdfium KHÔNG an toàn khi nhiều luồng dùng cùng lúc -> mọi thao tác với PDF đi qua khóa này
_pdfium_lock = threading.RLock()

CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; "
       "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


@app.after_request
def security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    resp.headers.setdefault("Content-Security-Policy", CSP)
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"  # kết quả OCR có thể chứa thông tin riêng tư
    return resp

# Model chạy trên CPU: mỗi lúc chỉ xử lý 1 ảnh để tránh quá tải RAM/CPU
_busy = threading.Lock()

pipeline.configure(_busy, _pdfium_lock)   # hàng đợi nhận dạng nền dùng CHUNG khóa với /api/ocr

# Bộ nhớ đệm kết quả: OCR lại cùng một file/trang sẽ có kết quả ngay
_cache = OrderedDict()
_CACHE_MAX = 24
_cache_lock = threading.Lock()

# Kho PDF đầu vào: tải lên một lần, sau đó OCR/xem từng trang theo doc_id (không phải gửi lại file lớn)
_pdf_store = OrderedDict()
_pdf_store_lock = threading.Lock()


def fail(message, status=400, **extra):
    return jsonify(success=False, message=message, **extra), status


# ---------------------------------------------------------------- Hệ thống tài khoản, tài liệu, duyệt, xuất
auth.ensure_secret_key(app)
app.before_request(auth.gate)
app.register_blueprint(auth.bp)
app.register_blueprint(api_docs.bp)


def init_system():
    """Tạo CSDL + mẫu trích xuất có sẵn + tài khoản quản trị mặc định (chạy một lần, an toàn khi gọi lại)."""
    db.init(seed_templates=extract.BUILTIN_TEMPLATES)
    auth.ensure_default_admin()
    pipeline.recover_after_restart()


init_system()


@app.context_processor
def inject_user():
    u = auth.current_user()
    return {"me": auth.public_user(u) if u else None}


@app.route("/")
def index():
    """Nhận dạng nhanh một ảnh/PDF (không lưu vào hệ thống)."""
    return render_template("index.html", active="quick")


@app.get("/documents")
def documents_page():
    return render_template("documents.html", active="documents")


@app.get("/review/<int:doc_id>")
def review_page(doc_id):
    return render_template("review.html", active="documents", doc_id=doc_id)


@app.get("/history")
def history_page():
    return render_template("history.html", active="history")


@app.get("/evaluation")
@auth.require_role("admin", "reviewer")
def evaluation_page():
    return render_template("evaluation.html", active="evaluation")


@app.get("/admin")
@auth.require_role("admin")
def admin_page():
    return render_template("admin.html", active="admin")


@app.errorhandler(413)
def too_large(_):
    return fail("Dữ liệu tải lên quá lớn (ảnh tối đa 10 MB/file, PDF tối đa 20 MB/file, tối đa 300 MB mỗi lần).", 413)


@app.errorhandler(500)
def server_error(_):
    return fail("Máy chủ gặp lỗi. Vui lòng thử lại sau.", 500)


@app.errorhandler(404)
def not_found(_):
    if request.path.startswith("/api/"):
        return fail("Không tìm thấy chức năng này.", 404)
    return "Không tìm thấy trang.", 404


@app.errorhandler(405)
def bad_method(_):
    return fail("Phương thức không được hỗ trợ.", 405)


# ---------------------------------------------------------------- Đọc file tải lên
class BadUpload(Exception):
    """Lỗi người dùng: message có thể hiển thị thẳng lên giao diện."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.message, self.status = message, status


def _ext(filename):
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def _read_upload():
    """Đọc file ảnh tải lên, trả về bytes."""
    file = request.files.get("image") or request.files.get("file")
    if file is None or not file.filename:
        raise BadUpload("Vui lòng chọn một ảnh trước khi nhận diện.")
    if _ext(file.filename) not in IMAGE_EXTENSIONS:
        raise BadUpload("Chỉ hỗ trợ file ảnh PNG, JPG, JPEG hoặc WEBP.")
    data = file.read()
    if not data:
        raise BadUpload("File rỗng hoặc không đọc được.")
    if len(data) > MAX_IMAGE_BYTES:
        raise BadUpload("Ảnh quá lớn, vui lòng chọn ảnh dưới 10 MB.", 413)
    return data


def _open_image(data):
    """Mở ảnh từ bytes, kiểm tra nội dung thật sự là PNG/JPEG/WEBP."""
    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format not in IMAGE_FORMATS:
                raise BadUpload("Chỉ hỗ trợ file ảnh PNG, JPG, JPEG hoặc WEBP.")
            if probe.width * probe.height > MAX_IMAGE_PIXELS:
                raise BadUpload(f"Ảnh có kích thước quá lớn ({probe.width}×{probe.height}px). Hãy thu nhỏ ảnh rồi thử lại.", 413)
            probe.verify()
        image = Image.open(io.BytesIO(data))
        image.load()
        return image
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise BadUpload("Ảnh không hợp lệ hoặc bị hỏng.")


def _pdf_put(data, pages):
    doc_id = hashlib.sha1(data).hexdigest()[:24]
    with _pdf_store_lock:
        _pdf_store[doc_id] = {"data": data, "pages": pages}
        _pdf_store.move_to_end(doc_id)
        while len(_pdf_store) > _PDF_STORE_MAX:
            _pdf_store.popitem(last=False)
    return doc_id


def _pdf_get(doc_id):
    with _pdf_store_lock:
        doc = _pdf_store.get(doc_id)
        if doc is not None:
            _pdf_store.move_to_end(doc_id)
    if doc is None:
        raise BadUpload("File PDF không còn trong bộ nhớ máy chủ (có thể máy chủ đã khởi động lại). Hãy chọn lại file PDF.", 410)
    return doc


def _page_number(doc, raw):
    try:
        page = int(raw)
    except (TypeError, ValueError):
        raise BadUpload("Số trang không hợp lệ.")
    if not 1 <= page <= doc["pages"]:
        raise BadUpload(f"Trang {page} không tồn tại (PDF có {doc['pages']} trang).")
    return page


def _render_pdf_page(doc, page, max_side=pdf_pages.MAX_RENDER_SIDE):
    """Vẽ một trang PDF thành ảnh PIL (trong khóa pdfium)."""
    import pypdfium2 as pdfium
    with _pdfium_lock:
        try:
            pdf = pdfium.PdfDocument(doc["data"])
        except Exception:
            raise BadUpload("Không đọc được file PDF (file hỏng hoặc có đặt mật khẩu).")
        try:
            return pdf_pages.render_page(pdf, page - 1, max_side)
        except BadUpload:
            raise
        except Exception:
            log.exception("Lỗi khi vẽ trang PDF")
            raise BadUpload(f"Không đọc được trang {page} của PDF.", 422)
        finally:
            pdf.close()


def _read_input_pdf():
    """Đọc file PDF tải lên làm ĐẦU VÀO OCR (nhiều trang, mỗi trang thường là ảnh scan)."""
    file = request.files.get("file")
    if file is None or not file.filename:
        raise BadUpload("Vui lòng chọn một file PDF.")
    if _ext(file.filename) != "pdf":
        raise BadUpload("Đây không phải file PDF.")
    data = file.read()
    if not data:
        raise BadUpload("File rỗng hoặc không đọc được.")
    if len(data) > MAX_OCR_PDF_BYTES:
        raise BadUpload("File PDF quá lớn, vui lòng chọn file nhỏ hơn 20 MB.", 413)
    if not data.lstrip()[:5].startswith(b"%PDF"):
        raise BadUpload("File PDF không hợp lệ hoặc bị hỏng.")
    return data


def _adjust_options():
    """Hiệu chỉnh ảnh thủ công từ form (adj_*). None nếu người dùng không chỉnh gì."""
    try:
        return preprocess.parse_adjust(request.form)
    except (ValueError, TypeError):
        raise BadUpload("Giá trị hiệu chỉnh ảnh không hợp lệ.")


def _source_key():
    """Nguồn ảnh của yêu cầu: ('pdf', doc_id, trang) hoặc None (ảnh tải lên trực tiếp)."""
    doc_id = request.form.get("doc_id")
    if not doc_id:
        return None
    doc = _pdf_get(doc_id)
    return ("pdf", doc_id, _page_number(doc, request.form.get("page", "1"))), doc


def _ocr_options():
    """Đọc các tuỳ chọn từ form: xoay thủ công, tự xoay đúng chiều, chế độ xử lý ảnh, ảnh xem trước, nối đoạn."""
    try:
        rotation = int(request.form.get("rotation", "0")) % 360
    except ValueError:
        rotation = -1
    if rotation not in (0, 90, 180, 270):
        raise BadUpload("Góc xoay không hợp lệ.")
    auto = request.form.get("auto_orient", "1") != "0"
    enhance = request.form.get("enhance", "auto")
    if enhance not in preprocess.ENHANCE_MODES:
        enhance = "auto"
    reflow = request.form.get("reflow", "0") == "1"   # mặc định GIỮ NGUYÊN từng dòng như trong ảnh
    return rotation, auto, enhance, request.form.get("want_preview") == "1", reflow


def _script_option():
    """Chế độ loại chữ: mặc định 'auto' (tự nhận diện). 'printed'/'handwriting' chỉ để đánh giá/gỡ lỗi qua API, giao diện không còn lựa chọn này."""
    v = request.form.get("script", "auto")
    return v if v in ("auto", "printed", "handwriting") else "auto"


def _cache_get(key):
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
        return hit


def _cache_put(key, result):
    with _cache_lock:
        _cache[key] = result
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)


@app.post("/api/pdf-open")
def api_pdf_open():
    """Nhận PDF nhiều trang làm đầu vào OCR: kiểm tra, đếm trang, giữ trong bộ nhớ và trả về doc_id. Chưa OCR gì cả."""
    try:
        data = _read_input_pdf()
        import pypdfium2 as pdfium
        with _pdfium_lock:
            try:
                pdf = pdfium.PdfDocument(data)
                n = len(pdf)
            except Exception:
                raise BadUpload("Không đọc được file PDF (file hỏng hoặc có đặt mật khẩu).")
            finally:
                try:
                    pdf.close()
                except Exception:
                    pass
        if n < 1:
            raise BadUpload("File PDF không có trang nào hợp lệ.")
        if n > MAX_OCR_PDF_PAGES:
            raise BadUpload(f"File PDF có {n} trang, vượt giới hạn {MAX_OCR_PDF_PAGES} trang. Hãy tách nhỏ file rồi thử lại.")
        return jsonify(success=True, doc_id=_pdf_put(data, n), pages=n)
    except BadUpload as e:
        return fail(e.message, e.status)
    except Exception:
        log.exception("Lỗi khi mở PDF")
        return fail("Không đọc được file PDF. Vui lòng thử file khác.", 422)


@app.get("/api/pdf-page")
def api_pdf_page():
    """Ảnh xem trước một trang PDF (JPEG, cạnh dài ~1100px)."""
    try:
        doc = _pdf_get(request.args.get("doc_id", ""))
        page = _page_number(doc, request.args.get("page", "1"))
        img = pdf_pages.thumbnail(_render_pdf_page(doc, page))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=88)
        buf.seek(0)
        return send_file(buf, mimetype="image/jpeg")
    except BadUpload as e:
        return fail(e.message, e.status)


@app.post("/api/adjust-preview")
def api_adjust_preview():
    """
    Xem trước hiệu chỉnh ảnh: giao diện gửi bản ảnh đã thu nhỏ, máy chủ áp dụng ĐÚNG hàm hiệu chỉnh sẽ dùng khi OCR
    (preprocess.apply_adjust) rồi trả về JPEG. Không lưu gì lại.
    """
    try:
        file = request.files.get("image")
        data = file.read() if file else b""
        if not data:
            raise BadUpload("Thiếu ảnh để xem trước.")
        if len(data) > MAX_ADJUST_PREVIEW_BYTES:
            raise BadUpload("Ảnh xem trước quá lớn.", 413)
        adjust = _adjust_options()
        image = preprocess.to_rgb(_open_image(data))
        arr = preprocess.apply_adjust(np.array(image), adjust) if adjust else np.array(image)
        buf = io.BytesIO()
        Image.fromarray(arr).save(buf, "JPEG", quality=88)
        buf.seek(0)
        return send_file(buf, mimetype="image/jpeg")
    except BadUpload as e:
        return fail(e.message, e.status)
    except Exception:
        log.exception("Lỗi khi xem trước hiệu chỉnh")
        return fail("Không tạo được ảnh xem trước.", 500)


@app.post("/api/ocr")
def api_ocr():
    """OCR một ảnh, hoặc một trang của PDF đã mở bằng /api/pdf-open (gửi doc_id + page)."""
    try:
        rotation, auto, enhance, preview, reflow = _ocr_options()
        adjust = _adjust_options()
        script = _script_option()
        lang = request.form.get("lang", "auto")
        lang = lang if lang in ("auto", "vi", "en") else "auto"
        if script == "handwriting" and not ocr_engine.handwriting_available():
            return fail("Chưa có model chữ viết tay (models/viethtr.pth). Hãy huấn luyện bằng train_handwriting.py.", 503)
        src = _source_key()
        if src is not None:                       # trang PDF: khóa theo doc_id + số trang
            (_, _, page), doc = src
            base_key = src[0]
        else:
            data = _read_upload()
            base_key = (hashlib.sha1(data).hexdigest(),)

        # Kiểm tra bộ nhớ đệm TRƯỚC khi giải mã/vẽ trang (tiết kiệm thời gian)
        key = base_key + (rotation, auto, enhance, preview, reflow, preprocess.adjust_key(adjust), script, lang)
        hit = _cache_get(key)
        if hit is not None:
            return jsonify(success=True, **dict(hit, cached=True, elapsed_ms=5))
        image = _render_pdf_page(doc, page) if src is not None else _open_image(data)
    except BadUpload as e:
        return fail(e.message, e.status)
    is_photo = src is None   # trang PDF đã vẽ sạch: không cần tìm/cắt tờ giấy hay cảnh báo độ phân giải

    # Model chạy trên CPU, mỗi lúc chỉ xử lý 1 ảnh: yêu cầu đến sau xếp hàng chờ thay vì bị từ chối
    if not _busy.acquire(timeout=BUSY_WAIT):
        return fail("Hệ thống đang bận xử lý file khác. Vui lòng thử lại sau ít giây.", 429)
    try:
        result = ocr_engine.recognize_page(image, is_photo, {
            "rotation": rotation, "auto_orient": auto, "enhance": enhance, "want_preview": preview,
            "reflow": reflow, "adjust": adjust, "script": script, "lang": lang})
    except ocr_engine.NoTextFound as e:
        q = getattr(e, "quality", None)
        return jsonify(success=False, message="Không phát hiện được vùng chữ nào trong ảnh.",
                       quality=q, advice=input_advisor.build(q, enhance, auto, is_photo)), 422
    except Exception:
        log.exception("Lỗi khi chạy OCR")  # chi tiết lỗi chỉ ghi ở server, không gửi ra giao diện
        return fail("Quá trình nhận diện gặp lỗi. Vui lòng thử lại hoặc dùng ảnh khác.", 500)
    finally:
        _busy.release()

    _cache_put(key, result)
    return jsonify(success=True, **result)


@app.get("/api/config")
def api_config():
    return jsonify(ai_available=ai_review.available(), ai_model=ai_review.model_name(), ai_provider=ai_review.provider_label(),
                   max_image_mb=MAX_IMAGE_BYTES // 2**20, ai_sends_images=bool(ai_review.SEND_IMAGES))


@app.get("/api/health")
def api_health():
    return jsonify(ok=True, models_loaded=ocr_engine.models_loaded(), handwriting_available=ocr_engine.handwriting_available())


@app.post("/api/quality")
def api_quality():
    """Quality Score của ảnh đầu vào (xanh/vàng/đỏ) + cảnh báo/đề xuất xử lý, tính cục bộ ngay khi người dùng chọn file. Không dùng AI ngoài, không gửi ảnh đi đâu.
    Có thể đánh giá một trang PDF đã mở (doc_id + page)."""
    try:
        from PIL import ImageOps
        src = _source_key()
        if src is not None:
            (_, _, page), doc = src
            image, is_photo = _render_pdf_page(doc, page), False
        else:
            image, is_photo = ImageOps.exif_transpose(_open_image(_read_upload())), True
        q = quality.assess(preprocess.to_rgb(image), is_photo)
        return jsonify(success=True, quality=q, advice=input_advisor.build(q, "auto", True, is_photo))
    except BadUpload as e:
        return fail(e.message, e.status)
    except Exception:
        log.exception("Lỗi khi đánh giá chất lượng ảnh")
        return fail("Không đánh giá được chất lượng ảnh.", 422)


@app.get("/api/ai-check")
def api_ai_check():
    """Chẩn đoán kết nối AI: mở http://127.0.0.1:5000/api/ai-check để biết key/model/mạng có ổn không."""
    return jsonify(ai_review.check())


def _ai_unavailable_response():
    return fail(AI_DOWN, 503, code="ai_unavailable", detail="Chưa cấu hình AI. Hãy đặt biến môi trường GEMINI_API_KEY (xem run.bat) rồi chạy lại.")


@app.post("/api/ai/start")
def api_ai_start():
    """
    Nhận diện nhanh: bắt đầu Kiểm tra bằng AI cho TOÀN BỘ các dòng (không lọc theo độ tin cậy). Trả về job_id để theo dõi tiến độ.
    Body: {lines: [{i, text, conf?, script?, box?}]}. Chỉ gửi VĂN BẢN tới AI (không gửi ảnh); chữ OCR gốc không bị thay đổi.
    """
    if not ai_review.available():
        return _ai_unavailable_response()
    payload = request.get_json(silent=True) or {}
    lines = payload.get("lines")
    if not isinstance(lines, list) or not lines:
        return fail("Không có nội dung để kiểm tra.")
    try:
        job_id = ai_review.start_job(auth.current_user()["id"], lines)
    except ai_review.AIError as e:
        return fail(str(e), 400)
    return jsonify(success=True, job_id=job_id)


@app.get("/api/ai/<job_id>")
def api_ai_status(job_id):
    u = auth.current_user()
    job = ai_review.get_job(job_id, u["id"], u["role"] == "admin")
    if job is None:
        return fail("Không tìm thấy phiên kiểm tra AI (có thể máy chủ đã khởi động lại). Hãy bấm Kiểm tra bằng AI lại.", 404)
    return jsonify(success=True, **job)


@app.post("/api/ai/<job_id>/retry")
def api_ai_retry(job_id):
    """Thử lại CHỈ các dòng chưa kiểm tra được; kết quả đã có được giữ nguyên."""
    if not ai_review.retry_job(job_id, auth.current_user()["id"]):
        return fail("Không thể thử lại (phiên không tồn tại hoặc đang chạy).", 409)
    return jsonify(success=True, job_id=job_id)


# ---------------------------------------------------------------- Xuất PDF
build_pdf = pdf_export.build_pdf


@app.post("/api/export-text")
def api_export_text():
    """
    Nhận diện nhanh: xuất văn bản người dùng đang có trên màn hình (đã chỉnh/xác nhận), không cần lưu tài liệu.
    Body: {text, format: txt|docx|pdf|json, filename?, raw_text?, lines?, confidence?, script_summary?}.
    """
    return _export_text(request.get_json(silent=True) or {})


def _export_text(payload):
    text, fmt = payload.get("text"), payload.get("format", "pdf")
    if fmt not in ("txt", "docx", "pdf", "json"):
        return fail("Định dạng xuất không hợp lệ (txt, docx, pdf, json).")
    if not isinstance(text, str) or not text.strip():
        return fail("Không có nội dung để xuất.")
    if len(text) > MAX_EXPORT_CHARS:
        return fail("Nội dung quá dài để xuất.", 413)
    name = payload.get("filename") if isinstance(payload.get("filename"), str) else "ket_qua_ocr"
    item = {"id": 0, "filename": name[:120] or "ket_qua_ocr", "batch": None, "doc_type": "generic", "doc_type_name": "Văn bản chung",
            "status": "approved", "status_label": "Nhận diện nhanh", "confirmed": True, "confidence": payload.get("confidence"),
            "owner": None, "reviewer": None, "created_at": None, "reviewed_at": None, "text": text, "fields": []}
    if fmt in ("json", "docx"):
        lines = payload.get("lines")
        if isinstance(lines, list):
            item["pages"] = [{"page": 1, "image_size": payload.get("image_size"), "script_summary": payload.get("script_summary"),
                              "lines": [{k: ln.get(k) for k in ("id", "text", "raw", "conf", "level", "script", "engine", "box")}
                                        for ln in lines[:20000] if isinstance(ln, dict)]}]
        if isinstance(payload.get("raw_text"), str):
            item["raw_text"] = payload["raw_text"][:MAX_EXPORT_CHARS]
    try:
        data, mime, fname = exporters.build(fmt, [item], plain_docx=True)
    except Exception:
        log.exception("Lỗi khi xuất %s", fmt)
        return fail("Không thể tạo file xuất. Vui lòng thử lại.", 500)
    resp = send_file(io.BytesIO(data), mimetype=mime, as_attachment=True, download_name=fname)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/export-pdf")
def api_export_pdf():
    """Giữ lại để tương thích với bản cũ: tương đương /api/export-text với format=pdf."""
    return _export_text({**(request.get_json(silent=True) or {}), "format": "pdf"})


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    host = os.environ.get("OCR_HOST", "127.0.0.1")  # đặt 0.0.0.0 nếu muốn máy khác trong mạng LAN truy cập
    port = int(os.environ.get("OCR_PORT", "5000"))
    print("Đang tải model OCR (chỉ một lần khi khởi động, có thể mất vài phút)...")
    try:
        ocr_engine.load_models()
    except RuntimeError as e:
        raise SystemExit(f"\nLỖI: {e}")
    ai_review.warm()   # dò sẵn model AI ở nền (không chờ)
    print(f"Sẵn sàng: http://{'127.0.0.1' if host in ('0.0.0.0', '') else host}:{port}")
    app.run(host=host, port=port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
