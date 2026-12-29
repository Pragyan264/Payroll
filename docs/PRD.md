# PRD.md — Product Requirements Document

## 1. Product Overview
**TinyPay AI** is an automated, security-hardened Indian Payroll & Tax SaaS web application purpose-built for small businesses employing **fewer than 10 workers** (hard-capped at **9 active employees** per workspace). It replaces manual monthly spreadsheet calculations with **one-click payroll**, automated Indian statutory compliance (**Income Tax TDS FY 2026–27**, **EPF**, **ESI**, **Professional Tax**, **Labour Welfare Fund**, **Gratuity**), **ReportLab PDF payslips**, **WhatsApp salary notifications**, **Matplotlib visual reports**, and an **AI Payroll Copilot**.

---

## 2. Problem Statement
Small business owners with fewer than 10 employees spend hours every month manually calculating salaries, attendance, paid/unpaid leave balances, overtime hours, and festival bonuses. Existing enterprise payroll platforms are designed for large organizations: they are overly complex, expensive, and lack one-click simplicity for tiny teams—while still leaving small employers exposed to miscalculated Indian statutory deductions (e.g., deducting PT in states like Uttar Pradesh where it does not apply, or misapplying EPF/ESI ceilings).

---

## 3. Target Audience
- **Primary**: Indian micro and small business owners, startup founders, agencies, clinics, and studios employing **1 to 9 active workers**.
- **Secondary**: System administrators overseeing multi-workspace health, user verification, and security audit logs.

---

## 4. Main Features
1. **Employee Management (`< 10` Workers Cap)**: Store worker profiles, salary components (Basic, HRA, DA, Conveyance, Other Allowances), state, tax regime, leave quota, and working hours/day, with automatic sequential numbering (`EMP-01`, `EMP-02`, ...).
2. **Attendance & Monthly Working Days**: Track `present_days`, `paid_leave_days`, `unpaid_leave_days`, `arrears`, and `incentives`, plus bulk **Mark All Present** and **Set Monthly Working Days / Hrs**.
3. **Paid & Unpaid Leave Accounting**: Tracks annual `paid_leave_quota` across prior months of the calendar year and automatically converts excess paid leave into unpaid leave (Loss of Pay).
4. **Overtime Calculator**: Configurable per-day working hours (default `8.0`) and overtime multiplier (default `1.5x`) with dedicated **Log Overtime** and inline **+ Set OT** controls.
5. **Festival Bonuses & Incentives**: Apply bonuses to individual workers or the entire tiny team in one click.
6. **Account Modes (`Company` vs `Shop`)**:
   - Chosen at registration (`/register`): **Company** accounts see the full Indian tax and statutory deduction engine, while **Shop** accounts hide the tax system completely and run simplified payroll (Base Salary, Leaves, Overtime, Bonuses, Unpaid Leave Deductions).
7. **Automated Indian Tax & Statutory Self-Adjustment Engine** *(Company accounts)*:
   - **Income Tax (TDS FY 2026–27)**: New & Old regimes, age-based senior/super-senior slabs, `₹75,000` / `₹50,000` standard deductions, Section 87A rebate + marginal relief, surcharge + marginal relief, 4% cess, and remaining-FY-month TDS distribution.
   - **EPF** (`12%` Emp / `12%` Er, `₹15,000` ceiling, headcount & existing-member checks, 50% allowance add-back rule).
   - **ESI** (`0.75%` Emp / `3.25%` Er, `₹21,000` ceiling / `₹25,000` disability ceiling).
   - **Professional Tax (PT)**: State-wise slabs and exemptions (skipped in Uttar Pradesh, Delhi, Haryana, Rajasthan; female `<= ₹25,000` exemption in Maharashtra; etc.).
   - **Labour Welfare Fund (LWF)**: State-wise applicability and monthly/half-yearly/annual schedules.
   - **Gratuity Liability**: Employer-only accrual (`15/26 × (Basic + DA) / 12`), never deducted from employee take-home pay.
8. **One-Click Payroll & Exports**: Finalize monthly runs (`payroll_runs` + `payslips` snapshots), export Payroll CSV and Indian Compliance CSV (Company accounts).
9. **Downloadable PDF Payslips & WhatsApp Notifications**: 3D payslip preview, ReportLab PDF download (adapted for Company vs Shop), and pre-filled WhatsApp salary summary (`wa.me` or Twilio API).
10. **Charts & AI Payroll Copilot**: Matplotlib compensation/mix/trend charts and natural-language Q&A + what-if bonus simulations.
11. **Contact Us, Support Tracking & Notifications**: `/contact` page with required user consent, `Pending`/`Solved` inquiry tracking, follow-up reference dropdown, Admin Panel resolution (locked once `Solved`), and real-time polling Admin & Client notification bell (`🔔 Alerts`).
12. **Security, Legal & Admin**: Argon2id, strong password policy, email verification, password reset links, QR TOTP 2FA, brute-force lockout, Fernet PII encryption, encrypted backups + restore tests, Admin Panel (`/admin`), Privacy Policy, Terms & Conditions, FAQ, Cookie Consent Banner, and custom 404 page.

