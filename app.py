from __future__ import annotations

import os
import secrets
import sqlite3
from functools import wraps
from pathlib import Path

from flask import (
    Flask, abort, flash, g, redirect, render_template, request, session, url_for
)
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / "instance"
INSTANCE_DIR.mkdir(exist_ok=True)
DB_PATH = INSTANCE_DIR / "fellahi.db"

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("FELLAHI_SECRET_KEY", "change-this-development-key-before-public-deployment"),
    DATABASE=str(DB_PATH),
    MAX_CONTENT_LENGTH=2 * 1024 * 1024,
)


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = sqlite3.connect(app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db() -> None:
    db = sqlite3.connect(app.config["DATABASE"])
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE COLLATE NOCASE,
            phone TEXT DEFAULT '',
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('admin','farmer','worker')),
            city TEXT DEFAULT '',
            skills TEXT DEFAULT '',
            experience TEXT DEFAULT '',
            bio TEXT DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
        );

        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            farmer_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            city TEXT NOT NULL,
            workers_needed INTEGER NOT NULL DEFAULT 1,
            wage REAL NOT NULL DEFAULT 0,
            wage_type TEXT NOT NULL DEFAULT 'يومي',
            start_date TEXT NOT NULL,
            end_date TEXT DEFAULT '',
            description TEXT NOT NULL,
            requirements TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected','closed')),
            created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
            FOREIGN KEY(farmer_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id INTEGER NOT NULL,
            worker_id INTEGER NOT NULL,
            message TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','accepted','rejected')),
            created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
            UNIQUE(job_id, worker_id),
            FOREIGN KEY(job_id) REFERENCES jobs(id) ON DELETE CASCADE,
            FOREIGN KEY(worker_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_jobs_status_city ON jobs(status, city);
        CREATE INDEX IF NOT EXISTS idx_applications_job ON applications(job_id);
        """
    )
    db.commit()

    # Demo accounts make the local installation immediately testable.
    demos = [
        ("مدير المنصة", "admin@fellahi.dz", "0550000000", "Admin@123", "admin", "الجزائر"),
        ("أحمد بن يوسف", "farmer@fellahi.dz", "0551111111", "Farmer@123", "farmer", "عين الدفلى"),
        ("محمد بن علي", "worker@fellahi.dz", "0552222222", "Worker@123", "worker", "حمام ريغة"),
    ]
    for name, email, phone, password, role, city in demos:
        db.execute(
            "INSERT OR IGNORE INTO users(name,email,phone,password_hash,role,city) VALUES(?,?,?,?,?,?)",
            (name, email, phone, generate_password_hash(password), role, city),
        )
    farmer = db.execute("SELECT id FROM users WHERE email=?", ("farmer@fellahi.dz",)).fetchone()[0]
    db.execute(
        "INSERT INTO jobs(farmer_id,title,category,city,workers_needed,wage,wage_type,start_date,end_date,description,requirements,status) "
        "SELECT ?,?,?,?,?,?,?,?,?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM jobs WHERE title=?)",
        (farmer, "عمال لجني الزيتون", "جني المحاصيل", "عين الدفلى", 8, 2500, "يومي", "2026-11-15", "2026-11-22",
         "نبحث عن عمال للمشاركة في موسم جني الزيتون. العمل ضمن فريق مع توفير مكان للاستراحة.",
         "الجدية والقدرة على العمل الميداني", "approved", "عمال لجني الزيتون"),
    )
    db.execute(
        "INSERT INTO jobs(farmer_id,title,category,city,workers_needed,wage,wage_type,start_date,end_date,description,requirements,status) "
        "SELECT ?,?,?,?,?,?,?,?,?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM jobs WHERE title=?)",
        (farmer, "مساعدون في غرس البطاطا", "الغرس والزراعة", "حمام ريغة", 5, 2200, "يومي", "2026-11-18", "2026-11-20",
         "المساعدة في تجهيز الأرض وغرس البطاطا وترتيب المعدات بعد انتهاء العمل.",
         "يفضل وجود خبرة سابقة، ولا تشترط الخبرة", "approved", "مساعدون في غرس البطاطا"),
    )
    db.commit()
    db.close()


@app.before_request
def load_user_and_check_csrf():
    user_id = session.get("user_id")
    g.user = None
    if user_id:
        user = get_db().execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if user and user["active"]:
            g.user = user
        else:
            session.clear()

    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        expected = session.get("csrf_token", "")
        if not sent or not expected or not secrets.compare_digest(sent, expected):
            abort(400, description="انتهت صلاحية النموذج. حدّث الصفحة وحاول مرة أخرى.")


@app.context_processor
def inject_template_helpers():
    def csrf_token():
        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_hex(24)
        return session["csrf_token"]

    return {"csrf_token": csrf_token}


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not g.user:
            flash("يرجى تسجيل الدخول أولاً.", "warning")
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def get_job_or_404(job_id: int):
    job = get_db().execute(
        "SELECT jobs.*, users.name AS farmer_name, users.phone AS farmer_phone "
        "FROM jobs JOIN users ON users.id=jobs.farmer_id WHERE jobs.id=?", (job_id,)
    ).fetchone()
    if not job:
        abort(404)
    return job


@app.route("/")
def index():
    db = get_db()
    jobs = db.execute(
        "SELECT jobs.*, users.name AS farmer_name FROM jobs JOIN users ON users.id=jobs.farmer_id "
        "WHERE jobs.status='approved' ORDER BY jobs.created_at DESC LIMIT 6"
    ).fetchall()
    stats = {
        "jobs": db.execute("SELECT COUNT(*) FROM jobs WHERE status='approved'").fetchone()[0],
        "farmers": db.execute("SELECT COUNT(*) FROM users WHERE role='farmer' AND active=1").fetchone()[0],
        "workers": db.execute("SELECT COUNT(*) FROM users WHERE role='worker' AND active=1").fetchone()[0],
    }
    return render_template("index.html", jobs=jobs, stats=stats)


@app.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        city = request.form.get("city", "").strip()
        role = request.form.get("role", "worker")
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        if not all([name, email, password, city]):
            flash("يرجى ملء الحقول المطلوبة.", "danger")
        elif role not in ("farmer", "worker"):
            flash("نوع الحساب غير صالح.", "danger")
        elif len(password) < 8:
            flash("كلمة المرور يجب أن تتكون من 8 أحرف على الأقل.", "danger")
        elif password != confirm:
            flash("كلمتا المرور غير متطابقتين.", "danger")
        else:
            try:
                cur = get_db().execute(
                    "INSERT INTO users(name,email,phone,password_hash,role,city) VALUES(?,?,?,?,?,?)",
                    (name, email, phone, generate_password_hash(password), role, city),
                )
                get_db().commit()
                session.clear()
                session["user_id"] = cur.lastrowid
                flash("تم إنشاء حسابك بنجاح. مرحباً بك في فلاحي!", "success")
                return redirect(url_for("dashboard"))
            except sqlite3.IntegrityError:
                flash("هذا البريد الإلكتروني مسجل من قبل.", "danger")
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = get_db().execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if user and user["active"] and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            flash(f"مرحباً {user['name']}، تم تسجيل الدخول.", "success")
            return redirect(url_for("dashboard"))
        flash("بيانات الدخول غير صحيحة أو الحساب غير نشط.", "danger")
    return render_template("login.html")


@app.post("/logout")
@login_required
def logout():
    session.clear()
    flash("تم تسجيل الخروج بنجاح.", "info")
    return redirect(url_for("index"))


@app.route("/dashboard")
@login_required
def dashboard():
    db = get_db()
    user = g.user
    if user["role"] == "admin":
        return redirect(url_for("admin_dashboard"))
    if user["role"] == "farmer":
        jobs = db.execute(
            "SELECT jobs.*, (SELECT COUNT(*) FROM applications WHERE applications.job_id=jobs.id) AS application_count "
            "FROM jobs WHERE farmer_id=? ORDER BY created_at DESC LIMIT 5", (user["id"],)
        ).fetchall()
        stats = {
            "jobs": db.execute("SELECT COUNT(*) FROM jobs WHERE farmer_id=?", (user["id"],)).fetchone()[0],
            "pending": db.execute("SELECT COUNT(*) FROM jobs WHERE farmer_id=? AND status='pending'", (user["id"],)).fetchone()[0],
            "applications": db.execute("SELECT COUNT(*) FROM applications JOIN jobs ON jobs.id=applications.job_id WHERE jobs.farmer_id=?", (user["id"],)).fetchone()[0],
        }
        return render_template("dashboard.html", jobs=jobs, stats=stats)
    applications = db.execute(
        "SELECT applications.*, jobs.title, jobs.city, jobs.wage, jobs.wage_type, jobs.start_date, users.name AS farmer_name "
        "FROM applications JOIN jobs ON jobs.id=applications.job_id JOIN users ON users.id=jobs.farmer_id "
        "WHERE applications.worker_id=? ORDER BY applications.created_at DESC LIMIT 5", (user["id"],)
    ).fetchall()
    stats = {
        "applications": db.execute("SELECT COUNT(*) FROM applications WHERE worker_id=?", (user["id"],)).fetchone()[0],
        "accepted": db.execute("SELECT COUNT(*) FROM applications WHERE worker_id=? AND status='accepted'", (user["id"],)).fetchone()[0],
        "available": db.execute("SELECT COUNT(*) FROM jobs WHERE status='approved'").fetchone()[0],
    }
    return render_template("dashboard.html", applications=applications, stats=stats)


@app.route("/jobs")
def jobs():
    search = request.args.get("q", "").strip()
    city = request.args.get("city", "").strip()
    category = request.args.get("category", "").strip()
    sql = "SELECT jobs.*, users.name AS farmer_name FROM jobs JOIN users ON users.id=jobs.farmer_id WHERE jobs.status='approved'"
    params = []
    if search:
        sql += " AND (jobs.title LIKE ? OR jobs.description LIKE ? OR jobs.category LIKE ?)"
        params.extend([f"%{search}%"] * 3)
    if city:
        sql += " AND jobs.city LIKE ?"
        params.append(f"%{city}%")
    if category:
        sql += " AND jobs.category=?"
        params.append(category)
    sql += " ORDER BY jobs.created_at DESC"
    result = get_db().execute(sql, params).fetchall()
    return render_template("jobs.html", jobs=result, q=search, city=city, category=category)


@app.route("/jobs/new", methods=["GET", "POST"])
@role_required("farmer")
def job_new():
    if request.method == "POST":
        data = read_job_form()
        error = validate_job(data)
        if error:
            flash(error, "danger")
        else:
            get_db().execute(
                "INSERT INTO jobs(farmer_id,title,category,city,workers_needed,wage,wage_type,start_date,end_date,description,requirements) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (g.user["id"], data["title"], data["category"], data["city"], data["workers_needed"], data["wage"],
                 data["wage_type"], data["start_date"], data["end_date"], data["description"], data["requirements"]),
            )
            get_db().commit()
            flash("تم إرسال عرض العمل للمراجعة قبل نشره للعمال.", "success")
            return redirect(url_for("farmer_jobs"))
    return render_template("job_form.html", job=None)


def read_job_form():
    try:
        workers_needed = int(request.form.get("workers_needed", "1"))
        wage = float(request.form.get("wage", "0"))
    except ValueError:
        workers_needed, wage = 0, -1
    return {
        "title": request.form.get("title", "").strip(),
        "category": request.form.get("category", "").strip(),
        "city": request.form.get("city", "").strip(),
        "workers_needed": workers_needed,
        "wage": wage,
        "wage_type": request.form.get("wage_type", "يومي"),
        "start_date": request.form.get("start_date", "").strip(),
        "end_date": request.form.get("end_date", "").strip(),
        "description": request.form.get("description", "").strip(),
        "requirements": request.form.get("requirements", "").strip(),
    }


def validate_job(data):
    if not all([data["title"], data["category"], data["city"], data["start_date"], data["description"]]):
        return "يرجى ملء عنوان العرض والنشاط والبلدية وتاريخ البداية والوصف."
    if data["workers_needed"] < 1 or data["workers_needed"] > 500:
        return "عدد العمال يجب أن يكون بين 1 و500."
    if data["wage"] < 0:
        return "يرجى إدخال أجر صحيح."
    if data["wage_type"] not in ("يومي", "بالساعة", "أسبوعي", "حسب المهمة"):
        return "نوع الأجر غير صالح."
    if data["end_date"] and data["end_date"] < data["start_date"]:
        return "تاريخ نهاية العمل يجب ألا يسبق تاريخ البداية."
    return None


@app.route("/jobs/<int:job_id>", methods=["GET", "POST"])
def job_detail(job_id):
    job = get_job_or_404(job_id)
    is_owner = bool(g.user and g.user["id"] == job["farmer_id"])
    is_admin = bool(g.user and g.user["role"] == "admin")
    if job["status"] != "approved" and not (is_owner or is_admin):
        abort(404)
    existing = None
    if g.user and g.user["role"] == "worker":
        existing = get_db().execute("SELECT * FROM applications WHERE job_id=? AND worker_id=?", (job_id, g.user["id"])).fetchone()
    if request.method == "POST":
        if not g.user:
            return redirect(url_for("login"))
        if g.user["role"] != "worker":
            abort(403)
        message = request.form.get("message", "").strip()
        try:
            get_db().execute("INSERT INTO applications(job_id,worker_id,message) VALUES(?,?,?)", (job_id, g.user["id"], message))
            get_db().commit()
            flash("تم إرسال طلبك إلى الفلاح بنجاح.", "success")
        except sqlite3.IntegrityError:
            flash("سبق لك التقديم على هذا العرض.", "warning")
        return redirect(url_for("job_detail", job_id=job_id))
    return render_template("job_detail.html", job=job, existing=existing, is_owner=is_owner)


@app.route("/farmer/jobs")
@role_required("farmer")
def farmer_jobs():
    result = get_db().execute(
        "SELECT jobs.*, (SELECT COUNT(*) FROM applications WHERE applications.job_id=jobs.id) AS application_count "
        "FROM jobs WHERE farmer_id=? ORDER BY created_at DESC", (g.user["id"],)
    ).fetchall()
    return render_template("farmer_jobs.html", jobs=result)


@app.route("/applications")
@role_required("farmer", "worker")
def applications():
    if g.user["role"] == "worker":
        result = get_db().execute(
            "SELECT applications.*, jobs.title, jobs.city, jobs.wage, jobs.wage_type, jobs.start_date, users.name AS other_name "
            "FROM applications JOIN jobs ON jobs.id=applications.job_id JOIN users ON users.id=jobs.farmer_id "
            "WHERE applications.worker_id=? ORDER BY applications.created_at DESC", (g.user["id"],)
        ).fetchall()
        heading = "طلباتي"
    else:
        result = get_db().execute(
            "SELECT applications.*, jobs.title, jobs.city, users.name AS other_name, users.phone AS other_phone, users.email AS other_email, users.skills, users.experience "
            "FROM applications JOIN jobs ON jobs.id=applications.job_id JOIN users ON users.id=applications.worker_id "
            "WHERE jobs.farmer_id=? ORDER BY applications.created_at DESC", (g.user["id"],)
        ).fetchall()
        heading = "طلبات العمال"
    return render_template("applications.html", applications=result, heading=heading)


@app.post("/applications/<int:application_id>/status")
@role_required("farmer")
def application_status(application_id):
    status = request.form.get("status")
    if status not in ("accepted", "rejected"):
        abort(400)
    application = get_db().execute(
        "SELECT applications.id FROM applications JOIN jobs ON jobs.id=applications.job_id "
        "WHERE applications.id=? AND jobs.farmer_id=?", (application_id, g.user["id"])
    ).fetchone()
    if not application:
        abort(404)
    get_db().execute("UPDATE applications SET status=? WHERE id=?", (status, application_id))
    get_db().commit()
    flash("تم تحديث حالة طلب العامل.", "success")
    return redirect(url_for("applications"))


@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()
        city = request.form.get("city", "").strip()
        skills = request.form.get("skills", "").strip()
        experience = request.form.get("experience", "").strip()
        bio = request.form.get("bio", "").strip()
        if not name or not city:
            flash("الاسم والبلدية مطلوبان.", "danger")
        else:
            get_db().execute(
                "UPDATE users SET name=?,phone=?,city=?,skills=?,experience=?,bio=? WHERE id=?",
                (name, phone, city, skills, experience, bio, g.user["id"]),
            )
            get_db().commit()
            flash("تم تحديث الملف الشخصي.", "success")
            return redirect(url_for("profile"))
    return render_template("profile.html")


@app.route("/admin")
@role_required("admin")
def admin_dashboard():
    db = get_db()
    stats = {
        "users": db.execute("SELECT COUNT(*) FROM users").fetchone()[0],
        "farmers": db.execute("SELECT COUNT(*) FROM users WHERE role='farmer'").fetchone()[0],
        "workers": db.execute("SELECT COUNT(*) FROM users WHERE role='worker'").fetchone()[0],
        "jobs": db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],
        "pending": db.execute("SELECT COUNT(*) FROM jobs WHERE status='pending'").fetchone()[0],
        "applications": db.execute("SELECT COUNT(*) FROM applications").fetchone()[0],
    }
    pending_jobs = db.execute(
        "SELECT jobs.*, users.name AS farmer_name FROM jobs JOIN users ON users.id=jobs.farmer_id "
        "WHERE jobs.status='pending' ORDER BY jobs.created_at DESC LIMIT 8"
    ).fetchall()
    users = db.execute("SELECT id,name,email,role,city,active,created_at FROM users ORDER BY created_at DESC LIMIT 8").fetchall()
    return render_template("admin.html", stats=stats, pending_jobs=pending_jobs, users=users)


@app.post("/admin/jobs/<int:job_id>/review")
@role_required("admin")
def admin_review_job(job_id):
    status = request.form.get("status")
    if status not in ("approved", "rejected"):
        abort(400)
    cur = get_db().execute("UPDATE jobs SET status=? WHERE id=? AND status='pending'", (status, job_id))
    get_db().commit()
    if cur.rowcount:
        flash("تم تحديث حالة عرض العمل.", "success")
    else:
        flash("العرض غير موجود أو تمت مراجعته مسبقاً.", "warning")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/users")
@role_required("admin")
def admin_users():
    users = get_db().execute("SELECT id,name,email,phone,role,city,active,created_at FROM users ORDER BY created_at DESC").fetchall()
    return render_template("admin_users.html", users=users)


@app.post("/admin/users/<int:user_id>/toggle")
@role_required("admin")
def admin_toggle_user(user_id):
    if user_id == g.user["id"]:
        flash("لا يمكنك تعطيل حساب الإدارة الذي تستخدمه حالياً.", "warning")
        return redirect(url_for("admin_users"))
    user = get_db().execute("SELECT id,role,active FROM users WHERE id=?", (user_id,)).fetchone()
    if not user or user["role"] == "admin":
        abort(404)
    get_db().execute("UPDATE users SET active=? WHERE id=?", (0 if user["active"] else 1, user_id))
    get_db().commit()
    flash("تم تحديث حالة الحساب.", "success")
    return redirect(url_for("admin_users"))


@app.errorhandler(403)
def forbidden(_error):
    return render_template("error.html", code=403, message="ليس لديك صلاحية للوصول إلى هذه الصفحة."), 403


@app.errorhandler(404)
def not_found(_error):
    return render_template("error.html", code=404, message="الصفحة أو المحتوى المطلوب غير موجود."), 404


@app.errorhandler(400)
def bad_request(error):
    return render_template("error.html", code=400, message=getattr(error, "description", "طلب غير صالح.")), 400


if __name__ == "__main__":
    init_db()
    app.run(host="127.0.0.1", port=5000, debug=True)
