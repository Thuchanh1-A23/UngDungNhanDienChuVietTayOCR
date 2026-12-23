"""
API quản lý tài liệu: tải lên (nhiều file, theo lô), nhận dạng hàng loạt, trích xuất trường, duyệt & sửa,
xuất Word/Excel/JSON, lịch sử, mẫu trích xuất và đánh giá chất lượng OCR từ các bản đã duyệt.

Quy tắc quyền:
- Người dùng (user): chỉ thấy/sửa tài liệu của mình; tải lên, nhận dạng, sửa, gửi duyệt, xuất.
- Người duyệt (reviewer): thấy mọi tài liệu; sửa, duyệt/từ chối tài liệu đã gửi; xuất; xem đánh giá.
- Quản trị viên (admin): toàn quyền, kèm quản lý tài khoản, mẫu trích xuất, xóa mọi tài liệu.
Luồng trạng thái: Chờ nhận dạng -> Đang nhận dạng -> Đã nhận dạng -> Chờ duyệt -> Đã duyệt | Bị từ chối (-> sửa -> gửi lại).
"""

import io
import logging
import os
import re
import shutil
import time
import uuid

from flask import Blueprint, jsonify, request, send_file

import accuracy
import auth
import db
import exporters
import extract
import pipeline
from auth import fail, require_role, current_user, can_view_doc

bp = Blueprint("docs", __name__)
log = logging.getLogger("docs")

