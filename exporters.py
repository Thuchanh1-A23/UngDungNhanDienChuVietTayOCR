"""
Xuất kết quả ra TXT, Word (.docx), PDF, JSON và Excel (.xlsx, chỉ để tổng hợp một lô nhiều tài liệu).

Đầu vào là danh sách "bản xuất" (dict) do api_docs.export_view() dựng:
  id, filename, batch, doc_type, doc_type_name, status, status_label, confirmed (bool), confidence,
  owner, reviewer, created_at, reviewed_at, text, fields [{key,label,value}]
"""

import io
import json
import re
import time
from datetime import datetime

import layout
import reflow
from extract import fold

FONT = "Times New Roman"
XLSX_CELL_LIMIT = 32000
_PAGE_MARK = re.compile(r"^[ \t]*=== Trang (\d+) ===[ \t]*$")
_XML_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")   # ký tự điều khiển làm hỏng XML của docx/xlsx


def _clean(s):
    return _XML_BAD.sub("", s) if isinstance(s, str) else s


def _ts(t):
    return datetime.fromtimestamp(t).strftime("%d/%m/%Y %H:%M") if t else ""


# ---------------------------------------------------------------- Phân tích cấu trúc từ văn bản
_HEADING_PREFIX = re.compile(r"^(chương|phần|mục|điều|phụ lục|bài)\s+([0-9]+|[ivxlc]+)\b", re.I)
_LIST_ITEM = re.compile(r"^\s*(?:[-•*–·]|\d{1,3}[.)]|[a-zA-Zđ][.)])\s+\S")


def _is_heading(lines):
    """Đoạn một dòng ngắn: TOÀN CHỮ HOA hoặc mở đầu bằng 'Chương/Phần/Mục/Điều + số' -> tiêu đề. Không đoán thêm."""
    if len(lines) != 1:
        return False
    s = lines[0].strip()
    letters = [c for c in s if c.isalpha()]
    if not s or len(s) > 90 or len(letters) < 3 or s[-1] in ",;":
        return False
    return all(c.isupper() for c in letters) or bool(_HEADING_PREFIX.match(s))


def _cells(line):
    """Dòng bảng "ô | ô | ô" (từ 3 ô trở lên) -> danh sách ô; không phải dòng bảng -> None."""
    cells = [c.strip() for c in line.split("|")]
    return cells if len(cells) >= 3 else None


# ---------------------------------------------------------------- Hàng hóa
_ITEM_COLS = (("stt", ("stt",)), ("name", ("ten hang", "ten san pham", "mat hang", "dien giai")),
              ("unit", ("don vi tinh", "dvt")), ("qty", ("so luong", "sl")), ("price", ("don gia",)), ("amount", ("thanh tien",)))


def _number(s):
    """'15.990.000' -> 15990000, '1,5' -> 1.5; không chắc là số -> giữ nguyên chữ."""
    t = re.sub(r"(vnđ|vnd|đ)$", "", (s or "").strip(), flags=re.I).strip()
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+|\d+", t):
        return int(re.sub(r"[.,]", "", t))
    if re.fullmatch(r"\d+[.,]\d{1,2}", t):
        return float(t.replace(",", "."))
    return s


def line_items(text):
    """Các dòng hàng hóa trong mọi bảng có cột "Tên hàng" và ít nhất một cột số."""
    out = []
    for kind, rows in text_to_blocks(text):
        if kind != "table":
            continue
        head = [fold(c) for c in rows[0]]
        col = {key: i for key, words in _ITEM_COLS for i, h in enumerate(head)
               if any(h == w or (len(w) > 3 and h.startswith(w)) for w in words)}
        if "name" not in col or not {"qty", "price", "amount"} & set(col):
            continue
        for row in rows[1:]:
            item = {k: (row[i] if i < len(row) else "") for k, i in col.items()}
            for k in ("stt", "qty", "price", "amount"):
                if k in item:
                    item[k] = _number(item[k])
            q, pr, am = (item.get(k) for k in ("qty", "price", "amount"))
            note = ""
            if len(row) != len(head) or any(item.get(k) == "" for k in ("name", "qty", "price", "amount") if k in col):
                note = "Thiếu hoặc lệch ô, cần kiểm tra"
            elif any(isinstance(item.get(k), str) for k in ("qty", "price", "amount") if k in col):
                note = "Số đọc không rõ, cần kiểm tra"
            elif all(isinstance(v, (int, float)) for v in (q, pr, am)) and abs(q * pr - am) > 1:
                note = "Số lượng × đơn giá khác thành tiền"
            item["note"] = note
            out.append(item)
    return out


