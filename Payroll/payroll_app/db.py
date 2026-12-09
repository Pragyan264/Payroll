import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .security import encrypt_value, get_fernet, hash_password

DB_PATH = Path(__file__).resolve().parent.parent / "payroll.db"
KEY_PATH = Path(__file__).resolve().parent.parent / ".payroll.key"
BACKUP_DIR = Path(__file__).resolve().parent.parent / "backups"


def get_db(db_path: Path | str | None = None) -> sqlite3.Connection:
    """Open a SQLite connection with row_factory set to sqlite3.Row."""
    path = str(db_path or DB_PATH)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Path | str | None = None) -> None:
    """Create database tables if they do not exist."""
    conn = get_db(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE NOT NULL,
                full_name TEXT NOT NULL,
                company_name TEXT NOT NULL DEFAULT 'TinyTeam Studio',
                password_hash TEXT NOT NULL,
                totp_secret TEXT,
                totp_enabled INTEGER NOT NULL DEFAULT 0,
                failed_attempts INTEGER NOT NULL DEFAULT 0,
                locked_until TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                event_type TEXT NOT NULL,
                detail TEXT NOT NULL,
                ip_address TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS employees (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                emp_code TEXT NOT NULL,
                full_name TEXT NOT NULL,
                role TEXT NOT NULL,
                email TEXT,
                phone TEXT,
                monthly_salary REAL NOT NULL,
                working_days_per_month INTEGER NOT NULL DEFAULT 22,
                overtime_multiplier REAL NOT NULL DEFAULT 1.5,
                paid_leave_quota INTEGER NOT NULL DEFAULT 12,
                join_date TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                employee_id INTEGER NOT NULL,
                month TEXT NOT NULL, -- YYYY-MM
                present_days REAL NOT NULL DEFAULT 22,
                paid_leave_days REAL NOT NULL DEFAULT 0,
                unpaid_leave_days REAL NOT NULL DEFAULT 0,
                overtime_hours REAL NOT NULL DEFAULT 0,
                notes TEXT DEFAULT '',
                updated_at TEXT NOT NULL,
                UNIQUE (employee_id, month),
                FOREIGN KEY (employee_id) REFERENCES employees (id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS bonuses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                employee_id INTEGER NOT NULL,
                month TEXT NOT NULL, -- YYYY-MM
                title TEXT NOT NULL,
                amount REAL NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (employee_id) REFERENCES employees (id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS payroll_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                month TEXT NOT NULL, -- YYYY-MM
                employee_count INTEGER NOT NULL,
                total_gross REAL NOT NULL,
                total_deductions REAL NOT NULL,
                total_net REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'Generated',
                generated_at TEXT NOT NULL,
                UNIQUE (user_id, month),
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS payslips (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                payroll_run_id INTEGER NOT NULL,
                employee_id INTEGER NOT NULL,
                month TEXT NOT NULL, -- YYYY-MM
                base_salary REAL NOT NULL,
                working_days INTEGER NOT NULL,
                present_days REAL NOT NULL,
                paid_leave_days REAL NOT NULL,
                unpaid_leave_days REAL NOT NULL,
                overtime_hours REAL NOT NULL,
                overtime_pay REAL NOT NULL,
                bonus_total REAL NOT NULL,
                unpaid_deduction REAL NOT NULL,
                gross_pay REAL NOT NULL,
                net_pay REAL NOT NULL,
                paid_leave_remaining REAL NOT NULL,
                generated_at TEXT NOT NULL,
                UNIQUE (employee_id, month),
                FOREIGN KEY (payroll_run_id) REFERENCES payroll_runs (id) ON DELETE CASCADE,
                FOREIGN KEY (employee_id) REFERENCES employees (id) ON DELETE CASCADE
            );
            """
        )
        # Safe migrations for existing databases
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(users);").fetchall()}
        if "totp_secret" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN totp_secret TEXT;")
        if "totp_enabled" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN totp_enabled INTEGER NOT NULL DEFAULT 0;")
        if "failed_attempts" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN failed_attempts INTEGER NOT NULL DEFAULT 0;")
        if "locked_until" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN locked_until TEXT;")

        conn.commit()
    finally:
        conn.close()

    try:
        if Path(db_path or DB_PATH).exists():
            os.chmod(str(db_path or DB_PATH), 0o600)
    except OSError:
        pass


def seed_demo_data(db_path: Path | str | None = None, key_path: Path | str | None = None) -> None:
    """Seed a demo business owner and 6-person tiny team if database is empty."""
    conn = get_db(db_path)
    fernet = get_fernet(key_path or KEY_PATH)
    try:
        existing = conn.execute("SELECT id FROM users LIMIT 1").fetchone()
        if existing:
            return

        now = datetime.now(timezone.utc).isoformat()
        cur = conn.execute(
            """
            INSERT INTO users (email, full_name, company_name, password_hash, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                "admin@payroll.local",
                "Alex Rivera",
                "BrightSpark Studio",
                hash_password("Admin@12345!"),
                now,
            ),
        )
        user_id = cur.lastrowid

        demo_employees = [
            ("EMP-01", "Maya Lin", "Lead Product Designer", "maya@brightspark.io", "+1-555-0101", 4800.0, 22, 1.5, 12, "2024-03-01"),
            ("EMP-02", "Jordan Patel", "Full-Stack Engineer", "jordan@brightspark.io", "+1-555-0102", 5400.0, 22, 1.5, 12, "2024-04-15"),
            ("EMP-03", "Sofia Gomez", "Growth & Operations", "sofia@brightspark.io", "+1-555-0103", 3900.0, 22, 1.5, 12, "2024-06-10"),
            ("EMP-04", "Liam O'Connor", "Customer Success", "liam@brightspark.io", "+1-555-0104", 3500.0, 22, 1.5, 12, "2025-01-08"),
            ("EMP-05", "Aisha Khan", "AI & Data Analyst", "aisha@brightspark.io", "+1-555-0105", 5100.0, 22, 1.75, 14, "2025-02-20"),
            ("EMP-06", "Noah Kim", "QA & Support Specialist", "noah@brightspark.io", "+1-555-0106", 3300.0, 22, 1.5, 12, "2025-05-12"),
        ]

        emp_ids = []
        for code, name, role, email, phone, sal, wdays, otm, plq, jdate in demo_employees:
            c = conn.execute(
                """
                INSERT INTO employees (
                    user_id, emp_code, full_name, role, email, phone,
                    monthly_salary, working_days_per_month, overtime_multiplier,
                    paid_leave_quota, join_date, is_active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    user_id,
                    code,
                    name,
                    role,
                    encrypt_value(email, fernet),
                    encrypt_value(phone, fernet),
                    sal,
                    wdays,
                    otm,
                    plq,
                    jdate,
                    now,
                ),
            )
            emp_ids.append(c.lastrowid)

        current_month = datetime.now().strftime("%Y-%m")
        # Previous 2 months + current month attendance
        y, m = map(int, current_month.split("-"))
        months = []
        for offset in (2, 1, 0):
            mm = m - offset
            yy = y
            while mm <= 0:
                mm += 12
                yy -= 1
            months.append(f"{yy:04d}-{mm:02d}")

        attendance_patterns = [
            # present, paid_leave, unpaid_leave, overtime_hours
            (20, 2, 0, 4.5, "UI sprint overtime"),
            (22, 0, 0, 8.0, "Release deployment"),
            (19, 1, 2, 2.0, "2 unpaid personal days"),
            (21, 1, 0, 3.0, "Onboarding support"),
            (22, 0, 0, 6.0, "Model tuning"),
            (20, 1, 1, 1.5, "1 unpaid leave day"),
        ]

        for m_idx, month_str in enumerate(months):
            for idx, emp_id in enumerate(emp_ids):
                p, pl, ul, ot, note = attendance_patterns[idx]
                if m_idx < 2:
                    # Slight variation for historical months
                    ot = max(0.0, ot - (2 - m_idx) * 1.5)
                    ul = 0 if m_idx == 0 else ul
                conn.execute(
                    """
                    INSERT INTO attendance (
                        employee_id, month, present_days, paid_leave_days,
                        unpaid_leave_days, overtime_hours, notes, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (emp_id, month_str, p, pl, ul, ot, note, now),
                )

        # Festival bonuses for current month
        bonuses = [
            (emp_ids[0], current_month, "Year-End Festival Bonus", 400.0),
            (emp_ids[1], current_month, "Year-End Festival Bonus", 450.0),
            (emp_ids[2], current_month, "Year-End Festival Bonus", 300.0),
            (emp_ids[3], current_month, "Year-End Festival Bonus", 300.0),
            (emp_ids[4], current_month, "Year-End Festival Bonus", 400.0),
            (emp_ids[5], current_month, "Year-End Festival Bonus", 250.0),
        ]
        for emp_id, month_str, title, amt in bonuses:
            conn.execute(
                """
                INSERT INTO bonuses (employee_id, month, title, amount, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (emp_id, month_str, title, amt, now),
            )

        # Safe migrations for existing databases
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(users);").fetchall()}
        if "totp_secret" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN totp_secret TEXT;")
        if "totp_enabled" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN totp_enabled INTEGER NOT NULL DEFAULT 0;")
        if "failed_attempts" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN failed_attempts INTEGER NOT NULL DEFAULT 0;")
        if "locked_until" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN locked_until TEXT;")

        conn.commit()
    finally:
        conn.close()

    try:
        if Path(db_path or DB_PATH).exists():
            os.chmod(str(db_path or DB_PATH), 0o600)
    except OSError:
        pass
