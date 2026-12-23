"""
Trích xuất trường theo mẫu của loại tài liệu (ví dụ hóa đơn: ngày, tổng tiền, đơn vị bán) bằng LUẬT (nhãn + biểu thức chính quy),
chạy cục bộ trên văn bản OCR, không cần AI ngoài.

Mẫu (template) là JSON, lưu trong CSDL và quản trị viên có thể sửa/thêm trên giao diện:
{
  "name": "Hóa đơn",
  "detect": ["hoa don", "invoice"],                 # từ khóa (không dấu, chữ thường) để tự nhận ra loại tài liệu
  "fields": [
    {"key": "total", "label": "Tổng tiền thanh toán", "type": "money",
     "rules": [
        {"kind": "label", "labels": ["tong tien thanh toan", "tong cong"], "occurrence": -1},
        {"kind": "regex", "pattern": "..."}]}
  ]
}
- type: text | money | date | tax_code
- kind "label": tìm dòng chứa nhãn, lấy phần chữ sau nhãn (hoặc dòng kế tiếp nếu để trống). Nhãn viết KHÔNG DẤU, chữ thường.
- kind "regex": biểu thức áp dụng trên dòng đã bỏ dấu + chữ thường; lấy nhóm tên `v` (hoặc nhóm 0); giá trị lấy từ dòng GỐC (còn dấu).
- occurrence: 1 = lần xuất hiện đầu tiên (mặc định), 2 = thứ hai, -1 = cuối cùng. Các luật đứng trước được ưu tiên.
"""

import re
import unicodedata

FIELD_TYPES = ("text", "money", "date", "tax_code")
MAX_FIELDS = 40
MAX_REGEX_LEN = 300
PAGE_MARK = re.compile(r"^[ \t]*=== Trang (\d+) ===[ \t]*$")

_FOLD_CACHE = {}


def fold_char(c):
    if c in "đĐ":
        return "d"
    f = _FOLD_CACHE.get(c)
    if f is None:
        d = unicodedata.normalize("NFD", c)
        f = d[0].lower() if d else c.lower()
        if len(f) != 1:
            f = c.lower()[:1] or c
        _FOLD_CACHE[c] = f
    return f


def fold(s):
    """Bỏ dấu + chữ thường, GIỮ NGUYÊN độ dài (để vị trí khớp trên chuỗi đã bỏ dấu dùng được cho chuỗi gốc)."""
    return "".join(fold_char(c) for c in s)


# ---------------------------------------------------------------- Chuẩn hóa theo kiểu trường
_NUM = re.compile(r"\d[\d.,\s]*\d|\d")
_TAX = re.compile(r"\d[\d\s.\-]{8,18}\d")
_DATE_WORDS = re.compile(r"(\d{1,2})\D{1,12}?(\d{1,2})\D{1,12}?(\d{4})")


def _coerce_money(s):
    nums = [m.group(0) for m in _NUM.finditer(s)]
    if not nums:
        return None
    raw = nums[-1]
    raw = re.sub(r"\s+", "", raw)
    raw = re.sub(r"[.,]\d{1,2}$", "", raw) if re.search(r"[.,]\d{3}[.,]\d{1,2}$", raw) or re.search(r"[.,]00$", raw) else raw
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return None
    n = int(digits)
    return f"{n:,}".replace(",", ".")


def _coerce_date(s):
    m = _DATE_WORDS.search(s)
    if not m:
        return None
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= d <= 31 and 1 <= mo <= 12 and 1900 <= y <= 2100):
        return None
    return f"{d:02d}/{mo:02d}/{y}"


def _coerce_tax(s):
    for m in _TAX.finditer(s):
        digits = re.sub(r"\D", "", m.group(0))
        if len(digits) == 10:
            return digits
        if len(digits) == 13:
            return f"{digits[:10]}-{digits[10:]}"
    plain = re.sub(r"\D", "", s)
    if len(plain) in (10, 13) and len(re.sub(r"[\d\s.\-]", "", s)) == 0:
        return plain if len(plain) == 10 else f"{plain[:10]}-{plain[10:]}"
    return None


def _coerce_text(s):
    s = s.strip(" \t.,;:-–—_|")
    return s if re.search(r"\w", s) else None


def coerce(ftype, s):
    if s is None:
        return None
    s = s.strip()
    if not s:
        return None
    if ftype == "money":
        return _coerce_money(s)
    if ftype == "date":
        return _coerce_date(s)
    if ftype == "tax_code":
        return _coerce_tax(s)
    return _coerce_text(s)


