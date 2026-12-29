# rules.md — Development Rules

## 1. Coding Standards
- Write modular, single-purpose Python functions with type annotations and concise docstrings.
- Never duplicate calculation or formatting logic across routes; place shared payroll logic in `payroll_engine.py`, tax/eligibility rules in `indian_payroll.py`, and security helpers in `security.py`.
- Always use timezone-aware UTC timestamps (`datetime.now(timezone.utc)`) for new code.
- Keep `run.py` clean as the application entrypoint only.

---

## 2. Security Requirements
- **Never** store plain-text passwords, raw reset tokens, or raw email verification tokens in SQLite. Use **Argon2id** for passwords and **SHA-256** hashes for tokens.
- **Never** store employee or contact inquiry `email` / `phone` in plain text; always wrap with `encrypt_value(..., fernet)` before `INSERT`/`UPDATE` and `decrypt_value(..., fernet)` on read.
- **Never** grant `is_admin = 1` to the public demo account (`admin@payroll.local`).
- **Never** allow notifications or contact history to leak across sessions/users: clear `session["my_contact_ids"]` on `/login`, `/login/2fa`, and `/logout`, and filter authenticated queries strictly by `user_id = current_user.id`.
- **Never** allow an admin to re-answer or reopen a `contact_messages` inquiry once its status is `Solved`.
- Every state-changing HTTP method (`POST`, `PUT`, `DELETE`, `PATCH`) must pass CSRF validation (`X-CSRFToken` header or `csrf_token` form field).
- Escape all user-supplied strings in JavaScript with `escapeHtml()` before inserting into `innerHTML`.
- Maintain strict security headers (`Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`).

---

## 3. File Organization
- `payroll_app/` — All application Python modules, templates, and static assets.
- `payroll_app/templates/` — Jinja2 HTML templates; shared UI partials (`footer.html`, `cookie_banner.html`) must be included via `{% include %}` rather than duplicated.
- `payroll_app/static/css/` and `payroll_app/static/js/` — All stylesheets and client scripts (avoid large inline CSS/JS blocks).
- `tests/` — All automated Pytest test suites.
- `backups/` — Encrypted `.db.gz.enc` backups only (never commit or expose unencrypted DB dumps).

---

## 4. Naming Conventions
- **Python**: `snake_case` for functions, variables, and modules; `PascalCase` for classes (`User`, `RateLimiter`).
- **Database**: `snake_case` plural table names (`users`, `employees`, `payroll_runs`, `payslips`, `audit_logs`) and `snake_case` columns.
- **API Routes**: `/api/<resource>` using RESTful verbs (`GET`, `POST`, `PUT`, `DELETE`).
- **HTML/CSS/JS**: `kebab-case` for IDs and CSS classes (`.kpi-card`, `#emp-modal`), `camelCase` for JS functions (`loadOverview`, `escapeHtml`).

---

## 5. Error Handling
- Validate all numeric inputs (`monthly_salary > 0`, `working_days 1–31`, `working_hours_per_day 1–24`, non-negative leaves/overtime/bonuses) and return JSON `{"error": "..."}` with HTTP `400` on invalid input.
- Return `403` for unauthorized admin/override attempts, `404` for missing records (or custom `404.html` for browser routes), and `429` for rate-limit or brute-force lockouts.
- Never silently swallow statutory violations; block illegal overrides with an explicit `400` error.

---

## 6. Database Rules
- Always use parameterized SQLite queries (`?` placeholders); **never** interpolate user input into SQL strings.
- Keep `PRAGMA foreign_keys = ON;` enabled on every connection.
- Add backward-compatible schema changes via `ALTER TABLE` checks inside `init_db()` so existing `payroll.db` files migrate cleanly without data loss.
- Never hardcode Indian tax slabs, PT slabs, or LWF rates inside calculation functions; store them in `statutory_rule_versions` (`statutory_rules.py`).

---

## 7. Testing Requirements
- Every new feature, route, tax rule, or bug fix **must** have an automated Pytest test in `tests/test_payroll.py`.
- Run `python -m pytest -v` after every change and ensure **100% of tests pass** before finishing.
- Tests must use isolated `tmp_path` SQLite databases and encryption keys (`TESTING=True`).

---

## 8. Restrictions on Modifying Existing Code
- Do **not** remove or weaken the `< 10` workers cap (`MAX_TINY_TEAM_SIZE = 9`).
- Do **not** change `Working Day = Present Day + Paid Leaves + Unpaid Leaves` or divide per-day salary by `present_days`.
- Do **not** deduct Gratuity from employee `net_pay`; it is strictly an employer liability.
- Do **not** re-introduce internal library names (e.g., Pandas, Matplotlib) into user-facing UI labels.
- Preserve existing security audit logging (`log_audit`) on all sensitive actions.
