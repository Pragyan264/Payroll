from __future__ import annotations

import io
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import (
    Flask,
    Response,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from flask_login import (
    LoginManager,
    UserMixin,
    current_user,
    login_required,
    login_user,
    logout_user,
)

from .charts import generate_payroll_charts
from .db import BACKUP_DIR, DB_PATH, KEY_PATH, get_db, init_db, seed_demo_data
from .payroll_engine import (
    MAX_TINY_TEAM_SIZE,
    answer_ai_question,
    build_payroll_dataframe,
    generate_ai_insights,
    run_one_click_payroll,
)
from .payslip_pdf import generate_payslip_pdf
from .security import (
    RateLimiter,
    auto_backup_if_due,
    create_encrypted_backup,
    encrypt_value,
    generate_totp_secret,
    get_csrf_token,
    get_fernet,
    get_totp_uri,
    hash_password,
    list_backups,
    test_restore_backup,
    validate_password_policy,
    verify_csrf_token,
    verify_password,
    verify_totp_code,
)

MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15
BACKUP_NAME_RE = re.compile(r"^payroll_backup_\d{8}_\d{6}\.db\.gz\.enc$")


class User(UserMixin):
    def __init__(self, row):
        self.id = row["id"]
        self.email = row["email"]
        self.full_name = row["full_name"]
        self.company_name = row["company_name"]
        self.totp_enabled = bool(row["totp_enabled"]) if "totp_enabled" in row.keys() else False


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config["SECRET_KEY"] = os.environ.get("PAYROLL_SECRET_KEY", "tinypay-dev-secret-change-me")
    app.config["DB_PATH"] = str(DB_PATH)
    app.config["KEY_PATH"] = str(KEY_PATH)
    app.config["BACKUP_DIR"] = str(BACKUP_DIR)
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024  # 2 MB payload limit
    app.config["CSRF_ENABLED"] = True
    app.config["RATE_LIMIT_ENABLED"] = True

    if test_config:
        app.config.update(test_config)

    db_path = Path(app.config["DB_PATH"])
    key_path = Path(app.config["KEY_PATH"])
    backup_dir = Path(app.config["BACKUP_DIR"])
    fernet = get_fernet(key_path)
    limiter = RateLimiter()

    init_db(db_path)
    if not app.config.get("TESTING"):
        seed_demo_data(db_path, key_path)
        auto_backup_if_due(db_path, backup_dir, fernet, max_age_hours=24)

    login_manager = LoginManager()
    login_manager.login_view = "login"
    login_manager.init_app(app)

    def get_conn():
        if "db_conn" not in g:
            g.db_conn = get_db(app.config["DB_PATH"])
        return g.db_conn

    def renumber_active_employees(conn, user_id: int) -> None:
        """Ensure active employees for a user are always numbered EMP-01..EMP-0N."""
        rows = conn.execute(
            "SELECT id, emp_code FROM employees WHERE user_id = ? AND is_active = 1 ORDER BY id ASC",
            (user_id,),
        ).fetchall()
        changed = False
        for idx, row in enumerate(rows, start=1):
            expected = f"EMP-{idx:02d}"
            if row["emp_code"] != expected:
                conn.execute("UPDATE employees SET emp_code = ? WHERE id = ?", (expected, row["id"]))
                changed = True
        if changed:
            conn.commit()

    def log_audit(conn, user_id: int | None, event_type: str, detail: str) -> None:
        conn.execute(
            """
            INSERT INTO audit_logs (user_id, event_type, detail, ip_address, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                user_id,
                event_type,
                detail,
                request.remote_addr or "unknown",
                datetime.now(timezone.utc).isoformat(),
            ),
        )

    @app.teardown_appcontext
    def close_conn(exception=None):
        conn = g.pop("db_conn", None)
        if conn is not None:
            conn.close()

    @app.context_processor
    def inject_security_context():
        return {"csrf_token": get_csrf_token()}

    @app.before_request
    def security_gate():
        # 1. Rate limiting
        if app.config.get("RATE_LIMIT_ENABLED", True):
            ip = request.remote_addr or "127.0.0.1"
            if request.path in ("/login", "/login/2fa", "/register"):
                ok, retry = limiter.check(f"auth:{ip}", limit=15, window_seconds=60)
                if not ok:
                    return jsonify({"error": "Too many authentication requests. Please wait."}), 429, {"Retry-After": str(retry)}
            elif request.path.startswith("/api/"):
                ok, retry = limiter.check(f"api:{ip}", limit=120, window_seconds=60)
                if not ok:
                    return jsonify({"error": "Rate limit exceeded. Slow down."}), 429, {"Retry-After": str(retry)}

        # 2. CSRF validation for state-changing methods
        if app.config.get("CSRF_ENABLED", True) and request.method in ("POST", "PUT", "DELETE", "PATCH"):
            if not verify_csrf_token():
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Invalid or missing CSRF token."}), 403
                flash("Security check failed (CSRF token invalid). Please try again.", "error")
                return redirect(request.url)

    @app.after_request
    def add_security_headers(response: Response) -> Response:
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; "
            "object-src 'none'; "
            "frame-ancestors 'none';"
        )
        return response

    @login_manager.user_loader
    def load_user(user_id: str):
        conn = get_conn()
        row = conn.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)).fetchone()
        return User(row) if row else None

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))

        if request.method == "POST":
            email = (request.form.get("email") or "").strip().lower()
            password = request.form.get("password") or ""
            conn = get_conn()
            row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()

            if row and row["locked_until"]:
                locked_until = datetime.fromisoformat(row["locked_until"])
                now = datetime.now(timezone.utc)
                if locked_until > now:
                    mins = max(1, int((locked_until - now).total_seconds() // 60) + 1)
                    flash(f"Account temporarily locked due to failed attempts. Try again in {mins} min.", "error")
                    return render_template("login.html"), 429

            if row:
                valid, needs_rehash = verify_password(row["password_hash"], password)
                if valid:
                    if needs_rehash:
                        conn.execute(
                            "UPDATE users SET password_hash = ? WHERE id = ?",
                            (hash_password(password), row["id"]),
                        )
                    conn.execute(
                        "UPDATE users SET failed_attempts = 0, locked_until = NULL WHERE id = ?",
                        (row["id"],),
                    )
                    if row["totp_enabled"]:
                        session["pending_2fa_user_id"] = row["id"]
                        log_audit(conn, row["id"], "LOGIN_2FA_CHALLENGE", f"Password verified for {email}")
                        conn.commit()
                        return redirect(url_for("login_2fa"))

                    log_audit(conn, row["id"], "LOGIN_SUCCESS", f"Signed in as {email}")
                    conn.commit()
                    login_user(User(row), remember=True)
                    return redirect(url_for("dashboard"))

                # Failed password
                attempts = int(row["failed_attempts"] or 0) + 1
                locked_until_str = None
                if attempts >= MAX_FAILED_LOGINS:
                    locked_until_str = (datetime.now(timezone.utc) + timedelta(minutes=LOCKOUT_MINUTES)).isoformat()
                    log_audit(conn, row["id"], "LOGIN_LOCKED", f"Account locked after {attempts} failed attempts")
                else:
                    log_audit(conn, row["id"], "LOGIN_FAILED", f"Failed attempt #{attempts} for {email}")
                conn.execute(
                    "UPDATE users SET failed_attempts = ?, locked_until = ? WHERE id = ?",
                    (attempts, locked_until_str, row["id"]),
                )
                conn.commit()
                if locked_until_str:
                    flash(f"Account temporarily locked due to failed attempts. Try again in {LOCKOUT_MINUTES} min.", "error")
                    return render_template("login.html"), 429

            flash("Invalid email or password.", "error")

        return render_template("login.html")

    @app.route("/login/2fa", methods=["GET", "POST"])
    def login_2fa():
        pending_id = session.get("pending_2fa_user_id")
        if not pending_id:
            return redirect(url_for("login"))

        if request.method == "POST":
            code = (request.form.get("code") or "").strip()
            conn = get_conn()
            row = conn.execute("SELECT * FROM users WHERE id = ?", (int(pending_id),)).fetchone()
            if row and row["totp_secret"] and verify_totp_code(row["totp_secret"], code):
                session.pop("pending_2fa_user_id", None)
                log_audit(conn, row["id"], "LOGIN_2FA_SUCCESS", "2FA verified")
                conn.commit()
                login_user(User(row), remember=True)
                return redirect(url_for("dashboard"))
            flash("Invalid 6-digit authentication code.", "error")

        return render_template("login_2fa.html")

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))

        if request.method == "POST":
            full_name = (request.form.get("full_name") or "").strip()
            company_name = (request.form.get("company_name") or "").strip() or "My Tiny Team"
            email = (request.form.get("email") or "").strip().lower()
            password = request.form.get("password") or ""

            if not full_name or not email:
                flash("Please provide your name and a valid email.", "error")
                return render_template("register.html")

            ok_pw, pw_msg = validate_password_policy(password)
            if not ok_pw:
                flash(pw_msg, "error")
                return render_template("register.html")

            conn = get_conn()
            exists = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
            if exists:
                flash("An account with this email already exists.", "error")
                return render_template("register.html")

            cur = conn.execute(
                """
                INSERT INTO users (email, full_name, company_name, password_hash, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (email, full_name, company_name, hash_password(password), datetime.now(timezone.utc).isoformat()),
            )
            log_audit(conn, cur.lastrowid, "REGISTER", f"Workspace '{company_name}' created")
            conn.commit()
            user_row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
            login_user(User(user_row), remember=True)
            return redirect(url_for("dashboard"))

        return render_template("register.html")

    @app.route("/logout")
    @login_required
    def logout():
        logout_user()
        session.pop("pending_2fa_user_id", None)
        return redirect(url_for("login"))

    @app.route("/")
    @login_required
    def dashboard():
        current_month = datetime.now().strftime("%Y-%m")
        return render_template(
            "dashboard.html",
            current_month=current_month,
            max_team_size=MAX_TINY_TEAM_SIZE,
        )

    @app.route("/api/overview")
    @login_required
    def api_overview():
        month = (request.args.get("month") or datetime.now().strftime("%Y-%m")).strip()
        conn = get_conn()
        renumber_active_employees(conn, current_user.id)
        df, summary = build_payroll_dataframe(conn, current_user.id, month, fernet=fernet)
        insights = generate_ai_insights(df, summary, month)

        bonuses = [
            dict(r)
            for r in conn.execute(
                """
                SELECT b.id, b.employee_id, e.full_name, e.emp_code, b.title, b.amount, b.created_at
                FROM bonuses b
                JOIN employees e ON e.id = b.employee_id
                WHERE e.user_id = ? AND b.month = ?
                ORDER BY b.id DESC
                """,
                (current_user.id, month),
            ).fetchall()
        ]

        payroll_run = conn.execute(
            "SELECT * FROM payroll_runs WHERE user_id = ? AND month = ?",
            (current_user.id, month),
        ).fetchone()

        history = [
            dict(r)
            for r in conn.execute(
                """
                SELECT month, employee_count, total_gross, total_deductions, total_net, status, generated_at
                FROM payroll_runs
                WHERE user_id = ?
                ORDER BY month ASC
                LIMIT 12
                """,
                (current_user.id,),
            ).fetchall()
        ]

        charts = generate_payroll_charts(df, summary, history)

        return jsonify(
            {
                "month": month,
                "max_team_size": MAX_TINY_TEAM_SIZE,
                "summary": summary,
                "employees": df.to_dict(orient="records"),
                "bonuses": bonuses,
                "insights": insights,
                "charts": charts,
                "payroll_run": dict(payroll_run) if payroll_run else None,
                "history": history,
            }
        )

    @app.route("/api/employees", methods=["POST"])
    @login_required
    def api_add_employee():
        data = request.get_json(silent=True) or {}
        conn = get_conn()

        active_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM employees WHERE user_id = ? AND is_active = 1",
            (current_user.id,),
        ).fetchone()["cnt"]

        if active_count >= MAX_TINY_TEAM_SIZE:
            return (
                jsonify(
                    {
                        "error": f"Tiny-team cap reached ({MAX_TINY_TEAM_SIZE} active workers). "
                        "TinyPay AI is purpose-built for businesses with fewer than 10 workers."
                    }
                ),
                400,
            )

        full_name = (data.get("full_name") or "").strip()
        role = (data.get("role") or "").strip()
        if not full_name or not role:
            return jsonify({"error": "Employee name and role are required."}), 400

        try:
            monthly_salary = float(data.get("monthly_salary") or 0)
            working_days = int(data.get("working_days_per_month") or 22)
            overtime_multiplier = float(data.get("overtime_multiplier") or 1.5)
            paid_leave_quota = int(data.get("paid_leave_quota") or 12)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid numeric values provided."}), 400

        if monthly_salary <= 0 or working_days <= 0:
            return jsonify({"error": "Monthly salary and working days must be positive."}), 400

        emp_code = (data.get("emp_code") or "").strip()
        if not emp_code:
            emp_code = f"EMP-{active_count + 1:02d}"

        now = datetime.now(timezone.utc).isoformat()
        cur = conn.execute(
            """
            INSERT INTO employees (
                user_id, emp_code, full_name, role, email, phone,
                monthly_salary, working_days_per_month, overtime_multiplier,
                paid_leave_quota, join_date, is_active, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (
                current_user.id,
                emp_code,
                full_name,
                role,
                encrypt_value(data.get("email"), fernet),
                encrypt_value(data.get("phone"), fernet),
                monthly_salary,
                working_days,
                overtime_multiplier,
                paid_leave_quota,
                (data.get("join_date") or datetime.now().strftime("%Y-%m-%d")),
                now,
            ),
        )
        conn.commit()
        return jsonify({"id": cur.lastrowid, "emp_code": emp_code, "message": "Employee added."}), 201

    @app.route("/api/employees/<int:emp_id>", methods=["PUT"])
    @login_required
    def api_update_employee(emp_id: int):
        data = request.get_json(silent=True) or {}
        conn = get_conn()
        emp = conn.execute(
            "SELECT * FROM employees WHERE id = ? AND user_id = ?",
            (emp_id, current_user.id),
        ).fetchone()
        if not emp:
            return jsonify({"error": "Employee not found."}), 404

        try:
            monthly_salary = float(data.get("monthly_salary", emp["monthly_salary"]))
            working_days = int(data.get("working_days_per_month", emp["working_days_per_month"]))
            overtime_multiplier = float(data.get("overtime_multiplier", emp["overtime_multiplier"]))
            paid_leave_quota = int(data.get("paid_leave_quota", emp["paid_leave_quota"]))
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid numeric values."}), 400

        enc_email = encrypt_value(data.get("email"), fernet) if "email" in data else (emp["email"] or "")
        enc_phone = encrypt_value(data.get("phone"), fernet) if "phone" in data else (emp["phone"] or "")

        conn.execute(
            """
            UPDATE employees
            SET full_name = ?, role = ?, email = ?, phone = ?,
                monthly_salary = ?, working_days_per_month = ?,
                overtime_multiplier = ?, paid_leave_quota = ?
            WHERE id = ? AND user_id = ?
            """,
            (
                (data.get("full_name") or emp["full_name"]).strip(),
                (data.get("role") or emp["role"]).strip(),
                enc_email,
                enc_phone,
                monthly_salary,
                working_days,
                overtime_multiplier,
                paid_leave_quota,
                emp_id,
                current_user.id,
            ),
        )
        conn.commit()
        return jsonify({"message": "Employee updated."})

    @app.route("/api/employees/<int:emp_id>", methods=["DELETE"])
    @login_required
    def api_delete_employee(emp_id: int):
        conn = get_conn()
        cur = conn.execute(
            "UPDATE employees SET is_active = 0 WHERE id = ? AND user_id = ? AND is_active = 1",
            (emp_id, current_user.id),
        )
        if cur.rowcount == 0:
            return jsonify({"error": "Employee not found."}), 404

        # Renumber remaining active employees sequentially (EMP-01, EMP-02, ...)
        renumber_active_employees(conn, current_user.id)
        conn.commit()
        return jsonify({"message": "Employee removed and roster renumbered."})

    @app.route("/api/attendance", methods=["POST"])
    @login_required
    def api_upsert_attendance():
        data = request.get_json(silent=True) or {}
        emp_id = data.get("employee_id")
        month = (data.get("month") or "").strip()
        if not emp_id or not month:
            return jsonify({"error": "employee_id and month are required."}), 400

        conn = get_conn()
        emp = conn.execute(
            "SELECT id FROM employees WHERE id = ? AND user_id = ? AND is_active = 1",
            (int(emp_id), current_user.id),
        ).fetchone()
        if not emp:
            return jsonify({"error": "Employee not found."}), 404

        try:
            present_days = max(0.0, float(data.get("present_days", 22)))
            paid_leave_days = max(0.0, float(data.get("paid_leave_days", 0)))
            unpaid_leave_days = max(0.0, float(data.get("unpaid_leave_days", 0)))
            overtime_hours = max(0.0, float(data.get("overtime_hours", 0)))
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid attendance numbers."}), 400

        notes = (data.get("notes") or "").strip()
        now = datetime.now(timezone.utc).isoformat()

        conn.execute(
            """
            INSERT INTO attendance (
                employee_id, month, present_days, paid_leave_days,
                unpaid_leave_days, overtime_hours, notes, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(employee_id, month) DO UPDATE SET
                present_days = excluded.present_days,
                paid_leave_days = excluded.paid_leave_days,
                unpaid_leave_days = excluded.unpaid_leave_days,
                overtime_hours = excluded.overtime_hours,
                notes = excluded.notes,
                updated_at = excluded.updated_at
            """,
            (int(emp_id), month, present_days, paid_leave_days, unpaid_leave_days, overtime_hours, notes, now),
        )
        conn.commit()
        return jsonify({"message": "Attendance updated."})

    @app.route("/api/overtime", methods=["POST"])
    @login_required
    def api_upsert_overtime():
        data = request.get_json(silent=True) or {}
        emp_id = data.get("employee_id")
        month = (data.get("month") or "").strip()
        if not emp_id or not month:
            return jsonify({"error": "employee_id and month are required."}), 400

        conn = get_conn()
        emp = conn.execute(
            "SELECT id, working_days_per_month FROM employees WHERE id = ? AND user_id = ? AND is_active = 1",
            (int(emp_id), current_user.id),
        ).fetchone()
        if not emp:
            return jsonify({"error": "Employee not found."}), 404

        try:
            overtime_hours = max(0.0, float(data.get("overtime_hours", 0)))
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid overtime hours."}), 400

        notes = (data.get("notes") or "").strip()
        now = datetime.now(timezone.utc).isoformat()

        conn.execute(
            """
            INSERT INTO attendance (
                employee_id, month, present_days, paid_leave_days,
                unpaid_leave_days, overtime_hours, notes, updated_at
            ) VALUES (?, ?, ?, 0, 0, ?, ?, ?)
            ON CONFLICT(employee_id, month) DO UPDATE SET
                overtime_hours = excluded.overtime_hours,
                notes = CASE WHEN excluded.notes != '' THEN excluded.notes ELSE attendance.notes END,
                updated_at = excluded.updated_at
            """,
            (int(emp_id), month, float(emp["working_days_per_month"]), overtime_hours, notes, now),
        )
        conn.commit()
        return jsonify({"message": f"Overtime updated to {overtime_hours:.1f} hrs."})

    @app.route("/api/attendance/mark-all-present", methods=["POST"])
    @login_required
    def api_mark_all_present():
        data = request.get_json(silent=True) or {}
        month = (data.get("month") or datetime.now().strftime("%Y-%m")).strip()
        conn = get_conn()
        emps = conn.execute(
            "SELECT id, working_days_per_month FROM employees WHERE user_id = ? AND is_active = 1",
            (current_user.id,),
        ).fetchall()
        now = datetime.now(timezone.utc).isoformat()
        for emp in emps:
            conn.execute(
                """
                INSERT INTO attendance (
                    employee_id, month, present_days, paid_leave_days,
                    unpaid_leave_days, overtime_hours, notes, updated_at
                ) VALUES (?, ?, ?, 0, 0, 0, 'Marked full present', ?)
                ON CONFLICT(employee_id, month) DO UPDATE SET
                    present_days = excluded.present_days,
                    paid_leave_days = 0,
                    unpaid_leave_days = 0,
                    updated_at = excluded.updated_at
                """,
                (emp["id"], month, float(emp["working_days_per_month"]), now),
            )
        conn.commit()
        return jsonify({"message": f"Marked {len(emps)} workers full present for {month}."})

    @app.route("/api/bonuses", methods=["POST"])
    @login_required
    def api_add_bonus():
        data = request.get_json(silent=True) or {}
        month = (data.get("month") or "").strip()
        title = (data.get("title") or "").strip() or "Festival Bonus"
        target = data.get("employee_id")

        try:
            amount = float(data.get("amount") or 0)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid bonus amount."}), 400

        if not month or amount <= 0:
            return jsonify({"error": "Month and positive bonus amount are required."}), 400

        conn = get_conn()
        now = datetime.now(timezone.utc).isoformat()

        if str(target) == "all":
            emps = conn.execute(
                "SELECT id FROM employees WHERE user_id = ? AND is_active = 1",
                (current_user.id,),
            ).fetchall()
            for emp in emps:
                conn.execute(
                    "INSERT INTO bonuses (employee_id, month, title, amount, created_at) VALUES (?, ?, ?, ?, ?)",
                    (emp["id"], month, title, amount, now),
                )
            conn.commit()
            return jsonify({"message": f"Applied '{title}' (${amount:,.2f}) to {len(emps)} workers."}), 201

        emp = conn.execute(
            "SELECT id FROM employees WHERE id = ? AND user_id = ? AND is_active = 1",
            (int(target), current_user.id),
        ).fetchone()
        if not emp:
            return jsonify({"error": "Employee not found."}), 404

        cur = conn.execute(
            "INSERT INTO bonuses (employee_id, month, title, amount, created_at) VALUES (?, ?, ?, ?, ?)",
            (emp["id"], month, title, amount, now),
        )
        conn.commit()
        return jsonify({"id": cur.lastrowid, "message": "Festival bonus added."}), 201

    @app.route("/api/bonuses/<int:bonus_id>", methods=["DELETE"])
    @login_required
    def api_delete_bonus(bonus_id: int):
        conn = get_conn()
        cur = conn.execute(
            """
            DELETE FROM bonuses
            WHERE id = ? AND employee_id IN (SELECT id FROM employees WHERE user_id = ?)
            """,
            (bonus_id, current_user.id),
        )
        conn.commit()
        if cur.rowcount == 0:
            return jsonify({"error": "Bonus not found."}), 404
        return jsonify({"message": "Bonus removed."})

    @app.route("/api/payroll/run", methods=["POST"])
    @login_required
    def api_run_payroll():
        data = request.get_json(silent=True) or {}
        month = (data.get("month") or datetime.now().strftime("%Y-%m")).strip()
        conn = get_conn()
        try:
            df, summary, run_id = run_one_click_payroll(conn, current_user.id, month, fernet=fernet)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        log_audit(conn, current_user.id, "PAYROLL_RUN", f"Generated {month} payroll (${summary['total_net']:,.2f})")
        conn.commit()
        return jsonify(
            {
                "run_id": run_id,
                "summary": summary,
                "employees": df.to_dict(orient="records"),
                "message": f"One-click payroll generated for {month} ({summary['employee_count']} workers).",
            }
        )

    @app.route("/api/payslips/<int:emp_id>/pdf")
    @login_required
    def api_payslip_pdf(emp_id: int):
        month = (request.args.get("month") or datetime.now().strftime("%Y-%m")).strip()
        conn = get_conn()
        df, _ = build_payroll_dataframe(conn, current_user.id, month, fernet=fernet)
        match = df[df["employee_id"] == emp_id]
        if match.empty:
            return jsonify({"error": "Employee payslip not found."}), 404

        row = match.iloc[0].to_dict()
        pdf_bytes = generate_payslip_pdf(current_user.company_name, row, month)
        filename = f"Payslip_{row['emp_code']}_{month}.pdf"
        return send_file(
            io.BytesIO(pdf_bytes),
            mimetype="application/pdf",
            as_attachment=True,
            download_name=filename,
        )

    @app.route("/api/payroll/export-csv")
    @login_required
    def api_export_csv():
        month = (request.args.get("month") or datetime.now().strftime("%Y-%m")).strip()
        conn = get_conn()
        df, _ = build_payroll_dataframe(conn, current_user.id, month, fernet=fernet)
        csv_data = df.to_csv(index=False)
        return Response(
            csv_data,
            mimetype="text/csv",
            headers={"Content-Disposition": f"attachment; filename=payroll_{month}.csv"},
        )

    @app.route("/api/ai/ask", methods=["POST"])
    @login_required
    def api_ai_ask():
        data = request.get_json(silent=True) or {}
        month = (data.get("month") or datetime.now().strftime("%Y-%m")).strip()
        question = (data.get("question") or "").strip()
        if not question:
            return jsonify({"error": "Please enter a question."}), 400

        conn = get_conn()
        df, summary = build_payroll_dataframe(conn, current_user.id, month, fernet=fernet)
        answer = answer_ai_question(df, summary, month, question)
        return jsonify({"answer": answer})

    # --- Security Center APIs (2FA, Encrypted Backups, Restore Tests, Audit Logs) ---
    @app.route("/api/security/status")
    @login_required
    def api_security_status():
        conn = get_conn()
        logs = [
            dict(r)
            for r in conn.execute(
                """
                SELECT event_type, detail, ip_address, created_at
                FROM audit_logs
                WHERE user_id = ?
                ORDER BY id DESC
                LIMIT 10
                """,
                (current_user.id,),
            ).fetchall()
        ]
        return jsonify(
            {
                "totp_enabled": current_user.totp_enabled,
                "password_hash": "Argon2id",
                "db_encryption": "Fernet (AES-128-CBC + HMAC-SHA256)",
                "csrf_enabled": bool(app.config.get("CSRF_ENABLED", True)),
                "backups": list_backups(app.config["BACKUP_DIR"]),
                "audit_logs": logs,
            }
        )

    @app.route("/api/security/2fa/setup", methods=["POST"])
    @login_required
    def api_2fa_setup():
        secret = generate_totp_secret()
        session["pending_totp_secret"] = secret
        uri = get_totp_uri(secret, current_user.email)
        return jsonify({"secret": secret, "otpauth_uri": uri})

    @app.route("/api/security/2fa/enable", methods=["POST"])
    @login_required
    def api_2fa_enable():
        data = request.get_json(silent=True) or {}
        code = (data.get("code") or "").strip()
        secret = session.get("pending_totp_secret")
        if not secret:
            return jsonify({"error": "Start 2FA setup first."}), 400
        if not verify_totp_code(secret, code):
            return jsonify({"error": "Invalid 6-digit TOTP code."}), 400

        conn = get_conn()
        conn.execute(
            "UPDATE users SET totp_secret = ?, totp_enabled = 1 WHERE id = ?",
            (secret, current_user.id),
        )
        log_audit(conn, current_user.id, "2FA_ENABLED", "TOTP two-factor authentication enabled")
        conn.commit()
        session.pop("pending_totp_secret", None)
        return jsonify({"message": "Two-factor authentication (2FA) enabled."})

    @app.route("/api/security/2fa/disable", methods=["POST"])
    @login_required
    def api_2fa_disable():
        conn = get_conn()
        conn.execute(
            "UPDATE users SET totp_secret = NULL, totp_enabled = 0 WHERE id = ?",
            (current_user.id,),
        )
        log_audit(conn, current_user.id, "2FA_DISABLED", "TOTP two-factor authentication disabled")
        conn.commit()
        return jsonify({"message": "Two-factor authentication disabled."})

    @app.route("/api/security/backups/create", methods=["POST"])
    @login_required
    def api_backup_create():
        info = create_encrypted_backup(app.config["DB_PATH"], app.config["BACKUP_DIR"], fernet)
        conn = get_conn()
        log_audit(conn, current_user.id, "BACKUP_CREATED", f"Encrypted backup {info['filename']}")
        conn.commit()
        return jsonify({"backup": info, "message": f"Encrypted backup created: {info['filename']}"}), 201

    @app.route("/api/security/backups/test-restore", methods=["POST"])
    @login_required
    def api_backup_test_restore():
        data = request.get_json(silent=True) or {}
        filename = (data.get("filename") or "").strip()
        bdir = Path(app.config["BACKUP_DIR"])
        if filename:
            if not BACKUP_NAME_RE.match(filename):
                return jsonify({"error": "Invalid backup filename."}), 400
            target = bdir / filename
        else:
            backups = list_backups(bdir)
            if not backups:
                return jsonify({"error": "No backups available to test."}), 404
            target = bdir / backups[0]["filename"]

        report = test_restore_backup(target, fernet)
        conn = get_conn()
        log_audit(
            conn,
            current_user.id,
            "BACKUP_RESTORE_TEST",
            f"Verified {report['filename']}: integrity={report['integrity_check']}",
        )
        conn.commit()
        return jsonify({"report": report, "message": f"Restore test passed for {report['filename']}"})

    @app.route("/api/security/backups/<filename>")
    @login_required
    def api_backup_download(filename: str):
        if not BACKUP_NAME_RE.match(filename):
            return jsonify({"error": "Invalid backup filename."}), 400
        target = Path(app.config["BACKUP_DIR"]) / filename
        if not target.exists():
            return jsonify({"error": "Backup not found."}), 404
        return send_file(target, as_attachment=True, download_name=filename)

    return app
