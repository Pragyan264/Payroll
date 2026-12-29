import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .security import encrypt_value, get_fernet, hash_password
from .statutory_rules import seed_statutory_rules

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
                is_admin INTEGER NOT NULL DEFAULT 0,
                email_verified INTEGER NOT NULL DEFAULT 0,
                business_type TEXT NOT NULL DEFAULT 'company',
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

            CREATE TABLE IF NOT EXISTS password_resets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                token_hash TEXT UNIQUE NOT NULL,
                expires_at TEXT NOT NULL,
                used_at TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS email_verifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                token_hash TEXT UNIQUE NOT NULL,
                expires_at TEXT NOT NULL,
                used_at TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS contact_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL,
                phone TEXT DEFAULT '',
                subject TEXT NOT NULL,
                message TEXT NOT NULL,
                consent_accepted INTEGER NOT NULL DEFAULT 1,
                consent_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Pending',
                solution TEXT DEFAULT '',
                resolved_at TEXT,
                ip_address TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                contact_id INTEGER,
                role_target TEXT NOT NULL, -- 'admin' or 'client'
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                link TEXT NOT NULL DEFAULT '/contact',
                is_read INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
                FOREIGN KEY (contact_id) REFERENCES contact_messages (id) ON DELETE CASCADE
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
                basic_salary REAL NOT NULL DEFAULT 0,
                hra REAL NOT NULL DEFAULT 0,
                da REAL NOT NULL DEFAULT 0,
                conveyance_allowance REAL NOT NULL DEFAULT 0,
                other_allowances REAL NOT NULL DEFAULT 0,
                working_days_per_month INTEGER NOT NULL DEFAULT 22,
                working_hours_per_day REAL NOT NULL DEFAULT 8.0,
                overtime_multiplier REAL NOT NULL DEFAULT 1.5,
                paid_leave_quota INTEGER NOT NULL DEFAULT 12,
                state TEXT NOT NULL DEFAULT 'Maharashtra',
                age INTEGER NOT NULL DEFAULT 30,
                gender TEXT NOT NULL DEFAULT 'Other',
                employment_category TEXT NOT NULL DEFAULT 'Permanent',
                is_disabled INTEGER NOT NULL DEFAULT 0,
                existing_epf_member INTEGER NOT NULL DEFAULT 0,
                epf_on_full_basic INTEGER NOT NULL DEFAULT 0,
                tax_regime TEXT NOT NULL DEFAULT 'new',
                declared_80c REAL NOT NULL DEFAULT 0,
                declared_80d REAL NOT NULL DEFAULT 0,
                declared_hra_exempt REAL NOT NULL DEFAULT 0,
                prior_tds_deducted REAL NOT NULL DEFAULT 0,
                join_date TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS establishment_settings (
                user_id INTEGER PRIMARY KEY,
                state TEXT NOT NULL DEFAULT 'Maharashtra',
                epf_registered INTEGER NOT NULL DEFAULT 0,
                esi_registered INTEGER NOT NULL DEFAULT 0,
                pt_registered INTEGER NOT NULL DEFAULT 1,
                lwf_registered INTEGER NOT NULL DEFAULT 1,
                gratuity_applicable INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS statutory_rule_versions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                effective_from TEXT NOT NULL,
                effective_to TEXT,
                rule_type TEXT NOT NULL,
                rule_key TEXT NOT NULL,
                description TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS employee_overrides (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                employee_id INTEGER NOT NULL,
                deduction_type TEXT NOT NULL, -- epf, esi, pt, lwf, tds, gratuity
                action TEXT NOT NULL, -- force_enable, force_disable
                reason TEXT NOT NULL,
                overridden_by INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (employee_id, deduction_type),
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
                FOREIGN KEY (employee_id) REFERENCES employees (id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                employee_id INTEGER NOT NULL,
                month TEXT NOT NULL, -- YYYY-MM
                present_days REAL NOT NULL DEFAULT 22,
                paid_leave_days REAL NOT NULL DEFAULT 0,
                unpaid_leave_days REAL NOT NULL DEFAULT 0,
                overtime_hours REAL NOT NULL DEFAULT 0,
                arrears REAL NOT NULL DEFAULT 0,
                incentives REAL NOT NULL DEFAULT 0,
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
                statutory_breakdown_json TEXT,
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
        if "is_admin" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0;")
        if "email_verified" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 0;")
            conn.execute("UPDATE users SET email_verified = 1;")
        if "business_type" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN business_type TEXT NOT NULL DEFAULT 'company';")
        # Never allow the public demo workspace account to hold admin privileges
        conn.execute("UPDATE users SET is_admin = 0 WHERE email = 'admin@payroll.local';")
        if "failed_attempts" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN failed_attempts INTEGER NOT NULL DEFAULT 0;")
        if "locked_until" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN locked_until TEXT;")

        emp_cols = {r["name"] for r in conn.execute("PRAGMA table_info(employees);").fetchall()}
        emp_migrations = [
            ("basic_salary", "REAL NOT NULL DEFAULT 0"),
            ("hra", "REAL NOT NULL DEFAULT 0"),
            ("da", "REAL NOT NULL DEFAULT 0"),
            ("conveyance_allowance", "REAL NOT NULL DEFAULT 0"),
            ("other_allowances", "REAL NOT NULL DEFAULT 0"),
            ("working_hours_per_day", "REAL NOT NULL DEFAULT 8.0"),
            ("state", "TEXT NOT NULL DEFAULT 'Maharashtra'"),
            ("age", "INTEGER NOT NULL DEFAULT 30"),
            ("gender", "TEXT NOT NULL DEFAULT 'Other'"),
            ("employment_category", "TEXT NOT NULL DEFAULT 'Permanent'"),
            ("is_disabled", "INTEGER NOT NULL DEFAULT 0"),
            ("existing_epf_member", "INTEGER NOT NULL DEFAULT 0"),
            ("epf_on_full_basic", "INTEGER NOT NULL DEFAULT 0"),
            ("tax_regime", "TEXT NOT NULL DEFAULT 'new'"),
            ("declared_80c", "REAL NOT NULL DEFAULT 0"),
            ("declared_80d", "REAL NOT NULL DEFAULT 0"),
            ("declared_hra_exempt", "REAL NOT NULL DEFAULT 0"),
            ("prior_tds_deducted", "REAL NOT NULL DEFAULT 0"),
        ]
        for col_name, col_def in emp_migrations:
            if col_name not in emp_cols:
                conn.execute(f"ALTER TABLE employees ADD COLUMN {col_name} {col_def};")
        conn.execute(
            """
            UPDATE employees
            SET basic_salary = ROUND(monthly_salary * 0.50, 2),
                hra = ROUND(monthly_salary * 0.25, 2),
                conveyance_allowance = ROUND(monthly_salary * 0.10, 2),
                other_allowances = ROUND(monthly_salary * 0.15, 2)
            WHERE basic_salary = 0 AND monthly_salary > 0;
            """
        )

        att_cols = {r["name"] for r in conn.execute("PRAGMA table_info(attendance);").fetchall()}
        if "arrears" not in att_cols:
            conn.execute("ALTER TABLE attendance ADD COLUMN arrears REAL NOT NULL DEFAULT 0;")
        if "incentives" not in att_cols:
            conn.execute("ALTER TABLE attendance ADD COLUMN incentives REAL NOT NULL DEFAULT 0;")

        ps_cols = {r["name"] for r in conn.execute("PRAGMA table_info(payslips);").fetchall()}
        if "statutory_breakdown_json" not in ps_cols:
            conn.execute("ALTER TABLE payslips ADD COLUMN statutory_breakdown_json TEXT;")

        cm_cols = {r["name"] for r in conn.execute("PRAGMA table_info(contact_messages);").fetchall()}
        if "status" not in cm_cols:
            conn.execute("ALTER TABLE contact_messages ADD COLUMN status TEXT NOT NULL DEFAULT 'Pending';")
        if "solution" not in cm_cols:
            conn.execute("ALTER TABLE contact_messages ADD COLUMN solution TEXT DEFAULT '';")
        if "resolved_at" not in cm_cols:
            conn.execute("ALTER TABLE contact_messages ADD COLUMN resolved_at TEXT;")

        seed_statutory_rules(conn)
        conn.commit()
    finally:
        conn.close()


def set_admin(email: str, is_admin: bool = True, db_path: Path | str | None = None) -> bool:
    """Grant or revoke admin privileges for a specific user email (blocks demo account)."""
    clean_email = (email or "").strip().lower()
    if not clean_email or clean_email == "admin@payroll.local":
        return False
    conn = get_db(db_path)
    try:
        cur = conn.execute(
            "UPDATE users SET is_admin = ? WHERE email = ?",
            (1 if is_admin else 0, clean_email),
        )
        conn.commit()
        return cur.rowcount > 0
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
            INSERT INTO users (email, full_name, company_name, password_hash, is_admin, email_verified, created_at)
            VALUES (?, ?, ?, ?, 0, 1, ?)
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

        conn.execute(
            """
            INSERT INTO establishment_settings (
                user_id, state, epf_registered, esi_registered, pt_registered, lwf_registered, gratuity_applicable, updated_at
            ) VALUES (?, 'Maharashtra', 1, 1, 1, 1, 0, ?)
            """,
            (user_id, now),
        )

        demo_employees = [
            # code, name, role, email, phone, monthly_salary, basic, hra, da, conv, other, wdays, ot_mult, plq, state, age, gender, regime, 80c, jdate
            ("EMP-01", "Maya Lin", "Lead Product Designer", "maya@brightspark.io", "+91-9876501001", 115000.0, 57500.0, 28750.0, 0.0, 8000.0, 20750.0, 22, 1.5, 12, "Maharashtra", 29, "Female", "new", 0.0, "2024-03-01"),
            ("EMP-02", "Jordan Patel", "Full-Stack Engineer", "jordan@brightspark.io", "+91-9876501002", 140000.0, 70000.0, 35000.0, 0.0, 10000.0, 25000.0, 22, 1.5, 12, "Karnataka", 32, "Male", "old", 150000.0, "2024-04-15"),
            ("EMP-03", "Sofia Gomez", "Growth & Operations", "sofia@brightspark.io", "+91-9876501003", 48000.0, 24000.0, 12000.0, 0.0, 4000.0, 8000.0, 22, 1.5, 12, "Uttar Pradesh", 27, "Female", "new", 0.0, "2024-06-10"),
            ("EMP-04", "Liam O'Connor", "Customer Success", "liam@brightspark.io", "+91-9876501004", 19500.0, 10500.0, 4500.0, 0.0, 2000.0, 2500.0, 22, 1.5, 12, "Maharashtra", 24, "Male", "new", 0.0, "2025-01-08"),
            ("EMP-05", "Aisha Khan", "AI & Data Analyst", "aisha@brightspark.io", "+91-9876501005", 92000.0, 46000.0, 23000.0, 0.0, 6000.0, 17000.0, 22, 1.75, 14, "Maharashtra", 28, "Female", "new", 0.0, "2025-02-20"),
            ("EMP-06", "Noah Kim", "QA & Support Specialist", "noah@brightspark.io", "+91-9876501006", 18000.0, 9500.0, 4000.0, 0.0, 1500.0, 3000.0, 22, 1.5, 12, "Uttar Pradesh", 23, "Male", "new", 0.0, "2025-05-12"),
        ]

        emp_ids = []
        for (
            code, name, role, email, phone, sal, basic, hra, da, conv, other,
            wdays, otm, plq, state, age, gender, regime, dec80c, jdate
        ) in demo_employees:
            c = conn.execute(
                """
                INSERT INTO employees (
                    user_id, emp_code, full_name, role, email, phone,
                    monthly_salary, basic_salary, hra, da, conveyance_allowance, other_allowances,
                    working_days_per_month, overtime_multiplier, paid_leave_quota,
                    state, age, gender, tax_regime, declared_80c,
                    join_date, is_active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    user_id, code, name, role,
                    encrypt_value(email, fernet), encrypt_value(phone, fernet),
                    sal, basic, hra, da, conv, other,
                    wdays, otm, plq, state, age, gender, regime, dec80c, jdate, now,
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
            (emp_ids[0], current_month, "Diwali Festival Bonus", 5000.0),
            (emp_ids[1], current_month, "Diwali Festival Bonus", 6000.0),
            (emp_ids[2], current_month, "Diwali Festival Bonus", 3000.0),
            (emp_ids[3], current_month, "Diwali Festival Bonus", 1500.0),
            (emp_ids[4], current_month, "Diwali Festival Bonus", 4500.0),
            (emp_ids[5], current_month, "Diwali Festival Bonus", 1500.0),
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
        if "is_admin" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0;")
        if "email_verified" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 0;")
            conn.execute("UPDATE users SET email_verified = 1;")
        if "business_type" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN business_type TEXT NOT NULL DEFAULT 'company';")
        # Never allow the public demo workspace account to hold admin privileges
        conn.execute("UPDATE users SET is_admin = 0 WHERE email = 'admin@payroll.local';")
        if "failed_attempts" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN failed_attempts INTEGER NOT NULL DEFAULT 0;")
        if "locked_until" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN locked_until TEXT;")

        emp_cols = {r["name"] for r in conn.execute("PRAGMA table_info(employees);").fetchall()}
        emp_migrations = [
            ("basic_salary", "REAL NOT NULL DEFAULT 0"),
            ("hra", "REAL NOT NULL DEFAULT 0"),
            ("da", "REAL NOT NULL DEFAULT 0"),
            ("conveyance_allowance", "REAL NOT NULL DEFAULT 0"),
            ("other_allowances", "REAL NOT NULL DEFAULT 0"),
            ("working_hours_per_day", "REAL NOT NULL DEFAULT 8.0"),
            ("state", "TEXT NOT NULL DEFAULT 'Maharashtra'"),
            ("age", "INTEGER NOT NULL DEFAULT 30"),
            ("gender", "TEXT NOT NULL DEFAULT 'Other'"),
            ("employment_category", "TEXT NOT NULL DEFAULT 'Permanent'"),
            ("is_disabled", "INTEGER NOT NULL DEFAULT 0"),
            ("existing_epf_member", "INTEGER NOT NULL DEFAULT 0"),
            ("epf_on_full_basic", "INTEGER NOT NULL DEFAULT 0"),
            ("tax_regime", "TEXT NOT NULL DEFAULT 'new'"),
            ("declared_80c", "REAL NOT NULL DEFAULT 0"),
            ("declared_80d", "REAL NOT NULL DEFAULT 0"),
            ("declared_hra_exempt", "REAL NOT NULL DEFAULT 0"),
            ("prior_tds_deducted", "REAL NOT NULL DEFAULT 0"),
        ]
        for col_name, col_def in emp_migrations:
            if col_name not in emp_cols:
                conn.execute(f"ALTER TABLE employees ADD COLUMN {col_name} {col_def};")
        conn.execute(
            """
            UPDATE employees
            SET basic_salary = ROUND(monthly_salary * 0.50, 2),
                hra = ROUND(monthly_salary * 0.25, 2),
                conveyance_allowance = ROUND(monthly_salary * 0.10, 2),
                other_allowances = ROUND(monthly_salary * 0.15, 2)
            WHERE basic_salary = 0 AND monthly_salary > 0;
            """
        )

        att_cols = {r["name"] for r in conn.execute("PRAGMA table_info(attendance);").fetchall()}
        if "arrears" not in att_cols:
            conn.execute("ALTER TABLE attendance ADD COLUMN arrears REAL NOT NULL DEFAULT 0;")
        if "incentives" not in att_cols:
            conn.execute("ALTER TABLE attendance ADD COLUMN incentives REAL NOT NULL DEFAULT 0;")

        ps_cols = {r["name"] for r in conn.execute("PRAGMA table_info(payslips);").fetchall()}
        if "statutory_breakdown_json" not in ps_cols:
            conn.execute("ALTER TABLE payslips ADD COLUMN statutory_breakdown_json TEXT;")

        cm_cols = {r["name"] for r in conn.execute("PRAGMA table_info(contact_messages);").fetchall()}
        if "status" not in cm_cols:
            conn.execute("ALTER TABLE contact_messages ADD COLUMN status TEXT NOT NULL DEFAULT 'Pending';")
        if "solution" not in cm_cols:
            conn.execute("ALTER TABLE contact_messages ADD COLUMN solution TEXT DEFAULT '';")
        if "resolved_at" not in cm_cols:
            conn.execute("ALTER TABLE contact_messages ADD COLUMN resolved_at TEXT;")

        seed_statutory_rules(conn)
        conn.commit()
    finally:
        conn.close()


def set_admin(email: str, is_admin: bool = True, db_path: Path | str | None = None) -> bool:
    """Grant or revoke admin privileges for a specific user email (blocks demo account)."""
    clean_email = (email or "").strip().lower()
    if not clean_email or clean_email == "admin@payroll.local":
        return False
    conn = get_db(db_path)
    try:
        cur = conn.execute(
            "UPDATE users SET is_admin = ? WHERE email = ?",
            (1 if is_admin else 0, clean_email),
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()

    try:
        if Path(db_path or DB_PATH).exists():
            os.chmod(str(db_path or DB_PATH), 0o600)
    except OSError:
        pass