# ---------------------------------------------------------------- Chuẩn bị dòng
def lines_from_text(text):
    """Văn bản (có thể kèm dòng '=== Trang N ===') -> [{text, conf, page}]."""
    out, page = [], 1
    for raw in (text or "").splitlines():
        m = PAGE_MARK.match(raw)
        if m:
            page = int(m.group(1))
            continue
        if raw.strip():
            out.append({"text": unicodedata.normalize("NFC", raw.strip()), "conf": None, "page": page})
    return out


def lines_from_pages(pages):
    """Kết quả OCR theo trang -> danh sách dòng phẳng."""
    out = []
    for pg in pages or []:
        for ln in pg.get("lines", []):
            t = unicodedata.normalize("NFC", (ln.get("text") or "").strip())
            if t:
                out.append({"text": t, "conf": ln.get("conf"), "page": pg.get("page", 1)})
    return out


# ---------------------------------------------------------------- Luật
_SEP_LEAD = re.compile(r"^[\s:;.\-–—_|]+")
_PAREN_LEAD = re.compile(r"^\s*\([^)]{0,40}\)")


def _label_regex(label):
    words = [re.escape(w) for w in label.split()]
    return re.compile(r"(?<![a-z0-9])" + r"\s*".join(words))


def _after_label(text, end):
    rest = text[end:]
    rest = _PAREN_LEAD.sub("", rest)
    return _SEP_LEAD.sub("", rest).strip()


def _candidates_label(rule, ftype, lines, folded):
    for label in rule.get("labels", []):
        rx = _label_regex(fold(label).strip())
        cands = []
        for i, f in enumerate(folded):
            m = rx.search(f)
            if not m:
                continue
            rest = _after_label(lines[i]["text"], m.end())
            val = coerce(ftype, rest)
            if val is None and not rest and i + 1 < len(lines):
                nxt = lines[i + 1]["text"]
                short_ok = ftype == "text" or len(nxt) <= 25
                if ":" not in nxt and short_ok:
                    v2 = coerce(ftype, nxt)
                    if v2 is not None:
                        cands.append((v2, i + 1))
                        continue
            if val is not None:
                cands.append((val, i))
        if cands:
            return cands
    return []


def _candidates_regex(rule, ftype, lines, folded):
    try:
        rx = re.compile(rule["pattern"], re.I)
    except (re.error, KeyError):
        return []
    cands = []
    for i, f in enumerate(folded):
        m = rx.search(f)
        if not m:
            continue
        g = "v" if "v" in rx.groupindex else 0
        a, b = m.span(g)
        if a < 0:
            continue
        val = coerce(ftype, lines[i]["text"][a:b])
        if val is not None:
            cands.append((val, i))
    return cands


def _pick(cands, occurrence):
    if not cands:
        return None
    try:
        occ = int(occurrence)
    except (TypeError, ValueError):
        occ = 1
    if occ == 0:
        occ = 1
    idx = occ - 1 if occ > 0 else occ
    return cands[idx] if -len(cands) <= idx < len(cands) else None


def extract_fields(template, lines):
    """Chạy các luật của mẫu trên danh sách dòng. Trả về [{key,label,type,value,conf,page,line}] theo đúng thứ tự trong mẫu."""
    folded = [fold(l["text"]) for l in lines]
    results = []
    for fd in template.get("fields", []):
        ftype = fd.get("type", "text")
        found = None
        for rule in fd.get("rules", []):
            kind = rule.get("kind")
            if kind == "label":
                cands = _candidates_label(rule, ftype, lines, folded)
            elif kind == "regex":
                cands = _candidates_regex(rule, ftype, lines, folded)
            else:
                continue
            found = _pick(cands, rule.get("occurrence", 1))
            if found:
                break
        item = {"key": fd["key"], "label": fd.get("label", fd["key"]), "type": ftype,
                "value": "", "conf": None, "page": None, "line": None}
        if found:
            val, i = found
            item.update(value=val, conf=lines[i].get("conf"), page=lines[i].get("page"), line=i)
        results.append(item)
    return results


def detect_type(templates, lines):
    """Chọn loại tài liệu có nhiều từ khóa `detect` xuất hiện nhất; không khớp thì 'generic'."""
    blob = " ".join(fold(l["text"]) for l in lines)
    best, best_score = "generic", 0
    for key, tpl in templates.items():
        score = sum(1 for kw in tpl.get("detect", []) if fold(kw) in blob)
        if score > best_score:
            best, best_score = key, score
    return best


