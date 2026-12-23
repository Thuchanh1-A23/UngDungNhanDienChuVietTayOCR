"""
Đăng nhập, phiên làm việc và phân quyền 3 vai trò: Quản trị viên (admin), Người dùng (user), Người duyệt (reviewer).
Cộng thêm API quản trị tài khoản (chỉ admin).
"""

import os
import re
import secrets
import threading
import time
from functools import wraps
from urllib.parse import urlparse

from flask import Blueprint, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import db

bp = Blueprint("auth", __name__)

DEFAULT_ADMIN_USER = "admin"
DEFAULT_ADMIN_PASSWORD = os.environ.get("OCR_ADMIN_PASSWORD", "")   # trống: sinh ngẫu nhiên khi tạo tài khoản đầu tiên
LEGACY_ADMIN_PASSWORD = "Admin@123"  # mật khẩu mặc định của bản cũ, chỉ dùng để nhắc người dùng đổi
MIN_PASSWORD_LEN = 6
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.@-]{3,40}$")

# Chặn dò mật khẩu: sai 5 lần liên tiếp thì khóa 60 giây (theo tên đăng nhập + IP)
_fails = {}
_fails_lock = threading.Lock()
MAX_FAILS, LOCK_SECONDS = 5, 60

# Đăng ký tài khoản tự do (trang đăng nhập). Tài khoản tạo ra LUÔN là vai trò "user"; tắt bằng OCR_ALLOW_REGISTER=0.
REGISTER_MAX_PER_HOUR = 5          # tối đa số lần đăng ký thành công từ một địa chỉ IP trong 1 giờ (chống tạo hàng loạt)
_registered = {}
_registered_lock = threading.Lock()


def allow_register():
    """Đọc biến môi trường mỗi lần gọi để bật/tắt không cần sửa mã (mặc định BẬT)."""
    return os.environ.get("OCR_ALLOW_REGISTER", "1").strip().lower() not in ("0", "false", "no", "off")


def fail(message, status=400, **extra):
    return jsonify(success=False, message=message, **extra), status


def ensure_secret_key(app):
    """Khóa ký phiên: lấy từ OCR_SECRET_KEY hoặc sinh một lần rồi lưu vào data/secret.key."""
    key = os.environ.get("OCR_SECRET_KEY")
    if not key:
        path = os.path.join(db.DATA_DIR, "secret.key")
        os.makedirs(db.DATA_DIR, exist_ok=True)
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                key = f.read().strip()
        if not key:
            key = secrets.token_hex(32)
            with open(path, "w", encoding="utf-8") as f:
                f.write(key)
    app.secret_key = key
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      PERMANENT_SESSION_LIFETIME=60 * 60 * 12)


def ensure_default_admin():
    if db.q1("SELECT id FROM users LIMIT 1") is None:
        password = DEFAULT_ADMIN_PASSWORD or secrets.token_urlsafe(12)
        db.run("INSERT INTO users(username,password_hash,full_name,role,active,created_at) VALUES(?,?,?,?,1,?)",
               (DEFAULT_ADMIN_USER, generate_password_hash(password), "Quản trị viên", "admin", time.time()))
        shown = "(lấy từ OCR_ADMIN_PASSWORD)" if DEFAULT_ADMIN_PASSWORD else password
        print(f"[OCR-Web] Đã tạo tài khoản quản trị mặc định: {DEFAULT_ADMIN_USER} / {shown}  (hãy đổi mật khẩu sau khi đăng nhập)")


def public_user(u):
    return {"id": u["id"], "username": u["username"], "full_name": u["full_name"], "role": u["role"],
            "role_label": db.ROLE_LABELS.get(u["role"], u["role"]), "active": bool(u["active"])}


def current_user():
    if "user" in g.__dict__:
        return g.user
    g.user = None
    uid = session.get("uid")
    if uid:
        u = db.q1("SELECT * FROM users WHERE id=? AND active=1", (uid,))
        if u:
            g.user = u
        else:
            session.clear()
    return g.user


# ---------------------------------------------------------------- Kiểm quyền
def is_public_endpoint():
    p = request.path
    return (p in ("/login", "/api/login", "/api/register", "/api/health") or p.startswith("/static/") or p == "/favicon.ico")


def gate():
    """before_request: mọi trang/API (trừ đăng nhập) đều cần đăng nhập; chặn gọi chéo nguồn (CSRF)."""
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("Origin")
        if origin and urlparse(origin).netloc != request.host:
            return fail("Yêu cầu bị từ chối (khác nguồn).", 403)
    if is_public_endpoint():
        return None
    if current_user() is None:
        if request.path.startswith("/api/"):
            return fail("Bạn cần đăng nhập.", 401, code="login_required")
        return redirect(url_for("auth.login_page", next=request.full_path.rstrip("?")))
    return None


