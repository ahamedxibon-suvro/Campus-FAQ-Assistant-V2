# app.py — FINAL FIXED
from flask import Flask, render_template, jsonify, request, session, redirect, url_for, flash, g, has_request_context
from werkzeug.security import generate_password_hash, check_password_hash
from api.agent import run_agent, client, related_questions
from config import DATA_DIR, DB_PATH
from database import connect, cloud_mode, execute_many
import media_storage
from urllib.parse import urlsplit
from pathlib import Path
from PIL import Image, ImageOps
import secrets, time, hashlib, click
from api.tools import bust_faq_cache
from api.university_data import UNIVERSITY_INFO
import sqlite3, os, csv, uuid, re, io, zipfile
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv
from functools import wraps

load_dotenv()

app = Flask(__name__)
production = os.getenv("CAMPUS_PRODUCTION") == "1"
app.secret_key = os.getenv("FLASK_SECRET_KEY")
if not app.secret_key:
    if production:
        raise RuntimeError("Set FLASK_SECRET_KEY before production startup.")
    key_path = DATA_DIR / "local.key"
    if not key_path.exists():
        try:
            with key_path.open("x") as handle:
                handle.write(secrets.token_hex(32))
        except FileExistsError:
            pass
    app.secret_key = key_path.read_text().strip()
if len(app.secret_key) < 32:
    raise RuntimeError("Use at least 32 characters for FLASK_SECRET_KEY.")
app.config.update(MAX_CONTENT_LENGTH=32 * 1024 * 1024, SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=production,
                  SESSION_COOKIE_NAME="campus_session_v2", PERMANENT_SESSION_LIFETIME=timedelta(days=7),
                  SESSION_REFRESH_EACH_REQUEST=False)
DM_MEDIA = DATA_DIR / "message_media"
PRIVATE_IMAGES = DATA_DIR / "private"
PUBLIC_IMAGES = DATA_DIR / "lost_found"
for directory in (PRIVATE_IMAGES, PUBLIC_IMAGES, DM_MEDIA):
    directory.mkdir(exist_ok=True)

# ---------- DB helpers ----------
def get_db():
    conn = connect()
    if has_request_context():
        g.setdefault("campus_connections", []).append(conn)
    return conn


@app.teardown_request
def close_request_connections(error=None):
    for conn in g.pop("campus_connections", []):
        conn.close()


def _column_exists(conn, table, col):
    return any(r["name"] == col for r in conn.execute(f"PRAGMA table_info({table})").fetchall())


def _add_column_if_missing(conn, table, col, col_def):
    if not _column_exists(conn, table, col):
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")
            conn.commit()
        except sqlite3.OperationalError:
            if not _column_exists(conn, table, col):
                raise


def migrate_db(conn):
    _add_column_if_missing(conn, "notices", "title_cn", "TEXT DEFAULT ''")
    for name in ("description", "description_cn"):
        _add_column_if_missing(conn, "notices", name, "TEXT DEFAULT ''")
    _add_column_if_missing(conn, "user_messages", "media_type", "TEXT DEFAULT ''")
    _add_column_if_missing(conn, "user_messages", "media_file", "TEXT DEFAULT ''")
    _add_column_if_missing(conn, "lost_found", "contact", "TEXT DEFAULT ''")
    _add_column_if_missing(conn, "lost_found", "created_at", "TEXT DEFAULT ''")
    _add_column_if_missing(conn, "comments", "user_id", "INTEGER")
    _add_column_if_missing(conn, "comments", "username", "TEXT")


