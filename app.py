import csv
import io
import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path

import mysql.connector
from flask import Flask, abort, flash, jsonify, make_response, redirect, render_template, request, session, url_for, send_from_directory
from werkzeug.security import check_password_hash, generate_password_hash

BASE = Path(__file__).resolve().parent
EXAM_SECONDS = 2 * 60 * 60
QUESTION_COUNT = 70
QUESTION_BANK_SIZE = 150

app = Flask(__name__)
secret = os.environ.get("SECRET_KEY")
if not secret:
    raise RuntimeError("Set a persistent, random SECRET_KEY environment variable before starting the application.")
app.secret_key = secret
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=4),
)


def db():
    return mysql.connector.connect(
        host=os.environ.get("MYSQL_HOST", "127.0.0.1"),
        port=int(os.environ.get("MYSQL_PORT", "3306")),
        user=os.environ["MYSQL_USER"],
        password=os.environ["MYSQL_PASSWORD"],
        database=os.environ["MYSQL_DATABASE"],
        autocommit=False,
        connection_timeout=10,
    )


def init_db():
    statements = [
        """CREATE TABLE IF NOT EXISTS students (
            id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
            name VARCHAR(160) NOT NULL,
            email VARCHAR(254) NOT NULL UNIQUE,
            password_hash VARCHAR(255) NOT NULL,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS administrators (
            id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
            email VARCHAR(254) NOT NULL UNIQUE,
            password_hash VARCHAR(255) NOT NULL,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS questions (
            id INT UNSIGNED PRIMARY KEY,
            question_text TEXT NOT NULL,
            option_a TEXT NOT NULL,
            option_b TEXT NOT NULL,
            option_c TEXT NOT NULL,
            option_d TEXT NOT NULL,
            correct_option TINYINT UNSIGNED NULL,
            CHECK (correct_option IS NULL OR correct_option BETWEEN 0 AND 3)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS exam_attempts (
            id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
            student_id BIGINT UNSIGNED NOT NULL,
            started_at DATETIME NOT NULL,
            deadline_at DATETIME NOT NULL,
            submitted_at DATETIME NULL,
            status ENUM('in_progress','submitted','auto_submitted') NOT NULL DEFAULT 'in_progress',
            score INT UNSIGNED NULL,
            total_questions INT UNSIGNED NOT NULL DEFAULT 70,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT fk_attempt_student FOREIGN KEY (student_id) REFERENCES students(id),
            UNIQUE KEY uq_one_attempt_per_student (student_id),
            INDEX idx_attempt_student_status (student_id, status),
            INDEX idx_attempt_submitted (submitted_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        """CREATE TABLE IF NOT EXISTS responses (
            id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
            attempt_id BIGINT UNSIGNED NOT NULL,
            question_id INT UNSIGNED NOT NULL,
            selected_option TINYINT UNSIGNED NULL,
            marked_for_review BOOLEAN NOT NULL DEFAULT FALSE,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            UNIQUE KEY uq_attempt_question (attempt_id, question_id),
            CONSTRAINT fk_response_attempt FOREIGN KEY (attempt_id) REFERENCES exam_attempts(id) ON DELETE CASCADE,
            CONSTRAINT fk_response_question FOREIGN KEY (question_id) REFERENCES questions(id),
            CHECK (selected_option IS NULL OR selected_option BETWEEN 0 AND 3)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"""
    ]
    con = db()
    try:
        cur = con.cursor()
        for statement in statements:
            cur.execute(statement)
        con.commit()
    finally:
        con.close()


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


app.jinja_env.globals["csrf_token"] = csrf_token



@app.before_request
def enforce_csrf():
    if request.method == "POST":
        if request.endpoint in ("api_admin_login", "api_login"):
            return

        token = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")

        if not token or not secrets.compare_digest(token, session.get("csrf", "")):
            abort(400, "Invalid security token.")


def student_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("student_id"):
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapped


def admin_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("admin_id"):
            return redirect(url_for("admin_login"))
        return fn(*args, **kwargs)
    return wrapped


def get_attempt(con, attempt_id, student_id, lock=False):
    cur = con.cursor(dictionary=True)
    cur.execute(
        "SELECT * FROM exam_attempts WHERE id=%s AND student_id=%s" + (" FOR UPDATE" if lock else ""),
        (attempt_id, student_id),
    )
    return cur.fetchone()



def grade_attempt(con, attempt_id):
    cur = con.cursor(dictionary=True)
    cur.execute("""
        SELECT COUNT(*) AS total,
               SUM(CASE WHEN r.selected_option = q.correct_option THEN 1 ELSE 0 END) AS score,
               SUM(CASE WHEN q.correct_option IS NOT NULL THEN 1 ELSE 0 END) AS gradable
        FROM responses r
        JOIN questions q ON q.id = r.question_id
        WHERE r.attempt_id = %s
    """, (attempt_id,))
    row = cur.fetchone()

    # Do not publish a misleading score if any question has no answer key.
    if not row or row["total"] != QUESTION_COUNT or row["gradable"] != QUESTION_COUNT:
        raise RuntimeError("Cannot grade: all 70 assigned questions must have a valid correct_option (0-3).")

    return int(row["score"] or 0)


def finalize_attempt(con, attempt, automatic=False):
    if attempt["status"] != "in_progress":
        return attempt.get("score")
    score = grade_attempt(con, attempt["id"])
    cur = con.cursor()
    cur.execute(
        """UPDATE exam_attempts
           SET status=%s, submitted_at=UTC_TIMESTAMP(), score=%s
           WHERE id=%s AND status='in_progress'""",
        ("auto_submitted" if automatic else "submitted", score, attempt["id"]),
    )
    return score



def ensure_attempt(student_id):
    con = db()
    try:
        cur = con.cursor(dictionary=True)

        cur.execute(
            "SELECT * FROM exam_attempts WHERE student_id=%s ORDER BY id DESC LIMIT 1",
            (student_id,)
        )
        attempt = cur.fetchone()

        # Resume an existing attempt without changing its questions.
        if attempt:
            return attempt

        # Check that all 150 questions are available.
        cur.execute("SELECT COUNT(*) AS n FROM questions")
        bank_size = cur.fetchone()["n"]

        if bank_size != QUESTION_BANK_SIZE:
            raise RuntimeError(
                "Import exactly 150 complete questions before starting the examination."
            )

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        deadline = now + timedelta(seconds=EXAM_SECONDS)

        cur = con.cursor()
        cur.execute(
            """
            INSERT INTO exam_attempts
            (student_id, started_at, deadline_at, total_questions)
            VALUES (%s, %s, %s, %s)
            """,
            (student_id, now, deadline, QUESTION_COUNT)
        )

        attempt_id = cur.lastrowid

        # Randomly select 70 questions and save their order.
        cur.execute(
            "SELECT id FROM questions ORDER BY RAND() LIMIT %s",
            (QUESTION_COUNT,)
        )

        selected_ids = [row[0] for row in cur.fetchall()]

        if len(selected_ids) != QUESTION_COUNT:
            raise RuntimeError("Could not select 70 questions.")

        # Save the selected questions permanently for this attempt.
        cur.executemany(
            """
            INSERT INTO responses (attempt_id, question_id)
            VALUES (%s, %s)
            """,
            [(attempt_id, qid) for qid in selected_ids]
        )

        con.commit()

        cur = con.cursor(dictionary=True)
        cur.execute(
            "SELECT * FROM exam_attempts WHERE id=%s",
            (attempt_id,)
        )

        return cur.fetchone()

    except mysql.connector.IntegrityError:
        con.rollback()
        cur = con.cursor(dictionary=True)
        cur.execute(
            "SELECT * FROM exam_attempts WHERE student_id=%s ORDER BY id DESC LIMIT 1",
            (student_id,)
        )
        attempt = cur.fetchone()

        if attempt:
            return attempt
        raise

    except Exception:
        con.rollback()
        raise

    finally:
        con.close()



def attempt_state(attempt_id, student_id):
    con = db()
    try:
        cur = con.cursor(dictionary=True)
        cur.execute("""
            SELECT a.*, r.question_id, r.selected_option, r.marked_for_review
            FROM exam_attempts a
            JOIN responses r ON r.attempt_id=a.id
            WHERE a.id=%s AND a.student_id=%s
            ORDER BY r.question_id
        """, (attempt_id, student_id))
        rows = cur.fetchall()
        if not rows:
            return None, {}
        attempt = {k: v for k, v in rows[0].items() if k not in ("question_id","selected_option","marked_for_review")}
        response_map = {
            str(row["question_id"]): {
                "answer": row["selected_option"],
                "review": bool(row["marked_for_review"])
            } for row in rows
        }
        return attempt, response_map
    finally:
        con.close()


def react_shell():
    return render_template("react.html")


@app.get("/")
def index():
    return redirect(url_for("exam") if session.get("student_id") else url_for("login"))


@app.get("/privacy")
def privacy_policy():
    return render_template("privacy_policy.html")


@app.get("/terms")
def terms():
    return render_template("terms.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        con = db()
        try:
            cur = con.cursor(dictionary=True)
            cur.execute("SELECT id,name,email,password_hash FROM students WHERE email=%s AND is_active=TRUE", (email,))
            user = cur.fetchone()
        finally:
            con.close()
        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["student_id"] = user["id"]
            session["student_email"] = user["email"]
            session["student_name"] = user["name"]
            session["csrf"] = secrets.token_urlsafe(32)
            session.permanent = True
            return redirect(url_for("exam"))
        flash("The email address or password is incorrect.", "error")
    return react_shell()


@app.get("/exam")
@student_required
def exam():
    attempt = ensure_attempt(session["student_id"])
    if attempt["status"] != "in_progress":
        return redirect(url_for("submitted"))
    if datetime.now(timezone.utc).replace(tzinfo=None) >= attempt["deadline_at"]:
        con = db()
        try:
            locked = get_attempt(con, attempt["id"], session["student_id"], lock=True)
            if locked and locked["status"] == "in_progress":
                finalize_attempt(con, locked, automatic=True)
                con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()
        return redirect(url_for("submitted"))
    attempt, responses = attempt_state(attempt["id"], session["student_id"])
    con = db()
    try:
        cur = con.cursor(dictionary=True)
        cur.execute("""
    SELECT q.id, q.question_text,
           q.option_a, q.option_b, q.option_c, q.option_d
    FROM responses r
    JOIN questions q ON q.id = r.question_id
    WHERE r.attempt_id = %s
    ORDER BY r.id
""", (attempt["id"],))
        questions = cur.fetchall()
    finally:
        con.close()
    safe_questions = [{
        "id": q["id"], "text": q["question_text"],
        "options": [q["option_a"],q["option_b"],q["option_c"],q["option_d"]]
    } for q in questions]
    return react_shell()


@app.post("/api/response")
@student_required
def save_response():
    payload = request.get_json(silent=True) or {}
    qid, answer = payload.get("question_id"), payload.get("answer")
    if not isinstance(qid, int) or not 1 <= qid <= 150:
        return jsonify(ok=False, error="Invalid question."), 400
    if answer is not None and (not isinstance(answer, int) or answer not in range(4)):
        return jsonify(ok=False, error="Invalid answer."), 400
    con = db()
    try:
        attempt = get_attempt(con, session.get("attempt_id") or payload.get("attempt_id"), session["student_id"], lock=True)
        if not attempt:
            cur = con.cursor(dictionary=True)
            cur.execute("SELECT * FROM exam_attempts WHERE student_id=%s ORDER BY id DESC LIMIT 1", (session["student_id"],))
            attempt = cur.fetchone()
        if not attempt or attempt["status"] != "in_progress":
            con.rollback()
            return jsonify(ok=False, submitted=True), 409
        if datetime.now(timezone.utc).replace(tzinfo=None) >= attempt["deadline_at"]:
            finalize_attempt(con, attempt, automatic=True)
            con.commit()
            return jsonify(ok=False, expired=True), 410
        cur = con.cursor()
        cur.execute(
            "UPDATE responses SET selected_option=%s WHERE attempt_id=%s AND question_id=%s",
            (answer, attempt["id"], qid),
        )
        if cur.rowcount != 1:
            con.rollback()
            return jsonify(ok=False, error="Question not found."), 404
        con.commit()
        return jsonify(ok=True, saved=True)
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.post("/api/review")
@student_required
def toggle_review():
    payload = request.get_json(silent=True) or {}
    qid = payload.get("question_id")
    if not isinstance(qid, int) or not 1 <= qid <= 150:
        return jsonify(ok=False), 400
    con = db()
    try:
        cur = con.cursor(dictionary=True)
        cur.execute("SELECT * FROM exam_attempts WHERE student_id=%s ORDER BY id DESC LIMIT 1 FOR UPDATE", (session["student_id"],))
        attempt = cur.fetchone()
        if not attempt or attempt["status"] != "in_progress":
            con.rollback()
            return jsonify(ok=False, submitted=True), 409
        if datetime.now(timezone.utc).replace(tzinfo=None) >= attempt["deadline_at"]:
            finalize_attempt(con, attempt, automatic=True)
            con.commit()
            return jsonify(ok=False, expired=True), 410
        cur = con.cursor()
        cur.execute("UPDATE responses SET marked_for_review=NOT marked_for_review WHERE attempt_id=%s AND question_id=%s", (attempt["id"],qid))
        con.commit()
        cur = con.cursor(dictionary=True)
        cur.execute("SELECT marked_for_review FROM responses WHERE attempt_id=%s AND question_id=%s", (attempt["id"],qid))
        marked = bool(cur.fetchone()["marked_for_review"])
        return jsonify(ok=True, marked=marked)
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.post("/submit")
@student_required
def submit():
    con = db()
    try:
        cur = con.cursor(dictionary=True)
        cur.execute("SELECT * FROM exam_attempts WHERE student_id=%s ORDER BY id DESC LIMIT 1 FOR UPDATE", (session["student_id"],))
        attempt = cur.fetchone()
        if attempt and attempt["status"] == "in_progress":
            automatic = datetime.now(timezone.utc).replace(tzinfo=None) >= attempt["deadline_at"]
            finalize_attempt(con, attempt, automatic=automatic)
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return redirect(url_for("submitted"))


@app.get("/submitted")
@student_required
def submitted():
    con = db()
    try:
        cur = con.cursor(dictionary=True)
        cur.execute("""
            SELECT a.score,a.total_questions,a.status,a.submitted_at
            FROM exam_attempts a WHERE a.student_id=%s ORDER BY a.id DESC LIMIT 1
        """, (session["student_id"],))
        result = cur.fetchone()
    finally:
        con.close()
    if not result or result["status"] == "in_progress":
        return redirect(url_for("exam"))
    return react_shell()


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        con = db()
        try:
            cur = con.cursor(dictionary=True)
            cur.execute("SELECT id,email,password_hash FROM administrators WHERE email=%s AND is_active=TRUE", (email,))
            admin = cur.fetchone()
        finally:
            con.close()
        if admin and check_password_hash(admin["password_hash"], password):
            session.clear()
            session["admin_id"] = admin["id"]
            session["admin_email"] = admin["email"]
            session["csrf"] = secrets.token_urlsafe(32)
            session.permanent = True
            return redirect(url_for("admin_submissions"))
        flash("Invalid administrator credentials.", "error")
    return react_shell()


@app.get("/admin/submissions")
@admin_required
def admin_submissions():
    con = db()
    try:
        cur = con.cursor(dictionary=True)
        cur.execute("""
            SELECT a.id,a.started_at,a.submitted_at,a.status,a.score,a.total_questions,
                   s.name,s.email,
                   (SELECT COUNT(*) FROM responses r WHERE r.attempt_id=a.id AND r.selected_option IS NOT NULL) AS answered,
                   (SELECT COUNT(*) FROM responses r WHERE r.attempt_id=a.id AND r.marked_for_review=TRUE) AS review_count
            FROM exam_attempts a JOIN students s ON s.id=a.student_id
            ORDER BY a.started_at DESC
        """)
        records = cur.fetchall()
    finally:
        con.close()
    return react_shell()


@app.get("/admin/submissions/<int:attempt_id>.json")
@admin_required
def export_submission(attempt_id):
    con = db()
    try:
        cur = con.cursor(dictionary=True)
        cur.execute("""
            SELECT a.id,a.started_at,a.submitted_at,a.status,a.score,a.total_questions,s.name,s.email
            FROM exam_attempts a JOIN students s ON s.id=a.student_id WHERE a.id=%s
        """, (attempt_id,))
        attempt = cur.fetchone()
        if not attempt:
            abort(404)
        cur.execute("""
            SELECT r.question_id,r.selected_option,r.marked_for_review,q.correct_option
            FROM responses r JOIN questions q ON q.id=r.question_id
            WHERE r.attempt_id=%s ORDER BY r.question_id
        """, (attempt_id,))
        responses = cur.fetchall()
    finally:
        con.close()
    payload = {
        "attempt": {k: (v.isoformat() if isinstance(v, datetime) else v) for k,v in attempt.items()},
        "responses": responses,
    }
    return jsonify(payload)


@app.get("/admin/submissions.csv")
@admin_required
def export_all_csv():
    con = db()
    try:
        cur = con.cursor(dictionary=True)
        cur.execute("""
            SELECT s.name,s.email,a.id AS attempt_id,a.started_at,a.submitted_at,a.status,
                   a.score,a.total_questions,
                   (SELECT COUNT(*) FROM responses r WHERE r.attempt_id=a.id AND r.selected_option IS NOT NULL) AS answered
            FROM exam_attempts a JOIN students s ON s.id=a.student_id ORDER BY a.started_at DESC
        """)
        rows = cur.fetchall()
    finally:
        con.close()
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=list(rows[0].keys()) if rows else
                            ["name","email","attempt_id","started_at","submitted_at","status","score","total_questions","answered"])
    writer.writeheader()
    for row in rows:
        writer.writerow({k: (v.isoformat() if isinstance(v, datetime) else v) for k,v in row.items()})
    response = make_response(output.getvalue())
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = "attachment; filename=exam-results.csv"
    return response


@app.post("/admin/students/<int:student_id>/reset")
@admin_required
def reset_student_attempt(student_id):
    con = db()
    try:
        cur = con.cursor()
        cur.execute("UPDATE exam_attempts SET status='submitted' WHERE student_id=%s AND status='in_progress'", (student_id,))
        # Reset endpoint intentionally does not silently create another attempt.
        con.commit()
        flash("Any active attempt was closed. Contact the system operator to authorize a new attempt.", "success")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return redirect(url_for("admin_submissions"))


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.get("/api/bootstrap")
def api_bootstrap():
    token = csrf_token()
    user = None
    if session.get("student_id"):
        user = {"role": "student", "email": session.get("student_email"), "name": session.get("student_name")}
    elif session.get("admin_id"):
        user = {"role": "admin", "email": session.get("admin_email")}
    return jsonify(csrf_token=token, user=user)


@app.post("/api/login")
def api_login():
    payload = request.get_json(silent=True) or {}
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))
    con = db()
    try:
        cur = con.cursor(dictionary=True)
        cur.execute("SELECT id,name,email,password_hash FROM students WHERE email=%s AND is_active=TRUE", (email,))
        user = cur.fetchone()
    finally:
        con.close()
    if not user or not check_password_hash(user["password_hash"], password):
        return jsonify(ok=False, error="The email address or password is incorrect."), 401
    session.clear()
    session["student_id"] = user["id"]
    session["student_email"] = user["email"]
    session["student_name"] = user["name"]
    session["csrf"] = secrets.token_urlsafe(32)
    session.permanent = True
    return jsonify(ok=True, redirect="/exam", csrf_token=session["csrf"])


@app.post("/api/admin/login")
def api_admin_login():
    payload = request.get_json(silent=True) or {}
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))
    con = db()
    try:
        cur = con.cursor(dictionary=True)
        cur.execute("SELECT id,email,password_hash FROM administrators WHERE email=%s AND is_active=TRUE", (email,))
        admin = cur.fetchone()
    finally:
        con.close()
    if not admin or not check_password_hash(admin["password_hash"], password):
        return jsonify(ok=False, error="Invalid administrator credentials."), 401
    session.clear()
    session["admin_id"] = admin["id"]
    session["admin_email"] = admin["email"]
    session["csrf"] = secrets.token_urlsafe(32)
    session.permanent = True
    return jsonify(ok=True, redirect="/admin/submissions", csrf_token=session["csrf"])


@app.get("/api/exam")
@student_required
def api_exam():
    attempt = ensure_attempt(session["student_id"])
    if attempt["status"] != "in_progress":
        return jsonify(submitted=True), 409
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if now >= attempt["deadline_at"]:
        con = db()
        try:
            locked = get_attempt(con, attempt["id"], session["student_id"], lock=True)
            if locked and locked["status"] == "in_progress":
                finalize_attempt(con, locked, automatic=True)
                con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()
        return jsonify(submitted=True, expired=True), 409
    _, responses = attempt_state(attempt["id"], session["student_id"])
    con = db()
    try:
        cur = con.cursor(dictionary=True)

        cur.execute("""
            SELECT q.id, q.question_text,
                   q.option_a, q.option_b, q.option_c, q.option_d
            FROM responses r
            JOIN questions q ON q.id = r.question_id
            WHERE r.attempt_id = %s
            ORDER BY r.id
        """, (attempt["id"],))

        questions = cur.fetchall()
    finally:
        con.close()

    safe_questions = [
        {
            "id": q["id"],
            "text": q["question_text"],
            "options": [
                q["option_a"],
                q["option_b"],
                q["option_c"],
                q["option_d"]
            ]
        }
        for q in questions
    ]

    return jsonify(
        questions=safe_questions,
        responses=responses,
        deadline=int(
            attempt["deadline_at"].replace(tzinfo=timezone.utc).timestamp()
        ),
        email=session["student_email"],
        name=session.get("student_name")
    )
@app.post("/api/submit")
@student_required
def api_submit():
    con = db()
    try:
        cur = con.cursor(dictionary=True)
        cur.execute("SELECT * FROM exam_attempts WHERE student_id=%s ORDER BY id DESC LIMIT 1 FOR UPDATE",
                    (session["student_id"],))
        attempt = cur.fetchone()
        if attempt and attempt["status"] == "in_progress":
            automatic = datetime.now(timezone.utc).replace(tzinfo=None) >= attempt["deadline_at"]
            finalize_attempt(con, attempt, automatic=automatic)
        con.commit()
        cur = con.cursor(dictionary=True)
        cur.execute("SELECT score,total_questions,status,submitted_at FROM exam_attempts WHERE student_id=%s ORDER BY id DESC LIMIT 1",
                    (session["student_id"],))
        result = cur.fetchone()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return jsonify(ok=True, result={k: (v.isoformat() if isinstance(v, datetime) else v)
                                    for k,v in result.items()})


@app.get("/api/submitted")
@student_required
def api_submitted():
    con = db()
    try:
        cur = con.cursor(dictionary=True)
        cur.execute("SELECT score,total_questions,status,submitted_at FROM exam_attempts WHERE student_id=%s ORDER BY id DESC LIMIT 1",
                    (session["student_id"],))
        result = cur.fetchone()
    finally:
        con.close()
    if not result or result["status"] == "in_progress":
        return jsonify(submitted=False), 404
    return jsonify(email=session["student_email"],
                   result={k: (v.isoformat() if isinstance(v, datetime) else v) for k,v in result.items()})


@app.get("/api/admin/submissions")
@admin_required
def api_admin_submissions():
    con = db()
    try:
        cur = con.cursor(dictionary=True)
        cur.execute("""
            SELECT a.id,a.started_at,a.submitted_at,a.status,a.score,a.total_questions,
                   s.name,s.email,
                   (SELECT COUNT(*) FROM responses r WHERE r.attempt_id=a.id AND r.selected_option IS NOT NULL) AS answered,
                   (SELECT COUNT(*) FROM responses r WHERE r.attempt_id=a.id AND r.marked_for_review=TRUE) AS review_count
            FROM exam_attempts a JOIN students s ON s.id=a.student_id
            ORDER BY a.started_at DESC
        """)
        records = cur.fetchall()
    finally:
        con.close()
    for record in records:
        for key in ("started_at", "submitted_at"):
            if isinstance(record[key], datetime):
                record[key] = record[key].isoformat()
    return jsonify(records=records)


@app.post("/api/logout")
def api_logout():
    session.clear()
    return jsonify(ok=True)


if __name__ == "__main__":
    init_db()
    app.run(host="127.0.0.1", port=5000, debug=False)
