import os
import sqlite3
import smtplib
import random
import string
from datetime import datetime, timedelta
from email.message import EmailMessage
from flask import (
    Flask, render_template, request, redirect, url_for, flash, session, g
)

# -----------------------
# Configuration
# -----------------------
DATABASE = "taskapp.db"
SECRET_KEY = os.environ.get("FLASK_SECRET", "dev-secret-change-me")
# Email SMTP config (optional). If not provided, code will be printed to console for dev.
SMTP_SERVER = os.environ.get("SMTP_SERVER")  # e.g. "smtp.gmail.com"
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER")
SMTP_PASS = os.environ.get("SMTP_PASS")
CODE_EXPIRY_MINUTES = 10

app = Flask(__name__)
app.config["SECRET_KEY"] = SECRET_KEY
app.config["DATABASE"] = DATABASE


# -----------------------
# DB helpers
# -----------------------
def get_db():
    db = getattr(g, "_database", None)
    if db is None:
        db = g._database = sqlite3.connect(app.config["DATABASE"])
        db.row_factory = sqlite3.Row
    return db


def init_db():
    db = get_db()
    cur = db.cursor()
    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE NOT NULL
        );
        CREATE TABLE IF NOT EXISTS verification_codes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_email TEXT NOT NULL,
            code TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_email TEXT NOT NULL,
            name TEXT NOT NULL,
            deadline TEXT NOT NULL
        );
        """
    )
    db.commit()


@app.teardown_appcontext
def close_connection(exception):
    db = getattr(g, "_database", None)
    if db is not None:
        db.close()


# -----------------------
# Email code sending
# -----------------------
def generate_code(length=6):
    return "".join(random.choices(string.digits, k=length))


def send_code_via_smtp(to_email, code):
    if not (SMTP_SERVER and SMTP_USER and SMTP_PASS):
        # SMTP not configured â€” fallback to printing to console (development)
        print(f"[DEV] Verification code for {to_email}: {code}")
        return True, "SMTP not configured â€” code printed to server console for development."
    try:
        msg = EmailMessage()
        msg["Subject"] = "Your verification code"
        msg["From"] = SMTP_USER
        msg["To"] = to_email
        msg.set_content(f"Your verification code is: {code}\nIt expires in {CODE_EXPIRY_MINUTES} minutes.")

        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT, timeout=10) as s:
            s.starttls()
            s.login(SMTP_USER, SMTP_PASS)
            s.send_message(msg)
        return True, "Code sent via email."
    except Exception as e:
        print("Error sending email:", e)
        print(f"[DEV fallback] Verification code for {to_email}: {code}")
        return False, f"Failed to send by SMTP: {e}. Code printed to console."


def store_verification_code(email, code):
    db = get_db()
    expires = (datetime.utcnow() + timedelta(minutes=CODE_EXPIRY_MINUTES)).isoformat()
    cur = db.cursor()
    cur.execute("DELETE FROM verification_codes WHERE user_email = ?", (email,))
    cur.execute(
        "INSERT INTO verification_codes (user_email, code, expires_at) VALUES (?, ?, ?)",
        (email, code, expires),
    )
    db.commit()


def check_verification_code(email, code):
    db = get_db()
    cur = db.cursor()
    cur.execute(
        "SELECT code, expires_at FROM verification_codes WHERE user_email = ? ORDER BY id DESC LIMIT 1",
        (email,),
    )
    row = cur.fetchone()
    if not row:
        return False, "No code found for this email. Please request a new one."
    if row["code"] != code:
        return False, "Incorrect code."
    expires_at = datetime.fromisoformat(row["expires_at"])
    if datetime.utcnow() > expires_at:
        return False, "Code has expired. Request a fresh code."
    cur.execute("DELETE FROM verification_codes WHERE user_email = ?", (email,))
    db.commit()
    return True, "Code verified."


# -----------------------
# User / tasks helpers
# -----------------------
def user_exists(email):
    cur = get_db().cursor()
    cur.execute("SELECT id FROM users WHERE email = ?", (email,))
    return cur.fetchone() is not None


def create_user(email):
    db = get_db()
    cur = db.cursor()
    cur.execute("INSERT INTO users (email) VALUES (?)", (email,))
    db.commit()


def add_task_for_user(email, name, deadline_iso):
    db = get_db()
    cur = db.cursor()
    cur.execute(
        "INSERT INTO tasks (user_email, name, deadline) VALUES (?, ?, ?)",
        (email, name, deadline_iso),
    )
    db.commit()


def get_tasks_sorted(email):
    cur = get_db().cursor()
    cur.execute("SELECT id, name, deadline FROM tasks WHERE user_email = ? ORDER BY deadline ASC", (email,))
    return cur.fetchall()


def delete_task_by_id(task_id, email):
    cur = get_db().cursor()
    cur.execute("DELETE FROM tasks WHERE id = ? AND user_email = ?", (task_id, email))
    get_db().commit()
    return cur.rowcount > 0


# -----------------------
# Routes
# -----------------------
with app.app_context():
    init_db()


@app.route("/")
def index():
    if session.get("user_email"):
        return redirect(url_for("menu"))
    return render_template("index.html")


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        if not email:
            flash("Please enter an email address.", "danger")
            return redirect(url_for("signup"))
        if user_exists(email):
            flash("Email already used â€” please use a different email or login instead.", "danger")
            return redirect(url_for("signup"))
        code = generate_code()
        ok, message = send_code_via_smtp(email, code)
        store_verification_code(email, code)
        flash(f"Verification code sent. {message}", "info")
        session["pending_email"] = email
        session["pending_action"] = "signup"
        return redirect(url_for("verify_code"))
    return render_template("signup.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        if not email:
            flash("Please enter an email address.", "danger")
            return redirect(url_for("login"))
        if not user_exists(email):
            flash("Account not found â€” click Sign up to register.", "warning")
            return redirect(url_for("login"))
        code = generate_code()
        ok, message = send_code_via_smtp(email, code)
        store_verification_code(email, code)
        flash(f"Verification code sent. {message}", "info")
        session["pending_email"] = email
        session["pending_action"] = "login"
        return redirect(url_for("verify_code"))
    return render_template("login.html")


@app.route("/verify", methods=["GET", "POST"])
def verify_code():
    pending_email = session.get("pending_email")
    pending_action = session.get("pending_action")
    if not pending_email or not pending_action:
        flash("No pending action. Please login or sign up first.", "warning")
        return redirect(url_for("index"))
    if request.method == "POST":
        code = request.form.get("code", "").strip()
        ok, msg = check_verification_code(pending_email, code)
        if not ok:
            flash(msg, "danger")
            return redirect(url_for("verify_code"))
        if pending_action == "signup":
            create_user(pending_email)
            flash("Account created and verified. You are now logged in.", "success")
        else:
            flash("Login verified. You are now logged in.", "success")
        session.pop("pending_action", None)
        session.pop("pending_email", None)
        session["user_email"] = pending_email
        return redirect(url_for("menu"))
    return render_template("verify.html", email=pending_email)


@app.route("/menu")
def menu():
    if not session.get("user_email"):
        flash("You must be logged in to access the menu.", "warning")
        return redirect(url_for("index"))
    return render_template("menu.html", email=session["user_email"])


@app.route("/add", methods=["GET", "POST"])
def add_task():
    if not session.get("user_email"):
        flash("Please login first.", "warning")
        return redirect(url_for("index"))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        deadline = request.form.get("deadline", "").strip()
        if not name or not deadline:
            flash("Please provide both task name and deadline.", "danger")
            return redirect(url_for("add_task"))
        try:
            if "T" in deadline:
                dt = datetime.fromisoformat(deadline)
            else:
                dt = datetime.fromisoformat(deadline)
            deadline_iso = dt.isoformat()
        except Exception:
            deadline_iso = deadline
        add_task_for_user(session["user_email"], name, deadline_iso)
        flash("Task added (sorted by deadline).", "success")
        return redirect(url_for("menu"))
    today = datetime.now().date().isoformat()
    return render_template("add_task.html", today=today)


@app.route("/view")
def view_tasks():
    if not session.get("user_email"):
        flash("Please login first.", "warning")
        return redirect(url_for("index"))
    tasks = get_tasks_sorted(session["user_email"])
    display_tasks = []
    for row in tasks:
        d = row["deadline"]
        try:
            dt = datetime.fromisoformat(d)
            dstr = dt.strftime("%Y-%m-%d %H:%M") if dt.time() != datetime.min.time() else dt.strftime("%Y-%m-%d")
        except Exception:
            dstr = d
        display_tasks.append({"id": row["id"], "name": row["name"], "deadline": dstr})
    return render_template("view_tasks.html", tasks=display_tasks)


@app.route("/delete", methods=["GET", "POST"])
def delete_tasks():
    if not session.get("user_email"):
        flash("Please login first.", "warning")
        return redirect(url_for("index"))
    if request.method == "POST":
        task_id = request.form.get("task_id")
        if not task_id:
            flash("No task selected.", "danger")
            return redirect(url_for("delete_tasks"))
        ok = delete_task_by_id(task_id, session["user_email"])
        if ok:
            flash("Task deleted.", "success")
        else:
            flash("Task not found or you are not authorized.", "danger")
        return redirect(url_for("menu"))
    tasks = get_tasks_sorted(session["user_email"])
    display_tasks = []
    for row in tasks:
        d = row["deadline"]
        try:
            dt = datetime.fromisoformat(d)
            dstr = dt.strftime("%Y-%m-%d %H:%M") if dt.time() != datetime.min.time() else dt.strftime("%Y-%m-%d")
        except Exception:
            dstr = d
        display_tasks.append({"id": row["id"], "name": row["name"], "deadline": dstr})
    return render_template("delete_task.html", tasks=display_tasks)


@app.route("/logout")
def logout():
    session.clear()
    flash("Logged out.", "info")
    return redirect(url_for("index"))


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", debug=True, port=port)