# ---------------------------------------------------------------- Kiểm tra mẫu do quản trị viên sửa
def validate_template(tpl):
    """Trả về (đã_chuẩn_hóa, lỗi). Lỗi là None nếu hợp lệ."""
    if not isinstance(tpl, dict):
        return None, "Mẫu phải là một đối tượng JSON."
    fields = tpl.get("fields")
    if not isinstance(fields, list) or not fields:
        return None, "Mẫu cần có ít nhất một trường (fields)."
    if len(fields) > MAX_FIELDS:
        return None, f"Tối đa {MAX_FIELDS} trường."
    seen, clean_fields = set(), []
    for i, fd in enumerate(fields, 1):
        if not isinstance(fd, dict):
            return None, f"Trường #{i} không hợp lệ."
        key = str(fd.get("key", "")).strip()
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", key):
            return None, f"Trường #{i}: key phải là chữ thường/số/gạch dưới, bắt đầu bằng chữ cái."
        if key in seen:
            return None, f"Key trùng: {key}"
        seen.add(key)
        ftype = fd.get("type", "text")
        if ftype not in FIELD_TYPES:
            return None, f"Trường {key}: type phải là một trong {', '.join(FIELD_TYPES)}."
        rules = fd.get("rules")
        if not isinstance(rules, list) or not rules:
            return None, f"Trường {key}: cần ít nhất một luật (rules)."
        clean_rules = []
        for r in rules:
            if not isinstance(r, dict) or r.get("kind") not in ("label", "regex"):
                return None, f"Trường {key}: luật phải có kind là 'label' hoặc 'regex'."
            if r["kind"] == "label":
                labels = r.get("labels")
                if not isinstance(labels, list) or not labels or not all(isinstance(x, str) and x.strip() for x in labels):
                    return None, f"Trường {key}: luật label cần danh sách 'labels' (chuỗi)."
                clean = {"kind": "label", "labels": [fold(x).strip() for x in labels]}
            else:
                pat = r.get("pattern")
                if not isinstance(pat, str) or not pat or len(pat) > MAX_REGEX_LEN:
                    return None, f"Trường {key}: 'pattern' trống hoặc dài quá {MAX_REGEX_LEN} ký tự."
                try:
                    re.compile(pat, re.I)
                except re.error as e:
                    return None, f"Trường {key}: biểu thức chính quy lỗi ({e})."
                clean = {"kind": "regex", "pattern": pat}
            occ = r.get("occurrence", 1)
            if not isinstance(occ, int) or isinstance(occ, bool) or occ == 0 or abs(occ) > 20:
                return None, f"Trường {key}: occurrence phải là số nguyên khác 0 (1, 2, ... hoặc -1)."
            clean["occurrence"] = occ
            clean_rules.append(clean)
        clean_fields.append({"key": key, "label": str(fd.get("label") or key)[:80], "type": ftype, "rules": clean_rules})
    detect = tpl.get("detect", [])
    if not isinstance(detect, list) or not all(isinstance(x, str) for x in detect):
        return None, "'detect' phải là danh sách chuỗi."
    return {"name": str(tpl.get("name", ""))[:80], "detect": [fold(x).strip() for x in detect if x.strip()],
            "fields": clean_fields}, None


# ---------------------------------------------------------------- Mẫu có sẵn
def _lbl(*labels, occ=1):
    return {"kind": "label", "labels": list(labels), "occurrence": occ}


def _rx(pattern, occ=1):
    return {"kind": "regex", "pattern": pattern, "occurrence": occ}