IMAGE_EXTS = {"png", "jpg", "jpeg", "webp"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_PDF_BYTES = 20 * 1024 * 1024
MAX_PDF_PAGES = 50
MAX_FILES_PER_UPLOAD = 100
MAX_TEXT_CHARS = 2_000_000
MAX_EXPORT_DOCS = 500

EDITABLE = {db.ST_OCR_DONE, db.ST_REJECTED, db.ST_ERROR, db.ST_UPLOADED}     # người dùng được sửa khi ở các trạng thái này
REVIEWER_EDITABLE = EDITABLE | {db.ST_PENDING}


def _ext(name):
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _safe_name(name):
    name = os.path.basename(name or "").replace("\x00", "")
    name = re.sub(r"[\\/:*?\"<>|\r\n\t]+", "_", name).strip(" .")
    return (name or "tai_lieu")[:150]


# ---------------------------------------------------------------- Trình bày tài liệu
LIST_COLS = ("d.id, d.batch_id, d.owner_id, d.filename, d.kind, d.pages, d.doc_type, d.status, d.error, d.confidence, "
             "d.created_at, d.updated_at, d.ocr_at, d.submitted_at, d.reviewed_at, d.review_note, "
             "u.username AS owner, r.username AS reviewer, b.name AS batch")
LIST_FROM = ("FROM documents d JOIN users u ON u.id=d.owner_id LEFT JOIN users r ON r.id=d.reviewer_id "
             "LEFT JOIN batches b ON b.id=d.batch_id")


def _brief(r):
    r["status_label"] = db.STATUS_LABELS.get(r["status"], r["status"])
    return r


def _get_doc(doc_id, user, write=False):
    """Trả về (doc, lỗi_response). Kiểm tra tồn tại + quyền xem."""
    doc = db.q1(f"SELECT d.*, u.username AS owner, r.username AS reviewer, b.name AS batch {LIST_FROM} WHERE d.id=?", (doc_id,))
    if not doc or not can_view_doc(user, doc):
        return None, fail("Không tìm thấy tài liệu.", 404)
    return doc, None


def _templates_map():
    return pipeline.load_templates()


def _current_fields(doc):
    """Danh sách trường hiện hành [{key,label,type,value,conf,...}] ghép giữa mẫu, bản tự trích và bản đã sửa."""
    auto = db.jloads(doc.get("fields_auto"), []) or []
    src = db.jloads(doc.get("final_fields") if doc["status"] == db.ST_APPROVED else doc.get("draft_fields"), None)
    values = {f["key"]: f.get("value", "") for f in (src or [])}
    out = []
    for f in auto:
        item = dict(f)
        item["auto_value"] = f.get("value", "")
        item["value"] = values.get(f["key"], f.get("value", "")) if src is not None else f.get("value", "")
        out.append(item)
    return out


def baseline_text(doc):
    """Kết quả OCR ban đầu người dùng thấy (đã hậu xử lý). Bản NGUYÊN BẢN máy đọc là ocr_text (không bao giờ bị ghi đè)."""
    return doc.get("pp_text") if doc.get("pp_text") is not None else (doc.get("ocr_text") or "")


def _current_text(doc):
    if doc["status"] == db.ST_APPROVED and doc.get("final_text") is not None:
        return doc["final_text"]
    return doc["draft_text"] if doc.get("draft_text") is not None else baseline_text(doc)


def _can_edit(user, doc):
    if user["role"] == "admin":
        return doc["status"] != db.ST_PROCESSING
    if user["role"] == "reviewer":
        return doc["status"] in REVIEWER_EDITABLE
    return doc["owner_id"] == user["id"] and doc["status"] in EDITABLE


def _can_delete(user, doc):
    if doc["status"] == db.ST_PROCESSING:
        return False
    if user["role"] == "admin":
        return True
    return doc["owner_id"] == user["id"] and doc["status"] not in (db.ST_APPROVED, db.ST_PENDING)


def _detail(doc, user):
    d = {k: doc[k] for k in ("id", "batch_id", "batch", "owner_id", "owner", "reviewer", "filename", "kind", "pages", "doc_type",
                             "status", "error", "confidence", "review_note", "created_at", "updated_at", "ocr_at",
                             "submitted_at", "reviewed_at")}
    d["status_label"] = db.STATUS_LABELS.get(doc["status"], doc["status"])
    d["pages_info"] = db.jloads(doc.get("ocr_pages"), []) or []
    d["ocr_text"] = doc.get("ocr_text") or ""          # nguyên bản máy đọc
    d["baseline_text"] = baseline_text(doc)             # kết quả OCR ban đầu (sau hậu xử lý) - khôi phục về bản này
    d["ai_review_saved"] = bool(doc.get("ai_review"))
    d["text"] = _current_text(doc)
    d["fields"] = _current_fields(doc)
    d["can_edit"] = _can_edit(user, doc)
    d["can_delete"] = _can_delete(user, doc)
    d["can_submit"] = (doc["status"] in (db.ST_OCR_DONE, db.ST_REJECTED) and (doc["owner_id"] == user["id"] or user["role"] == "admin"))
    d["can_review"] = user["role"] in ("admin", "reviewer") and doc["status"] == db.ST_PENDING
    d["can_reopen"] = user["role"] in ("admin", "reviewer") and doc["status"] in (db.ST_APPROVED, db.ST_REJECTED)
    return d


# ---------------------------------------------------------------- Danh sách / lô
@bp.get("/api/docs")
def api_list():
    user = current_user()
    where, args = [], []
    if user["role"] == "user":
        where.append("d.owner_id=?"); args.append(user["id"])
    status = request.args.get("status")
    if status:
        where.append("d.status=?"); args.append(status)
    batch = request.args.get("batch_id")
    if batch:
        if batch == "none":
            where.append("d.batch_id IS NULL")
        elif batch.isdigit():
            where.append("d.batch_id=?"); args.append(int(batch))
    dtype = request.args.get("doc_type")
    if dtype:
        where.append("d.doc_type=?"); args.append(dtype)
    s = (request.args.get("q") or "").strip()
    if s:
        where.append("d.filename LIKE ? ESCAPE '\\'")
        args.append("%" + s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    if request.args.get("mine") == "1":
        where.append("d.owner_id=?"); args.append(user["id"])
    try:
        limit = min(500, max(1, int(request.args.get("limit", 200))))
        offset = max(0, int(request.args.get("offset", 0)))
    except ValueError:
        return fail("Tham số phân trang không hợp lệ.")
    w = ("WHERE " + " AND ".join(where)) if where else ""
    total = db.q1(f"SELECT COUNT(*) AS n {LIST_FROM} {w}", args)["n"]
    rows = db.q(f"SELECT {LIST_COLS} {LIST_FROM} {w} ORDER BY d.id DESC LIMIT ? OFFSET ?", (*args, limit, offset))
    own = "WHERE owner_id=?" if user["role"] == "user" else ""
    counts = db.q(f"SELECT status, COUNT(*) AS n FROM documents {own} GROUP BY status",
                  (user["id"],) if user["role"] == "user" else ())
    return jsonify(success=True, docs=[_brief(r) for r in rows], total=total,
                   status_counts={c["status"]: c["n"] for c in counts}, queue=pipeline.queue_size())


@bp.get("/api/batches")
def api_batches():
    user = current_user()
    own = "WHERE d.owner_id=?" if user["role"] == "user" else ""
    args = (user["id"],) if user["role"] == "user" else ()
    rows = db.q(f"""SELECT b.id, b.name, b.created_at, u.username AS owner,
                    COUNT(d.id) AS total,
                    SUM(CASE WHEN d.status='approved' THEN 1 ELSE 0 END) AS approved,
                    SUM(CASE WHEN d.status='pending_review' THEN 1 ELSE 0 END) AS pending,
                    SUM(CASE WHEN d.status IN ('uploaded','processing') THEN 1 ELSE 0 END) AS waiting,
                    SUM(CASE WHEN d.status='error' THEN 1 ELSE 0 END) AS errors
                    FROM batches b JOIN users u ON u.id=b.owner_id JOIN documents d ON d.batch_id=b.id {own}
                    GROUP BY b.id ORDER BY b.id DESC LIMIT 200""", args)
    return jsonify(success=True, batches=rows)


@bp.get("/api/doc-types")
def api_doc_types():
    rows = db.q("SELECT key, name FROM templates ORDER BY builtin DESC, key")
    return jsonify(success=True, types=[{"key": "auto", "name": "Tự nhận biết"}] + rows)


# ---------------------------------------------------------------- Tải lên
def _validate_upload(file):
    name = _safe_name(file.filename)
    ext = _ext(name)
    data = file.read()
    if not data:
        return None, "File rỗng."
    if ext in IMAGE_EXTS:
        if len(data) > MAX_IMAGE_BYTES:
            return None, "Ảnh quá lớn (tối đa 10 MB)."
        try:
            from PIL import Image
            with Image.open(io.BytesIO(data)) as im:
                if im.format not in ("PNG", "JPEG", "WEBP"):
                    return None, "Nội dung không phải ảnh PNG/JPG/WEBP."
                if im.width * im.height > 60_000_000:
                    return None, "Ảnh có kích thước quá lớn."
                im.verify()
        except Exception:
            return None, "Ảnh không hợp lệ hoặc bị hỏng."
        return (name, "image", data, 1), None
    if ext == "pdf":
        if len(data) > MAX_PDF_BYTES:
            return None, "PDF quá lớn (tối đa 20 MB)."
        if not data.lstrip()[:5].startswith(b"%PDF"):
            return None, "File PDF không hợp lệ."
        try:
            import pypdfium2 as pdfium
            with pipeline._pdfium_lock:
                pdf = pdfium.PdfDocument(data)
                try:
                    n = len(pdf)
                finally:
                    pdf.close()
        except Exception:
            return None, "Không đọc được PDF (hỏng hoặc có mật khẩu)."
        if n < 1:
            return None, "PDF không có trang nào."
        if n > MAX_PDF_PAGES:
            return None, f"PDF có {n} trang, vượt giới hạn {MAX_PDF_PAGES} trang."
        return (name, "pdf", data, n), None
    return None, "Chỉ hỗ trợ PNG, JPG, JPEG, WEBP hoặc PDF."


@bp.post("/api/docs/upload")
@require_role("admin", "user")
def api_upload():
    """Tải lên nhiều file một lúc. Form: files (nhiều), batch_name hoặc batch_id, doc_type, auto_ocr=1."""
    user = current_user()
    files = request.files.getlist("files") or request.files.getlist("file")
    files = [f for f in files if f and f.filename]
    if not files:
        return fail("Chưa chọn file nào.")
    if len(files) > MAX_FILES_PER_UPLOAD:
        return fail(f"Mỗi lần tải tối đa {MAX_FILES_PER_UPLOAD} file.")
    doc_type = request.form.get("doc_type", "generic")
    if doc_type != "auto" and not db.q1("SELECT key FROM templates WHERE key=?", (doc_type,)):
        return fail("Loại tài liệu không hợp lệ.")

    batch_id = None
    if request.form.get("batch_id", "").isdigit():
        b = db.q1("SELECT * FROM batches WHERE id=?", (int(request.form["batch_id"]),))
        if not b or (user["role"] == "user" and b["owner_id"] != user["id"]):
            return fail("Không tìm thấy lô.", 404)
        batch_id = b["id"]

    valid, rejected = [], []
    for f in files:
        res, err = _validate_upload(f)
        if err:
            rejected.append({"filename": _safe_name(f.filename), "message": err})
        else:
            valid.append(res)
    if not valid:
        return jsonify(success=False, message="Không có file nào hợp lệ.", rejected=rejected), 400

    if batch_id is None and (len(valid) > 1 or request.form.get("batch_name", "").strip()):
        name = request.form.get("batch_name", "").strip()[:100] or time.strftime("Lô %d/%m/%Y %H:%M")
        batch_id = db.run("INSERT INTO batches(name,owner_id,created_at) VALUES(?,?,?)", (name, user["id"], time.time()))

    now, ids = time.time(), []
    for name, kind, data, pages in valid:
        did = db.run("""INSERT INTO documents(batch_id,owner_id,filename,kind,file_path,pages,doc_type,status,created_at,updated_at)
                        VALUES(?,?,?,?,?,?,?,?,?,?)""", (batch_id, user["id"], name, kind, "", pages, doc_type, db.ST_UPLOADED, now, now))
        folder = pipeline.doc_dir(did)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"original_{uuid.uuid4().hex[:8]}.{'pdf' if kind == 'pdf' else _ext(name)}")
        with open(path, "wb") as fh:
            fh.write(data)
        db.run("UPDATE documents SET file_path=? WHERE id=?", (path, did))
        db.log_history(user, "upload", did, f"{name} ({kind}, {pages} trang)")
        ids.append(did)

    started = 0
    if request.form.get("auto_ocr", "1") == "1":
        started = pipeline.enqueue(ids, user)
    return jsonify(success=True, ids=ids, batch_id=batch_id, rejected=rejected, queued=started)


@bp.post("/api/docs/ocr")
@require_role("admin", "user", "reviewer")
def api_ocr_many():
    """Nhận dạng (lại) nhiều tài liệu: {ids:[...]} hoặc {batch_id}. Chỉ tài liệu chưa chốt (không phải Chờ duyệt/Đã duyệt)."""
    user = current_user()
    p = request.get_json(silent=True) or {}
    ids = p.get("ids")
    if ids is None and isinstance(p.get("batch_id"), int):
        ids = [r["id"] for r in db.q("SELECT id FROM documents WHERE batch_id=?", (p["batch_id"],))]
    if not isinstance(ids, list) or not ids or not all(isinstance(i, int) for i in ids) or len(ids) > 1000:
        return fail("Danh sách tài liệu không hợp lệ.")
    ok, skipped = [], []
    for i in ids:
        doc = db.q1("SELECT * FROM documents WHERE id=?", (i,))
        if not doc or not can_view_doc(user, doc):
            skipped.append({"id": i, "message": "Không tìm thấy."})
        elif doc["status"] in (db.ST_PENDING, db.ST_APPROVED, db.ST_PROCESSING):
            skipped.append({"id": i, "message": f"Đang ở trạng thái “{db.STATUS_LABELS[doc['status']]}”."})
        else:
            ok.append(i)
    n = pipeline.enqueue(ok, user)
    return jsonify(success=True, queued=n, skipped=skipped)


@bp.get("/api/docs/<int:doc_id>")
def api_detail(doc_id):
    user = current_user()
    doc, err = _get_doc(doc_id, user)
    if err:
        return err
    return jsonify(success=True, doc=_detail(doc, user))


@bp.get("/api/docs/<int:doc_id>/image")
def api_image(doc_id):
    """Ảnh của một trang: ?page=N&kind=processed (ảnh máy đã xử lý, khớp với khung chữ) hoặc original."""
    user = current_user()
    doc, err = _get_doc(doc_id, user)
    if err:
        return err
    try:
        page = int(request.args.get("page", "1"))
    except ValueError:
        return fail("Số trang không hợp lệ.")
    if not 1 <= page <= max(1, doc["pages"]):
        return fail("Trang không tồn tại.", 404)
    kind = request.args.get("kind", "processed")
    if kind == "processed":
        pages = db.jloads(doc.get("ocr_pages"), []) or []
        name = next((p.get("preview") for p in pages if p.get("page") == page), None)
        path = os.path.join(pipeline.doc_dir(doc_id), name) if name else None
        if path and os.path.isfile(path):
            resp = send_file(path, mimetype="image/jpeg")
            resp.headers["Cache-Control"] = "private, max-age=60"
            return resp
    try:
        from PIL import Image
        img = pipeline.page_image(doc, page).convert("RGB")
        img.thumbnail((1600, 1600))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=85)
        buf.seek(0)
        resp = send_file(buf, mimetype="image/jpeg")
        resp.headers["Cache-Control"] = "private, max-age=60"
        return resp
    except Exception:
        log.exception("Không tạo được ảnh tài liệu %s", doc_id)
        return fail("Không đọc được ảnh của tài liệu.", 500)


