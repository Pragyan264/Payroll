# TinyPay AI — Payroll SaaS for Tiny Teams (< 10 Workers)

**TinyPay AI** is a full-stack, security-hardened Payroll AI SaaS built for small businesses employing **fewer than 10 workers** (capped at **9 active employees**). It eliminates hours of manual monthly spreadsheet work by automating attendance, paid/unpaid leave accounting, overtime pay, festival bonuses, **one-click payroll**, **ReportLab PDF payslips**, **Matplotlib charts**, and **AI payroll insights**.

---

## Key Features

1. **Employee Management (Tiny-Team Focused)**
   - Store worker details (`emp_code`, full name, role, encrypted email & phone, monthly base salary, working days/month, overtime multiplier, annual paid leave quota, join date).
   - Enforces a `< 10` workers cap (`MAX_TINY_TEAM_SIZE = 9` active workers).
   - Automatically renumbers active workers sequentially (`EMP-01`, `EMP-02`, ...) whenever a worker is added, removed, or the dashboard loads.

2. **Attendance Tracking**
   - Record monthly `present_days`, `paid_leave_days`, `unpaid_leave_days`, `overtime_hours`, and notes per worker.
   - Includes a one-click **Mark All Present** action for the selected month.

3. **Paid Leave Management**
   - Tracks each worker's annual `paid_leave_quota` across prior months in the same calendar year.
   - Paid leaves within the available quota do not reduce salary; any excess paid leave automatically overflows into `effective_unpaid_days` with an AI alert.

4. **Unpaid Leave Calculation**
   - Automatically deducts pro-rata salary for unpaid absences (and any paid-leave quota overflow).

5. **Overtime Calculator**
   - Dedicated **Log Overtime** modal (`⏱ Log Overtime`) and inline **+ Set OT** button in the table so overtime hours can be updated without overwriting attendance/leave days.
   - Live preview of hourly rate, multiplier (e.g. `1.5x`, `1.75x`), and estimated overtime payout.

6. **Festival Bonuses & Incentives**
   - Add bonuses for an individual worker or apply a festival bonus across the **entire tiny team** in one click.

7. **One-Click Payroll & CSV Export**
   - Powered by **Pandas** vectorized DataFrame calculations (`build_payroll_dataframe`, `run_one_click_payroll`).
   - Persists finalized monthly runs (`payroll_runs`) and individual payslips (`payslips`) in SQLite, and supports one-click CSV export.

8. **Downloadable PDF Payslips (ReportLab)**
   - Interactive **3D Payslip Preview** modal plus downloadable corporate PDF payslips (`Payslip_<EMP_CODE>_<YYYY-MM>.pdf`) with earnings, deductions, attendance summary, leave balance, and net payable salary.

9. **Charts & Reports (Matplotlib)**
   - Server-rendered base64 PNG charts:
     - **Employee Compensation Breakdown** (stacked bar: Base + Overtime + Festival Bonus - Unpaid Deduction)
     - **Payroll Cost Mix** (donut chart)
     - **Finalized Payroll Runs Trend** (Gross vs. Net line/area chart)

10. **AI Payroll Copilot**
    - Surfaces automatic insights from the monthly Pandas DataFrame (overtime leaders, unpaid leave deductions, paid leave quota overflows, bonus share, and estimated time saved).
    - Natural-language Q&A (e.g., *"Who has the highest overtime?"*, *"What if I give everyone $250 festival bonus?"*, *"Summarize unpaid leave deductions"*).

---

## Visual & 3D Design

- **Color Palette**:
  - **Deep Sage Green** (`#4B5A50`) — primary surfaces, headers, buttons, and table accents
  - **Warm Ivory** (`#F1EEE3`) — canvas background, frosted cards, and chart surfaces
  - **Vibrant Vermillion Red** (`#E34234`) — focal **One-Click Payroll** CTA, live status indicator, deduction highlights, and chart accents
- **3D Elements**:
  - Interactive **Three.js** WebGL floating 3D geometry background (`three_bg.js`) reacting to cursor movement.
  - Mouse-tracking **3D Tilt Glassmorphic KPI Cards** and **3D Payslip Preview Card** (`perspective(900px) rotateX/rotateY` with specular sheen).

---

## Tech Stack