def init_db():
    conn = get_db()
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL, is_admin INTEGER DEFAULT 0, is_blocked INTEGER DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    c.execute("""CREATE TABLE IF NOT EXISTS faqs (id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT, category_cn TEXT, question TEXT, question_cn TEXT, answer TEXT, answer_cn TEXT, keywords TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, title TEXT, is_pinned INTEGER DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    c.execute("""CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER NOT NULL, role TEXT, content TEXT, tools TEXT, timestamp TEXT DEFAULT CURRENT_TIMESTAMP)""")
    c.execute("""CREATE TABLE IF NOT EXISTS notices (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, title_cn TEXT DEFAULT '', link TEXT, date TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    c.execute("""CREATE TABLE IF NOT EXISTS emergency_contacts (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, number TEXT, icon TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS lost_found (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, title TEXT NOT NULL, description TEXT, status TEXT NOT NULL CHECK(status IN ('Lost','Found')), date TEXT NOT NULL, contact TEXT DEFAULT '', image_path TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    c.execute("""CREATE TABLE IF NOT EXISTS comments (id INTEGER PRIMARY KEY AUTOINCREMENT, post_id INTEGER, user_id INTEGER, username TEXT, content TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    c.execute("""CREATE TABLE IF NOT EXISTS user_messages (id INTEGER PRIMARY KEY AUTOINCREMENT, sender_id INTEGER, receiver_id INTEGER, content TEXT, is_read INTEGER DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    c.execute("""CREATE TABLE IF NOT EXISTS calendar_events (id INTEGER PRIMARY KEY AUTOINCREMENT, semester TEXT, event TEXT, event_cn TEXT, date TEXT, description TEXT, description_cn TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS contact_messages (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, email TEXT, subject TEXT, message TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    conn.commit()
    migrate_db(conn)

    if not c.execute("SELECT * FROM settings WHERE key='exam_date'").fetchone():
        c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('exam_date', '')")
        conn.commit()

    if not c.execute("SELECT 1 FROM settings WHERE key='official_catalog_v4'").fetchone():
        # Seed changes are committed atomically, in one conditional batch on Turso.
        legacy = set((Path(__file__).parent / "data/v3_seed_hashes.txt").read_text().splitlines())
        operations = []
        for table, columns in (("faqs", "category,category_cn,question,question_cn,answer,answer_cn,keywords"),
                               ("calendar_events", "semester,event,event_cn,date,description,description_cn")):
            for record in c.execute(f"SELECT id,{columns} FROM {table}").fetchall():
                fingerprint = hashlib.sha256("\x1f".join(str(v or "") for v in tuple(record)[1:]).encode()).hexdigest()
                if fingerprint in legacy:
                    operations.append((f"DELETE FROM {table} WHERE id=?", (record["id"],)))
        with (Path(__file__).parent / "data/campus_data.csv").open(encoding="utf-8") as seed:
            operations.extend(("INSERT INTO faqs(category,category_cn,question,question_cn,answer,answer_cn,keywords) VALUES(?,?,?,?,?,?,?)", tuple(row.values())) for row in csv.DictReader(seed))
        with (Path(__file__).parent / "data/academic_calendar.csv").open(encoding="utf-8") as seed:
            operations.extend(("INSERT INTO calendar_events(semester,event,event_cn,date) VALUES(?,?,?,?)", tuple(row)) for row in csv.reader(list(seed)[1:]))
        operations.append(("INSERT INTO settings VALUES('official_catalog_v4','1')", ()))
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM settings WHERE key='official_catalog_v4'").fetchone():
            execute_many(conn, operations)
        conn.commit()

    if not c.execute("SELECT 1 FROM settings WHERE key='final_catalog'").fetchone():
        with (Path(__file__).parent / "data/expanded_faq.csv").open(encoding="utf-8") as seed:
            operations = [("INSERT INTO faqs(category,category_cn,question,question_cn,answer,answer_cn,keywords) VALUES(?,?,?,?,?,?,?)", tuple(row.values())) for row in csv.DictReader(seed)]
        operations.append(("INSERT INTO settings VALUES('final_catalog','1')", ()))
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM settings WHERE key='final_catalog'").fetchone():
            execute_many(conn, operations)
        conn.commit()

    c.execute("CREATE TABLE IF NOT EXISTS dm_preferences(owner INTEGER,peer INTEGER,hidden_until INTEGER DEFAULT 0,blocked INTEGER DEFAULT 0,PRIMARY KEY(owner,peer))")
    for name in ("exam_date", "avatar","display_name","programme","campus","bio","student_id"):
        _add_column_if_missing(conn, "users", name, "TEXT DEFAULT ''")
    for name, kind in (("owner_id","INTEGER"), ("staff_unread","INTEGER DEFAULT 1"), ("owner_unread","INTEGER DEFAULT 0"), ("updated_at","TEXT")):
        _add_column_if_missing(conn, "contact_messages", name, kind)
    c.execute("CREATE TABLE IF NOT EXISTS support_replies(id INTEGER PRIMARY KEY,thread_id INTEGER NOT NULL,author TEXT NOT NULL,is_staff INTEGER NOT NULL,body TEXT NOT NULL,created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
    _add_column_if_missing(conn, "users", "auth_version", "INTEGER NOT NULL DEFAULT 0")
    c.execute("CREATE TABLE IF NOT EXISTS request_limits (scope TEXT, identity TEXT, bucket INTEGER, hits INTEGER, expires INTEGER, PRIMARY KEY(scope,identity,bucket))")
    c.execute("CREATE TABLE IF NOT EXISTS login_sessions(token_hash TEXT PRIMARY KEY,user_id INTEGER NOT NULL,auth_version INTEGER NOT NULL,expires INTEGER NOT NULL)")
    c.execute("CREATE INDEX IF NOT EXISTS login_sessions_user ON login_sessions(user_id)")
    c.execute("CREATE INDEX IF NOT EXISTS login_sessions_expires ON login_sessions(expires)")
    c.execute("CREATE INDEX IF NOT EXISTS user_messages_inbox ON user_messages(receiver_id,is_read,sender_id)")
    c.execute("CREATE INDEX IF NOT EXISTS user_messages_pair ON user_messages(sender_id,receiver_id,id)")
    c.execute("CREATE INDEX IF NOT EXISTS messages_session ON messages(session_id,id)")
    c.execute("CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id)")
    conn.commit()
    conn.close()
    print("[init_db] Ready:", "Turso Cloud" if cloud_mode() else DB_PATH, flush=True)


@app.cli.command("create-admin")
@click.option("--username", prompt=True)
@click.password_option()
def create_admin(username, password):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,30}", username) or len(password) < 12:
        raise click.ClickException("Use a 3–30 character username and a password of at least 12 characters.")
    conn = get_db()
    try:
        conn.execute("INSERT INTO users(username,password,is_admin) VALUES(?,?,1)",
                     (username, generate_password_hash(password)))
        conn.commit()
    except sqlite3.IntegrityError:
        raise click.ClickException("Username already exists. Choose a new admin username.")
    finally:
        conn.close()


def allow_request(scope, identity, limits):
    now = int(time.time())
    identity = hashlib.sha256(f"{app.secret_key}:{identity}".encode()).hexdigest()
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM request_limits WHERE expires <= ?", (now,))
        for seconds, maximum in limits:
            bucket = now // seconds
            counter = (f"{scope}/{seconds}", identity, bucket)
            conn.execute("INSERT INTO request_limits VALUES(?,?,?,1,?) ON CONFLICT(scope,identity,bucket) DO UPDATE SET hits=hits+1",
                         (*counter, (bucket + 1) * seconds))
            hits = conn.execute("SELECT hits FROM request_limits WHERE scope=? AND identity=? AND bucket=?", counter).fetchone()[0]
            if hits > maximum:
                conn.commit()
                return False
        conn.commit()
        return True
    finally:
        conn.close()


@app.before_request
def check_request():
    if request.endpoint in ("static", "health"):
        return
    if request.method in {"POST", "PUT", "DELETE"} and request.headers.get("X-Campus-Request") != "1":
        return jsonify(message="Please reload the page and try again."), 403
    if "user_id" in session:
        conn = get_db()
        token = session.get("login_token", "")
        user = conn.execute("""SELECT u.username,u.is_admin,u.is_blocked,u.auth_version,u.avatar
            FROM users u JOIN login_sessions l ON l.user_id=u.id
            WHERE u.id=? AND l.token_hash=? AND l.expires>? AND l.auth_version=u.auth_version""",
            (session["user_id"], hashlib.sha256(token.encode()).hexdigest(), int(time.time()))).fetchone()
        conn.close()
        if not user or user["is_blocked"] or session.get("auth_version") != user["auth_version"]:
            session.clear()
        else:
            for key, value in (("has_avatar", bool(user["avatar"])), ("username", user["username"]), ("is_admin", bool(user["is_admin"]))):
                if session.get(key) != value:
                    session[key] = value
    limits = {"login": [(60, 15)], "register": [(3600, 10)], "submit_contact": [(3600, 12)]}
    if request.method == "POST" and request.endpoint in limits:
        if not allow_request(request.endpoint, request.remote_addr, limits[request.endpoint]):
            return jsonify(status="error", message="Too many requests. Please try again later."), 429


@app.after_request
def response_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    if session or request.path.startswith("/uploads/"):
        response.headers["Cache-Control"] = "private, no-store"
    return response


# ---------- Decorators (API-aware) ----------
def _wants_json():
    return request.path.startswith("/api/") or request.is_json or \
           request.headers.get("Accept", "").startswith("application/json")


def login_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if "user_id" not in session:
            if _wants_json():
                return jsonify({"status": "error", "message": "Login required"}), 401
            return redirect(url_for("login"))
        return fn(*a, **kw)
    return wrapper


def admin_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if "user_id" not in session:
            if _wants_json():
                return jsonify({"status": "error", "message": "Login required"}), 401
            return redirect(url_for("login"))
        conn = get_db()
        u = conn.execute("SELECT is_admin FROM users WHERE id=?", (session["user_id"],)).fetchone()
        conn.close()
        if not u or not u["is_admin"]:
            if _wants_json():
                return jsonify({"status": "error", "message": "Admin required"}), 403
            flash("Admin access required.", "error")
            return redirect(url_for("home"))
        return fn(*a, **kw)
    return wrapper


# ---------- Error handlers ----------
@app.errorhandler(413)
def upload_too_large(e):
    return jsonify(message="This file is too large. Please choose a file under 32 MB."), 413


@app.errorhandler(404)
def _404(e):
    if _wants_json():
        return jsonify({"status": "error", "message": "Not found"}), 404
    return ("Not found", 404)


@app.errorhandler(500)
def _500(e):
    if _wants_json():
        return jsonify({"status": "error", "message": "Server error"}), 500
    return ("Server error", 500)


# ---------- Auth ----------
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        username = (data.get("username") or "").strip()
        password = (data.get("password") or "").strip()
        conn = get_db()
        user = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        conn.close()
        if user:
            if user["is_blocked"]:
                return jsonify({"status": "error", "message": "Your account is blocked."})
            if check_password_hash(user["password"], password):
                # Separate, revocable login token for each browser; store only its hash.
                token = secrets.token_urlsafe(32)
                conn = get_db()
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("DELETE FROM login_sessions WHERE expires<=?", (int(time.time()),))
                if session.get("login_token"):
                    conn.execute("DELETE FROM login_sessions WHERE token_hash=?", (hashlib.sha256(session["login_token"].encode()).hexdigest(),))
                conn.execute("INSERT INTO login_sessions VALUES(?,?,?,?)", (hashlib.sha256(token.encode()).hexdigest(), user["id"], user["auth_version"], int(time.time())+7*86400))
                conn.commit()
                conn.close()
                session.clear()
                session.permanent = True
                session["login_token"] = token
                session["user_id"] = user["id"]
                session["auth_version"] = user["auth_version"]
                session["username"] = user["username"]
                session["is_admin"] = bool(user["is_admin"])
                return jsonify({"status": "success", "message": "Login successful!"})
        return jsonify({"status": "error", "message": "Invalid username or password."})
    return render_template("login.html")


@app.route("/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip()
    password = (data.get("password") or "").strip()
    if len(username) < 3 or len(username) > 30:
        return jsonify({"status": "error", "message": "Username must be 3–30 chars."})
    if not re.match(r"^[A-Za-z0-9_.-]+$", username):
        return jsonify({"status": "error", "message": "Only letters, digits, _ . - allowed."})
    if len(password) < 6:
        return jsonify({"status": "error", "message": "Password too short."})
    if not any(ch.isdigit() for ch in password):
        return jsonify({"status": "error", "message": "Need a number."})
    if not any(ch.isupper() for ch in password):
        return jsonify({"status": "error", "message": "Need an uppercase letter."})
    try:
        conn = get_db()
        conn.execute("INSERT INTO users (username, password) VALUES (?,?)",
                     (username, generate_password_hash(password)))
        conn.commit()
        conn.close()
        return jsonify({"status": "success", "message": "Account created! Please login."})
    except sqlite3.IntegrityError:
        return jsonify({"status": "error", "message": "Username already exists."})


@app.post("/logout")
def logout():
    if session.get("login_token"):
        conn = get_db()
        conn.execute("DELETE FROM login_sessions WHERE token_hash=?", (hashlib.sha256(session["login_token"].encode()).hexdigest(),))
        conn.commit()
        conn.close()
    session.clear()
    return redirect(url_for("login"))


# ---------- Pages ----------
@app.route("/")
@login_required
def home():
    conn = get_db()
    row = conn.execute("SELECT value FROM settings WHERE key='exam_date'").fetchone()
    personal = conn.execute("SELECT exam_date FROM users WHERE id=?", (session["user_id"],)).fetchone()[0]
    exam_date_str = personal or (row["value"] if row else "")
    try:
        days_left = (datetime.strptime(exam_date_str, "%Y-%m-%d").date() - datetime.now(timezone(timedelta(hours=8))).date()).days
    except Exception:
        days_left = -1
    notices = conn.execute("SELECT * FROM notices ORDER BY id DESC LIMIT 10").fetchall()
    top_calendar = conn.execute("SELECT date, event, event_cn FROM calendar_events ORDER BY id LIMIT 5").fetchall()
    recent_lf = conn.execute("SELECT id, title, status FROM lost_found ORDER BY id DESC LIMIT 3").fetchall()
    unread = conn.execute("SELECT COUNT(*) FROM user_messages WHERE receiver_id=? AND is_read=0",
                          (session["user_id"],)).fetchone()[0]
    conn.close()
    return render_template("index.html", ai_enabled=client is not None, username=session["username"],
                           is_admin=session.get("is_admin", False), uni=UNIVERSITY_INFO,
                           notices=[dict(n) for n in notices],
                           calendar=[dict(c) for c in top_calendar],
                           recent_lf=[dict(l) for l in recent_lf],
                           my_exam_date=personal or "", exam_days=days_left if days_left >= 0 else None, unread_count=unread)


@app.route("/calendar")
def calendar_page():
    conn = get_db()
    events = conn.execute("SELECT * FROM calendar_events ORDER BY id").fetchall()
    conn.close()
    return render_template("calendar.html", uni=UNIVERSITY_INFO, current_month=datetime.now().strftime("%Y-%m"), events=[dict(e) for e in events])


@app.route("/lost-found")
def lost_found_page():
    conn = get_db()
    items = conn.execute("SELECT * FROM lost_found ORDER BY id DESC").fetchall()
    conn.close()
    return render_template("lost_found.html", uni=UNIVERSITY_INFO, items=[dict(i) for i in items],
                           username=session.get("username"), user_id=session.get("user_id"))


@app.route("/contact")
def contact():
    conn = get_db()
    emergency = conn.execute("SELECT * FROM emergency_contacts").fetchall()
    conn.close()
    return render_template("contact.html", uni=UNIVERSITY_INFO, emergency=[dict(e) for e in emergency])


@app.route("/about")
def about(): return render_template("about.html", uni=UNIVERSITY_INFO)


@app.route("/studenthub")
def studenthub(): return render_template("studenthub.html", uni=UNIVERSITY_INFO)


@app.route("/notice")
def notice(): return render_template("notice.html", uni=UNIVERSITY_INFO)


@app.route("/services")
def services():
    conn = get_db()
    news = conn.execute("SELECT * FROM notices ORDER BY id DESC LIMIT 5").fetchall()
    conn.close()
    return render_template("services.html", uni=UNIVERSITY_INFO, news=news)


@app.route("/messages")
@login_required
def messages_page():
    conn = get_db()
    users = conn.execute("""WITH visible AS (
        SELECT m.*,CASE WHEN sender_id=:uid THEN receiver_id ELSE sender_id END AS peer
        FROM user_messages m WHERE (sender_id=:uid OR receiver_id=:uid)
        AND m.id>COALESCE((SELECT hidden_until FROM dm_preferences p WHERE p.owner=:uid AND p.peer=CASE WHEN m.sender_id=:uid THEN m.receiver_id ELSE m.sender_id END),0)
    ) SELECT u.id,u.username,u.avatar,p.blocked,
        (SELECT content FROM visible WHERE peer=u.id ORDER BY id DESC LIMIT 1) AS preview
        FROM users u LEFT JOIN dm_preferences p ON p.owner=:uid AND p.peer=u.id
        WHERE u.id!=:uid AND u.is_blocked=0
        ORDER BY (SELECT max(id) FROM visible WHERE peer=u.id) DESC,u.username""",{"uid":session["user_id"]}).fetchall()
    chat_with_user = None
    cw = request.args.get("chat_with")
    if cw:
        try:
            cw_int = int(cw)
            chat_with_user = conn.execute("SELECT id, username FROM users WHERE id=?", (cw_int,)).fetchone()
        except (TypeError, ValueError):
            pass
    conn.close()
    return render_template("messages.html", uni=UNIVERSITY_INFO,
                           users=[dict(u) for u in users], username=session.get("username"),
                           chat_with_user=dict(chat_with_user) if chat_with_user else None)


# ---------- Public APIs ----------
@app.route("/api/live_notices")
def live_notices():
    conn = get_db()
    rows = conn.execute("SELECT id, title, title_cn, link, date, description, description_cn FROM notices ORDER BY date DESC, id DESC").fetchall()
    conn.close()
    return jsonify({"notices": [dict(r) for r in rows]})


# ---------- Uploads ----------
@app.get("/uploads/<filename>")
@login_required
def uploaded_file(filename):
    return media_storage.serve(PRIVATE_IMAGES / str(session["user_id"]) / filename, "image/jpeg")


def decode_image(stream):
    image = Image.open(stream)
    if image.format not in {"JPEG", "PNG", "GIF", "WEBP"} or image.width * image.height > 50000000:
        raise ValueError("Unsupported image")
    image.load()
    return ImageOps.exif_transpose(image).convert("RGB")


def save_photo(directory, url_prefix):
    if not allow_request("photo-upload", session["user_id"], [(86400, 25)]):
        return jsonify(message="Daily image limit reached."), 429
    file = request.files.get("file")
    if not file:
        return jsonify(message="Choose an image."), 400
    try:
        image = decode_image(file.stream)
    except (ValueError, OSError, Image.DecompressionBombError):
        return jsonify(message="Could not open this photo. Try a JPG, PNG, GIF or WebP image under 50 megapixels."), 400
    image.thumbnail((1800, 1800))
    directory.mkdir(parents=True, exist_ok=True)
    name = f"{session['user_id']}-{uuid.uuid4().hex}.jpg"
    try:
        buf = io.BytesIO()
        image.save(buf, "JPEG", quality=86)
        media_storage.write(directory / name, buf.getvalue(), "image/jpeg")
    except OSError:
        return jsonify(message="Could not save your photo. Please try again."), 500
    return jsonify(status="success", image_path=f"{url_prefix}/{name}")


@app.post("/api/upload_image")
@login_required
def user_upload_image():
    return save_photo(PRIVATE_IMAGES / str(session["user_id"]), "/uploads")


@app.get("/media/lost-found/<filename>")
def lost_found_image(filename):
    conn = get_db()
    published = conn.execute("SELECT 1 FROM lost_found WHERE image_path=? LIMIT 1", (f"/media/lost-found/{filename}",)).fetchone()
    conn.close()
    if not published:
        return "", 404
    return media_storage.serve(PUBLIC_IMAGES / filename, "image/jpeg")


@app.route("/api/lost_found", methods=["GET"])
def get_lost_found():
    conn = get_db()
    rows = conn.execute("SELECT id, user_id, title, description, status, date, contact, image_path, created_at FROM lost_found ORDER BY date DESC, id DESC").fetchall()
    conn.close()
    return jsonify({"items": [dict(r) for r in rows]})


@app.route("/api/lost_found", methods=["POST"])
@login_required
def add_lost_found():
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()[:100]
    desc = (data.get("description") or "").strip()[:500]
    status = data.get("status", "Lost")
    date = (data.get("date") or "").strip()
    contact = (data.get("contact") or "").strip()[:100]
    image_path = (data.get("image_path") or "").strip()
    user_id = session["user_id"]
    if image_path:
        if not re.fullmatch(rf"/media/lost-found/{user_id}-[0-9a-f]{{32}}\.jpg", image_path):
            return jsonify(message="Invalid uploaded image."), 400
        try:
            if not media_storage.exists(PUBLIC_IMAGES / Path(image_path).name):
                return jsonify(message="Invalid uploaded image."), 400
        except OSError:
            return jsonify(message="Media storage temporarily unavailable."), 503
    if not title or not date:
        return jsonify({"status": "error", "message": "Title and date required"}), 400
    if status not in ("Lost", "Found"):
        return jsonify({"status": "error", "message": "Invalid status"}), 400
    conn = get_db()
    conn.execute("INSERT INTO lost_found (user_id, title, description, status, date, contact, image_path) VALUES (?,?,?,?,?,?,?)",
                 (user_id, title, desc, status, date, contact, image_path))
    conn.commit()
    conn.close()
    return jsonify({"status": "success"})


@app.route("/api/lost_found/<int:item_id>", methods=["DELETE"])
@login_required
def delete_my_lost_found(item_id):
    conn = get_db()
    item = conn.execute("SELECT user_id FROM lost_found WHERE id=?", (item_id,)).fetchone()
    is_admin = session.get("is_admin", False)

    # FIX: Admin can delete any post, user can delete own post
    if not item or (item["user_id"] != session["user_id"] and not is_admin):
        conn.close()
        return jsonify({"status": "error"}), 403

    conn.execute("DELETE FROM lost_found WHERE id=?", (item_id,))
    conn.commit()
    conn.close()
    return jsonify({"status": "success"})


@app.route("/api/lost_found/<int:item_id>", methods=["PUT"])
@login_required
def update_my_lost_found(item_id):
    data = request.get_json(silent=True) or {}
    conn = get_db()
    item = conn.execute("SELECT user_id FROM lost_found WHERE id=?", (item_id,)).fetchone()
    if not item or item["user_id"] != session["user_id"]:
        conn.close()
        return jsonify({"status": "error"}), 403
    conn.execute("UPDATE lost_found SET title=?, description=?, contact=? WHERE id=?",
                 ((data.get("title") or "").strip()[:100],
                  (data.get("description") or "").strip()[:500],
                  (data.get("contact") or "").strip()[:100], item_id))
    conn.commit()
    conn.close()
    return jsonify({"status": "success"})


@app.route("/api/upload_lost_found_image", methods=["POST"])
@login_required
def upload_lost_found_image():
    return save_photo(PUBLIC_IMAGES, "/media/lost-found")


# ---------- Profile ----------
@app.route("/api/update_exam_date", methods=["POST"])
@login_required
def update_exam_date():
    data = request.get_json(silent=True) or {}
    date = (data.get("date") or "").strip()
    try:
        datetime.strptime(date, "%Y-%m-%d")
    except Exception:
        return jsonify({"status": "error", "message": "Invalid date"}), 400
    conn = get_db()
    conn.execute("UPDATE users SET exam_date=? WHERE id=?", (date,session["user_id"]))
    conn.commit()
    conn.close()
    return jsonify({"status": "success"})


@app.route("/api/update_profile", methods=["POST"])
@login_required
def update_profile():
    data = request.get_json(silent=True) or {}
    new_username = (data.get("username") or "").strip()
    if not (3 <= len(new_username) <= 30):
        return jsonify({"status": "error", "message": "Username 3–30 chars"}), 400
    if not re.match(r"^[A-Za-z0-9_.-]+$", new_username):
        return jsonify({"status": "error", "message": "Invalid characters"}), 400
    try:
        conn = get_db()
        conn.execute("UPDATE users SET username=? WHERE id=?", (new_username, session["user_id"]))
        conn.commit()
        conn.close()
    except sqlite3.IntegrityError:
        return jsonify({"status": "error", "message": "Username taken"}), 409
    session["username"] = new_username
    return jsonify({"status": "success"})


@app.route("/api/change_password", methods=["POST"])
@login_required
def change_password():
    data = request.get_json(silent=True) or {}
    old_pass = data.get("old_password") or ""
    new_pass = data.get("new_password") or ""
    if len(new_pass) < 6 or not any(c.isdigit() for c in new_pass) or not any(c.isupper() for c in new_pass):
        return jsonify({"status": "error", "message": "New password too weak"}), 400
    conn = get_db()
    user = conn.execute("SELECT password FROM users WHERE id=?", (session["user_id"],)).fetchone()
    if not user:
        conn.close()
        return jsonify({"status": "error", "message": "User not found"}), 404
    if not check_password_hash(user["password"], old_pass):
        conn.close()
        return jsonify({"status": "error", "message": "Old password incorrect"}), 400
    conn.execute("UPDATE users SET password=?, auth_version=auth_version+1 WHERE id=?",
                 (generate_password_hash(new_pass), session["user_id"]))
    new_version = session["auth_version"] + 1
    conn.execute("UPDATE login_sessions SET auth_version=? WHERE user_id=? AND token_hash=?", (new_version, session["user_id"], hashlib.sha256(session["login_token"].encode()).hexdigest()))
    conn.execute("DELETE FROM login_sessions WHERE user_id=? AND auth_version<>?", (session["user_id"], new_version))
    conn.commit()
    session["auth_version"] = new_version
    conn.close()
    return jsonify({"status": "success"})


# ---------- Direct messages ----------
@app.route("/api/send_message", methods=["POST"])
@login_required
def send_message():
    data = request.get_json(silent=True) or {}
    rid = data.get("receiver_id")
    content = (data.get("content") or "").strip()

    # FIX: Removed the check that blocked Admin from replying
    if not rid or not content:
        return jsonify({"status": "error", "message": "Invalid payload"}), 400

    conn = get_db()
    conn.execute("BEGIN IMMEDIATE")
    if conn.execute("SELECT 1 FROM dm_preferences WHERE blocked=1 AND ((owner=? AND peer=?) OR (owner=? AND peer=?))",(rid,session["user_id"],session["user_id"],rid)).fetchone():
        conn.close()
        return jsonify(message="Messaging is blocked for this conversation. / 此会话已屏蔽。"),403
    if len(content) > 4000 or not conn.execute("SELECT id FROM users WHERE id=? AND is_blocked=0", (rid,)).fetchone():
        conn.close()
        return jsonify(message="Invalid recipient or message too long."), 400
    conn.execute("INSERT INTO user_messages (sender_id, receiver_id, content) VALUES (?,?,?)",
                 (session["user_id"], rid, content))
    conn.commit()
    conn.close()
    return jsonify({"status": "success"})


@app.route("/api/get_messages/<int:other_id>", methods=["GET"])
@login_required
def get_messages(other_id):
    conn = get_db()
    uid = session["user_id"]
    conn.execute("UPDATE user_messages SET is_read=1 WHERE sender_id=? AND receiver_id=?", (other_id, uid))
    conn.commit()
    rows = conn.execute(
        "SELECT id, sender_id, receiver_id, content, is_read, created_at, media_type "
        "FROM user_messages WHERE ((sender_id=? AND receiver_id=?) OR (sender_id=? AND receiver_id=?)) AND id>COALESCE((SELECT hidden_until FROM dm_preferences WHERE owner=? AND peer=?),0) "
        "ORDER BY id DESC LIMIT 200",
        (uid, other_id, other_id, uid,uid,other_id)).fetchall()
    conn.close()
    return jsonify({"messages": [dict(m) for m in reversed(rows)]})


@app.post("/api/message_media")
@login_required
def send_message_media():
    uid = session["user_id"]
    try:
        rid = int(request.form.get("receiver_id", ""))
    except (TypeError, ValueError):
        return jsonify(message="Choose a recipient."), 400
    kind = request.form.get("kind")
    file = request.files.get("file")
    if rid == uid or not file or kind not in ("image", "voice"):
        return jsonify(message="Choose an image or voice recording."), 400
    if not allow_request("message-media", uid, [(60, 12), (86400, 100)]):
        return jsonify(message="Attachment limit reached. Try again later."), 429
    try:
        if kind == "image":
            image = decode_image(file.stream)
            image.thumbnail((1800, 1800))
            buf = io.BytesIO()
            image.save(buf, "JPEG", quality=86)
            raw, ext = buf.getvalue(), ".jpg"
        else:
            raw = file.stream.read(12 * 1024 * 1024 + 1)
            if not raw or len(raw) > 12 * 1024 * 1024:
                raise ValueError("Invalid recording")
            if raw.startswith(b"\x1a\x45\xdf\xa3"): ext = ".webm"
            elif raw.startswith(b"OggS"): ext = ".ogg"
            elif raw[4:8] == b"ftyp": ext = ".m4a"
            else: raise ValueError("Invalid recording")
    except (ValueError, OSError, Image.DecompressionBombError):
        return jsonify(message="Cannot read this attachment. Please try another file."), 400
    name = uuid.uuid4().hex + ext
    dest = DM_MEDIA / name
    mime = {".jpg":"image/jpeg", ".webm":"audio/webm", ".ogg":"audio/ogg", ".m4a":"audio/mp4"}[ext]
    conn = get_db()
    def permitted():
        if not conn.execute("SELECT 1 FROM users WHERE id=? AND is_blocked=0", (rid,)).fetchone():
            return 404
        if conn.execute("SELECT 1 FROM dm_preferences WHERE blocked=1 AND ((owner=? AND peer=?) OR (owner=? AND peer=?))", (rid,uid,uid,rid)).fetchone():
            return 403
        return None
    try:
        status = permitted()
        if status: return jsonify(message="Recipient unavailable or conversation blocked."), status
        # Do not keep a remote database write transaction open during an upload.
        media_storage.write(dest, raw, mime)
        conn.execute("BEGIN IMMEDIATE")
        status = permitted()
        if status:
            conn.rollback()
            try: media_storage.remove(dest)
            except OSError: pass
            return jsonify(message="Recipient unavailable or conversation blocked."), status
        cur = conn.execute("INSERT INTO user_messages(sender_id,receiver_id,content,media_type,media_file) VALUES(?,?,?,?,?)", (uid,rid,"Photo" if kind=="image" else "Voice message",kind,name))
        conn.commit()
        return jsonify(status="success", id=cur.lastrowid)
    except (OSError, sqlite3.Error):
        # Do not delete the object if the remote COMMIT outcome is uncertain.
        return jsonify(message="Could not confirm attachment was saved. Refresh before retrying."), 500
    finally:
        conn.close()


@app.get("/media/message/<int:mid>")
@login_required
def message_media(mid):
    uid = session["user_id"]
    conn = get_db()
    row = conn.execute("SELECT media_file,media_type FROM user_messages WHERE id=? AND (sender_id=? OR receiver_id=?)", (mid,uid,uid)).fetchone()
    conn.close()
    if not row or not row["media_file"]:
        return "", 404
    ext = Path(row["media_file"]).suffix
    mime = {".jpg":"image/jpeg", ".webm":"audio/webm", ".ogg":"audio/ogg", ".m4a":"audio/mp4"}.get(ext)
    if not mime: return "", 404
    return media_storage.serve(DM_MEDIA / row["media_file"], mime)


# ---------- Admin ----------
@app.route("/admin")
@admin_required
def admin():
    conn = get_db()
    totals = {
        "users": conn.execute("SELECT COUNT(*) FROM users").fetchone()[0],
        "sessions": conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],
        "messages": conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0],
        "faqs": conn.execute("SELECT COUNT(*) FROM faqs").fetchone()[0],
    }
    notices = conn.execute("SELECT * FROM notices ORDER BY id DESC").fetchall()
    calendar = conn.execute("SELECT * FROM calendar_events ORDER BY id").fetchall()
    emergency = conn.execute("SELECT * FROM emergency_contacts").fetchall()
    users_list = conn.execute("SELECT id, username, is_admin, is_blocked, created_at FROM users").fetchall()
    daily = conn.execute(
        "SELECT DATE(timestamp) AS d, COUNT(*) AS cnt FROM messages "
        "WHERE timestamp >= date('now','-14 days') GROUP BY d ORDER BY d").fetchall()
    inbox = conn.execute("SELECT c.*,u.username AS account FROM contact_messages c LEFT JOIN users u ON c.owner_id=u.id ORDER BY COALESCE(c.updated_at,c.created_at) DESC,c.id DESC LIMIT 8").fetchall()
    row = conn.execute("SELECT value FROM settings WHERE key='exam_date'").fetchone()
    exam_date_val = row["value"] if row else ""
    conn.close()
    return render_template("admin.html", uni=UNIVERSITY_INFO,
                           inbox=inbox, daily=daily, total_users=totals["users"], total_sessions=totals["sessions"],
                           total_messages=totals["messages"], total_faqs=totals["faqs"],
                           notices=notices, calendar=calendar, emergency=emergency,
                           users_list=users_list,
                           exam_date_val=exam_date_val)


@app.route("/admin/add/<kind>", methods=["POST"])
@admin_required
def admin_add(kind):
    data = request.get_json(silent=True) or {}
    conn = get_db()
    try:
        if kind == "notice":
            if not (data.get("title") or "").strip() or not (data.get("date") or "").strip():
                return jsonify({"status": "error", "message": "Title and date required"}), 400
            link = (data.get("link") or "#").strip()
            if link != "#" and (urlsplit(link).scheme not in {"https", "http"} or not urlsplit(link).netloc):
                return jsonify(message="Use a complete https:// or http:// notice URL."), 400
            conn.execute("INSERT INTO notices (title, title_cn, link, date, description, description_cn) VALUES (?,?,?,?,?,?)",
                         (data["title"].strip(), (data.get("title_cn") or "").strip(),
                          (data.get("link") or "#").strip(), data["date"].strip(), (data.get("description") or "").strip()[:10000], (data.get("description_cn") or "").strip()[:10000]))
        elif kind == "calendar":
            conn.execute("INSERT INTO calendar_events (semester, event, event_cn, date, description, description_cn) VALUES (?,?,?,?,?,?)",
                         (data.get("semester", "1"), data.get("event", ""), data.get("event_cn", ""),
                          data.get("date", ""), data.get("description", ""), data.get("description_cn", "")))
        elif kind == "emergency":
            conn.execute("INSERT INTO emergency_contacts (name, number, icon) VALUES (?,?,?)",
                         (data.get("name", ""), data.get("number", ""), data.get("icon", "📞")))
        elif kind == "exam_date":
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('exam_date', ?)",
                         (data.get("date", ""),))
        else:
            return jsonify({"status": "error", "message": f"Unknown kind: {kind}"}), 400
        conn.commit()
        return jsonify({"status": "success"})
    except Exception as e:
        return jsonify(message="Unable to save. Please try again."), 500
    finally:
        conn.close()


@app.route("/admin/delete/<kind>/<int:item_id>", methods=["DELETE"])
@admin_required
def admin_delete(kind, item_id):
    table = {"notice": "notices", "calendar": "calendar_events",
             "emergency": "emergency_contacts", "lost_found": "lost_found",
             "user": "users"}.get(kind)
    if not table:
        return jsonify({"status": "error", "message": f"Unknown kind: {kind}"}), 400
    if kind == "user" and item_id == session["user_id"]:
        return jsonify({"status": "error", "message": "Cannot delete yourself"}), 400
    conn = get_db()
    if kind == "user":
        conn.execute("BEGIN IMMEDIATE")
        protected = conn.execute("SELECT value FROM settings WHERE key='bootstrap_admin_id'").fetchone()
        if protected and int(protected[0]) == item_id:
            conn.close()
            return jsonify(message="Cannot delete the deployment administrator."), 403
        conn.execute("DELETE FROM messages WHERE session_id IN (SELECT id FROM sessions WHERE user_id=?)", (item_id,))
        conn.execute("DELETE FROM sessions WHERE user_id=?", (item_id,))
        conn.execute("DELETE FROM login_sessions WHERE user_id=?", (item_id,))
        conn.execute("DELETE FROM user_messages WHERE sender_id=? OR receiver_id=?", (item_id, item_id))
        conn.execute("DELETE FROM lost_found WHERE user_id=?", (item_id,))
    conn.execute(f"DELETE FROM {table} WHERE id=?", (item_id,))
    conn.commit()
    conn.close()
    return jsonify({"status": "success"})


@app.route("/admin/toggle_block/<int:user_id>", methods=["POST"])
@admin_required
def toggle_block(user_id):
    if user_id == session["user_id"]:
        return jsonify({"status": "error"}), 400
    conn = get_db()
    conn.execute("BEGIN IMMEDIATE")
    protected = conn.execute("SELECT value FROM settings WHERE key='bootstrap_admin_id'").fetchone()
    if protected and int(protected[0]) == user_id:
        conn.close()
        return jsonify(message="Cannot block the deployment administrator."), 403
    u = conn.execute("SELECT is_blocked FROM users WHERE id=?", (user_id,)).fetchone()
    if u:
        conn.execute("UPDATE users SET is_blocked=?, auth_version=auth_version+1 WHERE id=?",
                     (0 if u["is_blocked"] else 1, user_id))
        conn.commit()
    conn.close()
    return jsonify({"status": "success"})


# ---------- Admin FAQ CRUD (with cache bust) ----------
@app.route("/admin/api/faqs", methods=["GET"])
@admin_required
def admin_get_faqs():
    conn = get_db()
    rows = conn.execute("SELECT * FROM faqs ORDER BY id DESC").fetchall()
    conn.close()
    return jsonify({"faqs": [dict(r) for r in rows]})


@app.route("/admin/api/faqs", methods=["POST"])
@admin_required
def admin_add_faq():
    data = request.get_json(silent=True) or {}
    if not (data.get("question") or "").strip() or not (data.get("answer") or "").strip():
        return jsonify({"status": "error", "message": "Question and answer required"}), 400
    conn = get_db()
    cur = conn.execute("INSERT INTO faqs (category, category_cn, question, question_cn, answer, answer_cn, keywords) VALUES (?,?,?,?,?,?,?)",
                 (data.get("category", "General"), data.get("category_cn", ""),
                  data["question"].strip(), data.get("question_cn", ""),
                  data["answer"].strip(), data.get("answer_cn", ""),
                  data.get("keywords", "")))
    conn.commit()
    new_id = cur.lastrowid
    conn.close()
    bust_faq_cache()
    return jsonify({"status": "success", "id": new_id})


@app.route("/admin/api/faqs/<int:faq_id>", methods=["PUT"])
@admin_required
def admin_update_faq(faq_id):
    data = request.get_json(silent=True) or {}
    conn = get_db()
    conn.execute("UPDATE faqs SET category=?, category_cn=?, question=?, question_cn=?, answer=?, answer_cn=?, keywords=? WHERE id=?",
                 (data.get("category", "General"), data.get("category_cn", ""),
                  data.get("question", ""), data.get("question_cn", ""),
                  data.get("answer", ""), data.get("answer_cn", ""),
                  data.get("keywords", ""), faq_id))
    conn.commit()
    conn.close()
    bust_faq_cache()
    return jsonify({"status": "success"})


@app.route("/admin/api/faqs/<int:faq_id>", methods=["DELETE"])
@admin_required
def admin_delete_faq(faq_id):
    conn = get_db()
    conn.execute("DELETE FROM faqs WHERE id=?", (faq_id,))
    conn.commit()
    conn.close()
    bust_faq_cache()
    return jsonify({"status": "success"})


# ---------- Chat ----------
@app.route("/api/chat", methods=["POST"])
@login_required
def chat():
    data = request.get_json(silent=True) or {}
    user_text = (data.get("message") or "").strip()[:4000]
    session_id = data.get("session_id")
    user_id = session["user_id"]
    if not user_text:
        return jsonify({"reply": "Please type a question.", "tools": []})

    if session_id is not None:
        try:
            session_id = int(session_id)
        except (TypeError, ValueError):
            return jsonify({"reply": "Invalid session id.", "tools": ["error"]}), 400

    if not allow_request("chat", user_id, [(60, 6), (86400, 50)]) or (client and not allow_request("paid-chat", "site", [(86400, int(os.getenv("AI_DAILY_SITE_LIMIT", "300")))])):
        return jsonify(reply="Chat limit reached. Please try later. / 已达到聊天次数限制。", tools=["limit"]), 429

    conn = get_db()
    if session_id:
        own = conn.execute("SELECT user_id FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not own or own["user_id"] != user_id:
            conn.close()
            return jsonify({"reply": "Invalid session.", "tools": ["error"]}), 403
    else:
        title = user_text[:40] + ("..." if len(user_text) > 40 else "")
        cur = conn.execute("INSERT INTO sessions (user_id, title) VALUES (?,?)", (user_id, title))
        session_id = cur.lastrowid
        conn.commit()

    previous = conn.execute("SELECT role,content FROM messages WHERE session_id=? ORDER BY id DESC LIMIT 20", (session_id,)).fetchall()
    conn.execute("INSERT INTO messages (session_id, role, content) VALUES (?, 'user', ?)",
                 (session_id, user_text))
    conn.commit()
    conn.close()

    try:
        result = run_agent(user_text, [dict(row) for row in reversed(previous)])
    except Exception as e:
        result = {"reply": "Chat unavailable. Please try again.", "tools": ["error"]}

    if not user_text.startswith(("User's instruction:", "Document text:")) and "llm.error" not in result.get("tools",[]):
        suggestions = related_questions(user_text)
        if suggestions:
            heading = "相关问题" if re.search(r"[\u4e00-\u9fff]",suggestions[0]) else "Related questions"
            result["reply"] += "\n\n"+heading+"\n"+"\n".join("• "+q for q in suggestions)

    conn = get_db()
    conn.execute("INSERT INTO messages (session_id, role, content, tools) VALUES (?, 'assistant', ?, ?)",
                 (session_id, result.get("reply", ""), ",".join(result.get("tools") or [])))
    conn.execute("UPDATE sessions SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (session_id,))
    conn.commit()
    conn.close()

    result["ai_used"] = bool(result.get("ai_used", False))
    result["ai_status"] = "deepseek" if result["ai_used"] else ("unavailable" if any(t in ("llm.error", "error") for t in result.get("tools", [])) else "faq")
    result["session_id"] = session_id
    return jsonify(result)


@app.route("/api/sessions")
@login_required
def list_sessions():
    conn = get_db()
    rows = conn.execute("SELECT id, title, is_pinned, updated_at FROM sessions WHERE user_id=? "
                        "ORDER BY is_pinned DESC, updated_at DESC LIMIT 100",
                        (session["user_id"],)).fetchall()
    conn.close()
    return jsonify({"sessions": [dict(r) for r in rows]})


@app.route("/api/session/<int:sid>")
@login_required
def get_session(sid):
    conn = get_db()
    own = conn.execute("SELECT user_id FROM sessions WHERE id=?", (sid,)).fetchone()
    if not own or own["user_id"] != session["user_id"]:
        conn.close()
        return jsonify({"error": "Invalid session"}), 403
    msgs = conn.execute("SELECT role, content FROM messages WHERE session_id=? ORDER BY id ASC LIMIT 500",
                        (sid,)).fetchall()
    conn.close()
    return jsonify({"messages": [dict(m) for m in msgs]})


@app.route("/api/session/delete/<int:sid>", methods=["DELETE"])
@login_required
def delete_session(sid):
    conn = get_db()
    own = conn.execute("SELECT user_id FROM sessions WHERE id=?", (sid,)).fetchone()
    if not own or own["user_id"] != session["user_id"]:
        conn.close()
        return jsonify({"status": "error"}), 403
    conn.execute("DELETE FROM messages WHERE session_id=?", (sid,))
    conn.execute("DELETE FROM sessions WHERE id=?", (sid,))
    conn.commit()
    conn.close()
    return jsonify({"status": "success"})


# ---------- File readers ----------
@app.route("/api/read_image", methods=["POST"])
@login_required
def handle_image():
    if "file" not in request.files:
        return jsonify({"error": "No file"}), 400
    file = request.files["file"]
    try:
        import pytesseract
        from PIL import Image
        if os.name == "nt":
            for p in (r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                      r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"):
                if os.path.exists(p):
                    pytesseract.pytesseract.tesseract_cmd = p
                    break
        img = decode_image(file.stream)
        text = pytesseract.image_to_string(img, timeout=15, lang=os.getenv("OCR_LANG", "eng")).strip()[:3000]
        return jsonify({"text": text})
    except Exception as e:
        return jsonify(error="Could not read the image. Check the image and OCR installation."), 422


@app.route("/api/read_pdf", methods=["POST"])
@login_required
def handle_pdf():
    if "file" not in request.files:
        return jsonify({"error": "No file uploaded"}), 400
    file = request.files["file"]
    name = (file.filename or "").lower()
    try:
        if name.endswith(".pdf"):
            import pypdf
            reader = pypdf.PdfReader(io.BytesIO(file.read()))
            text = "".join((p.extract_text() or "") + "\n" for p in reader.pages[:20])[:4000]
            return jsonify({"text": text})
        elif name.endswith(".docx"):
            import docx
            document_data = io.BytesIO(file.read())
            with zipfile.ZipFile(document_data) as archive:
                if sum(member.file_size for member in archive.infolist()) > 20 * 1024 * 1024:
                    return jsonify(error="Document too large after decompression."), 413
            document_data.seek(0)
            doc = docx.Document(document_data)
            text = "\n".join(p.text for p in doc.paragraphs)[:4000]
            return jsonify({"text": text})
        elif name.endswith(".txt"):
            return jsonify({"text": file.read().decode("utf-8", errors="ignore")[:4000]})
        return jsonify({"error": "Unsupported format (use .pdf / .docx / .txt)"})
    except Exception as e:
        return jsonify(error="Could not read the document."), 422


# ---------- Contact form ----------
@app.route("/api/contact", methods=["POST"])
def submit_contact():
    data = request.get_json(silent=True) or {}
    name = session.get("username") or (data.get("name") or "").strip()[:100]
    email = (data.get("email") or "").strip()[:150]
    subject = (data.get("subject") or "").strip()[:200]
    message = (data.get("message") or "").strip()[:5000]
    if not name or not email or not message:
        return jsonify({"status": "error", "message": "Missing fields"}), 400
    if "@" not in email or "." not in email.split("@")[-1]:
        return jsonify({"status": "error", "message": "Invalid email"}), 400
    conn = get_db()
    try:
        ticket=conn.execute("INSERT INTO contact_messages (name, email, subject, message,owner_id) VALUES (?,?,?,?,?)",
                     (name, email, subject, message, session.get("user_id")))
        conn.commit()
        tid=ticket.lastrowid
        return jsonify(status="success",thread_url=url_for("support_thread",tid=tid) if session.get("user_id") else url_for("guest_access",tid=tid,key=guest_key(tid)))
    except Exception as e:
        return jsonify(message="Unable to save. Please try again."), 500
    finally:
        conn.close()


@app.get("/profile")
@login_required
def profile_page():
    conn = get_db()
    person = conn.execute("SELECT id,username,avatar,exam_date,created_at,display_name,programme,campus,bio,student_id FROM users WHERE id=?", (session["user_id"],)).fetchone()
    conn.close()
    return render_template("profile.html", person=person, uni=UNIVERSITY_INFO)


@app.post("/api/profile/details")
@login_required
def profile_details():
    data=request.get_json(silent=True) or {}
    fields=[data.get(k, "") for k in ("display_name","programme","campus","bio","student_id")]
    if any(not isinstance(value,str) or len(value)>limit for value,limit in zip(fields,[100,100,100,400,40])):
        return jsonify(message="Please shorten your details."),400
    conn=get_db()
    conn.execute("UPDATE users SET display_name=?,programme=?,campus=?,bio=?,student_id=? WHERE id=?", (*[v.strip() for v in fields],session["user_id"]))
    conn.commit()
    conn.close()
    return jsonify(status="success")


@app.post("/api/conversations/<int:peer>/action")
@login_required
def conversation_action(peer):
    uid=session["user_id"]
    action=(request.get_json(silent=True) or {}).get("action")
    if uid==peer or action not in ("delete","block","unblock"):
        return jsonify(message="Invalid action."),400
    conn=get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT id FROM users WHERE id=?", (peer,)).fetchone():
            return jsonify(message="User unavailable."),404
        conn.execute("INSERT OR IGNORE INTO dm_preferences(owner,peer) VALUES(?,?)",(uid,peer))
        if action=="delete":
            last=conn.execute("SELECT COALESCE(max(id),0) FROM user_messages WHERE (sender_id=? AND receiver_id=?) OR (sender_id=? AND receiver_id=?)",(peer,uid,uid,peer)).fetchone()[0]
            conn.execute("UPDATE dm_preferences SET hidden_until=? WHERE owner=? AND peer=?",(last,uid,peer))
            conn.execute("UPDATE user_messages SET is_read=1 WHERE sender_id=? AND receiver_id=? AND id<=?",(peer,uid,last))
        else:
            conn.execute("UPDATE dm_preferences SET blocked=? WHERE owner=? AND peer=?",(action=="block",uid,peer))
        conn.commit()
    finally:
        conn.close()
    return jsonify(status="success")


@app.post("/api/profile/photo")
@login_required
def profile_photo():
    uid = session["user_id"]
    result = save_photo(PRIVATE_IMAGES / str(uid), "/uploads")
    if isinstance(result, tuple):
        return result
    name = Path(result.get_json()["image_path"]).name
    conn = get_db()
    conn.execute("UPDATE users SET avatar=? WHERE id=?", (name, uid))
    conn.commit()
    conn.close()
    session["has_avatar"] = True
    return jsonify(status="success")


@app.get("/avatar/<int:uid>")
@login_required
def avatar(uid):
    conn = get_db()
    row = conn.execute("SELECT avatar FROM users WHERE id=? AND is_blocked=0", (uid,)).fetchone()
    conn.close()
    if not row or not row["avatar"]:
        return "", 404
    return media_storage.serve(PRIVATE_IMAGES / str(uid) / row["avatar"], "image/jpeg")


def guest_key(tid):
    import hmac
    return hmac.new(app.secret_key.encode(),f"guest-support:{tid}".encode(),"sha256").hexdigest()


@app.get("/support/<int:tid>/access/<key>")
def guest_access(tid,key):
    if not secrets.compare_digest(key,guest_key(tid)):
        return "",404
    conn=get_db()
    row=conn.execute("SELECT id FROM contact_messages WHERE id=? AND owner_id IS NULL",(tid,)).fetchone()
    conn.close()
    if not row:
        return "",404
    grants=session.get("guest_tickets",[])
    session["guest_tickets"]=(grants+[tid])[-30:]
    return redirect(url_for("support_thread",tid=tid))


def ticket_owner(thread):
    if thread["owner_id"] is None:
        return not session.get("is_admin") and thread["id"] in session.get("guest_tickets",[])
    return thread["owner_id"] == session.get("user_id")


def support_access(thread):
    return thread and (ticket_owner(thread) or session.get("is_admin"))


@app.get("/support")
@login_required
def support_page():
    conn = get_db()
    threads = conn.execute("""SELECT c.*,u.username AS account FROM contact_messages c
        LEFT JOIN users u ON u.id=c.owner_id WHERE c.owner_id=? OR ?
        ORDER BY COALESCE(c.updated_at,c.created_at) DESC,c.id DESC""",
        (session["user_id"], session.get("is_admin", False))).fetchall()
    conn.close()
    if request.args.get("rows") in ("all", "recent"):
        visible = threads[:8] if request.args["rows"] == "recent" else threads
        return render_template("ticket_rows.html", threads=visible)
    return render_template("support.html", threads=threads, uni=UNIVERSITY_INFO)


@app.get("/support/<int:tid>")
def support_thread(tid):
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        thread = conn.execute("""SELECT c.*,u.username AS account FROM contact_messages c
            LEFT JOIN users u ON u.id=c.owner_id WHERE c.id=?""", (tid,)).fetchone()
        if not support_access(thread):
            return "", 404
        owner = ticket_owner(thread)
        column = "owner_unread" if owner else "staff_unread"
        conn.execute(f"UPDATE contact_messages SET {column}=0 WHERE id=?", (tid,))
        replies = conn.execute("SELECT * FROM support_replies WHERE thread_id=? ORDER BY id", (tid,)).fetchall()
        conn.commit()
    finally:
        conn.close()
    return render_template("thread.html", thread=thread, replies=replies, guest_link=url_for("guest_access",tid=tid,key=guest_key(tid),_external=True) if thread["owner_id"] is None else None, uni=UNIVERSITY_INFO)


@app.post("/api/support/<int:tid>/reply")
def support_reply(tid):
    body = (request.get_json(silent=True) or {}).get("message","").strip()
    if not body or len(body)>5000:
        return jsonify(message="Enter 1–5000 characters."), 400
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        thread = conn.execute("SELECT * FROM contact_messages WHERE id=?", (tid,)).fetchone()
        if not support_access(thread):
            return "", 404
        staff = not ticket_owner(thread)
        conn.execute("INSERT INTO support_replies(thread_id,author,is_staff,body) VALUES(?,?,?,?)",
                     (tid,session.get("username") or thread["name"],staff,body))
        conn.execute("UPDATE contact_messages SET staff_unread=?,owner_unread=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                     (not staff,staff,tid))
        conn.commit()
    finally:
        conn.close()
    return jsonify(status="success")


@app.get("/api/notifications")
@login_required
def notifications():
    uid = session["user_id"]
    conn = get_db()
    senders = conn.execute("""SELECT u.id,u.username,count(*) AS unread FROM user_messages m
        JOIN users u ON u.id=m.sender_id WHERE m.receiver_id=? AND m.is_read=0
        GROUP BY u.id ORDER BY max(m.id) DESC""", (uid,)).fetchall()
    tickets = conn.execute("""SELECT count(*) FROM contact_messages WHERE
        (owner_id=? AND owner_unread=1) OR (? AND owner_id IS NOT ? AND staff_unread=1)""",
        (uid,session.get("is_admin",False),uid)).fetchone()[0]
    conn.close()
    return jsonify(senders=[dict(s) for s in senders], support=tickets)


@app.get("/health")
def health():
    # Render uses this cheap liveness check; startup validates cloud services.
    return jsonify(status="ok")


# ---------- Startup ----------
media_storage.validate_storage()
init_db()

if __name__ == "__main__":
    app.run(port=5000, debug=False)