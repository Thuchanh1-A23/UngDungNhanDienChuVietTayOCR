import io
import unittest

from docx import Document
from openpyxl import load_workbook

import exporters

TEXT = """HÓA ĐƠN BÁN HÀNG
STT | Tên hàng hóa | Số lượng | Đơn giá (VNĐ) | Thành tiền (VNĐ)
1 | Laptop ASUS Vivobook | 1 | 15.990.000 | 15.990.000
2 | Chuột không dây Logitech | 2 | 499.000 | 499.000
3 | Balo laptop |  | 799.000 | 799.000
Cộng tiền hàng: 17.288.000"""

ITEM = {"id": 1, "filename": "hd.png", "doc_type": "invoice", "doc_type_name": "Hóa đơn", "status": "x", "status_label": "x",
        "confirmed": False, "confidence": 90.0, "owner": None, "reviewer": None, "created_at": None, "reviewed_at": None,
        "batch": None, "text": TEXT, "fields": []}


class ExportTableTest(unittest.TestCase):
    def test_docx_has_table(self):
        doc = Document(io.BytesIO(exporters.to_docx([ITEM], plain=True)))
        self.assertEqual(len(doc.tables), 1)
        self.assertEqual(doc.tables[0].cell(2, 1).text, "Chuột không dây Logitech")
        self.assertIn("Cộng tiền hàng: 17.288.000", [p.text for p in doc.paragraphs])

    def test_xlsx_items(self):
        ws = load_workbook(io.BytesIO(exporters.to_xlsx([ITEM])))["Hàng hóa"]
        self.assertEqual(ws.max_row, 4)
        self.assertEqual(ws["H2"].value, 15990000)
        self.assertFalse(ws["I2"].value)
        self.assertIn("khác", ws["I3"].value)
        self.assertIn("Thiếu", ws["I4"].value)



class ExportParagraphTest(unittest.TestCase):
    def test_paragraphs_and_alignment(self):
        rows = [("TIÊU ĐỀ", [350, 0, 650, 40]), ("Anh là người, không phải sâu. Anh là", [40, 80, 960, 115]),
                ("con người cao cao tại thượng.", [40, 125, 500, 160]), ("Tôi: được rồi.", [80, 170, 400, 205])]
        it = dict(ITEM, doc_type="generic", text="\n".join(t for t, _ in rows),
                  pages=[{"lines": [{"text": t, "box": b} for t, b in rows]}])
        doc = Document(io.BytesIO(exporters.to_docx([it])))
        ps = [p for p in doc.paragraphs if p.text]
        self.assertEqual([p.text for p in ps], ["TIÊU ĐỀ", "Anh là người, không phải sâu. Anh là con người cao cao tại thượng.", "Tôi: được rồi."])
        self.assertEqual(ps[0].alignment, 1)
        self.assertEqual(len(doc.tables), 0)

if __name__ == "__main__":
    unittest.main()