| Purpose | Tool / Library |
| :--- | :--- |
| Language | Python 3.14 |
| Backend | Flask |
| Authentication | Flask-Login, Argon2id (`argon2-cffi`), TOTP 2FA (`pyotp`) |
| Frontend | HTML, CSS, JavaScript, Three.js |
| Database | SQLite (`payroll.db`) |
| Data Processing | Pandas |
| Charts & Reports | Matplotlib |
| PDF Payslips | ReportLab |
| Encryption & Backups | `cryptography` (Fernet AES-128-CBC + HMAC-SHA256), `gzip` |
| Testing | Pytest |

---

## Payroll Calculation Formulas

For each active employee in month `YYYY-MM`:

- `daily_rate = monthly_salary / working_days_per_month`
- `hourly_rate = daily_rate / 8`
- `available_paid_leave = max(0, paid_leave_quota - prior_paid_leave_used_in_year)`
- `covered_paid_leave = min(paid_leave_days, available_paid_leave)`
- `paid_leave_overflow = max(0, paid_leave_days - covered_paid_leave)`
- `effective_unpaid_days = unpaid_leave_days + paid_leave_overflow`
- `overtime_pay = overtime_hours * hourly_rate * overtime_multiplier`
- `unpaid_deduction = effective_unpaid_days * daily_rate`
- `gross_pay = monthly_salary + overtime_pay + bonus_total`
- `net_pay = max(0, gross_pay - unpaid_deduction)`

---

## Security Protections

1. **Strong Authentication**
   - **Argon2id** password hashing (`argon2.PasswordHasher`) with automatic rehash on login for legacy hashes.
   - **Strong Password Policy** on registration: minimum 10 characters with uppercase, lowercase, numeric, and special characters.
   - **Two-Factor Authentication (2FA)**: TOTP (`pyotp`) configurable from the **Security** modal (`POST /api/security/2fa/setup`, `/enable`, `/disable`) and enforced at `/login/2fa`.
   - **Brute-Force Lockout**: 5 consecutive failed logins lock the account for 15 minutes (`HTTP 429`) and log `LOGIN_LOCKED` to `audit_logs`.

2. **Database Protection**
   - **Field-Level PII Encryption**: Employee `email` and `phone` are encrypted at rest with Fernet (`enc::...`) using `.payroll.key` (or `PAYROLL_ENCRYPTION_KEY` environment variable) and decrypted transparently in Python.
   - **Parameterized SQL**: All SQLite queries use `?` parameter binding.
   - **Restricted File Permissions**: `0o600` applied to `payroll.db`, `.payroll.key`, and backup files (`0o700` on `backups/`).

