# Architecture.md — System Architecture

## 1. Technology Stack
- **Language**: Python 3.14
- **Web Framework**: Flask 3.x (`create_app` factory pattern)
- **Authentication**: Flask-Login + Argon2id (`argon2-cffi`) + TOTP 2FA (`pyotp` + `qrcode`)
- **Database**: SQLite 3 (`payroll.db`) with WAL-safe backup (`sqlite3.Connection.backup`)
- **Data Processing**: Pandas (`build_payroll_dataframe`)
- **Charts**: Matplotlib (`Agg` backend -> base64 PNG data URIs)
- **PDF Generation**: ReportLab (`SimpleDocTemplate` -> in-memory PDF bytes)
- **Encryption & Backups**: `cryptography.fernet.Fernet` + `gzip`
- **Frontend**: Vanilla HTML5, CSS3, ES6+ JavaScript, Three.js (`r128` WebGL background)
- **Testing**: Pytest

---

## 2. Frontend Structure
Located in `payroll_app/templates/` and `payroll_app/static/`:
- **Templates**:
  - `dashboard.html` — Main workspace: KPIs, 6-column payroll table, charts, AI Copilot, Festival Bonuses, Recent Runs, and modals (Add/Edit Worker, Monthly Working Days/Hrs, Attendance/OT, Quick Overtime, Festival Bonus, Statutory Setup, Tax/Rules Breakdown, 3D Payslip Preview, WhatsApp Notification, Security Center).
  - `admin.html` — Admin Panel (`/admin`) showing all registered users (`Company`/`Shop`), 2FA/lockout stats, Pending Contact Inquiries & Solutions, and system audit logs.
  - `login.html`, `login_2fa.html`, `register.html`, `verify_email.html`, `forgot_password.html`, `reset_password.html` — Authentication, `Company`/`Shop` registration, & recovery flows.
  - `contact.html`, `privacy.html`, `terms.html`, `faq.html`, `404.html` — Contact Us (with consent + previous inquiry solutions), legal, help, and error pages.
  - `footer.html`, `cookie_banner.html`, `notification_bell.html` — Shared partials included across pages.
- **Static Assets**:
  - `static/css/styles.css` — Deep Sage Green (`#4B5A50`), Warm Ivory (`#F1EEE3`), Vibrant Vermillion Red (`#E34234`) design system, 3D tilt cards, modals, notifications dropdown, and responsive grids.
  - `static/js/app.js` — Dashboard state (`Company` vs `Shop` adaptive UI), `fetch()` API wrapper (auto-attaching `X-CSRFToken`), `escapeHtml()` XSS sanitization, modal controllers, and live calculators.
  - `static/js/admin.js` — Admin panel user directory, unlock/role-toggle actions, and Contact Us inquiry resolution.
  - `static/js/notifications.js` — Polling notification bell (`15s`), unread badge, and mark-read actions.
  - `static/js/three_bg.js` — Interactive Three.js 3D floating geometry canvas.
  - `static/js/cookie_banner.js` — `localStorage`-backed cookie consent controller.

---

## 3. Backend Structure
Located in `payroll_app/`:
- `__init__.py` — Flask app factory, security gate (`before_request` rate limiting & CSRF, `after_request` CSP/security headers), auth routes, payroll/employee/attendance/overtime/working-days/statutory/admin/security REST APIs, and `404` handler.
- `db.py` — SQLite connection helper (`PRAGMA foreign_keys = ON`), schema creation, safe `ALTER TABLE` migrations, `set_admin()`, and demo data seeding.
- `statutory_rules.py` — Versioned statutory rules seed (`DEFAULT_RULES`) and date-effective rule loader (`load_rules_for_month`).
- `indian_payroll.py` — FY 2026–27 Income Tax slab/rebate/surcharge/cess calculator (`compute_annual_income_tax`), 50% allowance add-back calculator (`compute_statutory_wage`), and Self-Adjustment Engine (`evaluate_employee_deductions`).
- `payroll_engine.py` — Pandas payroll DataFrame builder, one-click payroll persistence, AI insights/Q&A, and WhatsApp message formatter.
- `charts.py` — Matplotlib server-side chart generator (`breakdown`, `mix`, `trend`).
- `payslip_pdf.py` — ReportLab INR statutory PDF payslip generator.
- `security.py` — Password policy, Argon2id hashing, Fernet PII encryption, TOTP 2FA + QR generator, CSRF, sliding-window `RateLimiter`, SMTP email sender, and encrypted backup/restore-test utilities.

---

