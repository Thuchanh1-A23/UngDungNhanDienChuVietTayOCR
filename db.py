"""
Lớp dữ liệu SQLite cho hệ thống quản lý tài liệu OCR (không cần cài server CSDL).

Bảng: users, batches, documents, templates (mẫu trích xuất trường), history (lịch sử thao tác).
File CSDL và file tải lên nằm trong thư mục data/ (đổi bằng biến môi trường OCR_DATA_DIR).
"""

import json
import os
import sqlite3
import threading
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("OCR_DATA_DIR") or os.path.join(BASE_DIR, "data")
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
DB_PATH = os.path.join(DATA_DIR, "ocr_web.db")

ROLES = ("admin", "user", "reviewer")
ROLE_LABELS = {"admin": "Quản trị viên", "user": "Người dùng", "reviewer": "Người duyệt"}

# Trạng thái tài liệu
ST_UPLOADED = "uploaded"          # đã tải lên, chờ nhận dạng
ST_PROCESSING = "processing"      # đang nhận dạng
ST_OCR_DONE = "ocr_done"          # đã nhận dạng, chờ người dùng soát
ST_PENDING = "pending_review"     # đã gửi, chờ người duyệt
ST_APPROVED = "approved"          # đã duyệt (bản xác nhận)
ST_REJECTED = "rejected"          # bị từ chối, cần sửa lại
ST_ERROR = "error"
STATUS_LABELS = {
    ST_UPLOADED: "Chờ nhận dạng", ST_PROCESSING: "Đang nhận dạng", ST_OCR_DONE: "Đã nhận dạng",
    ST_PENDING: "Chờ duyệt", ST_APPROVED: "Đã duyệt", ST_REJECTED: "Bị từ chối", ST_ERROR: "Lỗi",
}

_local = threading.local()
_init_lock = threading.Lock()
_inited = False

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password_hash TEXT NOT NULL,
  full_name TEXT NOT NULL DEFAULT '',
  role TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS batches(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  owner_id INTEGER NOT NULL REFERENCES users(id),
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS documents(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id INTEGER REFERENCES batches(id) ON DELETE SET NULL,
  owner_id INTEGER NOT NULL REFERENCES users(id),
  filename TEXT NOT NULL,
  kind TEXT NOT NULL,                 -- image | pdf
  file_path TEXT NOT NULL,
  pages INTEGER NOT NULL DEFAULT 1,
  doc_type TEXT NOT NULL DEFAULT 'auto',
  status TEXT NOT NULL,
  error TEXT,
  ocr_text TEXT,                      -- văn bản máy nhận dạng (giữ nguyên, không bị ghi đè khi sửa)
  ocr_pages TEXT,                     -- JSON: [{page, lines:[{text,conf,level,box}], image_size, confidence}]
  confidence REAL,
  fields_auto TEXT,                   -- JSON: trường trích xuất tự động
  draft_text TEXT,                    -- bản đang sửa
  draft_fields TEXT,                  -- JSON: trường đang sửa
  final_text TEXT,                    -- bản đã xác nhận (chỉ có khi đã duyệt)
  final_fields TEXT,
  reviewer_id INTEGER REFERENCES users(id),
  review_note TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL,
  ocr_at REAL,
  submitted_at REAL,
  reviewed_at REAL
);
CREATE INDEX IF NOT EXISTS idx_doc_status ON documents(status);
CREATE INDEX IF NOT EXISTS idx_doc_batch ON documents(batch_id);
CREATE INDEX IF NOT EXISTS idx_doc_owner ON documents(owner_id);
CREATE TABLE IF NOT EXISTS templates(
  key TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  definition TEXT NOT NULL,           -- JSON (xem extract.py)
  builtin INTEGER NOT NULL DEFAULT 0,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS history(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  user_id INTEGER,
  username TEXT,
  action TEXT NOT NULL,
  doc_id INTEGER,
  detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_hist_ts ON history(ts DESC);
CREATE INDEX IF NOT EXISTS idx_hist_doc ON history(doc_id);
"""


def conn():
    """Kết nối SQLite riêng cho mỗi luồng."""
    c = getattr(_local, "conn", None)
    if c is None:
        os.makedirs(DATA_DIR, exist_ok=True)
        c = sqlite3.connect(DB_PATH, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA journal_mode=WAL")
        _local.conn = c
    return c


def reset_connections():
    """Dùng cho test: bỏ kết nối của luồng hiện tại."""
    c = getattr(_local, "conn", None)
    if c is not None:
        c.close()
        _local.conn = None


# Cột bổ sung cho CSDL cũ (thêm nếu thiếu, không đụng dữ liệu hiện có)
MIGRATIONS = [
    ("documents", "pp_text", "TEXT"),        # văn bản sau hậu xử lý (kết quả OCR ban đầu hiển thị cho người dùng); ocr_text giữ NGUYÊN BẢN máy đọc
    ("documents", "ai_review", "TEXT"),      # JSON: kết quả Kiểm tra bằng AI từng dòng (tách riêng với văn bản)
]


def _migrate(c):
    for table, col, typ in MIGRATIONS:
        cols = {r["name"] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}
        if col not in cols:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")


def init(seed_templates=None):
    global _inited
    with _init_lock:
        os.makedirs(UPLOAD_DIR, exist_ok=True)
        c = conn()
        c.executescript(SCHEMA)
        _migrate(c)
        c.commit()
        if seed_templates:
            for key, name, definition in seed_templates:
                row = c.execute("SELECT builtin FROM templates WHERE key=?", (key,)).fetchone()
                if row is None:
                    c.execute("INSERT INTO templates(key,name,definition,builtin,updated_at) VALUES(?,?,?,1,?)",
                              (key, name, json.dumps(definition, ensure_ascii=False), time.time()))
            c.commit()
        _inited = True


def q(sql, args=()):
    return [dict(r) for r in conn().execute(sql, args).fetchall()]


def q1(sql, args=()):
    r = conn().execute(sql, args).fetchone()
    return dict(r) if r else None


def run(sql, args=()):
    c = conn()
    cur = c.execute(sql, args)
    c.commit()
    return cur.lastrowid


def jloads(s, default=None):
    if not s:
        return default
    try:
        return json.loads(s)
    except (TypeError, ValueError):
        return default


def jdumps(o):
    return json.dumps(o, ensure_ascii=False)


# ---------------------------------------------------------------- Lịch sử
def log_history(user, action, doc_id=None, detail=""):
    uid = user["id"] if user else None
    name = user["username"] if user else None
    run("INSERT INTO history(ts,user_id,username,action,doc_id,detail) VALUES(?,?,?,?,?,?)",
        (time.time(), uid, name, action, doc_id, detail[:500] if detail else ""))
