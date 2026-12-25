# memory.md — Project Memory

## 1. Current Project Status
- **Status**: Production-ready local SaaS build; all **18 Pytest unit & integration tests** pass (`python -m pytest -v`).
- **Workspace**: `c:\Users\PERSONAL\OneDrive\Desktop\Payroll`
- **Database**: SQLite (`payroll.db`) initialized and migrated; demo workspace (`admin@payroll.local` / `Admin@12345!`) is active with `is_admin = 0`.

---

## 2. Completed Features
- Core tiny-team (`< 10` workers) payroll engine in Pandas, ReportLab INR PDF payslips, Matplotlib charts, and AI Payroll Copilot.
- Complete Indian FY 2026–27 Tax & Statutory Engine: New/Old TDS regimes, EPF (50% allowance add-back), ESI, state-wise PT (skipped in UP/Delhi/Haryana/Rajasthan), state-wise LWF, and employer-only Gratuity liability.
- Security suite: Argon2id, strong password policy, email verification, password reset links, QR TOTP 2FA, brute-force lockout, Fernet PII encryption, CSRF, CSP, rate limiting, and encrypted backup/restore tests.
- UI & Pages: Deep Sage Green + Warm Ivory + Vibrant Vermillion Red 3D theme, 6-column non-scrolling table, WhatsApp salary notifications, Admin Panel (`/admin`), Privacy Policy, Terms & Conditions, FAQ (`/faq`), Cookie Consent Banner, Custom 404 page, and 3-column Footer.

---

## 3. Important Decisions
- **Global Python Environment**: Windows Application Control policy blocked `.venv` C-extension DLLs (e.g. `pandas._libs.tslibs.period`), so dependencies are installed and run via the global Python 3.14 interpreter (`python run.py`, `python -m pytest -v`).
- **Working Days & Per-Day Salary**: `Working Days = Present Days + Paid Leaves + Unpaid Leaves`. Per-day salary is always `Monthly Salary / Working Days` (never divided by `present_days`).
- **Demo Account Isolation**: `admin@payroll.local` is permanently forced to `is_admin = 0` in `init_db()` and `set_admin()` so demo visitors can never access `/admin`.
- **Establishment State Sync**: Updating the establishment state in **⚖️ Statutory Setup** syncs `state` across all active workers by default (`apply_state_to_all = True`).
- **No Library Names in UI**: End-user dashboard text must not expose internal library names like "Pandas" or "Matplotlib".

---

## 4. Known Bugs / Notes
- `Flask-Login` 0.6.3 emits a Python 3.14 `DeprecationWarning` for `datetime.utcnow()` internally during cookie expiry calculation; all application code uses `datetime.now(timezone.utc)`.
- When `SMTP_HOST` is not set in local dev mode, verification and password reset links are displayed directly in a dev helper box on `/verify-email` and `/forgot-password`.

---

## 5. Current Technology Stack
- Python 3.14, Flask 3.1, Flask-Login, Pandas, Matplotlib, ReportLab, SQLite 3, `argon2-cffi`, `pyotp`, `qrcode`, `cryptography` (Fernet), Three.js (`r128`), Pytest.

---

## 6. Things AI Should Remember
- Never exceed `MAX_TINY_TEAM_SIZE = 9` active workers.
- Never deduct Gratuity from employee `net_pay`.
- Always run `python -m pytest -v` after modifying backend, tax, security, or template logic.
- Always keep `employee` PII (`email`, `phone`) encrypted in SQLite via `encrypt_value` / `decrypt_value`.
- Footer owner label is currently intentionally set to `Owner of this product: Pending` and GitHub handle was removed per user request.

---

## 7. Last Completed Task
- Created project governance documentation suite: `PRD.md`, `Architecture.md`, `rules.md`, `Design.md`, `Tasks.md`, and `memory.md`.
- Previously completed: Added `working_hours_per_day` option across employee forms, **📅 Working Days / Hrs** modal, **⏱ Log Overtime** modal, payroll table, APIs, and tests (`18 passed`).