3. **Protection Against Cyberattacks**
   - **CSRF Protection**: Per-session CSRF tokens validated via `hmac.compare_digest` on all `POST`, `PUT`, `DELETE`, and `PATCH` requests.
   - **XSS & Security Headers**: `escapeHtml()` DOM sanitization in `app.js`, Jinja2 autoescaping, `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, `HttpOnly`, and `SameSite=Lax` cookies.
   - **Rate Limiting & Payload Cap**: Sliding-window rate limiter (`15 req/min` on auth routes, `120 req/min` on `/api/*`, returning `429` with `Retry-After`) and `2 MB` `MAX_CONTENT_LENGTH` limit.

4. **Secure Backups & Restore Testing**
   - **Automatic & On-Demand Encrypted Backups**: `auto_backup_if_due` creates gzipped, Fernet-encrypted SQLite backups (`backups/payroll_backup_YYYYMMDD_HHMMSS.db.gz.enc`) every 24 hours and on demand from the **Security** modal.
   - **Backup Restoration Testing**: `POST /api/security/backups/test-restore` decrypts the backup into a temporary SQLite database, runs `PRAGMA integrity_check`, verifies core tables (`users`, `employees`, `payroll_runs`), and logs the result.

---

## Project Structure

```text
Payroll/
├── run.py                          # Application entrypoint (127.0.0.1:5000)
├── requirements.txt                # Python dependencies
├── README.md                       # Project documentation
├── payroll.db                      # SQLite database (auto-created & seeded)
├── .payroll.key                    # Fernet encryption key (auto-generated)
├── backups/                        # Encrypted .db.gz.enc backups
├── tests/
│   └── test_payroll.py             # Pytest suite (payroll, auth, security, backups)
└── payroll_app/
    ├── __init__.py                 # Flask app factory, auth, security gate, REST APIs
    ├── db.py                       # SQLite schema, migrations, demo data seeding
    ├── payroll_engine.py           # Pandas payroll engine & AI Copilot
    ├── charts.py                   # Matplotlib base64 PNG chart generator
    ├── payslip_pdf.py              # ReportLab PDF payslip generator
    ├── security.py                 # Argon2id, Fernet, TOTP 2FA, CSRF, rate limiter, backups
    ├── static/
    │   ├── css/styles.css          # Deep Sage, Warm Ivory & Vermillion 3D UI styles
    │   └── js/
    │       ├── app.js              # Dashboard state, modals, 3D tilt, Security Center
    │       └── three_bg.js         # Three.js interactive 3D WebGL background
    └── templates/
        ├── dashboard.html          # Main payroll & AI copilot dashboard
        ├── login.html              # Sign-in page
        ├── login_2fa.html          # 2FA verification page
        └── register.html           # Workspace registration page
```

---

## Database Schema

- `users`: `id`, `email`, `full_name`, `company_name`, `password_hash`, `totp_secret`, `totp_enabled`, `failed_attempts`, `locked_until`, `created_at`
- `employees`: `id`, `user_id`, `emp_code`, `full_name`, `role`, `email` (encrypted), `phone` (encrypted), `monthly_salary`, `working_days_per_month`, `overtime_multiplier`, `paid_leave_quota`, `join_date`, `is_active`, `created_at`
- `attendance`: `id`, `employee_id`, `month`, `present_days`, `paid_leave_days`, `unpaid_leave_days`, `overtime_hours`, `notes`, `updated_at`
- `bonuses`: `id`, `employee_id`, `month`, `title`, `amount`, `created_at`
- `payroll_runs`: `id`, `user_id`, `month`, `employee_count`, `total_gross`, `total_deductions`, `total_net`, `status`, `generated_at`
- `payslips`: `id`, `payroll_run_id`, `employee_id`, `month`, `base_salary`, `working_days`, `present_days`, `paid_leave_days`, `unpaid_leave_days`, `overtime_hours`, `overtime_pay`, `bonus_total`, `unpaid_deduction`, `gross_pay`, `net_pay`, `paid_leave_remaining`, `generated_at`
- `audit_logs`: `id`, `user_id`, `event_type`, `detail`, `ip_address`, `created_at`

---

## API Endpoints

- **Auth & Pages**: `GET/POST /login`, `GET/POST /login/2fa`, `GET/POST /register`, `GET /logout`, `GET /`
- **Payroll & Data**:
  - `GET /api/overview?month=YYYY-MM`
  - `POST /api/employees`, `PUT /api/employees/<emp_id>`, `DELETE /api/employees/<emp_id>`
  - `POST /api/attendance`, `POST /api/attendance/mark-all-present`
  - `POST /api/overtime`
  - `POST /api/bonuses`, `DELETE /api/bonuses/<bonus_id>`
  - `POST /api/payroll/run`
  - `GET /api/payslips/<emp_id>/pdf?month=YYYY-MM`
  - `GET /api/payroll/export-csv?month=YYYY-MM`
  - `POST /api/ai/ask`
- **Security & Backups**:
  - `GET /api/security/status`
  - `POST /api/security/2fa/setup`, `/api/security/2fa/enable`, `/api/security/2fa/disable`
  - `POST /api/security/backups/create`, `POST /api/security/backups/test-restore`
  - `GET /api/security/backups/<filename>`

---

## Setup & Running

1. **Install dependencies**:
   ```powershell
   python -m pip install -r requirements.txt
   ```
2. **Optional environment variables**:
   - `PAYROLL_SECRET_KEY`: Flask session secret key
   - `PAYROLL_ENCRYPTION_KEY`: Base64 Fernet key (auto-generated into `.payroll.key` if omitted)
3. **Start the server**:
   ```powershell
   python run.py
   ```
4. **Open in browser**: `http://127.0.0.1:5000`
   - **Demo Credentials**: `admin@payroll.local` / `Admin@12345!`

---

## Running Tests

```powershell
python -m pytest -v
```
