from __future__ import annotations

import base64
import gzip
import hashlib
import hmac
import io
import os
import re
import secrets
import smtplib
import sqlite3
import tempfile
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import pyotp
import qrcode
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError
from cryptography.fernet import Fernet, InvalidToken
from flask import request, session
from werkzeug.security import check_password_hash

_ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
ENC_PREFIX = "enc::"


def validate_password_policy(password: str) -> tuple[bool, str]:
    """Enforce strong password policy: 10+ chars, upper, lower, digit, special char."""
    if len(password) < 10:
        return False, "Password must be at least 10 characters long."
    if not re.search(r"[A-Z]", password):
        return False, "Password must include at least one uppercase letter."
    if not re.search(r"[a-z]", password):
        return False, "Password must include at least one lowercase letter."
    if not re.search(r"\d", password):
        return False, "Password must include at least one number."
    if not re.search(r"[^A-Za-z0-9]", password):
        return False, "Password must include at least one special character (e.g. !@#$%)."
    return True, ""


def hash_password(password: str) -> str:
    """Hash password using Argon2id."""
    return _ph.hash(password)


def verify_password(stored_hash: str, password: str) -> tuple[bool, bool]:
    """Verify password against Argon2id (or legacy Werkzeug hash). Returns (valid, needs_rehash)."""
    if stored_hash.startswith("$argon2"):
        try:
            valid = _ph.verify(stored_hash, password)
            return valid, _ph.check_needs_rehash(stored_hash)
        except (VerifyMismatchError, VerificationError):
            return False, False
    # Legacy hash fallback -> auto-upgrade to Argon2id on successful login
    valid = check_password_hash(stored_hash, password)
    return valid, valid


def get_fernet(key_path: Path | str) -> Fernet:
    """Load or generate a persistent Fernet encryption key."""
    env_key = os.environ.get("PAYROLL_ENCRYPTION_KEY")
    if env_key:
        return Fernet(env_key.encode("utf-8"))

    path = Path(key_path)
    if path.exists():
        key = path.read_bytes().strip()
        return Fernet(key)

    path.parent.mkdir(parents=True, exist_ok=True)
    key = Fernet.generate_key()
    path.write_bytes(key)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return Fernet(key)


def encrypt_value(value: str | None, fernet: Fernet) -> str:
    """Encrypt a sensitive string field using Fernet."""
    text = (value or "").strip()
    if not text:
        return ""
    if text.startswith(ENC_PREFIX):
        return text
    token = fernet.encrypt(text.encode("utf-8")).decode("ascii")
    return f"{ENC_PREFIX}{token}"


def decrypt_value(value: str | None, fernet: Fernet) -> str:
    """Decrypt a sensitive string field; gracefully handles legacy plaintext."""
    text = value or ""
    if not text:
        return ""
    if not text.startswith(ENC_PREFIX):
        return text
    token = text[len(ENC_PREFIX):].encode("ascii")
    try:
        return fernet.decrypt(token).decode("utf-8")
    except InvalidToken:
        return "[decryption-error]"


# --- 2FA (TOTP) ---
def generate_totp_secret() -> str:
    return pyotp.random_base32()


def get_totp_uri(secret: str, email: str, issuer: str = "TinyPay AI") -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=issuer)


def generate_totp_qr_data_uri(otpauth_uri: str) -> str:
    """Render an otpauth:// URI as a base64 PNG data URI for authenticator scanning."""
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=6,
        border=2,
    )
    qr.add_data(otpauth_uri)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#242E27", back_color="#FAF8F2")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def verify_totp_code(secret: str, code: str) -> bool:
    cleaned = re.sub(r"\s+", "", code or "")
    if not cleaned.isdigit():
        return False
    return bool(pyotp.TOTP(secret).verify(cleaned, valid_window=1))


# --- Password Reset Tokens & Email ---
def hash_reset_token(raw_token: str) -> str:
    return hashlib.sha256((raw_token or "").encode("utf-8")).hexdigest()