INVOICE = {
    "name": "Hóa đơn",
    "detect": ["hoa don", "gtgt", "invoice", "ma so thue", "tong cong tien thanh toan", "don vi ban hang"],
    "fields": [
        {"key": "invoice_series", "label": "Ký hiệu hóa đơn", "type": "text", "rules": [
            _rx(r"ky\s*hieu(?:\s*(?:hoa\s*don|mau\s*so))?\s*(?:\([^)]*\))?\s*[:.]?\s*(?P<v>[a-z0-9/]{2,12})\b")]},
        {"key": "invoice_no", "label": "Số hóa đơn", "type": "text", "rules": [
            _rx(r"so\s*hoa\s*don\s*(?:\([^)]*\))?\s*[:.]?\s*(?P<v>\d{1,10})\b"),
            _rx(r"(?:^|\s)so\s*(?:\(\s*no\.?\s*\))?\s*[:.]\s*(?P<v>\d{1,10})\b")]},
        {"key": "invoice_date", "label": "Ngày lập", "type": "date", "rules": [
            _rx(r"ngay\s*\d{1,2}\s*(?:thang|/|-|\.)\s*\d{1,2}\s*(?:nam|/|-|\.)\s*\d{4}"),
            _rx(r"\b\d{1,2}\s*[/.-]\s*\d{1,2}\s*[/.-]\s*\d{4}\b")]},
        {"key": "seller_name", "label": "Đơn vị bán", "type": "text", "rules": [
            _lbl("don vi ban hang", "ten don vi ban", "ten nguoi ban", "nguoi ban hang", "ben ban"),
            _rx(r"^\s*(?:cong\s*ty|doanh\s*nghiep|cua\s*hang|chi\s*nhanh|ho\s*kinh\s*doanh|tong\s*cong\s*ty)\b.*$")]},
        {"key": "seller_tax_code", "label": "MST đơn vị bán", "type": "tax_code", "rules": [
            _lbl("ma so thue", "mst", occ=1)]},
        {"key": "seller_address", "label": "Địa chỉ đơn vị bán", "type": "text", "rules": [
            _lbl("dia chi", occ=1)]},
        {"key": "buyer_name", "label": "Người mua / Đơn vị mua", "type": "text", "rules": [
            _lbl("ten don vi mua", "don vi mua hang", "ten khach hang", "ho ten nguoi mua hang", "ten nguoi mua", "ben mua", "khach hang")]},
        {"key": "buyer_tax_code", "label": "MST bên mua", "type": "tax_code", "rules": [
            _lbl("ma so thue", "mst", occ=2)]},
        {"key": "subtotal", "label": "Cộng tiền hàng (chưa thuế)", "type": "money", "rules": [
            _lbl("cong tien hang", "tong tien chua thue", "tong tien hang", "thanh tien chua thue")]},
        {"key": "vat_rate", "label": "Thuế suất GTGT", "type": "text", "rules": [
            _rx(r"thue\s*suat(?:\s*gtgt)?\s*[:.]?\s*(?P<v>\d{1,2}\s*%|khong\s*chiu\s*thue|kct)"),
            _rx(r"thue\s*(?:gtgt|vat)\s*\(?\s*(?P<v>\d{1,2}\s*%)")]},
        {"key": "vat_amount", "label": "Tiền thuế GTGT", "type": "money", "rules": [
            _lbl("tien thue gtgt", "tien thue", "thue vat", "thue gtgt")]},
        {"key": "total", "label": "Tổng tiền thanh toán", "type": "money", "rules": [
            _lbl("tong cong tien thanh toan", "tong tien thanh toan", "tong thanh toan", "tong cong thanh toan",
                 "tong so tien thanh toan", "tong cong", "tong tien", occ=-1)]},
        {"key": "total_words", "label": "Số tiền bằng chữ", "type": "text", "rules": [
            _lbl("so tien viet bang chu", "so tien bang chu", "bang chu")]},
        {"key": "payment_method", "label": "Hình thức thanh toán", "type": "text", "rules": [
            _lbl("hinh thuc thanh toan")]},
    ],
}

GENERIC = {
    "name": "Văn bản chung",
    "detect": [],
    "fields": [
        {"key": "doc_number", "label": "Số / ký hiệu văn bản", "type": "text", "rules": [
            _rx(r"(?:^|\s)so\s*[:.]\s*(?P<v>[a-z0-9][a-z0-9/.\-]{1,30})")]},
        {"key": "doc_date", "label": "Ngày tháng", "type": "date", "rules": [
            _rx(r"ngay\s*\d{1,2}\s*(?:thang|/|-|\.)\s*\d{1,2}\s*(?:nam|/|-|\.)\s*\d{4}"),
            _rx(r"\b\d{1,2}\s*[/.-]\s*\d{1,2}\s*[/.-]\s*\d{4}\b")]},
        {"key": "subject", "label": "Trích yếu / V/v", "type": "text", "rules": [
            _lbl("ve viec", "trich yeu", "v/v")]},
        {"key": "amount", "label": "Số tiền", "type": "money", "rules": [
            _lbl("tong so tien", "so tien", "tong cong", "tong")]},
    ],
}

BUILTIN_TEMPLATES = [("invoice", "Hóa đơn", INVOICE), ("generic", "Văn bản chung", GENERIC)]