@bp.get("/api/docs/<int:doc_id>/original")
def api_original(doc_id):
    user = current_user()
    doc, err = _get_doc(doc_id, user)
    if err or not os.path.isfile(doc["file_path"]):
        return err or fail("Không tìm thấy file gốc.", 404)
    return send_file(doc["file_path"], as_attachment=True, download_name=doc["filename"])


# ---------------------------------------------------------------- Sửa / trích xuất lại
def _clean_fields(fields, doc):
    """Chỉ nhận các trường có trong mẫu của tài liệu; ép về chuỗi, giới hạn độ dài."""
    keys = [f["key"] for f in (db.jloads(doc.get("fields_auto"), []) or [])]
    sent = {f.get("key"): f.get("value") for f in fields if isinstance(f, dict)}
    out = []
    for k in keys:
        v = sent.get(k, "")
        v = "" if v is None else str(v)
        out.append({"key": k, "value": v[:2000]})
    return out


@bp.put("/api/docs/<int:doc_id>")
def api_save(doc_id):
    """Lưu bản nháp: {text?, fields?, doc_type?}."""
    user = current_user()
    doc, err = _get_doc(doc_id, user)
    if err:
        return err
    if not _can_edit(user, doc):
        return fail("Bạn không thể sửa tài liệu ở trạng thái hiện tại.", 403)
    p = request.get_json(silent=True) or {}
    sets, args, notes = [], [], []
    if "text" in p:
        if not isinstance(p["text"], str) or len(p["text"]) > MAX_TEXT_CHARS:
            return fail("Văn bản không hợp lệ hoặc quá dài.")
        sets.append("draft_text=?"); args.append(p["text"]); notes.append("văn bản")
    if "doc_type" in p and p["doc_type"] != doc["doc_type"]:
        tpl = db.q1("SELECT key FROM templates WHERE key=?", (p["doc_type"],))
        if not tpl:
            return fail("Loại tài liệu không hợp lệ.")
        text = p.get("text", doc.get("draft_text") or baseline_text(doc))
        pages = db.jloads(doc.get("ocr_pages"), []) or []
        lines = extract.lines_from_pages(pages) if (text == baseline_text(doc)) else extract.lines_from_text(text)
        dt, fields = pipeline.run_extraction(p["doc_type"], lines)
        simple = [{"key": f["key"], "value": f["value"]} for f in fields]
        sets += ["doc_type=?", "fields_auto=?", "draft_fields=?"]
        args += [dt, db.jdumps(fields), db.jdumps(simple)]
        notes.append(f"loại → {dt}")
        doc = dict(doc, fields_auto=db.jdumps(fields))
    elif "fields" in p:
        if not isinstance(p["fields"], list):
            return fail("Danh sách trường không hợp lệ.")
        sets.append("draft_fields=?"); args.append(db.jdumps(_clean_fields(p["fields"], doc))); notes.append("trường")
    if not sets:
        return fail("Không có gì để lưu.")
    sets.append("updated_at=?"); args.append(time.time())
    db.run(f"UPDATE documents SET {','.join(sets)} WHERE id=?", (*args, doc_id))
    db.log_history(user, "edit", doc_id, "Sửa " + ", ".join(notes))
    return jsonify(success=True)