def text_to_blocks(text):
    """
    Văn bản -> danh sách khối: ('page', n) | ('heading', text) | ('list', [dòng...]) | ('para', [dòng...]).
    Đoạn = các dòng liền nhau giữa hai dòng trống (giữ đúng xuống dòng của văn bản, không tự nối dòng). Chỉ dùng tín hiệu rõ ràng
    (dòng trống, chữ hoa toàn bộ, tiền tố Chương/Điều, ký hiệu danh sách); bảng biểu KHÔNG được dựng lại (OCR hiện chưa phát hiện cấu trúc bảng).
    """
    blocks, cur = [], []

    def flush():
        if not cur:
            return
        lines = list(cur)
        cur.clear()
        rows = [_cells(l) for l in lines]
        if any(rows):                                   # tách đoạn thành: chữ / bảng / chữ
            i = 0
            while i < len(lines):
                j = i
                while j < len(lines) and bool(rows[j]) == bool(rows[i]):
                    j += 1
                part = [r for r in rows[i:j] if r and not all(re.fullmatch(r":?-{2,}:?", c) for c in r)]
                if rows[i] and len(part) >= 2:
                    blocks.append(("table", part))
                else:
                    blocks.append(("para", lines[i:j]))
                i = j
            return
        if _is_heading(lines):
            blocks.append(("heading", lines[0].strip()))
        elif all(_LIST_ITEM.match(l) for l in lines):
            blocks.append(("list", lines))
        else:
            blocks.append(("para", lines))
    for raw in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        m = _PAGE_MARK.match(raw)
        if m:
            flush()
            blocks.append(("page", int(m.group(1))))
        elif not raw.strip():
            flush()
        else:
            cur.append(raw.rstrip())
    flush()
    return blocks


def _safe_stem(name, default="ket_qua_ocr"):
    stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", name or "")
    stem = re.sub(r"[^\w\- ]", "", stem, flags=re.UNICODE).strip().replace(" ", "_")[:60]
    return stem or default


# ---------------------------------------------------------------- TXT
def to_txt(items):
    """TXT: chỉ văn bản dễ đọc. Một tài liệu -> đúng nội dung; nhiều tài liệu -> ngăn cách bằng dòng tiêu đề tên file."""
    if len(items) == 1:
        return _clean(items[0]["text"] or "").rstrip("\n").encode("utf-8") + b"\n"
    parts = [f"===== {_clean(it['filename'])} =====\n{_clean(it['text'] or '').strip(chr(10))}" for it in items]
    return ("\n\n".join(parts) + "\n").encode("utf-8")


# ---------------------------------------------------------------- PDF
def to_pdf(items):
    import pdf_export
    if len(items) == 1:
        text = items[0]["text"] or " "
    else:   # mỗi tài liệu một mục (pdf_export tách trang theo dấu '=== Trang N ===')
        text = "\n".join(f"=== Trang {n} ===\n{_clean(it['filename'])}\n\n{_clean(it['text'] or '').strip(chr(10))}" for n, it in enumerate(items, 1))
    return pdf_export.build_pdf(text).getvalue()


# ---------------------------------------------------------------- JSON
def to_json(items):
    docs = []
    for it in items:
        d = {
            "id": it["id"], "filename": it["filename"], "batch": it.get("batch"),
            "doc_type": it["doc_type"], "status": it["status"], "confirmed": it["confirmed"],
            "confidence": it.get("confidence"), "owner": it.get("owner"), "reviewer": it.get("reviewer"),
            "created_at": _ts(it.get("created_at")), "reviewed_at": _ts(it.get("reviewed_at")),
            "fields": {f["key"]: f["value"] for f in it["fields"]},
            "text": it["text"],                                   # văn bản hiện hành (bản đã xác nhận nếu đã duyệt)
            "text_is_confirmed": it["confirmed"],
        }
        if it.get("raw_text") is not None:
            d["ocr_raw_text"] = it["raw_text"]                    # nguyên bản máy đọc, không bị sửa
        if it.get("pages") is not None:
            d["pages"] = it["pages"]                              # từng dòng: id, text, raw, conf, level, script, box
        if it.get("ai_review") is not None:
            d["ai_review"] = it["ai_review"]
        docs.append(d)
    payload = {"exported_at": datetime.now().isoformat(timespec="seconds"), "count": len(items), "documents": docs}
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


