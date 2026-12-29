# Tasks.md — Development Task Tracker

## Core Payroll & Tiny-Team Engine
- [x] Flask + SQLite + Flask-Login project setup (`payroll_app/`)
- [x] Employee management CRUD with `< 10` workers cap (`MAX_TINY_TEAM_SIZE = 9`)
- [x] Sequential employee renumbering (`EMP-01`..`EMP-0N`) on add, delete, and overview load
- [x] Attendance tracking (`present_days`, `paid_leave_days`, `unpaid_leave_days`, `arrears`, `incentives`) + Mark All Present
- [x] Working days formula enforced: `Working Days = Present Days + Paid Leaves + Unpaid Leaves`
- [x] Per-day salary calculated over total working days (`monthly_salary / working_days`)
- [x] Monthly Working Days & Per-Day Working Hours configuration (`📅 Working Days / Hrs` & `⏱ Log Overtime`)
- [x] Paid leave annual quota tracking with automatic overflow to unpaid leave
- [x] Overtime calculator with configurable `working_hours_per_day` and `overtime_multiplier`
- [x] Festival bonuses & incentives (single worker or entire tiny team)
- [x] One-click payroll generation (`payroll_runs` + immutable `payslips` snapshots)
- [x] ReportLab PDF payslip generation & CSV / Compliance CSV exports
- [x] Matplotlib charts (Compensation Breakdown, Cost Mix, Payroll Trend)
- [x] AI Payroll Copilot (automatic insights + natural-language Q&A + bonus simulation)

## Automated Indian Payroll Tax & Statutory Engine
- [x] Versioned statutory rules database (`statutory_rule_versions`)
- [x] Establishment statutory settings (`establishment_settings`) with state sync across workers
- [x] FY 2026–27 Income Tax (TDS) for New & Old regimes, age slabs, 87A rebate, surcharge, marginal relief, 4% cess
- [x] 50% allowance add-back rule for statutory wage calculation
- [x] Automatic eligibility & self-adjustment engine for EPF, ESI, PT, LWF, TDS, and Gratuity
- [x] Documented admin statutory overrides with illegal-override guardrails
- [x] Clear table labels (`Paid Leave Bal: X/Yd`, `Present/Working`, `Working: Xd`)

## Security, Auth & Compliance
- [x] Argon2id password hashing + 10-character strong password policy
- [x] Email verification flow (`/verify-email`, `/verify-email/resend`, `/verify-email/<token>`)
- [x] Password reset via expiring SHA-256 email links (`/forgot-password`, `/reset-password/<token>`)
- [x] TOTP 2FA with scannable QR code generation (`qrcode` + `pyotp`)
- [x] Brute-force login lockout (5 failed attempts -> 15 min lock, HTTP 429)
- [x] Fernet (AES-128 + HMAC) encryption at rest for employee email & phone
- [x] CSRF protection, XSS escaping, CSP & security headers, and sliding-window rate limiting
- [x] Automated & on-demand encrypted database backups + integrity restore testing

## UI, Pages & Integrations
- [x] Deep Sage Green (`#4B5A50`), Warm Ivory (`#F1EEE3`), Vibrant Vermillion Red (`#E34234`) 3D UI
- [x] WhatsApp payroll notification modal & `wa.me` / Twilio delivery
- [x] **Company vs. Shop** account type selection on `/register` (Shop accounts hide all tax/statutory controls, calculations, and tax lines)
- [x] **Contact Us** page (`/contact`) with required consent checkbox, Fernet-encrypted PII, `Pending`/`Solved` history, follow-up reference, and admin lock after `Solved`
- [x] **Admin & Client Notification System** (`🔔 Alerts` bell + dropdown, isolated strictly to admins on new queries and to the originating client when solved)
- [x] Admin Panel (`/admin`) restricted to `is_admin = 1` (demo user permanently blocked) with Pending Inquiries KPI & solver
- [x] Privacy Policy (`/privacy`), Terms & Conditions (`/terms`), FAQ (`/faq`), and Custom 404 (`/404`)
- [x] Cookie consent banner without FOUC (`hidden` attribute)
- [x] 3-column Footer branded for **Pragyan Solutions** (`Company: Pragyan Solutions`, Instagram `@pragyansolutions`), product numbers, Contact Us, and social handles
- [x] Comprehensive `README.md` and project governance docs (`PRD.md`, `Architecture.md`, `rules.md`, `Design.md`, `Tasks.md`, `memory.md`)

## Pending / Future Enhancements
- [ ] Configure production `SMTP_*` and `TWILIO_*` environment variables for live email/WhatsApp dispatch
- [x] Set final Product Owner name in `footer.html` (`Pragyan Solutions`)
- [ ] Add multi-year FY rule switcher UI for historical/upcoming Indian budgets
