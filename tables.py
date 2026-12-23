"""Dựng lại bảng hàng hóa từ toạ độ: mỗi hàng của bảng thành MỘT dòng "ô | ô | ô".
Chỉ can thiệp khi thấy dòng tiêu đề bảng; không thấy thì giữ nguyên kết quả."""
import re
from extract import fold

HEADERS = ("stt", "ten hang", "so luong", "don gia", "thanh tien", "don vi tinh", "dvt")
TOTALS = re.compile(r"^(cong|tong|thue|tien thue|chiet khau|giam gia|phai thu|khach)")
LEVELS = {"green": 0, "yellow": 1, "red": 2}

def _cy(l): return (l["box"][1] + l["box"][3]) / 2
def _cx(l): return (l["box"][0] + l["box"][2]) / 2
def _h(l): return max(1.0, l["box"][3] - l["box"][1])

def _rows(lines):
    rows = []
    for l in sorted(lines, key=_cy):
        if rows and abs(_cy(l) - _cy(rows[-1][0])) < 0.6 * min(_h(l), _h(rows[-1][0])):
            rows[-1].append(l)
        else:
            rows.append([l])
    return [sorted(r, key=lambda l: l["box"][0]) for r in rows]

def _merge(cells, key_text):
    out = dict(cells[0])
    for k in ("text", "raw"):
        out[k] = key_text(k)
    confs = [c["conf"] for c in cells if c.get("conf") is not None]
    out["conf"] = min(confs) if confs else None
    out["level"] = max((c.get("level", "green") for c in cells), key=lambda v: LEVELS.get(v, 0))
    out["bad"] = [b for c in cells for b in c.get("bad", [])]
    for k in ("refined", "postprocessed"):
        out[k] = any(c.get(k) for c in cells)
    if any(c.get("script") == "handwriting" for c in cells):
        out["script"] = "handwriting"
    out["box"] = [min(c["box"][0] for c in cells), min(c["box"][1] for c in cells),
                  max(c["box"][2] for c in cells), max(c["box"][3] for c in cells)]
    return out