# ---------------------------------------------------------------- Word
def _docx_header(doc, it):
    doc.add_heading(_clean(it["filename"]), level=1)
    meta = [("Mã tài liệu", f"#{it['id']}"), ("Loại tài liệu", it.get("doc_type_name") or it["doc_type"]),
            ("Trạng thái", it["status_label"] + (" (bản đã xác nhận)" if it["confirmed"] else " (CHƯA xác nhận)")),
            ("Độ tin cậy OCR", "" if it.get("confidence") is None else f"{it['confidence']:.1f}%"),
            ("Người tải lên", it.get("owner") or ""), ("Người duyệt", it.get("reviewer") or ""),
            ("Ngày duyệt", _ts(it.get("reviewed_at")))]
    t = doc.add_table(rows=0, cols=2)
    t.style = "Table Grid"
    for k, v in meta:
        row = t.add_row().cells
        row[0].text, row[1].text = k, _clean(str(v))
    if it["fields"]:
        doc.add_heading("Các trường trích xuất", level=2)
        t = doc.add_table(rows=1, cols=2)
        t.style = "Table Grid"
        t.rows[0].cells[0].text, t.rows[0].cells[1].text = "Trường", "Giá trị"
        for c in t.rows[0].cells:
            for r in c.paragraphs[0].runs:
                r.bold = True
        for f in it["fields"]:
            row = t.add_row().cells
            row[0].text, row[1].text = f["label"], _clean(f["value"] or "")
    doc.add_heading("Nội dung văn bản", level=2)


def reflow_by_layout(it):
    """Nối các dòng cùng đoạn và lấy căn giữa / căn phải theo vị trí chữ trên ảnh.
    Trả về (văn bản, {đoạn: căn lề}). Số dòng đã bị sửa khác số khung chữ -> giữ nguyên văn bản."""
    text = it["text"] or ""
    boxes = [ln for pg in it.get("pages") or [] for ln in pg.get("lines") or [] if (ln.get("text") or "").strip()]
    rows = [r for r in text.split("\n") if r.strip() and not _PAGE_MARK.match(r)]
    if not rows or len(rows) != len(boxes) or any(not b.get("box") for b in boxes):
        return text, {}
    out, align, seg, pos = [], {}, [], 0

    def flush():
        nonlocal pos
        if not seg:
            return
        items = [{"text": r, "box": boxes[pos + k]["box"], "conf": None} for k, r in enumerate(seg)]
        pos += len(seg)
        layout.analyze(items)
        table = False
        for p in reflow.paragraphs_from_geometry(items):
            part = [items[i]["text"] for i in p["lines"]]
            if any(_cells(r) for r in part):            # dòng bảng: không nối, giữ liền nhau
                if not table:
                    out.append("")
                out.extend(part)
                table = True
                continue
            table = False
            joined = " ".join(r.strip() for r in part)
            out.extend(["", joined])
            if len(part) == 1 and items[p["lines"][0]]["align"] != "left":
                align[joined.strip()] = items[p["lines"][0]]["align"]
        seg.clear()

    for r in text.split("\n"):
        if _PAGE_MARK.match(r):
            flush()
            out.extend(["", r])
        elif r.strip():
            seg.append(r)
    flush()
    return "\n".join(out), align


def to_docx(items, plain=False):
    from docx import Document
    from docx.enum.text import WD_BREAK
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt

    doc = Document()
    st = doc.styles["Normal"]
    st.font.name = FONT
    st.font.size = Pt(12)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
    for name in ("Heading 1", "Heading 2"):
        h = doc.styles[name]
        h.font.name = FONT
        h.element.rPr.rFonts.set(qn("w:ascii"), FONT)
        h.element.rPr.rFonts.set(qn("w:hAnsi"), FONT)

    for n, it in enumerate(items):
        if n:
            doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        if not plain and it["doc_type"] != "generic":   # văn bản thường: chỉ xuất nội dung
            _docx_header(doc, it)
        body, align = reflow_by_layout(it)
        for kind, val in text_to_blocks(body):
            if kind == "page":
                r = doc.add_paragraph().add_run(f"— Trang {val} —")
                r.bold = True
            elif kind == "table":
                width = max(len(r) for r in val)
                t = doc.add_table(rows=len(val), cols=width)
                t.style = "Table Grid"
                for i, row in enumerate(val):
                    for j, cell in enumerate(row):
                        t.cell(i, j).text = _clean(cell)
                        if i == 0:
                            for run in t.cell(i, j).paragraphs[0].runs:
                                run.bold = True
            elif kind == "heading":
                doc.add_heading(_clean(val), level=2)
            elif kind == "list":
                for ln in val:
                    p = doc.add_paragraph(_clean(ln.strip()))
                    p.paragraph_format.left_indent = Cm(0.9)
                    p.paragraph_format.first_line_indent = Cm(-0.5)
                    p.paragraph_format.space_after = Pt(2)
            else:
                p = doc.add_paragraph()
                for k, ln in enumerate(val):
                    if k:
                        p.add_run().add_break()
                    p.add_run(_clean(ln))
        for para in doc.paragraphs:
            side = align.get(para.text.strip())
            if side:
                para.alignment = {"center": 1, "right": 2}[side]
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- Excel
def _put(ws, row, col, value, bold=False, wrap=False):
    from openpyxl.styles import Alignment, Font
    c = ws.cell(row=row, column=col)
    v = _clean(value)
    c.value = v
    if isinstance(v, str):
        c.data_type = "s"          # luôn là chuỗi: văn bản bắt đầu bằng = + - @ không bị Excel hiểu là công thức
    if bold:
        c.font = Font(bold=True)
    if wrap:
        c.alignment = Alignment(wrap_text=True, vertical="top")
    return c