@bp.post("/api/docs/<int:doc_id>/re-extract")
def api_reextract(doc_id):
    """Trích xuất lại các trường từ văn bản ĐANG SỬA (sau khi người dùng chỉnh chữ) – ghi đè phần trường đang sửa."""
    user = current_user()
    doc, err = _get_doc(doc_id, user)
    if err:
        return err
    if not _can_edit(user, doc):
        return fail("Bạn không thể sửa tài liệu ở trạng thái hiện tại.", 403)
    p = request.get_json(silent=True) or {}
    text = p.get("text") if isinstance(p.get("text"), str) else (doc.get("draft_text") or baseline_text(doc))
    dt, fields = pipeline.run_extraction(p.get("doc_type") or doc["doc_type"], extract.lines_from_text(text))
    simple = [{"key": f["key"], "value": f["value"]} for f in fields]
    if dt == doc["doc_type"]:
        # cùng loại: chỉ cập nhật bản đang sửa; giữ nguyên kết quả tự trích xuất ban đầu (để khôi phục/đánh giá)
        db.run("UPDATE documents SET draft_fields=?, draft_text=?, updated_at=? WHERE id=?",
               (db.jdumps(simple), text, time.time(), doc_id))
    else:
        db.run("UPDATE documents SET doc_type=?, fields_auto=?, draft_fields=?, draft_text=?, updated_at=? WHERE id=?",
               (dt, db.jdumps(fields), db.jdumps(simple), text, time.time(), doc_id))
    db.log_history(user, "re_extract", doc_id, f"loại {dt}")
    doc2, _ = _get_doc(doc_id, user)
    return jsonify(success=True, doc=_detail(doc2, user))


@bp.post("/api/docs/<int:doc_id>/restore")
def api_restore(doc_id):
    """Khôi phục bản máy nhận dạng gốc (bỏ mọi chỉnh sửa)."""
    user = current_user()
    doc, err = _get_doc(doc_id, user)
    if err:
        return err
    if not _can_edit(user, doc):
        return fail("Bạn không thể sửa tài liệu ở trạng thái hiện tại.", 403)
    auto = db.jloads(doc.get("fields_auto"), []) or []
    simple = [{"key": f["key"], "value": f.get("value", "")} for f in auto]
    db.run("UPDATE documents SET draft_text=COALESCE(pp_text, ocr_text), draft_fields=?, updated_at=? WHERE id=?", (db.jdumps(simple), time.time(), doc_id))
    db.log_history(user, "restore", doc_id, "Khôi phục bản OCR gốc")
    doc2, _ = _get_doc(doc_id, user)
    return jsonify(success=True, doc=_detail(doc2, user))


# ---------------------------------------------------------------- Gửi duyệt / duyệt / từ chối
@bp.post("/api/docs/<int:doc_id>/submit")
def api_submit(doc_id):
    user = current_user()
    doc, err = _get_doc(doc_id, user)
    if err:
        return err
    if doc["owner_id"] != user["id"] and user["role"] != "admin":
        return fail("Chỉ người tải lên mới gửi duyệt được.", 403)
    if doc["status"] not in (db.ST_OCR_DONE, db.ST_REJECTED):
        return fail("Chỉ gửi duyệt được tài liệu đã nhận dạng hoặc bị từ chối.")
    db.run("UPDATE documents SET status=?, submitted_at=?, updated_at=?, review_note=NULL WHERE id=?",
           (db.ST_PENDING, time.time(), time.time(), doc_id))
    db.log_history(user, "submit", doc_id, doc["filename"])
    return jsonify(success=True)