def require_role(*roles):
    """Decorator: chỉ cho các vai trò trong `roles` (admin luôn được qua nếu 'admin' nằm trong danh sách)."""
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            u = current_user()
            if u is None:
                return fail("Bạn cần đăng nhập.", 401, code="login_required")
            if u["role"] not in roles:
                if request.path.startswith("/api/"):
                    return fail("Bạn không có quyền thực hiện thao tác này.", 403)
                return render_template("forbidden.html", user=public_user(u)), 403
            return fn(*a, **kw)
        return wrapper
    return deco


def can_view_doc(user, doc):
    """admin và người duyệt xem được mọi tài liệu; người dùng chỉ xem tài liệu của mình."""
    return user["role"] in ("admin", "reviewer") or doc["owner_id"] == user["id"]


# ---------------------------------------------------------------- Trang & API đăng nhập
@bp.get("/login")
def login_page():
    if current_user() is not None:
        return redirect(url_for("documents_page"))
    return render_template("login.html", allow_register=allow_register())


@bp.post("/api/login")
def api_login():
    p = request.get_json(silent=True) or {}
    username = str(p.get("username", "")).strip()
    password = str(p.get("password", ""))
    key = (username.lower(), request.remote_addr)
    now = time.time()
    with _fails_lock:
        n, until = _fails.get(key, (0, 0))
        if until > now:
            return fail(f"Sai quá nhiều lần. Thử lại sau {int(until - now) + 1} giây.", 429)
    u = db.q1("SELECT * FROM users WHERE username=?", (username,))
    if not u or not u["active"] or not check_password_hash(u["password_hash"], password):
        with _fails_lock:
            n, until = _fails.get(key, (0, 0))
            n += 1
            _fails[key] = (0, now + LOCK_SECONDS) if n >= MAX_FAILS else (n, 0)
        db.log_history(None, "login_failed", None, f"user={username[:40]}")
        return fail("Sai tên đăng nhập hoặc mật khẩu, hoặc tài khoản đã bị khóa.", 401)
    with _fails_lock:
        _fails.pop(key, None)
    session.clear()
    session["uid"] = u["id"]
    session.permanent = True
    db.log_history(u, "login")
    return jsonify(success=True, user=public_user(u))


@bp.post("/api/register")
def api_register():
    """
    Tự đăng ký tài khoản. Body: {username, password, confirm_password?, full_name?}.
    Không nhận vai trò từ phía người dùng: tài khoản mới luôn là "user" (chỉ admin mới nâng quyền được, ở /admin).
    Thành công thì đăng nhập luôn.
    """
    if not allow_register():
        return fail("Quản trị viên đã tắt đăng ký tự do. Vui lòng liên hệ quản trị viên để được cấp tài khoản.", 403)
    p = request.get_json(silent=True) or {}
    username = str(p.get("username", "")).strip()
    password = p.get("password")
    now = time.time()
    ip = request.remote_addr
    with _registered_lock:
        recent = [t for t in _registered.get(ip, []) if now - t < 3600]
        _registered[ip] = recent
        if len(recent) >= REGISTER_MAX_PER_HOUR:
            return fail("Bạn đã đăng ký quá nhiều tài khoản trong thời gian ngắn. Vui lòng thử lại sau.", 429)
    if not USERNAME_RE.match(username):
        return fail("Tên đăng nhập 3–40 ký tự, chỉ gồm chữ, số, dấu . _ - @")
    err = _check_new_password(password)
    if err:
        return fail(err)
    if password.lower() == username.lower():
        return fail("Mật khẩu không được trùng với tên đăng nhập.")
    if "confirm_password" in p and p.get("confirm_password") != password:
        return fail("Mật khẩu nhập lại không khớp.")
    if db.q1("SELECT id FROM users WHERE lower(username)=lower(?)", (username,)):
        return fail("Tên đăng nhập đã tồn tại.", 409)      # so không phân biệt hoa/thường để không ai mạo danh "Admin"
    now = time.time()
    uid = db.run("INSERT INTO users(username,password_hash,full_name,role,active,created_at) VALUES(?,?,?,?,1,?)",
                 (username, generate_password_hash(password), str(p.get("full_name", "")).strip()[:100], "user", now))
    with _registered_lock:
        _registered.setdefault(ip, []).append(now)
    u = db.q1("SELECT * FROM users WHERE id=?", (uid,))
    session.clear()
    session["uid"] = u["id"]
    session.permanent = True
    db.log_history(u, "register", None, username)
    return jsonify(success=True, user=public_user(u))


