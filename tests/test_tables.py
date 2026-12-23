import extract
import tables


def L(text, x0, x1, y):
    return {"text": text, "raw": text, "conf": 99.0, "level": "green", "bad": [], "box": [x0, y - 14, x1, y + 14]}


SAMPLE = [
    L("Ngày lập hóa đơn: 21/12/2026", 320, 715, 449),
    L("STT", 40, 97, 699), L("Đơn giá", 657, 762, 678), L("Thành tiền", 836, 980, 678),
    L("Tên hàng hóa", 201, 397, 699), L("Số lượng", 488, 604, 699), L("(VNĐ)", 668, 751, 716), L("(VNĐ)", 866, 948, 716),
    L("1", 63, 75, 775), L("Laptop ASUS Vivobook", 139, 426, 775), L("1", 542, 554, 775), L("15.990.000", 649, 785, 775), L("15.990.000", 848, 984, 775),
    L("2", 62, 76, 833), L("Chuột không dây Logitech", 139, 450, 833), L("1", 542, 554, 833), L("499.000", 686, 785, 833), L("499.000", 885, 984, 833),
    L("3", 62, 76, 891), L("Balo laptop", 139, 282, 891), L("1", 542, 554, 891), L("799.000", 686, 785, 891), L("799.000", 885, 984, 891),
    L("Cộng tiền hàng:", 492, 712, 951), L("17.288.000", 846, 989, 951),
    L("Thuế VAT (10%):", 492, 729, 1009), L("1.728.800", 862, 986, 1009),
    L("Tổng thanh toán:", 494, 770, 1071), L("19.016.800", 823, 991, 1071),
    L("Số tiền bằng chữ: Mười chín triệu", 40, 970, 1144),
]


def test_invoice_table():
    out = tables.merge_table_rows([dict(x) for x in SAMPLE])
    texts = [x["text"] for x in out]
    assert "2 | Chuột không dây Logitech | 1 | 499.000 | 499.000" in texts
    assert "Tổng thanh toán: 19.016.800" in texts
    fields = {f["key"]: f["value"] for f in extract.extract_fields(extract.INVOICE, extract.lines_from_pages([{"lines": out}]))}
    assert fields["vat_amount"] == "1.728.800" and fields["total"] == "19.016.800"


def test_padded_boxes():
    """Khung chữ OCR thật to hơn chữ: các ô tiêu đề chồng nhẹ lên nhau, STT dính vào tên hàng."""
    boxes = []
    for x in SAMPLE:
        a, b, c, d = x["box"]
        boxes.append(dict(x, box=[a - 28, b - 9, c + 28, d + 9]))
    boxes = [x for x in boxes if not (x["text"] in ("3", "Balo laptop"))]
    boxes.append(L("3 Balo laptop", 40, 300, 891))
    texts = [x["text"] for x in tables.merge_table_rows(boxes)]
    assert "STT | Tên hàng hóa | Số lượng | Đơn giá (VNĐ) | Thành tiền (VNĐ)" in texts, texts
    assert "1 | Laptop ASUS Vivobook | 1 | 15.990.000 | 15.990.000" in texts, texts
    assert "3 | Balo laptop | 1 | 799.000 | 799.000" in texts, texts


def test_columns_and_names():
    def B(text, x0, y0, x1, y1):
        return {"text": text, "raw": text, "box": [x0, y0, x1, y1]}
    page = [B("Mẫu số: 01GTKT0/001", 700, 40, 975, 76), B("Điện Máy Xanh", 195, 55, 535, 108), B("Ký hiệu: DX/2026", 700, 82, 918, 118),
            B("Uy tín tạo nên thương hiệu", 198, 115, 525, 150), B("Số hóa đơn: 0001287", 700, 124, 975, 160),
            B("Địa chỉ: 123 Nguyễn Văn Cừ", 90, 174, 640, 210), B("Điện thoại: 024.1234.5678", 90, 216, 372, 252),
            B("Website: www.dienmayxanh.vn", 90, 258, 424, 294), B("HÓA ĐƠN BÁN HÀNG", 238, 364, 802, 414),
            B("Tên khách hàng: nguyễn văn minh", 40, 488, 542, 526), B("Người mua hàng", 142, 1202, 390, 1240),
            B("Người bán hàng", 655, 1202, 892, 1240), B("(Ký, ghi rõ họ tên)", 155, 1248, 380, 1284),
            B("(Ký, ghi rõ họ tên)", 665, 1248, 890, 1284)]
    texts = [x["text"] for x in tables.capitalize_names(tables.order_columns(page))]
    assert texts == ["Điện Máy Xanh", "Uy tín tạo nên thương hiệu", "Địa chỉ: 123 Nguyễn Văn Cừ", "Điện thoại: 024.1234.5678",
                     "Website: www.dienmayxanh.vn", "Mẫu số: 01GTKT0/001", "Ký hiệu: DX/2026", "Số hóa đơn: 0001287",
                     "HÓA ĐƠN BÁN HÀNG", "Tên khách hàng: Nguyễn Văn Minh", "Người mua hàng", "(Ký, ghi rõ họ tên)",
                     "Người bán hàng", "(Ký, ghi rõ họ tên)"], texts


if __name__ == "__main__":
    out = tables.merge_table_rows([dict(x) for x in SAMPLE])
    print("\n".join(x["text"] for x in out))
    for f in extract.extract_fields(extract.INVOICE, extract.lines_from_pages([{"lines": out}])):
        print(f["key"], "=", f["value"])
    test_invoice_table(); print("OK")
    test_padded_boxes(); print("OK padded")
    test_columns_and_names(); print("OK columns")