@bp.post("/api/docs/submit")
def api_submit_many():
    user = current_user()
    ids = (request.get_json(silent=True) or {}).get("ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, int) for i in ids):
        return fail("Danh sách tài liệu không hợp lệ.")
    done, skipped = 0, 0
    for i in ids:
        doc = db.q1("SELECT * FROM documents WHERE id=?", (i,))
        if (doc and doc["status"] in (db.ST_OCR_DONE, db.ST_REJECTED)
                and (doc["owner_id"] == user["id"] or user["role"] == "admin")):
            db.run("UPDATE documents SET status=?, submitted_at=?, updated_at=?, review_note=NULL WHERE id=?",
                   (db.ST_PENDING, time.time(), time.time(), i))
            db.log_history(user, "submit", i, doc["filename"])
            done += 1
        else:
            skipped += 1
    return jsonify(success=True, submitted=done, skipped=skipped)


def _review(doc_id, approve):
    user = current_user()
    doc, err = _get_doc(doc_id, user)
    if err:
        return err
    if doc["status"] != db.ST_PENDING:
        return fail("Chỉ duyệt được tài liệu đang ở trạng thái Chờ duyệt.")
    p = request.get_json(silent=True) or {}
    note = str(p.get("note", "")).strip()[:500]
    now = time.time()
    if approve:
        text = doc.get("draft_text") if doc.get("draft_text") is not None else baseline_text(doc)
        fields = doc.get("draft_fields") or doc.get("fields_auto") or "[]"
        db.run("""UPDATE documents SET status=?, final_text=?, final_fields=?, reviewer_id=?, review_note=?, reviewed_at=?, updated_at=?
                  WHERE id=?""", (db.ST_APPROVED, text, fields, user["id"], note or None, now, now, doc_id))
        db.log_history(user, "approve", doc_id, note or doc["filename"])
    else:
        if not note:
            return fail("Vui lòng nhập lý do từ chối.")
        db.run("""UPDATE documents SET status=?, reviewer_id=?, review_note=?, reviewed_at=?, updated_at=? WHERE id=?""",
               (db.ST_REJECTED, user["id"], note, now, now, doc_id))
        db.log_history(user, "reject", doc_id, note)
    return jsonify(success=True)


@bp.post("/api/docs/<int:doc_id>/approve")
@require_role("admin", "reviewer")
def api_approve(doc_id):
    return _review(doc_id, True)


@bp.post("/api/docs/<int:doc_id>/reject")
@require_role("admin", "reviewer")
def api_reject(doc_id):
    return _review(doc_id, False)


@bp.post("/api/docs/<int:doc_id>/reopen")
@require_role("admin", "reviewer")
def api_reopen(doc_id):
    """Mở lại tài liệu đã duyệt/từ chối để sửa tiếp: về 'Đã nhận dạng' (bản xác nhận cũ bị bỏ)."""
    user = current_user()
    doc, err = _get_doc(doc_id, user)
    if err:
        return err
    if doc["status"] not in (db.ST_APPROVED, db.ST_REJECTED):
        return fail("Tài liệu không ở trạng thái đã duyệt/từ chối.")
    db.run("UPDATE documents SET status=?, final_text=NULL, final_fields=NULL, updated_at=? WHERE id=?",
           (db.ST_OCR_DONE, time.time(), doc_id))
    db.log_history(user, "reopen", doc_id, doc["filename"])
    return jsonify(success=True)


# ---------------------------------------------------------------- Kiểm tra bằng AI (toàn bộ dòng)
def _doc_ai_lines(doc):
    """Mọi dòng OCR của tài liệu theo thứ tự (đánh số phẳng qua các trang, khớp extract.lines_from_pages)."""
    out, n = [], 0
    for pg in db.jloads(doc.get("ocr_pages"), []) or []:
        for ln in pg.get("lines") or []:
            if not (ln.get("text") or "").strip():
                continue
            out.append({"i": n, "text": ln["text"], "conf": ln.get("conf"), "script": ln.get("script"), "box": ln.get("box"), "page": pg["page"]})
            n += 1
    return out


def _doc_image_provider(doc, lines):
    """Hàm cắt ảnh từng dòng (từ ảnh máy đã xử lý + khung chữ) để AI đối chiếu. Chỉ được dùng khi OCR_AI_SEND_IMAGES=1."""
    import base64
    from PIL import Image
    by_id = {l["i"]: l for l in lines}
    pages = {p["page"]: p for p in (db.jloads(doc.get("ocr_pages"), []) or [])}
    cache = {}

    def page_img(n):
        if n not in cache:
            name = (pages.get(n) or {}).get("preview")
            path = os.path.join(pipeline.doc_dir(doc["id"]), name) if name else None
            cache[n] = Image.open(path).convert("RGB") if path and os.path.isfile(path) else None
        return cache[n]

    def provider(i):
        ln = by_id.get(i)
        pg = pages.get(ln["page"]) if ln else None
        img = page_img(ln["page"]) if ln else None
        if not ln or not pg or img is None or not ln.get("box") or not pg.get("image_size"):
            return None
        k = img.width / float(pg["image_size"][0])
        x0, y0, x1, y1 = [v * k for v in ln["box"]]
        pad = 4
        crop = img.crop((max(0, int(x0 - pad)), max(0, int(y0 - pad)), min(img.width, int(x1 + pad)), min(img.height, int(y1 + pad))))
        if crop.width < 4 or crop.height < 4:
            return None
        if crop.height > 120:
            crop = crop.resize((max(1, int(crop.width * 120 / crop.height)), 120))
        buf = io.BytesIO()
        crop.save(buf, "JPEG", quality=80)
        return "image/jpeg", base64.b64encode(buf.getvalue()).decode("ascii")
    return provider


def _save_ai_result(doc_id, job):
    if not (job.get("summary") or {}).get("checked"):
        return          # lần chạy hỏng hoàn toàn: không ghi đè kết quả đã lưu trước đó
    prev = db.jloads((db.q1("SELECT ai_review FROM documents WHERE id=?", (doc_id,)) or {}).get("ai_review"), {}) or {}
    old = {str(v["i"]): v for v in prev.get("lines", [])}
    # giữ quyết định cũ CHỈ khi đề xuất của dòng đó không đổi (lần chạy mới có thể cho đề xuất khác)
    keep = {k: d for k, d in (prev.get("decisions") or {}).items()
            if k in old and any(str(l["i"]) == k and l["before"] == old[k]["before"] and l["after"] == old[k]["after"] for l in job["lines"])}
    db.run("UPDATE documents SET ai_review=? WHERE id=?", (db.jdumps({**job, "decisions": keep, "saved_at": time.time()}), doc_id))


def _ai_doc(doc_id, need_edit=True):
    user = current_user()
    doc, err = _get_doc(doc_id, user)
    if err:
        return None, None, err
    if need_edit and not _can_edit(user, doc):
        return None, None, fail("Bạn không thể kiểm tra AI tài liệu ở trạng thái hiện tại.", 403)
    return user, doc, None


@bp.post("/api/docs/<int:doc_id>/ai-review")
def api_ai_review_start(doc_id):
    """Kiểm tra bằng AI TOÀN BỘ dòng OCR của tài liệu (cùng cơ chế với Nhận diện nhanh). Trả về job_id; kết quả lưu riêng, không đụng văn bản."""
    import ai_review
    user, doc, err = _ai_doc(doc_id)
    if err:
        return err
    if not ai_review.available():
        return fail("AI kiểm tra hiện không khả dụng. Kết quả OCR vẫn được giữ nguyên.", 503, code="ai_unavailable",
                    detail="Chưa cấu hình AI. Hãy đặt biến môi trường GEMINI_API_KEY rồi chạy lại.")
    lines = _doc_ai_lines(doc)
    if not lines:
        return fail("Tài liệu chưa có dòng chữ nào để kiểm tra.")
    provider = _doc_image_provider(doc, lines) if ai_review.SEND_IMAGES else None
    try:
        job_id = ai_review.start_job(user["id"], lines, image_provider=provider, doc_id=doc_id,
                                     on_finish=lambda job, d=doc_id: _save_ai_result(d, job))
    except ai_review.AIError as e:
        return fail(str(e))
    db.log_history(user, "ai_review", doc_id, f"{len(lines)} dòng")
    return jsonify(success=True, job_id=job_id)


@bp.get("/api/docs/<int:doc_id>/ai-review")
def api_ai_review_get(doc_id):
    """Tiến độ (nếu đang chạy) hoặc kết quả đã lưu của lần kiểm tra AI gần nhất."""
    import ai_review
    user, doc, err = _ai_doc(doc_id, need_edit=False)
    if err:
        return err
    running = ai_review.find_job(user["id"], doc_id)
    if running:
        return jsonify(success=True, saved=False, **running)
    saved = db.jloads(doc.get("ai_review"), None)
    if not saved:
        return jsonify(success=True, saved=False, state="none")
    return jsonify(success=True, saved=True, **saved)


@bp.post("/api/docs/<int:doc_id>/ai-review/retry")
def api_ai_review_retry(doc_id):
    """Thử lại CHỈ các dòng chưa kiểm tra được từ lần trước; kết quả đã có được giữ nguyên."""
    import ai_review
    user, doc, err = _ai_doc(doc_id)
    if err:
        return err
    saved = db.jloads(doc.get("ai_review"), None)
    if not saved:
        return fail("Chưa có kết quả kiểm tra AI để thử lại.", 409)
    lines = _doc_ai_lines(doc)
    existing = {v["i"]: v for v in saved.get("lines", [])}
    provider = _doc_image_provider(doc, lines) if ai_review.SEND_IMAGES else None
    try:
        job_id = ai_review.start_job(user["id"], lines, image_provider=provider, doc_id=doc_id, existing=existing,
                                     on_finish=lambda job, d=doc_id: _save_ai_result(d, job))
    except ai_review.AIError as e:
        return fail(str(e))
    return jsonify(success=True, job_id=job_id)


@bp.post("/api/docs/<int:doc_id>/ai-decisions")
def api_ai_decisions(doc_id):
    """Ghi nhận quyết định của người dùng với từng đề xuất: {accepted:[id...], rejected:[id...]}. Chỉ ghi lịch sử/đánh dấu; nội dung văn bản do người dùng lưu bản nháp."""
    user, doc, err = _ai_doc(doc_id)
    if err:
        return err
    saved = db.jloads(doc.get("ai_review"), None)
    if not saved:
        return fail("Chưa có kết quả kiểm tra AI.", 409)
    p = request.get_json(silent=True) or {}
    valid = {v["i"] for v in saved.get("lines", [])}
    dec = dict(saved.get("decisions") or {})
    counts = {}
    for key, label in (("accepted", "accepted"), ("rejected", "rejected")):
        ids = [i for i in (p.get(key) or []) if isinstance(i, int) and i in valid]
        for i in ids:
            dec[str(i)] = label
        counts[label] = len(ids)
    saved["decisions"] = dec
    db.run("UPDATE documents SET ai_review=? WHERE id=?", (db.jdumps(saved), doc_id))
    if counts["accepted"]:
        db.log_history(user, "ai_accept", doc_id, f"{counts['accepted']} đề xuất")
    if counts["rejected"]:
        db.log_history(user, "ai_reject", doc_id, f"{counts['rejected']} đề xuất")
    return jsonify(success=True, decisions=dec)


# ---------------------------------------------------------------- Xóa
@bp.delete("/api/docs/<int:doc_id>")
def api_delete(doc_id):
    user = current_user()
    doc, err = _get_doc(doc_id, user)
    if err:
        return err
    if not _can_delete(user, doc):
        return fail("Không thể xóa tài liệu này (đang xử lý hoặc đã duyệt).", 403)
    db.run("DELETE FROM documents WHERE id=?", (doc_id,))
    shutil.rmtree(pipeline.doc_dir(doc_id), ignore_errors=True)
    db.log_history(user, "delete", doc_id, doc["filename"])
    return jsonify(success=True)


@bp.post("/api/docs/delete")
def api_delete_many():
    user = current_user()
    ids = (request.get_json(silent=True) or {}).get("ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, int) for i in ids):
        return fail("Danh sách tài liệu không hợp lệ.")
    n = 0
    for i in ids:
        doc = db.q1("SELECT * FROM documents WHERE id=?", (i,))
        if doc and can_view_doc(user, doc) and _can_delete(user, doc):
            db.run("DELETE FROM documents WHERE id=?", (i,))
            shutil.rmtree(pipeline.doc_dir(i), ignore_errors=True)
            db.log_history(user, "delete", i, doc["filename"])
            n += 1
    return jsonify(success=True, deleted=n)


# ---------------------------------------------------------------- Xuất kết quả
def _export_pages(doc):
    """Từng trang: kích thước ảnh + các dòng (id, chữ, nguyên bản, độ tin cậy, loại chữ, khung) để JSON giữ được tọa độ."""
    out = []
    for pg in db.jloads(doc.get("ocr_pages"), []) or []:
        out.append({"page": pg.get("page"), "image_size": pg.get("image_size"), "confidence": pg.get("confidence"),
                    "script_summary": pg.get("script_summary"), "preprocess_choice": pg.get("preprocess_choice"),
                    "lines": [{k: ln.get(k) for k in ("id", "text", "raw", "conf", "level", "script", "engine", "box")} for ln in pg.get("lines") or []]})
    return out


def _export_ai(doc):
    """Kết quả kiểm tra AI (nếu có): trạng thái, đề xuất và quyết định của người dùng; KHÔNG phải văn bản đã xác nhận."""
    saved = db.jloads(doc.get("ai_review"), None)
    if not saved:
        return None
    dec = saved.get("decisions") or {}
    return {"summary": saved.get("summary"), "model": saved.get("model"), "grounding": saved.get("grounding"),
            "lines": [{"i": v["i"], "status": v["status"], "before": v["before"], "after": v.get("after"), "type": v.get("type"),
                       "reason": v.get("reason"), "certainty": v.get("certainty"), "decision": dec.get(str(v["i"]))} for v in saved.get("lines", [])]}


def export_view(doc, tpl_names):
    confirmed = doc["status"] == db.ST_APPROVED
    return {
        "id": doc["id"], "filename": doc["filename"], "batch": doc.get("batch"), "doc_type": doc["doc_type"],
        "doc_type_name": tpl_names.get(doc["doc_type"], doc["doc_type"]), "status": doc["status"],
        "status_label": db.STATUS_LABELS.get(doc["status"], doc["status"]), "confirmed": confirmed,
        "confidence": doc.get("confidence"), "owner": doc.get("owner"), "reviewer": doc.get("reviewer"),
        "created_at": doc.get("created_at"), "reviewed_at": doc.get("reviewed_at"),
        "text": _current_text(doc),
        "raw_text": doc.get("ocr_text") or "",
        "pages": _export_pages(doc),
        "ai_review": _export_ai(doc),
        "fields": [{"key": f["key"], "label": f.get("label", f["key"]), "value": f.get("value", "")} for f in _current_fields(doc)],
    }


@bp.post("/api/export")
def api_export():
    """{ids:[...] | batch_id, format: txt|docx|pdf|json|xlsx, only_approved?: bool}. Xuất văn bản hiện hành (bản đã xác nhận nếu đã duyệt; đề xuất AI chưa chấp nhận không được đưa vào). Mỗi lần xuất được ghi vào lịch sử."""
    user = current_user()
    p = request.get_json(silent=True) or {}
    fmt = p.get("format")
    if fmt not in exporters.FORMATS:
        return fail("Định dạng xuất không hợp lệ (txt, docx, pdf, json, xlsx).")
    ids = p.get("ids")
    if ids is None and isinstance(p.get("batch_id"), int):
        ids = [r["id"] for r in db.q("SELECT id FROM documents WHERE batch_id=? ORDER BY id", (p["batch_id"],))]
    if not isinstance(ids, list) or not ids or not all(isinstance(i, int) for i in ids):
        return fail("Chưa chọn tài liệu để xuất.")
    if len(ids) > MAX_EXPORT_DOCS:
        return fail(f"Mỗi lần xuất tối đa {MAX_EXPORT_DOCS} tài liệu.")
    tpl_names = {r["key"]: r["name"] for r in db.q("SELECT key, name FROM templates")}
    items, skipped = [], 0
    for i in ids:
        doc, err = _get_doc(i, user)
        if err or doc["status"] in (db.ST_UPLOADED, db.ST_PROCESSING) or (doc["status"] == db.ST_ERROR and not doc.get("ocr_text")):
            skipped += 1
            continue
        if p.get("only_approved") and doc["status"] != db.ST_APPROVED:
            skipped += 1
            continue
        items.append(export_view(doc, tpl_names))
    if not items:
        return fail("Không có tài liệu nào đủ điều kiện để xuất (cần đã nhận dạng" + (" và đã duyệt" if p.get("only_approved") else "") + ").")
    try:
        data, mime, name = exporters.build(fmt, items)
    except Exception:
        log.exception("Lỗi xuất %s", fmt)
        return fail("Không tạo được file xuất. Vui lòng thử lại.", 500)
    ids_done = [it["id"] for it in items]
    for it in items:
        db.log_history(user, "export", it["id"], f"{fmt.upper()} – {name}" + ("" if it["confirmed"] else " (chưa xác nhận)"))
    resp = send_file(io.BytesIO(data), mimetype=mime, as_attachment=True, download_name=name)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Exported-Count"] = str(len(items))
    resp.headers["X-Skipped-Count"] = str(skipped)
    resp.headers["Access-Control-Expose-Headers"] = "X-Exported-Count, X-Skipped-Count, Content-Disposition"
    return resp


# ---------------------------------------------------------------- Lịch sử
@bp.get("/api/history")
def api_history():
    user = current_user()
    where, args = [], []
    if user["role"] == "user":
        where.append("(h.user_id=? OR d.owner_id=?)"); args += [user["id"], user["id"]]
    for key, col in (("action", "h.action"), ("doc_id", "h.doc_id")):
        v = request.args.get(key)
        if v:
            where.append(f"{col}=?"); args.append(int(v) if key == "doc_id" and v.isdigit() else v)
    if request.args.get("user") and user["role"] != "user":
        where.append("h.username=?"); args.append(request.args["user"])
    try:
        limit = min(500, max(1, int(request.args.get("limit", 100))))
        offset = max(0, int(request.args.get("offset", 0)))
    except ValueError:
        return fail("Tham số không hợp lệ.")
    w = ("WHERE " + " AND ".join(where)) if where else ""
    base = "FROM history h LEFT JOIN documents d ON d.id=h.doc_id"
    total = db.q1(f"SELECT COUNT(*) AS n {base} {w}", args)["n"]
    rows = db.q(f"SELECT h.id,h.ts,h.username,h.action,h.doc_id,h.detail,d.filename {base} {w} ORDER BY h.id DESC LIMIT ? OFFSET ?",
                (*args, limit, offset))
    actions = [r["action"] for r in db.q("SELECT DISTINCT action FROM history ORDER BY action")]
    return jsonify(success=True, history=rows, total=total, actions=actions, labels=ACTION_LABELS)


ACTION_LABELS = {
    "login": "Đăng nhập", "logout": "Đăng xuất", "login_failed": "Đăng nhập sai", "change_password": "Đổi mật khẩu",
    "user_create": "Tạo tài khoản", "register": "Đăng ký tài khoản", "user_update": "Sửa tài khoản", "upload": "Tải lên", "ocr": "Nhận dạng", "ocr_error": "Lỗi nhận dạng",
    "edit": "Sửa", "re_extract": "Trích xuất lại", "restore": "Khôi phục bản OCR", "submit": "Gửi duyệt", "approve": "Duyệt",
    "reject": "Từ chối", "reopen": "Mở lại", "delete": "Xóa", "export": "Xuất file", "template_save": "Lưu mẫu trích xuất",
    "template_delete": "Xóa mẫu trích xuất", "ai_review": "Kiểm tra bằng AI", "ai_accept": "Chấp nhận đề xuất AI", "ai_reject": "Từ chối đề xuất AI",
}


# ---------------------------------------------------------------- Mẫu trích xuất (admin)
@bp.get("/api/templates")
@require_role("admin", "reviewer")
def api_templates():
    rows = db.q("SELECT key, name, definition, builtin, updated_at FROM templates ORDER BY builtin DESC, key")
    for r in rows:
        r["definition"] = db.jloads(r["definition"], {})
    return jsonify(success=True, templates=rows)


@bp.put("/api/templates/<key>")
@require_role("admin")
def api_template_save(key):
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,29}", key) or key == "auto":
        return fail("Mã mẫu 2–30 ký tự: chữ thường, số, gạch dưới, bắt đầu bằng chữ cái.")
    tpl, err = extract.validate_template((request.get_json(silent=True) or {}).get("definition"))
    if err:
        return fail(err)
    if not tpl["name"]:
        return fail("Mẫu cần có tên (name).")
    exists = db.q1("SELECT builtin FROM templates WHERE key=?", (key,))
    now = time.time()
    if exists:
        db.run("UPDATE templates SET name=?, definition=?, updated_at=? WHERE key=?", (tpl["name"], db.jdumps(tpl), now, key))
    else:
        db.run("INSERT INTO templates(key,name,definition,builtin,updated_at) VALUES(?,?,?,0,?)", (key, tpl["name"], db.jdumps(tpl), now))
    db.log_history(current_user(), "template_save", None, f"{key}: {tpl['name']}")
    return jsonify(success=True)


@bp.delete("/api/templates/<key>")
@require_role("admin")
def api_template_delete(key):
    row = db.q1("SELECT builtin FROM templates WHERE key=?", (key,))
    if not row:
        return fail("Không tìm thấy mẫu.", 404)
    if row["builtin"]:
        return fail("Không xóa được mẫu có sẵn (chỉ sửa được).")
    if db.q1("SELECT id FROM documents WHERE doc_type=? LIMIT 1", (key,)):
        return fail("Mẫu đang được tài liệu sử dụng, không thể xóa.")
    db.run("DELETE FROM templates WHERE key=?", (key,))
    db.log_history(current_user(), "template_delete", None, key)
    return jsonify(success=True)


@bp.post("/api/templates/test")
@require_role("admin", "reviewer")
def api_template_test():
    """Thử một mẫu (chưa lưu) trên đoạn văn bản dán vào: {definition, text}."""
    p = request.get_json(silent=True) or {}
    tpl, err = extract.validate_template(p.get("definition"))
    if err:
        return fail(err)
    text = p.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 200_000:
        return fail("Hãy dán đoạn văn bản mẫu để thử.")
    return jsonify(success=True, fields=extract.extract_fields(tpl, extract.lines_from_text(text)))


# ---------------------------------------------------------------- Đánh giá mô hình OCR
@bp.get("/api/evaluation")
@require_role("admin", "reviewer")
def api_evaluation():
    """
    Đánh giá chất lượng OCR dựa trên các tài liệu ĐÃ DUYỆT: văn bản người duyệt xác nhận được coi là Ground Truth,
    so với văn bản máy nhận dạng gốc -> CER / WER; trường trích xuất tự động so với trường đã xác nhận.
    """
    rows = db.q("""SELECT id, filename, doc_type, confidence, COALESCE(pp_text, ocr_text) AS ocr_text, final_text, fields_auto, final_fields
                   FROM documents WHERE status='approved' ORDER BY id""")
    per_doc, results, by_type = [], [], {}
    f_total = f_correct = f_missing = 0
    by_field = {}
    for r in rows:
        ev = accuracy.evaluate(r["ocr_text"] or "", r["final_text"] or "")
        if ev.get("evaluated"):
            results.append(ev)
            by_type.setdefault(r["doc_type"], []).append(ev)
        per_doc.append({"id": r["id"], "filename": r["filename"], "doc_type": r["doc_type"], "confidence": r["confidence"],
                        "cer": ev.get("cer"), "wer": ev.get("wer"), "char_accuracy": ev.get("char_accuracy"),
                        "edited": (accuracy.normalize(r["ocr_text"] or "") != accuracy.normalize(r["final_text"] or ""))})
        auto = {f["key"]: (f.get("value") or "") for f in db.jloads(r["fields_auto"], []) or []}
        fin = {f["key"]: (f.get("value") or "") for f in db.jloads(r["final_fields"], []) or []}
        for k, truth in fin.items():
            if not truth.strip():
                continue
            st = by_field.setdefault(k, {"total": 0, "correct": 0, "missing": 0})
            st["total"] += 1
            f_total += 1
            a = auto.get(k, "")
            if not a.strip():
                st["missing"] += 1
                f_missing += 1
            elif a.strip() == truth.strip():
                st["correct"] += 1
                f_correct += 1
    agg = accuracy.aggregate(results)
    types = []
    for t, evs in by_type.items():
        a = accuracy.aggregate(evs)
        types.append({"doc_type": t, "samples": a.get("samples", 0), "cer": a.get("cer_micro"), "wer": a.get("wer_micro")})
    summary = db.q1("""SELECT COUNT(*) AS total,
                       SUM(CASE WHEN status='approved' THEN 1 ELSE 0 END) AS approved,
                       SUM(CASE WHEN status='error' THEN 1 ELSE 0 END) AS errors,
                       AVG(confidence) AS avg_conf FROM documents""")
    return jsonify(success=True, summary=summary, aggregate=agg, per_doc=per_doc[-200:], by_type=types,
                   fields={"total": f_total, "correct": f_correct, "missing": f_missing,
                           "accuracy": round(100 * f_correct / f_total, 1) if f_total else None,
                           "by_field": [{"key": k, **v, "accuracy": round(100 * v["correct"] / v["total"], 1)} for k, v in by_field.items()]},
                   note="Ground Truth = văn bản người duyệt đã xác nhận. Cần có tài liệu ở trạng thái “Đã duyệt” để có số liệu.")


@bp.get("/api/stats")
def api_stats():
    user = current_user()
    own = "WHERE owner_id=?" if user["role"] == "user" else ""
    args = (user["id"],) if user["role"] == "user" else ()
    rows = db.q(f"SELECT status, COUNT(*) AS n FROM documents {own} GROUP BY status", args)
    return jsonify(success=True, counts={r["status"]: r["n"] for r in rows}, queue=pipeline.queue_size())