def generate_reset_token() -> tuple[str, str]:
    """Return (raw_token, sha256_token_hash)."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_reset_token(raw)


def _send_smtp_email(to_email: str, subject: str, body: str) -> bool:
    """Send an email via SMTP if configured; returns True if sent."""
    host = os.environ.get("SMTP_HOST")
    user = os.environ.get("SMTP_USER")
    password = os.environ.get("SMTP_PASS")
    if not host:
        return False

    port = int(os.environ.get("SMTP_PORT") or 587)
    sender = os.environ.get("SMTP_FROM") or user or "noreply@tinypay.local"

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = to_email
    msg.set_content(body)

    with smtplib.SMTP(host, port, timeout=10) as server:
        server.starttls()
        if user and password:
            server.login(user, password)
        server.send_message(msg)
    return True


def send_reset_email(to_email: str, reset_url: str) -> bool:
    """Send password reset email via SMTP if configured; returns True if sent."""
    body = (
        "Hello,\n\n"
        "We received a request to reset your TinyPay AI Payroll password.\n"
        f"Click the link below to set a new password (expires in 15 minutes):\n\n{reset_url}\n\n"
        "If you did not request this, you can safely ignore this email.\n"
    )
    return _send_smtp_email(to_email, "TinyPay AI — Password Reset Request", body)


def send_verification_email(to_email: str, verify_url: str) -> bool:
    """Send email verification link via SMTP if configured; returns True if sent."""
    body = (
        "Welcome to TinyPay AI Payroll!\n\n"
        "Please verify your email address by clicking the link below (expires in 24 hours):\n\n"
        f"{verify_url}\n\n"
        "If you did not create this account, you can safely ignore this email.\n"
    )
    return _send_smtp_email(to_email, "TinyPay AI — Verify Your Email Address", body)


# --- CSRF ---
def get_csrf_token() -> str:
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def verify_csrf_token() -> bool:
    expected = session.get("_csrf_token")
    if not expected:
        return False
    provided = request.headers.get("X-CSRFToken") or request.form.get("csrf_token") or ""
    return hmac.compare_digest(str(expected), str(provided))


# --- Rate Limiter ---
class RateLimiter:
    """Thread-safe sliding-window rate limiter."""

    def __init__(self):
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            q = self._hits[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= limit:
                retry_after = max(1, int(q[0] + window_seconds - now) + 1)
                return False, retry_after
            q.append(now)
            return True, 0


# --- Encrypted Backups & Restore Testing ---
def create_encrypted_backup(db_path: Path | str, backup_dir: Path | str, fernet: Fernet) -> dict[str, Any]:
    """Create a consistent SQLite backup, gzip it, and encrypt it with Fernet."""
    db_file = Path(db_path)
    bdir = Path(backup_dir)
    bdir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(bdir, 0o700)
    except OSError:
        pass

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_name = f"payroll_backup_{stamp}.db.gz.enc"
    out_path = bdir / out_name

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        tmp_path = Path(tmp.name)

    try:
        src = sqlite3.connect(str(db_file))
        dst = sqlite3.connect(str(tmp_path))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()

        raw_bytes = tmp_path.read_bytes()
        gz_bytes = gzip.compress(raw_bytes, compresslevel=6)
        enc_bytes = fernet.encrypt(gz_bytes)
        out_path.write_bytes(enc_bytes)
        try:
            os.chmod(out_path, 0o600)
        except OSError:
            pass
    finally:
        tmp_path.unlink(missing_ok=True)

    return {
        "filename": out_name,
        "size_bytes": out_path.stat().st_size,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def list_backups(backup_dir: Path | str) -> list[dict[str, Any]]:
    bdir = Path(backup_dir)
    if not bdir.exists():
        return []
    items = []
    for p in sorted(bdir.glob("payroll_backup_*.db.gz.enc"), reverse=True):
        stat = p.stat()
        items.append(
            {
                "filename": p.name,
                "size_bytes": stat.st_size,
                "created_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
            }
        )
    return items


def test_restore_backup(backup_path: Path | str, fernet: Fernet) -> dict[str, Any]:
    """Decrypt an encrypted backup into a temp SQLite DB and verify integrity + tables."""
    bpath = Path(backup_path)
    if not bpath.exists():
        raise FileNotFoundError("Backup file not found.")

    enc_bytes = bpath.read_bytes()
    gz_bytes = fernet.decrypt(enc_bytes)
    raw_bytes = gzip.decompress(gz_bytes)

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        tmp_path = Path(tmp.name)

    try:
        tmp_path.write_bytes(raw_bytes)
        conn = sqlite3.connect(str(tmp_path))
        try:
            integrity = conn.execute("PRAGMA integrity_check;").fetchone()[0]
            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
            }
            user_count = conn.execute("SELECT COUNT(*) FROM users;").fetchone()[0] if "users" in tables else 0
            emp_count = conn.execute("SELECT COUNT(*) FROM employees;").fetchone()[0] if "employees" in tables else 0
        finally:
            conn.close()
    finally:
        tmp_path.unlink(missing_ok=True)

    return {
        "filename": bpath.name,
        "integrity_check": integrity,
        "ok": integrity == "ok" and {"users", "employees", "payroll_runs"}.issubset(tables),
        "users_count": int(user_count),
        "employees_count": int(emp_count),
        "tested_at": datetime.now(timezone.utc).isoformat(),
    }


def auto_backup_if_due(db_path: Path | str, backup_dir: Path | str, fernet: Fernet, max_age_hours: int = 24) -> None:
    """Automatically create an encrypted backup if the newest backup is older than max_age_hours."""
    if not Path(db_path).exists():
        return
    backups = list_backups(backup_dir)
    if not backups:
        create_encrypted_backup(db_path, backup_dir, fernet)
        return
    newest = Path(backup_dir) / backups[0]["filename"]
    age_seconds = time.time() - newest.stat().st_mtime
    if age_seconds > max_age_hours * 3600:
        create_encrypted_backup(db_path, backup_dir, fernet)
