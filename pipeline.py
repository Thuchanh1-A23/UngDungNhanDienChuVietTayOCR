"""
Hàng đợi nhận dạng nền cho tài liệu đã lưu: xử lý hàng loạt theo lô, mỗi lúc một tài liệu (model chạy CPU).

Quy trình một tài liệu: mở ảnh / vẽ từng trang PDF -> ocr_engine.run_ocr -> lưu ảnh đã xử lý từng trang (để vẽ khung chữ khi duyệt)
-> trích xuất trường theo mẫu -> trạng thái "Đã nhận dạng".
app.py gọi configure() để dùng CHUNG khóa với /api/ocr (model chỉ chạy một ảnh mỗi lúc, pdfium không an toàn đa luồng).
"""

import base64
import io
import logging
import os
import queue
import threading
import time

from PIL import Image

import db
import extract
import ocr_engine

log = logging.getLogger("pipeline")

_q = queue.Queue()
_worker = None
_worker_lock = threading.Lock()
_queued = set()                  # id tài liệu đang chờ/đang xử lý (tránh xếp trùng)
_queued_lock = threading.Lock()
_busy = threading.Lock()
_pdfium_lock = threading.RLock()
BUSY_WAIT = 600                  # chờ tối đa (giây) đến lượt dùng model khi đang có người OCR trực tiếp


def configure(busy, pdfium_lock):
    global _busy, _pdfium_lock
    _busy, _pdfium_lock = busy, pdfium_lock


def doc_dir(doc_id):
    return os.path.join(db.UPLOAD_DIR, str(doc_id))


def load_templates():
    out = {}
    for row in db.q("SELECT key, definition FROM templates"):
        d = db.jloads(row["definition"])
        if isinstance(d, dict):
            out[row["key"]] = d
    return out


def _render_page(path, page_index):
    import pypdfium2 as pdfium
    import pdf_pages
    with _pdfium_lock:
        pdf = pdfium.PdfDocument(path)
        try:
            return pdf_pages.render_page(pdf, page_index)
        finally:
            pdf.close()


def page_image(doc, page):
    """Ảnh gốc của một trang (PIL) – dùng cho OCR và xem lại."""
    if doc["kind"] == "pdf":
        return _render_page(doc["file_path"], page - 1)
    img = Image.open(doc["file_path"])
    img.load()
    return img


def _save_preview(doc_id, page, data_url):
    if not data_url or "," not in data_url:
        return None
    os.makedirs(doc_dir(doc_id), exist_ok=True)
    name = f"page_{page}.jpg"
    with open(os.path.join(doc_dir(doc_id), name), "wb") as f:
        f.write(base64.b64decode(data_url.split(",", 1)[1]))
    return name


def _line_brief(ln):
    """Thông tin mỗi dòng lưu trong CSDL: id ổn định trong trang, chữ sau hậu xử lý + nguyên bản, độ tin cậy, loại chữ, khung."""
    return {"id": ln.get("id"), "text": ln.get("text", ""), "raw": ln.get("raw", ln.get("text", "")), "conf": ln.get("conf"),
            "level": ln.get("level"), "box": ln.get("box"), "script": ln.get("script"), "engine": ln.get("engine"),
            "bad": ln.get("bad") or []}


def run_extraction(doc_type, lines):
    """Trả về (doc_type_đã_chọn, [{key,label,type,value,conf,page,line}])."""
    templates = load_templates()
    if doc_type == "auto" or doc_type not in templates:
        doc_type = extract.detect_type({k: v for k, v in templates.items() if k != "generic"}, lines)
    tpl = templates.get(doc_type) or templates.get("generic") or {"fields": []}
    return doc_type, extract.extract_fields(tpl, lines)