@bp.post("/api/logout")
def api_logout():
    u = current_user()
    if u:
        db.log_history(u, "logout")
    session.clear()
    return jsonify(success=True)


@bp.get("/api/me")
def api_me():
    u = current_user()
    default_pw = u["username"] == DEFAULT_ADMIN_USER and any(
        check_password_hash(u["password_hash"], p) for p in (DEFAULT_ADMIN_PASSWORD, LEGACY_ADMIN_PASSWORD) if p)
    return jsonify(success=True, user=public_user(u), default_password=default_pw)


def _check_new_password(pw):
    if not isinstance(pw, str) or len(pw) < MIN_PASSWORD_LEN:
        return f"Mật khẩu phải có ít nhất {MIN_PASSWORD_LEN} ký tự."
    return None


@bp.post("/api/me/password")
def api_change_password():
    u = current_user()
    p = request.get_json(silent=True) or {}
    if not check_password_hash(u["password_hash"], str(p.get("old_password", ""))):
        return fail("Mật khẩu hiện tại không đúng.", 400)
    err = _check_new_password(p.get("new_password"))
    if err:
        return fail(err)
    db.run("UPDATE users SET password_hash=? WHERE id=?", (generate_password_hash(p["new_password"]), u["id"]))
    db.log_history(u, "change_password")
    return jsonify(success=True)


# ---------------------------------------------------------------- Quản trị tài khoản (admin)
@bp.get("/api/admin/users")
@require_role("admin")
def api_users():
    rows = db.q("SELECT id,username,full_name,role,active,created_at FROM users ORDER BY id")
    for r in rows:
        r["role_label"] = db.ROLE_LABELS.get(r["role"], r["role"])
    return jsonify(success=True, users=rows, roles=[{"value": k, "label": v} for k, v in db.ROLE_LABELS.items()])


@bp.post("/api/admin/users")
@require_role("admin")
def api_user_create():
    p = request.get_json(silent=True) or {}
    username = str(p.get("username", "")).strip()
    role = p.get("role")
    if not USERNAME_RE.match(username):
        return fail("Tên đăng nhập 3–40 ký tự, chỉ gồm chữ, số, dấu . _ - @")
    if role not in db.ROLES:
        return fail("Vai trò không hợp lệ.")
    err = _check_new_password(p.get("password"))
    if err:
        return fail(err)
    if db.q1("SELECT id FROM users WHERE username=?", (username,)):
        return fail("Tên đăng nhập đã tồn tại.", 409)
    uid = db.run("INSERT INTO users(username,password_hash,full_name,role,active,created_at) VALUES(?,?,?,?,1,?)",
                 (username, generate_password_hash(p["password"]), str(p.get("full_name", "")).strip()[:100], role, time.time()))
    db.log_history(current_user(), "user_create", None, f"{username} ({role})")
    return jsonify(success=True, id=uid)


@bp.patch("/api/admin/users/<int:uid>")
@require_role("admin")
def api_user_update(uid):
    me = current_user()
    target = db.q1("SELECT * FROM users WHERE id=?", (uid,))
    if not target:
        return fail("Không tìm thấy tài khoản.", 404)
    p = request.get_json(silent=True) or {}
    sets, args, notes = [], [], []
    if "role" in p:
        if p["role"] not in db.ROLES:
            return fail("Vai trò không hợp lệ.")
        if uid == me["id"] and p["role"] != "admin":
            return fail("Không thể tự hạ quyền quản trị của chính mình.")
        sets.append("role=?"); args.append(p["role"]); notes.append(f"role={p['role']}")
    if "active" in p:
        if uid == me["id"] and not p["active"]:
            return fail("Không thể tự khóa tài khoản của chính mình.")
        sets.append("active=?"); args.append(1 if p["active"] else 0); notes.append(f"active={int(bool(p['active']))}")
    if "full_name" in p:
        sets.append("full_name=?"); args.append(str(p["full_name"]).strip()[:100])
    if "password" in p and p["password"]:
        err = _check_new_password(p["password"])
        if err:
            return fail(err)
        sets.append("password_hash=?"); args.append(generate_password_hash(p["password"])); notes.append("reset_password")
    if not sets:
        return fail("Không có gì để cập nhật.")
    db.run(f"UPDATE users SET {','.join(sets)} WHERE id=?", (*args, uid))
    db.log_history(me, "user_update", None, f"{target['username']}: {', '.join(notes) or 'full_name'}")
    return jsonify(success=True)
