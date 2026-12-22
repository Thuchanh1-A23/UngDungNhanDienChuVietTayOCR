"""CSDL của bản cũ (chưa có pp_text / ai_review) phải được nâng cấp tại chỗ, không mất dữ liệu."""
import sqlite3
import unittest

import helpers  # noqa: F401
import db


class MigrationTests(unittest.TestCase):
    def test_old_database_gets_new_columns_and_keeps_rows(self):
        c = sqlite3.connect(":memory:")
        c.row_factory = sqlite3.Row
        c.execute("CREATE TABLE documents (id INTEGER PRIMARY KEY, filename TEXT, ocr_text TEXT, draft_text TEXT)")
        c.execute("INSERT INTO documents (filename, ocr_text, draft_text) VALUES ('cu.png', 'văn bản gốc', 'bản nháp')")
        db._migrate(c)
        db._migrate(c)                                    # chạy lại nhiều lần vẫn an toàn
        cols = {r["name"] for r in c.execute("PRAGMA table_info(documents)")}
        self.assertTrue({"pp_text", "ai_review"} <= cols)
        row = c.execute("SELECT * FROM documents").fetchone()
        self.assertEqual((row["filename"], row["ocr_text"], row["draft_text"], row["pp_text"]), ("cu.png", "văn bản gốc", "bản nháp", None))

    def test_old_document_without_pp_text_still_restores_to_ocr_text(self):
        import api_docs
        self.assertEqual(api_docs.baseline_text({"ocr_text": "gốc", "pp_text": None}), "gốc")
        self.assertEqual(api_docs.baseline_text({"ocr_text": "gốc", "pp_text": "sau hậu xử lý"}), "sau hậu xử lý")


if __name__ == "__main__":
    unittest.main()