## 4. Database Schema
- `users`: `id`, `email`, `full_name`, `company_name`, `business_type` (`'company'`/`'shop'`), `password_hash`, `totp_secret`, `totp_enabled`, `is_admin`, `email_verified`, `failed_attempts`, `locked_until`, `created_at`
- `employees`: `id`, `user_id`, `emp_code`, `full_name`, `role`, `email` (Fernet), `phone` (Fernet), `monthly_salary`, `basic_salary`, `hra`, `da`, `conveyance_allowance`, `other_allowances`, `working_days_per_month`, `working_hours_per_day`, `overtime_multiplier`, `paid_leave_quota`, `state`, `age`, `gender`, `employment_category`, `is_disabled`, `existing_epf_member`, `epf_on_full_basic`, `tax_regime`, `declared_80c`, `declared_80d`, `declared_hra_exempt`, `prior_tds_deducted`, `join_date`, `is_active`, `created_at`
- `establishment_settings`: `user_id`, `state`, `epf_registered`, `esi_registered`, `pt_registered`, `lwf_registered`, `gratuity_applicable`, `updated_at`
- `statutory_rule_versions`: `id`, `effective_from`, `effective_to`, `rule_type`, `rule_key`, `description`, `payload_json`, `created_at`
- `employee_overrides`: `id`, `user_id`, `employee_id`, `deduction_type`, `action`, `reason`, `overridden_by`, `created_at`
- `attendance`: `id`, `employee_id`, `month`, `present_days`, `paid_leave_days`, `unpaid_leave_days`, `overtime_hours`, `arrears`, `incentives`, `notes`, `updated_at`
- `bonuses`: `id`, `employee_id`, `month`, `title`, `amount`, `created_at`
- `payroll_runs`: `id`, `user_id`, `month`, `employee_count`, `total_gross`, `total_deductions`, `total_net`, `status`, `generated_at`
- `payslips`: `id`, `payroll_run_id`, `employee_id`, `month`, `base_salary`, `working_days`, `present_days`, `paid_leave_days`, `unpaid_leave_days`, `overtime_hours`, `overtime_pay`, `bonus_total`, `unpaid_deduction`, `gross_pay`, `net_pay`, `paid_leave_remaining`, `statutory_breakdown_json`, `generated_at`
- `contact_messages`: `id`, `user_id`, `full_name`, `email` (Fernet), `phone` (Fernet), `subject`, `message`, `consent_accepted`, `consent_at`, `status` (`'Pending'`/`'Solved'`), `solution`, `resolved_at`, `ip_address`, `created_at`
- `notifications`: `id`, `user_id`, `contact_id`, `role_target` (`'admin'`/`'client'`), `title`, `message`, `link`, `is_read`, `created_at`
- `audit_logs`: `id`, `user_id`, `event_type`, `detail`, `ip_address`, `created_at`
- `password_resets` & `email_verifications`: `id`, `user_id`, `token_hash` (SHA-256), `expires_at`, `used_at`, `created_at`

---

## 5. API Endpoints
- **Pages & Auth**: `GET/POST /login`, `GET/POST /login/2fa`, `GET/POST /register`, `GET /verify-email`, `POST /verify-email/resend`, `GET /verify-email/<token>`, `GET/POST /forgot-password`, `GET/POST /reset-password/<token>`, `GET /logout`, `GET /`, `GET/POST /contact`, `GET /privacy`, `GET /terms`, `GET /faq`, `GET /admin`
- **Payroll & Employees**:
  - `GET /api/overview?month=YYYY-MM`
  - `POST /api/employees`, `PUT /api/employees/<id>`, `DELETE /api/employees/<id>`
  - `POST /api/attendance`, `POST /api/attendance/mark-all-present`, `POST /api/overtime`, `POST /api/working-days`
  - `POST /api/bonuses`, `DELETE /api/bonuses/<id>`
  - `POST /api/payroll/run`, `GET /api/payslips/<id>/pdf`, `GET /api/payroll/export-csv`, `GET /api/payroll/compliance-report`
  - `POST /api/employees/<id>/whatsapp`
  - `POST /api/ai/ask`
- **Statutory & Overrides** *(Company accounts)*: `GET/PUT /api/establishment`, `GET /api/statutory-rules`, `POST /api/employees/<id>/overrides`, `DELETE /api/employees/<id>/overrides/<type>`
- **Notifications**: `GET /api/notifications`, `POST /api/notifications/<id>/read`, `POST /api/notifications/read-all`
- **Security & Admin**: `GET /api/security/status`, `POST /api/security/2fa/setup|enable|disable`, `POST /api/security/backups/create|test-restore`, `GET /api/security/backups/<file>`, `GET /api/admin/users`, `POST /api/admin/users/<id>/unlock|toggle-admin`, `POST /api/admin/contacts/<id>/resolve`

---

## 6. Authentication Flow
1. User registers at `/register` (10+ char strong password policy) -> password hashed with Argon2id -> SHA-256 verification token created -> redirected to `/verify-email`.
2. User clicks `/verify-email/<token>` -> `email_verified = 1`.
3. User signs in at `/login` -> brute-force lockout checked -> Argon2id verified -> if `totp_enabled = 1`, redirected to `/login/2fa` -> Flask-Login session cookie (`HttpOnly`, `SameSite=Lax`) issued.

---

## 7. Data Flow
`Frontend (app.js)` -> `CSRF + Rate Limit Gate` -> `Flask Route` -> `SQLite (encrypted PII decrypted in Python)` + `statutory_rule_versions` -> `indian_payroll.py` + `Pandas (payroll_engine.py)` -> `JSON / Matplotlib PNG / ReportLab PDF / CSV`.

---

## 8. Third-Party Integrations
- **SMTP Email** (`smtplib` via `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `SMTP_FROM`): Sends email verification and password reset links (falls back to local dev link when `SMTP_HOST` is unset in debug/testing).
- **WhatsApp Delivery**: Generates `https://wa.me/<phone>?text=...` click-to-chat links by default, and supports optional automated delivery via **Twilio WhatsApp API** (`TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_WHATSAPP_FROM`).
- **Three.js CDN** (`cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js`): Ambient 3D WebGL background.