def process(doc_id, user=None):
    doc = db.q1("SELECT * FROM documents WHERE id=?", (doc_id,))
    if not doc:
        return
    db.run("UPDATE documents SET status=?, error=NULL, updated_at=? WHERE id=?", (db.ST_PROCESSING, time.time(), doc_id))
    pages_out, errors, text_parts, raw_parts = [], [], [], []
    try:
        n_pages = max(1, int(doc["pages"]))
        for p in range(1, n_pages + 1):
            try:
                image = page_image(doc, p)
                if not _busy.acquire(timeout=BUSY_WAIT):
                    raise RuntimeError("Hệ thống đang bận, thử lại sau.")
                try:
                    # CÙNG hàm nhận dạng với chế độ Nhận diện nhanh (ocr_engine.recognize_page): chỉ khác ở việc quản lý tài liệu
                    res = ocr_engine.recognize_page(image, doc["kind"] == "image", {"want_preview": True})
                finally:
                    _busy.release()
                pages_out.append({
                    "page": p, "lines": [_line_brief(l) for l in res["lines"]], "image_size": res.get("image_size"),
                    "confidence": res.get("confidence"), "preview": _save_preview(doc_id, p, res.get("processed_preview")),
                    "notes": res.get("notes", []), "script_summary": res.get("script_summary"),
                    "preprocess_choice": res.get("preprocess_choice"), "handwriting_model": res.get("handwriting_model")})
                text_parts.append((p, res["text"]))
                raw_parts.append((p, res.get("raw_text", res["text"])))
            except ocr_engine.NoTextFound:
                pages_out.append({"page": p, "lines": [], "image_size": None, "confidence": None, "preview": None,
                                  "notes": ["Không phát hiện được vùng chữ."]})
                text_parts.append((p, ""))
                raw_parts.append((p, ""))
            except Exception as e:                       # lỗi một trang không làm hỏng cả tài liệu
                log.exception("Lỗi OCR tài liệu %s trang %s", doc_id, p)
                errors.append(f"Trang {p}: {e}")
                pages_out.append({"page": p, "lines": [], "image_size": None, "confidence": None, "preview": None,
                                  "notes": ["Trang này bị lỗi khi nhận dạng."]})
                text_parts.append((p, ""))
                raw_parts.append((p, ""))
        if errors and len(errors) == n_pages:
            raise RuntimeError("; ".join(errors)[:300])

        def join_pages(parts):
            if n_pages == 1:
                return parts[0][1]
            return "\n\n".join(f"=== Trang {p} ===\n{t}" for p, t in parts)
        text, raw_text = join_pages(text_parts), join_pages(raw_parts)
        # Độ tin cậy chung: CÙNG công thức với màn hình Nhận diện nhanh (trung bình theo số ký tự trên toàn bộ dòng của mọi trang)
        confidence = ocr_engine.overall_confidence([ln for pg in pages_out for ln in pg["lines"]])

        doc_type, fields = run_extraction(doc["doc_type"], extract.lines_from_pages(pages_out))
        simple = [{"key": f["key"], "value": f["value"]} for f in fields]
        now = time.time()
        db.run("""UPDATE documents SET status=?, error=?, ocr_text=?, pp_text=?, ocr_pages=?, confidence=?, doc_type=?,
                  fields_auto=?, draft_text=?, draft_fields=?, final_text=NULL, final_fields=NULL, reviewer_id=NULL,
                  review_note=NULL, ai_review=NULL, ocr_at=?, submitted_at=NULL, reviewed_at=NULL, updated_at=? WHERE id=?""",
               (db.ST_OCR_DONE, "; ".join(errors)[:300] or None, raw_text, text, db.jdumps(pages_out), confidence, doc_type,
                db.jdumps(fields), text, db.jdumps(simple), now, now, doc_id))
        db.log_history(user, "ocr", doc_id, f"{doc['filename']} – {len(pages_out)} trang, tin cậy {confidence}%")
    except Exception as e:
        log.exception("Lỗi nhận dạng tài liệu %s", doc_id)
        db.run("UPDATE documents SET status=?, error=?, updated_at=? WHERE id=?",
               (db.ST_ERROR, str(e)[:300] or "Lỗi không xác định", time.time(), doc_id))
        db.log_history(user, "ocr_error", doc_id, str(e)[:200])


def _loop():
    while True:
        doc_id, user = _q.get()
        try:
            process(doc_id, user)
        except Exception:
            log.exception("Worker lỗi")
        finally:
            with _queued_lock:
                _queued.discard(doc_id)
            _q.task_done()


def enqueue(doc_ids, user=None):
    """Xếp tài liệu vào hàng đợi nhận dạng. Trả về số tài liệu thật sự được xếp."""
    global _worker
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_loop, name="ocr-worker", daemon=True)
            _worker.start()
    n = 0
    for did in doc_ids:
        with _queued_lock:
            if did in _queued:
                continue
            _queued.add(did)
        db.run("UPDATE documents SET status=?, error=NULL, updated_at=? WHERE id=?", (db.ST_UPLOADED, time.time(), did))
        _q.put((did, user))
        n += 1
    return n


def recover_after_restart():
    """Tài liệu đang 'processing' khi máy chủ tắt đột ngột -> đưa về 'chờ nhận dạng'."""
    db.run("UPDATE documents SET status=? WHERE status=?", (db.ST_UPLOADED, db.ST_PROCESSING))


def queue_size():
    return _q.qsize()