def to_xlsx(items):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Tổng hợp"

    field_cols, seen = [], set()      # hợp các trường của mọi tài liệu, giữ thứ tự xuất hiện
    for it in items:
        for f in it["fields"]:
            if f["key"] not in seen:
                seen.add(f["key"])
                field_cols.append((f["key"], f["label"]))

    head = ["Mã", "Tên file", "Lô", "Loại tài liệu", "Trạng thái", "Đã xác nhận", "Độ tin cậy OCR (%)"] + \
           [lbl for _, lbl in field_cols] + ["Người tải lên", "Người duyệt", "Ngày duyệt"]
    for j, h in enumerate(head, 1):
        _put(ws, 1, j, h, bold=True)
    for i, it in enumerate(items, 2):
        vals = [it["id"], it["filename"], it.get("batch") or "", it.get("doc_type_name") or it["doc_type"],
                it["status_label"], "Có" if it["confirmed"] else "Chưa", it.get("confidence")]
        by_key = {f["key"]: f["value"] for f in it["fields"]}
        vals += [by_key.get(k, "") for k, _ in field_cols]
        vals += [it.get("owner") or "", it.get("reviewer") or "", _ts(it.get("reviewed_at"))]
        for j, v in enumerate(vals, 1):
            _put(ws, i, j, v)
    for j in range(1, len(head) + 1):
        ws.column_dimensions[ws.cell(row=1, column=j).column_letter].width = 22
    ws.freeze_panes = "A2"

    ws2 = wb.create_sheet("Văn bản")
    for j, h in enumerate(["Mã", "Tên file", "Phần", "Nội dung"], 1):
        _put(ws2, 1, j, h, bold=True)
    r = 2
    for it in items:
        text = it["text"] or ""
        chunks = [text[k:k + XLSX_CELL_LIMIT] for k in range(0, len(text), XLSX_CELL_LIMIT)] or [""]
        for n, ch in enumerate(chunks, 1):
            _put(ws2, r, 1, it["id"])
            _put(ws2, r, 2, it["filename"])
            _put(ws2, r, 3, n)
            _put(ws2, r, 4, ch, wrap=True)
            r += 1
    ws2.column_dimensions["B"].width = 30
    ws2.column_dimensions["D"].width = 100
    goods = [(it, row) for it in items for row in line_items(it["text"] or "")]
    if goods:
        from openpyxl.styles import PatternFill
        ws3 = wb.create_sheet("Hàng hóa", 1)
        cols = [("Mã", None), ("Tên file", None), ("STT", "stt"), ("Tên hàng hóa", "name"), ("ĐVT", "unit"),
                ("Số lượng", "qty"), ("Đơn giá", "price"), ("Thành tiền", "amount"), ("Ghi chú", "note")]
        for j, (h, _) in enumerate(cols, 1):
            _put(ws3, 1, j, h, bold=True)
        for r, (it, row) in enumerate(goods, 2):
            vals = [it["id"], it["filename"]] + [row.get(k, "") for _, k in cols[2:]]
            for j, v in enumerate(vals, 1):
                c = _put(ws3, r, j, v)
                if isinstance(v, (int, float)) and cols[j - 1][1] in ("price", "amount"):
                    c.number_format = "#,##0"
                if row["note"]:
                    c.fill = PatternFill("solid", fgColor="FFF2CC")
        for letter, w in zip("ABCDEFGHI", (8, 28, 6, 40, 8, 10, 14, 16, 36)):
            ws3.column_dimensions[letter].width = w
        ws3.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


FORMATS = {
    "json": (to_json, "application/json", "json"),
    "docx": (to_docx, "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"),
    "txt": (to_txt, "text/plain; charset=utf-8", "txt"),
    "pdf": (to_pdf, "application/pdf", "pdf"),
    "xlsx": (to_xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
}


def build(fmt, items, plain_docx=False):
    fn, mime, ext = FORMATS[fmt]
    data = fn(items, plain=True) if (fmt == "docx" and plain_docx) else fn(items)
    stem = _safe_stem(items[0]["filename"]) + "_ocr" if len(items) == 1 else "ket_qua_ocr"
    return data, mime, f"{stem}_{time.strftime('%Y%m%d_%H%M%S')}.{ext}"