def merge_table_rows(lines):
    if not lines or any(not l.get("box") for l in lines):
        return lines
    keys = [(l, k) for l in lines for k in HEADERS if fold(l["text"]).startswith(k)]
    anchor = None
    for l, _ in keys:
        near = [(m, k) for m, k in keys if abs(_cy(m) - _cy(l)) < 1.6 * _h(l)]
        if len({k for _, k in near}) >= 3:
            anchor = [m for m, _ in near]
            break
    if not anchor:
        return lines
    h = sorted(_h(l) for l in anchor)[len(anchor) // 2]
    top, bottom = min(l["box"][1] for l in anchor), max(l["box"][3] for l in anchor)
    # tiêu đề dừng trước hàng dữ liệu đầu tiên (hàng đầu tiên có ô toàn số)
    nums = [_cy(l) for l in lines if _cy(l) > (top + bottom) / 2 and re.fullmatch(r"\d[\d.,]*", l["text"].strip())]
    limit = min([bottom + 1.2 * h] + [y - 0.6 * h for y in nums])
    header = [l for l in lines if top - 0.8 * h <= _cy(l) < limit]
    cols = []   # [x0, x1, [ô tiêu đề]]
    for l in sorted(header, key=lambda l: l["box"][0]):
        # cùng cột khi chồng nhau quá nửa bề rộng ô hẹp hơn (khung chữ hai cột cạnh nhau có thể chạm nhẹ)
        if cols and min(cols[-1][1], l["box"][2]) - l["box"][0] > 0.5 * min(cols[-1][1] - cols[-1][0], l["box"][2] - l["box"][0]):
            cols[-1][1] = max(cols[-1][1], l["box"][2]); cols[-1][2].append(l)
        else:
            cols.append([l["box"][0], l["box"][2], [l]])
    if len(cols) < 3:
        return lines
    centers = [(c[0] + c[1]) / 2 for c in cols]
    col_of = lambda l: min(range(len(cols)), key=lambda i: abs(_cx(l) - centers[i]))

    def joined(grid):
        return lambda k: " | ".join(" ".join(c.get(k, c["text"]) for c in sorted(cell, key=_cy)) for cell in grid)

    groups = [(header, _merge(header, joined([c[2] for c in cols])))]
    used = {id(l) for l in header}
    last_y, in_table = max(l["box"][3] for l in header), True
    for row in _rows([l for l in lines if id(l) not in used and _cy(l) > bottom]):
        if min(l["box"][1] for l in row) - last_y > 3 * h:
            break
        last_y = max(l["box"][3] for l in row)
        is_total = any(TOTALS.match(fold(l["text"])) for l in row)
        if in_table and not is_total and len(row) >= 3:
            grid = [[] for _ in cols]
            for l in row:
                grid[col_of(l)].append(l)
            # số thứ tự bị đọc dính vào tên hàng ("3 Balo laptop"): tách ra
            stuck = grid[0] + grid[1]   # ô dính có thể bị xếp vào cột STT hoặc cột tên
            if fold(cols[0][2][0]["text"]).startswith("stt") and len(stuck) == 1:
                cell = stuck[0]
                m = re.match(r"(\d{1,3})\s+(\D.*)", cell["text"])
                if m:
                    raw = re.sub(r"^\d{1,3}\s+", "", cell.get("raw", cell["text"]))
                    grid[0] = [dict(cell, text=m.group(1), raw=m.group(1))]
                    grid[1] = [dict(cell, text=m.group(2), raw=raw)]
            groups.append((row, _merge(row, joined(grid))))
        else:
            in_table = in_table and not is_total
            if is_total and len(row) == 2:
                groups.append((row, _merge(row, lambda k: f"{row[0].get(k, '').rstrip(' :')}: {row[1].get(k, '')}")))
            elif not is_total:
                break
    first, skip = {}, set()
    for members, merged in groups:
        ids = {id(m) for m in members}
        pos = min(i for i, l in enumerate(lines) if id(l) in ids)
        first[pos] = merged
        skip |= ids
    out = [first[i] if i in first else l for i, l in enumerate(lines) if i in first or id(l) not in skip]
    for i, l in enumerate(out):
        l["id"] = i
    return out


NAME_LABEL = re.compile(r"^(ten khach hang|khach hang|ho (va )?ten( nguoi mua( hang)?)?|ten nguoi (mua|ban)( hang)?|nguoi nhan( hang)?)\s*:")


def capitalize_names(lines):
    """Tên người sau nhãn bị đọc toàn chữ thường -> viết hoa đầu từ (raw giữ nguyên bản máy đọc)."""
    for l in lines:
        if NAME_LABEL.match(fold(l["text"])):
            label, value = l["text"].split(":", 1)
            if value.islower():
                l["text"] = label + ":" + " ".join(w[:1].upper() + w[1:] for w in value.split(" "))
                l["postprocessed"] = True
    return lines


def order_columns(lines):
    """Hai khối đặt cạnh nhau (đầu hóa đơn, chỗ ký): đọc hết khối trái rồi mới sang khối phải."""
    if len(lines) < 4 or any(not l.get("box") for l in lines):
        return lines
    out = sorted(lines, key=_cy)
    x_min, x_max = min(l["box"][0] for l in out), max(l["box"][2] for l in out)
    start, changed = 0, False
    while start < len(out):
        best = None
        for s in sorted({l["box"][0] - 1 for l in out if l["box"][0] > x_min + 0.45 * (x_max - x_min)}):
            end = start
            while end < len(out) and (out[end]["box"][2] <= s or out[end]["box"][0] > s):
                end += 1
            run = out[start:end]
            left = [l for l in run if l["box"][2] <= s]
            right = [l for l in run if l["box"][0] > s]
            if len(left) < 2 or len(right) < 2 or (best and len(run) <= len(best[0])):
                continue
            overlap = min(max(map(_cy, left)), max(map(_cy, right))) - max(min(map(_cy, left)), min(map(_cy, right)))
            # không đụng tới bảng và các cặp "nhãn: ... giá trị"
            if (overlap <= 0 or any("|" in l["text"] for l in run)
                    or any(l["text"].rstrip().endswith(":") for l in left)
                    or all(re.fullmatch(r"[\d., %đ]+", l["text"]) for l in right)):
                continue
            best = (run, left + right, end)
        if best:
            out[start:best[2]] = best[1]
            start, changed = best[2], True
        else:
            start += 1
    if not changed:
        return lines
    for i, l in enumerate(out):
        l["id"] = i
    return out