---

## 5. Functional Requirements
- **FR-1**: Enforce a maximum of **9 active employees** (`MAX_TINY_TEAM_SIZE = 9`) per user workspace.
- **FR-2**: Enforce `Working Days = Present Days + Paid Leaves + Unpaid Leaves` (`> 0`) for per-day salary (`monthly_salary / working_days`) and LOP (`effective_unpaid_days * daily_rate`).
- **FR-3**: Calculate `hourly_rate = daily_rate / working_hours_per_day` and `overtime_pay = overtime_hours * hourly_rate * overtime_multiplier`.
- **FR-4**: Apply the **50% allowance add-back rule** to compute `statutory_wage` before evaluating EPF.
- **FR-5**: Load effective-dated statutory rules from `statutory_rule_versions` for the selected `YYYY-MM` period and persist immutable snapshots in `payslips.statutory_breakdown_json`.
- **FR-6**: Never deduct Gratuity from employee net pay; include it in `employer_payroll_cost`.
- **FR-7**: Allow authorized admins (`is_admin = 1`) to override eligible deductions only with a documented reason, while blocking illegal overrides (e.g., disabling TDS or mandatory ESI `<= ₹21,000`).
- **FR-8**: Require email verification before login and support self-service password reset via expiring SHA-256 tokens.
- **FR-9**: Hide all statutory tax calculations, UI controls, and tax reports when `business_type == 'shop'`.
- **FR-10**: Require explicit consent on `/contact`, store inquiry status (`Pending`/`Solved`), lock inquiries once `Solved` by an admin, and deliver targeted notifications to admins on new queries and strictly to the originating client when solved.

---

## 6. Non-Functional Requirements
- **Security**: Argon2id hashing, AES-128-CBC + HMAC-SHA256 (Fernet) field-level PII & backup encryption, CSRF validation, XSS escaping, CSP headers, sliding-window rate limiting, and `0o600` file permissions.
- **Performance**: Sub-100ms Pandas payroll calculation for up to 9 workers.
- **Maintainability**: Modular separation across `db.py`, `statutory_rules.py`, `indian_payroll.py`, `payroll_engine.py`, `security.py`, `charts.py`, and `payslip_pdf.py`.
- **Reliability**: Automated encrypted SQLite backups (`24h` cadence) with `PRAGMA integrity_check` restore verification.

---

## 7. User Roles
1. **Business Owner (`is_admin = 0`)**: Manages their own tiny-team employees, establishment statutory setup, attendance, overtime, bonuses, one-click payroll, PDF payslips, WhatsApp notifications, 2FA, and backups. Cannot access `/admin` or set statutory overrides.
2. **System Administrator (`is_admin = 1`)**: Has all Business Owner capabilities plus access to `/admin` (all users, lockouts, role management, system audit logs) and documented statutory eligibility overrides.
3. **Demo User (`admin@payroll.local`)**: Non-admin sandboxed demo account (`is_admin = 0` permanently enforced) pre-seeded with sample team data.

---

## 8. Business Logic
- `daily_rate = monthly_salary / working_days`
- `hourly_rate = daily_rate / working_hours_per_day`
- `gross_pay = monthly_salary + overtime_pay + bonus_total + arrears + incentives`
- `earned_gross = max(0, gross_pay - unpaid_deduction)`
- `net_pay = max(0, earned_gross - (epf_employee + esi_employee + pt_employee + lwf_employee + tds_monthly))`
- `employer_payroll_cost = earned_gross + (epf_employer + esi_employer + lwf_employer) + gratuity_liability`

---

## 9. Success Criteria
- All **21 automated Pytest tests** pass (`python -m pytest -v`) covering payroll math, FY 2026–27 tax slabs, 50% allowance add-back, state-wise PT/LWF, Company vs Shop isolation, Contact Us + Admin notifications, security controls, and UI routes.
- A small business owner can configure their account (`Company` or `Shop`), add up to 9 workers, record attendance/overtime/bonuses, run one-click payroll, and download PDF payslips or send WhatsApp summaries in under 2 minutes.
