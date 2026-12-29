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
    build_whatsapp_share_url,
    format_whatsapp_payroll_message,
    generate_ai_insights,
    get_establishment_settings,
    run_one_click_payroll,
)
from .payslip_pdf import generate_payslip_pdf
from .statutory_rules import load_rules_for_month
from .security import (
    RateLimiter,
    auto_backup_if_due,
    create_encrypted_backup,
    decrypt_value,
    encrypt_value,
    generate_reset_token,
    generate_totp_qr_data_uri,
    generate_totp_secret,
    get_csrf_token,
    get_fernet,
    get_totp_uri,
    hash_password,
    hash_reset_token,
    list_backups,
    send_reset_email,
    send_verification_email,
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
        self.is_admin = bool(row["is_admin"]) if "is_admin" in row.keys() else False
        self.email_verified = bool(row["email_verified"]) if "email_verified" in row.keys() else True
        btype = row["business_type"] if "business_type" in row.keys() and row["business_type"] else "company"
        self.business_type = btype if btype in ("company", "shop") else "company"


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
    admin_env_email = (os.environ.get("PAYROLL_ADMIN_EMAIL") or "").strip().lower()
    if admin_env_email and admin_env_email != "admin@payroll.local":
        conn_adm = get_db(db_path)
        try:
            conn_adm.execute("UPDATE users SET is_admin = 1 WHERE email = ?", (admin_env_email,))
            conn_adm.commit()
        finally:
            conn_adm.close()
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
            if (
                request.path in ("/login", "/login/2fa", "/register", "/forgot-password", "/verify-email/resend", "/contact")
                or request.path.startswith("/reset-password/")
            ):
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
                    if not (row["email_verified"] if "email_verified" in row.keys() else 1):
                        session["pending_verify_email"] = email
                        conn.commit()
                        flash("Please verify your email address before signing in.", "error")
                        return redirect(url_for("verify_email_notice"))
                    if row["totp_enabled"]:
                        session["pending_2fa_user_id"] = row["id"]
                        log_audit(conn, row["id"], "LOGIN_2FA_CHALLENGE", f"Password verified for {email}")
                        conn.commit()
                        return redirect(url_for("login_2fa"))

                    log_audit(conn, row["id"], "LOGIN_SUCCESS", f"Signed in as {email}")
                    conn.commit()
                    session.pop("my_contact_ids", None)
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
                session.pop("my_contact_ids", None)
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
            business_type = (request.form.get("business_type") or "company").strip().lower()
            if business_type not in ("company", "shop"):
                business_type = "company"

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

            now = datetime.now(timezone.utc)
            cur = conn.execute(
                """
                INSERT INTO users (email, full_name, company_name, password_hash, email_verified, business_type, created_at)
                VALUES (?, ?, ?, ?, 0, ?, ?)
                """,
                (email, full_name, company_name, hash_password(password), business_type, now.isoformat()),
            )
            user_id = cur.lastrowid
            if business_type == "shop":
                conn.execute(
                    """
                    INSERT INTO establishment_settings (
                        user_id, state, epf_registered, esi_registered, pt_registered, lwf_registered, gratuity_applicable, updated_at
                    ) VALUES (?, 'Maharashtra', 0, 0, 0, 0, 0, ?)
                    """,
                    (user_id, now.isoformat()),
                )
            raw_token, token_hash = generate_reset_token()
            expires_at = (now + timedelta(hours=24)).isoformat()
            conn.execute(
                """
                INSERT INTO email_verifications (user_id, token_hash, expires_at, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (user_id, token_hash, expires_at, now.isoformat()),
            )
            verify_url = url_for("verify_email_token", token=raw_token, _external=True)
            sent = False
            try:
                sent = send_verification_email(email, verify_url)
            except Exception:
                sent = False
            log_audit(conn, user_id, "REGISTER", f"Workspace '{company_name}' created; verification {'emailed' if sent else 'generated'}")
            conn.commit()

            session["pending_verify_email"] = email
            if not sent and (app.debug or app.config.get("TESTING")):
                session["dev_verify_url"] = verify_url
            flash("Account created! Please verify your email address to activate sign-in.", "success")
            return redirect(url_for("verify_email_notice"))

        return render_template("register.html")

    @app.route("/verify-email")
    def verify_email_notice():
        email = session.get("pending_verify_email", "")
        dev_verify_url = session.pop("dev_verify_url", None)
        return render_template("verify_email.html", email=email, dev_verify_url=dev_verify_url)

    @app.route("/verify-email/resend", methods=["POST"])
    def verify_email_resend():
        email = (request.form.get("email") or session.get("pending_verify_email") or "").strip().lower()
        conn = get_conn()
        row = conn.execute("SELECT id, email, email_verified FROM users WHERE email = ?", (email,)).fetchone()
        if row and not row["email_verified"]:
            now = datetime.now(timezone.utc)
            raw_token, token_hash = generate_reset_token()
            expires_at = (now + timedelta(hours=24)).isoformat()
            conn.execute(
                "UPDATE email_verifications SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
                (now.isoformat(), row["id"]),
            )
            conn.execute(
                """
                INSERT INTO email_verifications (user_id, token_hash, expires_at, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (row["id"], token_hash, expires_at, now.isoformat()),
            )
            verify_url = url_for("verify_email_token", token=raw_token, _external=True)
            sent = False
            try:
                sent = send_verification_email(row["email"], verify_url)
            except Exception:
                sent = False
            log_audit(conn, row["id"], "EMAIL_VERIFICATION_RESENT", f"Verification link {'emailed' if sent else 'generated'}")
            conn.commit()
            session["pending_verify_email"] = row["email"]
            if not sent and (app.debug or app.config.get("TESTING")):
                session["dev_verify_url"] = verify_url

        flash("If that account is unverified, a fresh verification link has been sent.", "success")
        return redirect(url_for("verify_email_notice"))

    @app.route("/verify-email/<token>")
    def verify_email_token(token: str):
        conn = get_conn()
        token_hash = hash_reset_token(token)
        rec = conn.execute(
            """
            SELECT ev.id AS ver_id, ev.user_id, ev.expires_at, ev.used_at, u.email
            FROM email_verifications ev
            JOIN users u ON u.id = ev.user_id
            WHERE ev.token_hash = ?
            """,
            (token_hash,),
        ).fetchone()

        now = datetime.now(timezone.utc)
        valid = bool(rec and not rec["used_at"] and datetime.fromisoformat(rec["expires_at"]) > now)
        if not valid:
            flash("This verification link is invalid or has expired.", "error")
            return redirect(url_for("verify_email_notice"))

        conn.execute("UPDATE users SET email_verified = 1 WHERE id = ?", (rec["user_id"],))
        conn.execute("UPDATE email_verifications SET used_at = ? WHERE id = ?", (now.isoformat(), rec["ver_id"]))
        log_audit(conn, rec["user_id"], "EMAIL_VERIFIED", f"Verified {rec['email']}")
        conn.commit()
        session.pop("pending_verify_email", None)
        flash("Email verified! You can now sign in to your payroll workspace.", "success")
        return redirect(url_for("login"))

    @app.route("/logout")
    @login_required
    def logout():
        logout_user()
        session.pop("pending_2fa_user_id", None)
        session.pop("my_contact_ids", None)
        return redirect(url_for("login"))

    @app.route("/forgot-password", methods=["GET", "POST"])
    def forgot_password():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))

        dev_reset_url = None
        if request.method == "POST":
            email = (request.form.get("email") or "").strip().lower()
            conn = get_conn()
            row = conn.execute("SELECT id, email FROM users WHERE email = ?", (email,)).fetchone()
            if row:
                raw_token, token_hash = generate_reset_token()
                now = datetime.now(timezone.utc)
                expires_at = (now + timedelta(minutes=15)).isoformat()
                conn.execute(
                    "UPDATE password_resets SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
                    (now.isoformat(), row["id"]),
                )
                conn.execute(
                    """
                    INSERT INTO password_resets (user_id, token_hash, expires_at, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (row["id"], token_hash, expires_at, now.isoformat()),
                )
                reset_url = url_for("reset_password", token=raw_token, _external=True)
                sent = False
                try:
                    sent = send_reset_email(row["email"], reset_url)
                except Exception:
                    sent = False
                log_audit(
                    conn,
                    row["id"],
                    "PASSWORD_RESET_REQUESTED",
                    f"Reset link {'emailed' if sent else 'generated (local mode)'}",
                )
                conn.commit()
                if not sent and (app.debug or app.config.get("TESTING")):
                    dev_reset_url = reset_url

            flash(
                "If an account with that email exists, a password reset link has been sent (valid for 15 minutes).",
                "success",
            )
            return render_template("forgot_password.html", dev_reset_url=dev_reset_url)

        return render_template("forgot_password.html", dev_reset_url=None)

    @app.route("/reset-password/<token>", methods=["GET", "POST"])
    def reset_password(token: str):
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))

        conn = get_conn()
        token_hash = hash_reset_token(token)
        rec = conn.execute(
            """
            SELECT pr.id AS reset_id, pr.user_id, pr.expires_at, pr.used_at, u.email
            FROM password_resets pr
            JOIN users u ON u.id = pr.user_id
            WHERE pr.token_hash = ?
            """,
            (token_hash,),
        ).fetchone()

        now = datetime.now(timezone.utc)
        valid_token = bool(rec and not rec["used_at"] and datetime.fromisoformat(rec["expires_at"]) > now)
        if not valid_token:
            flash("This password reset link is invalid or has expired.", "error")
            return redirect(url_for("forgot_password"))

        if request.method == "POST":
            password = request.form.get("password") or ""
            confirm = request.form.get("confirm_password") or ""
            if password != confirm:
                flash("Passwords do not match.", "error")
                return render_template("reset_password.html", token=token)

            ok_pw, pw_msg = validate_password_policy(password)
            if not ok_pw:
                flash(pw_msg, "error")
                return render_template("reset_password.html", token=token)

            conn.execute(
                "UPDATE users SET password_hash = ?, failed_attempts = 0, locked_until = NULL WHERE id = ?",
                (hash_password(password), rec["user_id"]),
            )
            conn.execute(
                "UPDATE password_resets SET used_at = ? WHERE id = ?",
                (now.isoformat(), rec["reset_id"]),
            )
            log_audit(conn, rec["user_id"], "PASSWORD_RESET_COMPLETED", f"Password reset for {rec['email']}")
            conn.commit()
            flash("Your password has been reset. Please sign in with your new password.", "success")
            return redirect(url_for("login"))

        return render_template("reset_password.html", token=token)

    @app.route("/privacy")
    def privacy():
        return render_template("privacy.html")

    @app.route("/terms")
    def terms():
        return render_template("terms.html")

    @app.route("/faq")
    def faq():
        return render_template("faq.html")

    @app.route("/contact", methods=["GET", "POST"])
    def contact():
        conn = get_conn()

        def _load_client_contacts() -> list[dict]:
            if current_user.is_authenticated:
                rows = conn.execute(
                    """
                    SELECT id, full_name, subject, message, status, solution, resolved_at, created_at
                    FROM contact_messages
                    WHERE user_id = ?
                    ORDER BY id DESC
                    LIMIT 20
                    """,
                    (current_user.id,),
                ).fetchall()
                return [dict(r) for r in rows]

            session_ids = [int(i) for i in (session.get("my_contact_ids") or []) if str(i).isdigit()]
            if session_ids:
                placeholders = ",".join("?" for _ in session_ids)
                rows = conn.execute(
                    f"""
                    SELECT id, full_name, subject, message, status, solution, resolved_at, created_at
                    FROM contact_messages
                    WHERE user_id IS NULL AND id IN ({placeholders})
                    ORDER BY id DESC
                    LIMIT 20
                    """,
                    tuple(session_ids),
                ).fetchall()
                return [dict(r) for r in rows]
            return []

        if request.method == "POST":
            full_name = (request.form.get("full_name") or "").strip()
            email = (request.form.get("email") or "").strip().lower()
            phone = (request.form.get("phone") or "").strip()
            subject = (request.form.get("subject") or "").strip()
            message = (request.form.get("message") or "").strip()
            consent = (request.form.get("consent") or "").strip().lower()

            if consent not in ("on", "true", "1", "yes"):
                flash("Please check the consent box to allow us to process your contact inquiry.", "error")
                return render_template(
                    "contact.html",
                    form_data={"full_name": full_name, "email": email, "phone": phone, "subject": subject, "message": message},
                    previous_contacts=_load_client_contacts(),
                ), 400

            if not full_name or not email or not subject or not message:
                flash("Please fill in your name, email, subject, and message.", "error")
                return render_template(
                    "contact.html",
                    form_data={"full_name": full_name, "email": email, "phone": phone, "subject": subject, "message": message},
                    previous_contacts=_load_client_contacts(),
                ), 400

            now = datetime.now(timezone.utc).isoformat()
            uid = current_user.id if current_user.is_authenticated else None
            cur = conn.execute(
                """
                INSERT INTO contact_messages (
                    user_id, full_name, email, phone, subject, message,
                    consent_accepted, consent_at, status, solution, ip_address, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, 'Pending', '', ?, ?)
                """,
                (
                    uid,
                    full_name,
                    encrypt_value(email, fernet),
                    encrypt_value(phone, fernet),
                    subject,
                    message,
                    now,
                    request.remote_addr or "unknown",
                    now,
                ),
            )
            if uid is None:
                my_ids = list(session.get("my_contact_ids") or [])
                my_ids.append(cur.lastrowid)
                session["my_contact_ids"] = my_ids[-20:]

            # Notify all admins about the new client inquiry
            contact_id = cur.lastrowid
            admins = conn.execute("SELECT id FROM users WHERE is_admin = 1").fetchall()
            for adm in admins:
                conn.execute(
                    """
                    INSERT INTO notifications (
                        user_id, contact_id, role_target, title, message, link, is_read, created_at
                    ) VALUES (?, ?, 'admin', ?, ?, ?, 0, ?)
                    """,
                    (
                        adm["id"],
                        contact_id,
                        f"New Client Inquiry #{contact_id}",
                        f"{full_name}: {subject}",
                        "/admin#adm-contacts-section",
                        now,
                    ),
                )

            log_audit(conn, uid, "CONTACT_SUBMITTED", f"Inquiry #{contact_id} '{subject}' submitted (Pending)")
            conn.commit()
            flash("Thank you! Your inquiry (#" + str(contact_id) + ") is logged with status: Pending.", "success")
            return redirect(url_for("contact"))

        prefill = {}
        if current_user.is_authenticated:
            prefill = {"full_name": current_user.full_name, "email": current_user.email}
        return render_template(
            "contact.html",
            form_data=prefill,
            previous_contacts=_load_client_contacts(),
        )

    @app.route("/")
    @login_required
    def dashboard():
        current_month = datetime.now().strftime("%Y-%m")
        return render_template(
            "dashboard.html",
            current_month=current_month,
            max_team_size=MAX_TINY_TEAM_SIZE,
            business_type=current_user.business_type,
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
                "business_type": current_user.business_type,
                "max_team_size": MAX_TINY_TEAM_SIZE,
                "establishment": get_establishment_settings(conn, current_user.id),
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
            basic_salary = float(data.get("basic_salary") or 0)
            hra = float(data.get("hra") or 0)
            da = float(data.get("da") or 0)
            conveyance = float(data.get("conveyance_allowance") or 0)
            other_allow = float(data.get("other_allowances") or 0)
            component_sum = basic_salary + hra + da + conveyance + other_allow

            monthly_salary = float(data.get("monthly_salary") or 0)
            if component_sum > 0 and monthly_salary <= 0:
                monthly_salary = component_sum
            elif monthly_salary > 0 and component_sum <= 0:
                basic_salary = round(monthly_salary * 0.50, 2)
                hra = round(monthly_salary * 0.25, 2)
                conveyance = round(monthly_salary * 0.10, 2)
                other_allow = round(monthly_salary - basic_salary - hra - conveyance, 2)

            working_days = int(data.get("working_days_per_month") or 22)
            working_hours_per_day = float(data.get("working_hours_per_day") or 8.0)
            overtime_multiplier = float(data.get("overtime_multiplier") or 1.5)
            paid_leave_quota = int(data.get("paid_leave_quota") or 12)
            age = int(data.get("age") or 30)
            declared_80c = max(0.0, float(data.get("declared_80c") or 0))
            declared_80d = max(0.0, float(data.get("declared_80d") or 0))
            declared_hra_exempt = max(0.0, float(data.get("declared_hra_exempt") or 0))
            prior_tds_deducted = max(0.0, float(data.get("prior_tds_deducted") or 0))
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid numeric values provided."}), 400

        if monthly_salary <= 0 or working_days <= 0 or working_hours_per_day <= 0 or working_hours_per_day > 24:
            return jsonify({"error": "Monthly salary, working days, and working hours per day (1-24) must be positive."}), 400

        emp_code = (data.get("emp_code") or "").strip()
        if not emp_code:
            emp_code = f"EMP-{active_count + 1:02d}"

        est = get_establishment_settings(conn, current_user.id)
        now = datetime.now(timezone.utc).isoformat()
        cur = conn.execute(
            """
            INSERT INTO employees (
                user_id, emp_code, full_name, role, email, phone,
                monthly_salary, basic_salary, hra, da, conveyance_allowance, other_allowances,
                working_days_per_month, working_hours_per_day, overtime_multiplier, paid_leave_quota,
                state, age, gender, employment_category, is_disabled,
                existing_epf_member, epf_on_full_basic, tax_regime,
                declared_80c, declared_80d, declared_hra_exempt, prior_tds_deducted,
                join_date, is_active, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (
                current_user.id,
                emp_code,
                full_name,
                role,
                encrypt_value(data.get("email"), fernet),
                encrypt_value(data.get("phone"), fernet),
                monthly_salary,
                basic_salary,
                hra,
                da,
                conveyance,
                other_allow,
                working_days,
                working_hours_per_day,
                overtime_multiplier,
                paid_leave_quota,
                (data.get("state") or est["state"]).strip(),
                age,
                (data.get("gender") or "Other").strip(),
                (data.get("employment_category") or "Permanent").strip(),
                1 if data.get("is_disabled") else 0,
                1 if data.get("existing_epf_member") else 0,
                1 if data.get("epf_on_full_basic") else 0,
                (data.get("tax_regime") or "new").strip().lower(),
                declared_80c,
                declared_80d,
                declared_hra_exempt,
                prior_tds_deducted,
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
            basic_salary = float(data.get("basic_salary", emp["basic_salary"]))
            hra = float(data.get("hra", emp["hra"]))
            da = float(data.get("da", emp["da"]))
            conveyance = float(data.get("conveyance_allowance", emp["conveyance_allowance"]))
            other_allow = float(data.get("other_allowances", emp["other_allowances"]))
            if "basic_salary" in data or "hra" in data or "da" in data:
                comp_sum = basic_salary + hra + da + conveyance + other_allow
                if comp_sum > 0 and "monthly_salary" not in data:
                    monthly_salary = comp_sum
            elif "monthly_salary" in data and float(data["monthly_salary"]) != float(emp["monthly_salary"]):
                basic_salary = round(monthly_salary * 0.50, 2)
                hra = round(monthly_salary * 0.25, 2)
                conveyance = round(monthly_salary * 0.10, 2)
                other_allow = round(monthly_salary - basic_salary - hra - conveyance, 2)

            working_days = int(data.get("working_days_per_month", emp["working_days_per_month"]))
            working_hours_per_day = float(data.get("working_hours_per_day", emp["working_hours_per_day"] if "working_hours_per_day" in emp.keys() else 8.0))
            overtime_multiplier = float(data.get("overtime_multiplier", emp["overtime_multiplier"]))
            paid_leave_quota = int(data.get("paid_leave_quota", emp["paid_leave_quota"]))
            age = int(data.get("age", emp["age"]))
            declared_80c = max(0.0, float(data.get("declared_80c", emp["declared_80c"])))
            declared_80d = max(0.0, float(data.get("declared_80d", emp["declared_80d"])))
            declared_hra_exempt = max(0.0, float(data.get("declared_hra_exempt", emp["declared_hra_exempt"])))
            prior_tds_deducted = max(0.0, float(data.get("prior_tds_deducted", emp["prior_tds_deducted"])))
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid numeric values."}), 400

        enc_email = encrypt_value(data.get("email"), fernet) if "email" in data else (emp["email"] or "")
        enc_phone = encrypt_value(data.get("phone"), fernet) if "phone" in data else (emp["phone"] or "")

        conn.execute(
            """
            UPDATE employees
            SET full_name = ?, role = ?, email = ?, phone = ?,
                monthly_salary = ?, basic_salary = ?, hra = ?, da = ?,
                conveyance_allowance = ?, other_allowances = ?,
                working_days_per_month = ?, working_hours_per_day = ?, overtime_multiplier = ?, paid_leave_quota = ?,
                state = ?, age = ?, gender = ?, employment_category = ?,
                is_disabled = ?, existing_epf_member = ?, epf_on_full_basic = ?,
                tax_regime = ?, declared_80c = ?, declared_80d = ?,
                declared_hra_exempt = ?, prior_tds_deducted = ?
            WHERE id = ? AND user_id = ?
            """,
            (
                (data.get("full_name") or emp["full_name"]).strip(),
                (data.get("role") or emp["role"]).strip(),
                enc_email,
                enc_phone,
                monthly_salary,
                basic_salary,
                hra,
                da,
                conveyance,
                other_allow,
                working_days,
                working_hours_per_day,
                overtime_multiplier,
                paid_leave_quota,
                (data.get("state") or emp["state"]).strip(),
                age,
                (data.get("gender") or emp["gender"]).strip(),
                (data.get("employment_category") or emp["employment_category"]).strip(),
                1 if data.get("is_disabled", emp["is_disabled"]) else 0,
                1 if data.get("existing_epf_member", emp["existing_epf_member"]) else 0,
                1 if data.get("epf_on_full_basic", emp["epf_on_full_basic"]) else 0,
                (data.get("tax_regime") or emp["tax_regime"]).strip().lower(),
                declared_80c,
                declared_80d,
                declared_hra_exempt,
                prior_tds_deducted,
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
            "SELECT id, working_days_per_month FROM employees WHERE id = ? AND user_id = ? AND is_active = 1",
            (int(emp_id), current_user.id),
        ).fetchone()
        if not emp:
            return jsonify({"error": "Employee not found."}), 404

        try:
            present_days = max(0.0, float(data.get("present_days", emp["working_days_per_month"])))
            paid_leave_days = max(0.0, float(data.get("paid_leave_days", 0)))
            unpaid_leave_days = max(0.0, float(data.get("unpaid_leave_days", 0)))
            overtime_hours = max(0.0, float(data.get("overtime_hours", 0)))
            arrears = max(0.0, float(data.get("arrears", 0)))
            incentives = max(0.0, float(data.get("incentives", 0)))
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid attendance numbers."}), 400

        total_accounted = present_days + paid_leave_days + unpaid_leave_days
        if total_accounted <= 0:
            return (
                jsonify({"error": "Working days (Present + Paid leaves + Unpaid leaves) must be greater than 0."}),
                400,
            )

        notes = (data.get("notes") or "").strip()
        now = datetime.now(timezone.utc).isoformat()

        conn.execute(
            """
            INSERT INTO attendance (
                employee_id, month, present_days, paid_leave_days,
                unpaid_leave_days, overtime_hours, arrears, incentives, notes, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(employee_id, month) DO UPDATE SET
                present_days = excluded.present_days,
                paid_leave_days = excluded.paid_leave_days,
                unpaid_leave_days = excluded.unpaid_leave_days,
                overtime_hours = excluded.overtime_hours,
                arrears = excluded.arrears,
                incentives = excluded.incentives,
                notes = excluded.notes,
                updated_at = excluded.updated_at
            """,
            (int(emp_id), month, present_days, paid_leave_days, unpaid_leave_days, overtime_hours, arrears, incentives, notes, now),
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
            "SELECT id, working_days_per_month, working_hours_per_day FROM employees WHERE id = ? AND user_id = ? AND is_active = 1",
            (int(emp_id), current_user.id),
        ).fetchone()
        if not emp:
            return jsonify({"error": "Employee not found."}), 404

        try:
            overtime_hours = max(0.0, float(data.get("overtime_hours", 0)))
            working_hours_per_day = float(data.get("working_hours_per_day", emp["working_hours_per_day"] or 8.0))
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid overtime numbers."}), 400

        if working_hours_per_day <= 0 or working_hours_per_day > 24:
            return jsonify({"error": "Working hours per day must be between 1 and 24."}), 400

        if "working_hours_per_day" in data:
            conn.execute(
                "UPDATE employees SET working_hours_per_day = ? WHERE id = ?",
                (working_hours_per_day, int(emp_id)),
            )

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

    @app.route("/api/working-days", methods=["POST"])
    @login_required
    def api_set_monthly_working_days():
        data = request.get_json(silent=True) or {}
        month = (data.get("month") or datetime.now().strftime("%Y-%m")).strip()
        target = data.get("employee_id", "all")
        try:
            working_days = int(data.get("working_days") or 0)
            working_hours_per_day = float(data.get("working_hours_per_day") or 8.0)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid working days or hours value."}), 400

        if working_days < 1 or working_days > 31:
            return jsonify({"error": "Working days must be between 1 and 31."}), 400
        if working_hours_per_day <= 0 or working_hours_per_day > 24:
            return jsonify({"error": "Working hours per day must be between 1 and 24."}), 400

        conn = get_conn()
        if str(target) == "all":
            emps = conn.execute(
                "SELECT id FROM employees WHERE user_id = ? AND is_active = 1",
                (current_user.id,),
            ).fetchall()
        else:
            emps = conn.execute(
                "SELECT id FROM employees WHERE id = ? AND user_id = ? AND is_active = 1",
                (int(target), current_user.id),
            ).fetchall()
            if not emps:
                return jsonify({"error": "Employee not found."}), 404

        now = datetime.now(timezone.utc).isoformat()
        for emp in emps:
            emp_id = emp["id"]
            conn.execute(
                "UPDATE employees SET working_days_per_month = ?, working_hours_per_day = ? WHERE id = ?",
                (working_days, working_hours_per_day, emp_id),
            )
            att = conn.execute(
                "SELECT paid_leave_days, unpaid_leave_days FROM attendance WHERE employee_id = ? AND month = ?",
                (emp_id, month),
            ).fetchone()
            if att:
                pl = float(att["paid_leave_days"] or 0)
                ul = float(att["unpaid_leave_days"] or 0)
                new_present = max(0.0, float(working_days) - (pl + ul))
                conn.execute(
                    "UPDATE attendance SET present_days = ?, updated_at = ? WHERE employee_id = ? AND month = ?",
                    (new_present, now, emp_id, month),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO attendance (
                        employee_id, month, present_days, paid_leave_days,
                        unpaid_leave_days, overtime_hours, notes, updated_at
                    ) VALUES (?, ?, ?, 0, 0, 0, 'Monthly working days set', ?)
                    """,
                    (emp_id, month, float(working_days), now),
                )

        conn.commit()
        return jsonify({"message": f"Set {working_days} working days for {len(emps)} worker(s) in {month}."})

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
        pdf_bytes = generate_payslip_pdf(
            current_user.company_name, row, month, business_type=current_user.business_type
        )
        filename = f"Payslip_{row['emp_code']}_{month}.pdf"
        return send_file(
            io.BytesIO(pdf_bytes),
            mimetype="application/pdf",
            as_attachment=True,
            download_name=filename,
        )

    @app.route("/api/employees/<int:emp_id>/whatsapp", methods=["POST"])
    @login_required
    def api_whatsapp_notify(emp_id: int):
        data = request.get_json(silent=True) or {}
        month = (data.get("month") or datetime.now().strftime("%Y-%m")).strip()
        conn = get_conn()
        df, _ = build_payroll_dataframe(conn, current_user.id, month, fernet=fernet)
        match = df[df["employee_id"] == emp_id]
        if match.empty:
            return jsonify({"error": "Employee not found."}), 404

        row = match.iloc[0].to_dict()
        phone = str(row.get("phone") or "").strip()
        msg_text = format_whatsapp_payroll_message(
            current_user.company_name, row, month, business_type=current_user.business_type
        )
        wa_url = build_whatsapp_share_url(phone, msg_text)

        # Optional automated Twilio WhatsApp delivery if configured in environment
        sid = os.environ.get("TWILIO_ACCOUNT_SID")
        token = os.environ.get("TWILIO_AUTH_TOKEN")
        from_num = os.environ.get("TWILIO_WHATSAPP_FROM")
        delivered_via_api = False
        if sid and token and from_num and phone:
            import requests

            to_num = phone if phone.startswith("whatsapp:") else f"whatsapp:{phone}"
            from_wa = from_num if from_num.startswith("whatsapp:") else f"whatsapp:{from_num}"
            resp = requests.post(
                f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
                auth=(sid, token),
                data={"From": from_wa, "To": to_num, "Body": msg_text},
                timeout=10,
            )
            if resp.ok:
                delivered_via_api = True

        log_audit(
            conn,
            current_user.id,
            "WHATSAPP_SENT" if delivered_via_api else "WHATSAPP_PREPARED",
            f"Salary notification for {row['emp_code']} ({month})",
        )
        conn.commit()
        return jsonify(
            {
                "employee_name": row["full_name"],
                "phone": phone,
                "message": msg_text,
                "whatsapp_url": wa_url,
                "delivered_via_api": delivered_via_api,
            }
        )

    @app.route("/api/payroll/export-csv")
    @login_required
    def api_export_csv():
        month = (request.args.get("month") or datetime.now().strftime("%Y-%m")).strip()
        conn = get_conn()
        df, _ = build_payroll_dataframe(conn, current_user.id, month, fernet=fernet)
        export_df = df.drop(columns=["statutory_items", "tax_details"], errors="ignore")
        csv_data = export_df.to_csv(index=False)
        return Response(
            csv_data,
            mimetype="text/csv",
            headers={"Content-Disposition": f"attachment; filename=payroll_{month}.csv"},
        )

    @app.route("/api/payroll/compliance-report")
    @login_required
    def api_compliance_report():
        if current_user.business_type == "shop":
            return jsonify({"error": "Statutory compliance report is only available for Company accounts."}), 400
        month = (request.args.get("month") or datetime.now().strftime("%Y-%m")).strip()
        conn = get_conn()
        df, _ = build_payroll_dataframe(conn, current_user.id, month, fernet=fernet)
        cols = [
            "emp_code", "full_name", "state", "tax_regime", "earned_gross", "statutory_wage",
            "allowance_add_back", "epf_employee", "epf_employer", "esi_employee", "esi_employer",
            "pt_employee", "lwf_employee", "lwf_employer", "tds_monthly", "gratuity_liability",
            "total_employer_contributions", "employer_payroll_cost", "net_pay",
        ]
        comp_df = df[cols] if not df.empty else df
        return Response(
            comp_df.to_csv(index=False),
            mimetype="text/csv",
            headers={"Content-Disposition": f"attachment; filename=indian_compliance_{month}.csv"},
        )

    @app.route("/api/establishment", methods=["GET", "PUT"])
    @login_required
    def api_establishment():
        if current_user.business_type == "shop":
            return jsonify({"error": "Tax & statutory settings are disabled for Shop accounts."}), 400
        conn = get_conn()
        if request.method == "GET":
            return jsonify(get_establishment_settings(conn, current_user.id))

        data = request.get_json(silent=True) or {}
        now = datetime.now(timezone.utc).isoformat()
        state = (data.get("state") or "Maharashtra").strip()
        conn.execute(
            """
            INSERT INTO establishment_settings (
                user_id, state, epf_registered, esi_registered, pt_registered, lwf_registered, gratuity_applicable, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                state = excluded.state,
                epf_registered = excluded.epf_registered,
                esi_registered = excluded.esi_registered,
                pt_registered = excluded.pt_registered,
                lwf_registered = excluded.lwf_registered,
                gratuity_applicable = excluded.gratuity_applicable,
                updated_at = excluded.updated_at
            """,
            (
                current_user.id,
                state,
                1 if data.get("epf_registered") else 0,
                1 if data.get("esi_registered") else 0,
                1 if data.get("pt_registered", True) else 0,
                1 if data.get("lwf_registered", True) else 0,
                1 if data.get("gratuity_applicable") else 0,
                now,
            ),
        )
        log_audit(conn, current_user.id, "ESTABLISHMENT_UPDATED", f"Updated statutory registration ({state})")
        if data.get("apply_state_to_all", True):
            conn.execute(
                "UPDATE employees SET state = ? WHERE user_id = ? AND is_active = 1",
                (state, current_user.id),
            )
        conn.commit()
        return jsonify({"message": "Establishment statutory settings saved.", "establishment": get_establishment_settings(conn, current_user.id)})

    @app.route("/api/statutory-rules")
    @login_required
    def api_statutory_rules():
        month = (request.args.get("month") or datetime.now().strftime("%Y-%m")).strip()
        conn = get_conn()
        return jsonify({"month": month, "rules": load_rules_for_month(conn, month)})

    @app.route("/api/employees/<int:emp_id>/overrides", methods=["POST"])
    @login_required
    def api_set_override(emp_id: int):
        if current_user.business_type == "shop":
            return jsonify({"error": "Tax overrides are disabled for Shop accounts."}), 400
        if not current_user.is_admin:
            return jsonify({"error": "Only authorized administrators can override eligibility decisions."}), 403
        data = request.get_json(silent=True) or {}
        ded_type = (data.get("deduction_type") or "").strip().lower()
        action = (data.get("action") or "").strip().lower()
        reason = (data.get("reason") or "").strip()
        if ded_type not in ("epf", "esi", "pt", "lwf", "tds", "gratuity"):
            return jsonify({"error": "Invalid deduction type."}), 400
        if action not in ("force_enable", "force_disable"):
            return jsonify({"error": "Action must be force_enable or force_disable."}), 400
        if len(reason) < 5:
            return jsonify({"error": "A documented reason (5+ chars) is required for an override."}), 400

        conn = get_conn()
        emp = conn.execute("SELECT id, monthly_salary FROM employees WHERE id = ? AND user_id = ?", (emp_id, current_user.id)).fetchone()
        if not emp:
            return jsonify({"error": "Employee not found."}), 404

        # Guardrail: prevent illegal statutory bypasses
        est = get_establishment_settings(conn, current_user.id)
        if action == "force_disable" and ded_type == "esi" and est.get("esi_registered") and float(emp["monthly_salary"]) <= 21000:
            return jsonify({"error": "Statutory violation: Cannot disable ESI for an eligible worker <= Rs. 21,000 in an ESI-registered establishment."}), 400
        if action == "force_disable" and ded_type == "tds":
            return jsonify({"error": "Statutory violation: Income Tax (TDS) cannot be disabled by override."}), 400

        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """
            INSERT INTO employee_overrides (user_id, employee_id, deduction_type, action, reason, overridden_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(employee_id, deduction_type) DO UPDATE SET
                action = excluded.action,
                reason = excluded.reason,
                overridden_by = excluded.overridden_by,
                created_at = excluded.created_at
            """,
            (current_user.id, emp_id, ded_type, action, reason, current_user.id, now),
        )
        log_audit(conn, current_user.id, "STATUTORY_OVERRIDE", f"{ded_type} -> {action} for emp {emp_id}: {reason}")
        conn.commit()
        return jsonify({"message": f"Override saved for {ded_type.upper()}."})

    @app.route("/api/employees/<int:emp_id>/overrides/<deduction_type>", methods=["DELETE"])
    @login_required
    def api_clear_override(emp_id: int, deduction_type: str):
        if not current_user.is_admin:
            return jsonify({"error": "Only authorized administrators can remove overrides."}), 403
        conn = get_conn()
        conn.execute(
            "DELETE FROM employee_overrides WHERE employee_id = ? AND user_id = ? AND deduction_type = ?",
            (emp_id, current_user.id, deduction_type.lower()),
        )
        log_audit(conn, current_user.id, "STATUTORY_OVERRIDE_CLEARED", f"Cleared {deduction_type} override for emp {emp_id}")
        conn.commit()
        return jsonify({"message": "Override cleared."})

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
        qr_code = generate_totp_qr_data_uri(uri)
        return jsonify({"secret": secret, "otpauth_uri": uri, "qr_code": qr_code})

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

    # --- Admin Panel ---
    @app.route("/admin")
    @login_required
    def admin_panel():
        if not current_user.is_admin:
            return jsonify({"error": "Admin access required."}), 403
        return render_template("admin.html")

    @app.route("/api/admin/users")
    @login_required
    def api_admin_users():
        if not current_user.is_admin:
            return jsonify({"error": "Admin access required."}), 403
        conn = get_conn()
        users = [
            dict(r)
            for r in conn.execute(
                """
                SELECT u.id, u.email, u.full_name, u.company_name, u.business_type,
                       u.totp_enabled, u.is_admin, u.failed_attempts, u.locked_until, u.created_at,
                       COUNT(CASE WHEN e.is_active = 1 THEN 1 END) AS active_workers,
                       COUNT(DISTINCT pr.id) AS payroll_runs_count
                FROM users u
                LEFT JOIN employees e ON e.user_id = u.id
                LEFT JOIN payroll_runs pr ON pr.user_id = u.id
                GROUP BY u.id
                ORDER BY u.id ASC
                """
            ).fetchall()
        ]
        logs = [
            dict(r)
            for r in conn.execute(
                """
                SELECT a.id, a.user_id, u.email, a.event_type, a.detail, a.ip_address, a.created_at
                FROM audit_logs a
                LEFT JOIN users u ON u.id = a.user_id
                ORDER BY a.id DESC
                LIMIT 20
                """
            ).fetchall()
        ]
        contacts = []
        for c in conn.execute(
            """
            SELECT id, user_id, full_name, email, phone, subject, message,
                   status, solution, resolved_at, created_at
            FROM contact_messages
            ORDER BY id DESC
            LIMIT 30
            """
        ).fetchall():
            item = dict(c)
            item["email"] = decrypt_value(item["email"], fernet)
            item["phone"] = decrypt_value(item["phone"], fernet)
            contacts.append(item)

        return jsonify({"users": users, "audit_logs": logs, "contacts": contacts})

    @app.route("/api/admin/contacts/<int:contact_id>/resolve", methods=["POST"])
    @login_required
    def api_admin_resolve_contact(contact_id: int):
        if not current_user.is_admin:
            return jsonify({"error": "Admin access required."}), 403
        data = request.get_json(silent=True) or {}
        status = (data.get("status") or "Solved").strip()
        if status not in ("Pending", "Solved"):
            return jsonify({"error": "Status must be Pending or Solved."}), 400
        solution = (data.get("solution") or "").strip()
        if status == "Solved" and not solution:
            return jsonify({"error": "Please enter a solution before marking as Solved."}), 400

        conn = get_conn()
        existing = conn.execute(
            "SELECT id, user_id, subject, status FROM contact_messages WHERE id = ?",
            (contact_id,),
        ).fetchone()
        if not existing:
            return jsonify({"error": "Contact inquiry not found."}), 404
        if existing["status"] == "Solved":
            return jsonify({"error": "This inquiry is already Solved and cannot be re-answered."}), 400

        now = datetime.now(timezone.utc).isoformat()
        resolved_at = now if status == "Solved" else None
        conn.execute(
            """
            UPDATE contact_messages
            SET status = ?, solution = ?, resolved_at = ?
            WHERE id = ?
            """,
            (status, solution, resolved_at, contact_id),
        )
        if status == "Solved":
            # Mark admin notifications for this inquiry as read and notify the client
            conn.execute(
                "UPDATE notifications SET is_read = 1 WHERE contact_id = ? AND role_target = 'admin'",
                (contact_id,),
            )
            conn.execute(
                """
                INSERT INTO notifications (
                    user_id, contact_id, role_target, title, message, link, is_read, created_at
                ) VALUES (?, ?, 'client', ?, ?, ?, 0, ?)
                """,
                (
                    existing["user_id"],
                    contact_id,
                    f"Query #{contact_id} Solved",
                    f"Pragyan Solutions answered '{existing['subject']}': {solution}",
                    "/contact#previous-contacts-section",
                    now,
                ),
            )
        log_audit(conn, current_user.id, "CONTACT_UPDATED", f"Inquiry #{contact_id} marked {status}")
        conn.commit()
        return jsonify({"message": f"Inquiry #{contact_id} updated ({status})."})

    # --- Notification APIs (Admin & Client) ---
    def _client_notif_filter():
        if current_user.is_authenticated:
            return "user_id = ?", [current_user.id]
        session_ids = [int(i) for i in (session.get("my_contact_ids") or []) if str(i).isdigit()]
        if session_ids:
            ph = ",".join("?" for _ in session_ids)
            return f"(role_target = 'client' AND user_id IS NULL AND contact_id IN ({ph}))", session_ids
        return None, []

    @app.route("/api/notifications")
    def api_list_notifications():
        where_sql, params = _client_notif_filter()
        if not where_sql:
            return jsonify({"unread_count": 0, "notifications": []})
        conn = get_conn()
        rows = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT id, contact_id, role_target, title, message, link, is_read, created_at
                FROM notifications
                WHERE {where_sql}
                ORDER BY id DESC
                LIMIT 20
                """,
                tuple(params),
            ).fetchall()
        ]
        unread = sum(1 for r in rows if not r["is_read"])
        return jsonify({"unread_count": unread, "notifications": rows})

    @app.route("/api/notifications/<int:notif_id>/read", methods=["POST"])
    def api_mark_notification_read(notif_id: int):
        where_sql, params = _client_notif_filter()
        if not where_sql:
            return jsonify({"error": "Not authorized."}), 403
        conn = get_conn()
        conn.execute(
            f"UPDATE notifications SET is_read = 1 WHERE id = ? AND {where_sql}",
            (notif_id, *params),
        )
        conn.commit()
        return jsonify({"message": "Notification marked as read."})

    @app.route("/api/notifications/read-all", methods=["POST"])
    def api_mark_all_notifications_read():
        where_sql, params = _client_notif_filter()
        if not where_sql:
            return jsonify({"message": "No notifications."})
        conn = get_conn()
        conn.execute(f"UPDATE notifications SET is_read = 1 WHERE {where_sql}", tuple(params))
        conn.commit()
        return jsonify({"message": "All notifications marked as read."})

    @app.route("/api/admin/users/<int:user_id>/unlock", methods=["POST"])
    @login_required
    def api_admin_unlock_user(user_id: int):
        if not current_user.is_admin:
            return jsonify({"error": "Admin access required."}), 403
        conn = get_conn()
        cur = conn.execute(
            "UPDATE users SET failed_attempts = 0, locked_until = NULL WHERE id = ?",
            (user_id,),
        )
        if cur.rowcount == 0:
            return jsonify({"error": "User not found."}), 404
        log_audit(conn, current_user.id, "ADMIN_UNLOCK_USER", f"Unlocked user id={user_id}")
        conn.commit()
        return jsonify({"message": "User account unlocked."})

    @app.route("/api/admin/users/<int:user_id>/toggle-admin", methods=["POST"])
    @login_required
    def api_admin_toggle_role(user_id: int):
        if not current_user.is_admin:
            return jsonify({"error": "Admin access required."}), 403
        if user_id == current_user.id:
            return jsonify({"error": "You cannot revoke your own admin role."}), 400
        conn = get_conn()
        row = conn.execute("SELECT is_admin, email FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            return jsonify({"error": "User not found."}), 404
        new_val = 0 if row["is_admin"] else 1
        conn.execute("UPDATE users SET is_admin = ? WHERE id = ?", (new_val, user_id))
        log_audit(conn, current_user.id, "ADMIN_ROLE_CHANGE", f"Set is_admin={new_val} for {row['email']}")
        conn.commit()
        return jsonify({"message": f"Updated admin status for {row['email']}."})

    @app.errorhandler(404)
    def not_found(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Endpoint not found."}), 404
        return render_template("404.html"), 404

    return app
