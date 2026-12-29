from __future__ import annotations

import re
import sqlite3

import pyotp
import pytest

from payroll_app import create_app


@pytest.fixture()
def client(tmp_path):
    db_file = tmp_path / "test_payroll.db"
    key_file = tmp_path / "test.key"
    backup_dir = tmp_path / "backups"
    app = create_app(
        {
            "TESTING": True,
            "DB_PATH": str(db_file),
            "KEY_PATH": str(key_file),
            "BACKUP_DIR": str(backup_dir),
            "CSRF_ENABLED": True,
            "RATE_LIMIT_ENABLED": False,
        }
    )
    app.test_db_path = db_file
    with app.test_client() as c:
        yield c


def _extract_csrf(html_bytes: bytes) -> str:
    html = html_bytes.decode("utf-8")
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html) or re.search(
        r'<meta\s+name="csrf-token"\s+content="([^"]+)"', html
    )
    assert m, "CSRF token not found in HTML"
    return m.group(1)


def register_and_login(client, email="owner@tinyco.io", password="StrongPass@123!", business_type="company"):
    page = client.get("/register")
    csrf = _extract_csrf(page.data)
    res = client.post(
        "/register",
        data={
            "csrf_token": csrf,
            "full_name": "Test Owner",
            "company_name": "TinyCo",
            "business_type": business_type,
            "email": email,
            "password": password,
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    m = re.search(r"/verify-email/([A-Za-z0-9_\-]+)", res.data.decode("utf-8"))
    assert m, "Verification link not generated on register"
    v_res = client.get(f"/verify-email/{m.group(1)}", follow_redirects=True)
    assert v_res.status_code == 200
    login_csrf = _extract_csrf(v_res.data)
    login_res = client.post(
        "/login",
        data={"csrf_token": login_csrf, "email": email, "password": password},
        follow_redirects=True,
    )
    assert login_res.status_code == 200
    return _extract_csrf(login_res.data)


def test_auth_protection_and_security_headers(client):
    res = client.get("/")
    assert res.status_code == 302
    assert "/login" in res.headers["Location"]
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert res.headers["X-Frame-Options"] == "DENY"
    assert "Content-Security-Policy" in res.headers


def test_weak_password_rejected_and_csrf_enforced(client):
    # CSRF enforced on API without token
    csrf = register_and_login(client)
    res_no_csrf = client.post("/api/employees", json={"full_name": "A", "role": "B", "monthly_salary": 1000})
    assert res_no_csrf.status_code == 403

    # Weak password rejected on /register
    client.get("/logout")
    reg_page = client.get("/register")
    reg_csrf = _extract_csrf(reg_page.data)
    res_weak = client.post(
        "/register",
        data={
            "csrf_token": reg_csrf,
            "full_name": "Weak User",
            "company_name": "WeakCo",
            "email": "weak@tinyco.io",
            "password": "password123",
        },
    )
    assert b"uppercase" in res_weak.data or b"10 characters" in res_weak.data
    assert csrf


def test_argon2id_and_bruteforce_lockout(client):
    register_and_login(client, email="lock@tinyco.io", password="StrongPass@123!")

    # Verify Argon2id hash in SQLite
    conn = sqlite3.connect(str(client.application.test_db_path))
    p_hash = conn.execute("SELECT password_hash FROM users WHERE email = 'lock@tinyco.io'").fetchone()[0]
    conn.close()
    assert p_hash.startswith("$argon2id$")

    client.get("/logout")
    login_page = client.get("/login")
    csrf = _extract_csrf(login_page.data)

    for _ in range(5):
        r = client.post(
            "/login",
            data={"csrf_token": csrf, "email": "lock@tinyco.io", "password": "WrongPassword!1"},
        )
    assert r.status_code == 429
    assert b"locked" in r.data.lower()


def test_2fa_totp_and_encrypted_backup_restore(client):
    csrf = register_and_login(client, email="2fa@tinyco.io", password="StrongPass@123!")

    # Setup 2FA
    setup_res = client.post("/api/security/2fa/setup", headers={"X-CSRFToken": csrf})
    assert setup_res.status_code == 200
    setup_data = setup_res.get_json()
    assert setup_data["qr_code"].startswith("data:image/png;base64,")
    secret = setup_data["secret"]
    code = pyotp.TOTP(secret).now()

    en_res = client.post("/api/security/2fa/enable", headers={"X-CSRFToken": csrf}, json={"code": code})
    assert en_res.status_code == 200

    # Logout and test 2FA login challenge
    client.get("/logout")
    login_page = client.get("/login")
    login_csrf = _extract_csrf(login_page.data)
    res_login = client.post(
        "/login",
        data={"csrf_token": login_csrf, "email": "2fa@tinyco.io", "password": "StrongPass@123!"},
        follow_redirects=False,
    )
    assert res_login.status_code == 302
    assert "/login/2fa" in res_login.headers["Location"]

    twofa_page = client.get("/login/2fa")
    twofa_csrf = _extract_csrf(twofa_page.data)
    res_2fa = client.post(
        "/login/2fa",
        data={"csrf_token": twofa_csrf, "code": pyotp.TOTP(secret).now()},
        follow_redirects=True,
    )
    assert res_2fa.status_code == 200
    dash_csrf = _extract_csrf(res_2fa.data)

    # Create encrypted backup & test restore integrity
    b_res = client.post("/api/security/backups/create", headers={"X-CSRFToken": dash_csrf})
    assert b_res.status_code == 201
    r_res = client.post("/api/security/backups/test-restore", headers={"X-CSRFToken": dash_csrf}, json={})
    assert r_res.status_code == 200
    report = r_res.get_json()["report"]
    assert report["ok"] is True
    assert report["integrity_check"] == "ok"


def test_full_payroll_flow_and_pii_encryption(client):
    csrf = register_and_login(client)

    res = client.post(
        "/api/employees",
        headers={"X-CSRFToken": csrf},
        json={
            "full_name": "Maya Lin",
            "role": "Designer",
            "email": "maya@tinyco.io",
            "phone": "+1-555-9999",
            "monthly_salary": 4400,
            "working_days_per_month": 22,
            "overtime_multiplier": 1.5,
            "paid_leave_quota": 2,
        },
    )
    assert res.status_code == 201
    emp_id = res.get_json()["id"]

    # Verify PII is encrypted at rest in SQLite
    conn = sqlite3.connect(str(client.application.test_db_path))
    raw_email, raw_phone = conn.execute("SELECT email, phone FROM employees WHERE id = ?", (emp_id,)).fetchone()
    conn.close()
    assert raw_email.startswith("enc::")
    assert raw_phone.startswith("enc::")
    assert "maya@tinyco.io" not in raw_email

    # Attendance + OT + Paid leave overflow
    res = client.post(
        "/api/attendance",
        headers={"X-CSRFToken": csrf},
        json={
            "employee_id": emp_id,
            "month": "2026-12",
            "present_days": 18,
            "paid_leave_days": 3,
            "unpaid_leave_days": 1,
            "overtime_hours": 4,
            "notes": "Sprint finish",
        },
    )
    assert res.status_code == 200

    res = client.post(
        "/api/bonuses",
        headers={"X-CSRFToken": csrf},
        json={
            "employee_id": "all",
            "month": "2026-12",
            "title": "Winter Festival Bonus",
            "amount": 300,
        },
    )
    assert res.status_code == 201

    res = client.get("/api/overview?month=2026-12")
    assert res.status_code == 200
    data = res.get_json()
    row = data["employees"][0]

    assert row["email"] == "maya@tinyco.io"  # Decrypted transparently
    assert row["net_pay"] == 4425.0  # 4450 - 25 (Maharashtra Dec LWF)
    assert data["charts"]["breakdown"].startswith("data:image/png;base64,")

    # Quick Overtime endpoint preserves attendance & updates OT hours
    ot_res = client.post(
        "/api/overtime",
        headers={"X-CSRFToken": csrf},
        json={"employee_id": emp_id, "month": "2026-12", "overtime_hours": 6},
    )
    assert ot_res.status_code == 200
    ov2 = client.get("/api/overview?month=2026-12").get_json()["employees"][0]
    assert ov2["overtime_hours"] == 6.0
    assert ov2["present_days"] == 18.0  # Preserved!

    # Reset back to 4 hrs before running payroll assertion
    client.post(
        "/api/overtime",
        headers={"X-CSRFToken": csrf},
        json={"employee_id": emp_id, "month": "2026-12", "overtime_hours": 4},
    )

    res = client.post("/api/payroll/run", headers={"X-CSRFToken": csrf}, json={"month": "2026-12"})
    assert res.status_code == 200
    assert res.get_json()["summary"]["total_net"] == 4425.0

    res = client.get(f"/api/payslips/{emp_id}/pdf?month=2026-12")
    assert res.status_code == 200
    assert res.data.startswith(b"%PDF-")


def test_tiny_team_cap_under_10(client):
    csrf = register_and_login(client)
    for i in range(9):
        r = client.post(
            "/api/employees",
            headers={"X-CSRFToken": csrf},
            json={"full_name": f"Worker {i+1}", "role": "Staff", "monthly_salary": 3000},
        )
        assert r.status_code == 201

    r10 = client.post(
        "/api/employees",
        headers={"X-CSRFToken": csrf},
        json={"full_name": "Worker 10", "role": "Staff", "monthly_salary": 3000},
    )
    assert r10.status_code == 400
    assert "fewer than 10" in r10.get_json()["error"]


def test_employee_renumbering_after_delete(client):
    csrf = register_and_login(client, email="renum@tinyco.io")
    ids = []
    for name in ("Alice", "Bob", "Carol"):
        r = client.post(
            "/api/employees",
            headers={"X-CSRFToken": csrf},
            json={"full_name": name, "role": "Staff", "monthly_salary": 3000},
        )
        assert r.status_code == 201
        ids.append(r.get_json()["id"])

    # Remove Bob (EMP-02)
    del_res = client.delete(f"/api/employees/{ids[1]}", headers={"X-CSRFToken": csrf})
    assert del_res.status_code == 200

    overview = client.get("/api/overview?month=2026-12").get_json()
    codes = [(e["full_name"], e["emp_code"]) for e in overview["employees"]]
    assert codes == [("Alice", "EMP-01"), ("Carol", "EMP-02")]

    # Adding a new employee now gets EMP-03
    r_new = client.post(
        "/api/employees",
        headers={"X-CSRFToken": csrf},
        json={"full_name": "Dave", "role": "Staff", "monthly_salary": 3200},
    )
    assert r_new.status_code == 201
    assert r_new.get_json()["emp_code"] == "EMP-03"


def test_privacy_and_terms_pages(client):
    p = client.get("/privacy")
    assert p.status_code == 200
    assert b"Privacy Policy" in p.data
    assert b'id="cookie-banner"' in p.data

    t = client.get("/terms")
    assert t.status_code == 200
    assert b"Terms &amp; Conditions" in t.data

    f = client.get("/faq")
    assert f.status_code == 200
    assert b"Frequently Asked Questions" in f.data


def test_admin_panel_access_and_user_listing(client):
    # Non-admin user gets 403
    register_and_login(client, email="regular@tinyco.io")
    assert client.get("/admin").status_code == 403
    assert client.get("/api/admin/users").status_code == 403

    # Promote regular user to admin in DB and verify /admin + /api/admin/users
    conn = sqlite3.connect(str(client.application.test_db_path))
    conn.execute("UPDATE users SET is_admin = 1 WHERE email = 'regular@tinyco.io'")
    conn.commit()
    conn.close()

    res_page = client.get("/admin")
    assert res_page.status_code == 200
    assert b"Admin Panel" in res_page.data

    res_api = client.get("/api/admin/users")
    assert res_api.status_code == 200
    users = res_api.get_json()["users"]
    assert any(u["email"] == "regular@tinyco.io" and u["is_admin"] == 1 for u in users)


def test_demo_user_cannot_access_admin_panel(client):
    from payroll_app.db import seed_demo_data, set_admin

    seed_demo_data(client.application.test_db_path, client.application.config["KEY_PATH"])
    assert set_admin("admin@payroll.local", True, client.application.test_db_path) is False

    login_page = client.get("/login")
    csrf = _extract_csrf(login_page.data)
    res = client.post(
        "/login",
        data={"csrf_token": csrf, "email": "admin@payroll.local", "password": "Admin@12345!"},
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"/admin" not in res.data
    assert client.get("/admin").status_code == 403
    assert client.get("/api/admin/users").status_code == 403


def test_whatsapp_payroll_notification(client):
    csrf = register_and_login(client, email="wa@tinyco.io")
    r = client.post(
        "/api/employees",
        headers={"X-CSRFToken": csrf},
        json={
            "full_name": "Priya Nair",
            "role": "Engineer",
            "phone": "+91 98765-43210",
            "monthly_salary": 4400,
            "working_days_per_month": 22,
            "overtime_multiplier": 1.5,
            "paid_leave_quota": 12,
        },
    )
    assert r.status_code == 201
    emp_id = r.get_json()["id"]

    client.post(
        "/api/attendance",
        headers={"X-CSRFToken": csrf},
        json={
            "employee_id": emp_id,
            "month": "2026-12",
            "present_days": 20,
            "paid_leave_days": 1,
            "unpaid_leave_days": 1,
            "overtime_hours": 4,
        },
    )

    wa_res = client.post(
        f"/api/employees/{emp_id}/whatsapp",
        headers={"X-CSRFToken": csrf},
        json={"month": "2026-12"},
    )
    assert wa_res.status_code == 200
    data = wa_res.get_json()
    assert "Base Salary" in data["message"]
    assert "Paid Leave" in data["message"]
    assert "Overtime" in data["message"]
    assert "4,325.00" in data["message"]
    assert data["whatsapp_url"].startswith("https://wa.me/919876543210?text=")


def test_password_reset_flow(client):
    register_and_login(client, email="resetme@tinyco.io", password="StrongPass@123!")
    client.get("/logout")

    # Request reset link
    fp_page = client.get("/forgot-password")
    assert fp_page.status_code == 200
    fp_csrf = _extract_csrf(fp_page.data)
    res = client.post(
        "/forgot-password",
        data={"csrf_token": fp_csrf, "email": "resetme@tinyco.io"},
    )
    assert res.status_code == 200
    m = re.search(r"/reset-password/([A-Za-z0-9_\-]+)", res.data.decode("utf-8"))
    assert m, "Reset link not generated"
    raw_token = m.group(1)

    # Raw token must NOT be stored in SQLite (only SHA-256 hash)
    conn = sqlite3.connect(str(client.application.test_db_path))
    stored_hash = conn.execute("SELECT token_hash FROM password_resets ORDER BY id DESC LIMIT 1").fetchone()[0]
    conn.close()
    assert stored_hash != raw_token
    assert len(stored_hash) == 64

    # Submit new strong password
    rp_page = client.get(f"/reset-password/{raw_token}")
    assert rp_page.status_code == 200
    rp_csrf = _extract_csrf(rp_page.data)
    res_pw = client.post(
        f"/reset-password/{raw_token}",
        data={
            "csrf_token": rp_csrf,
            "password": "NewStrongPass@999!",
            "confirm_password": "NewStrongPass@999!",
        },
        follow_redirects=True,
    )
    assert res_pw.status_code == 200

    # Token cannot be reused
    reuse = client.get(f"/reset-password/{raw_token}", follow_redirects=True)
    assert b"invalid or has expired" in reuse.data

    # Sign in with new password
    login_csrf = _extract_csrf(client.get("/login").data)
    login_res = client.post(
        "/login",
        data={"csrf_token": login_csrf, "email": "resetme@tinyco.io", "password": "NewStrongPass@999!"},
        follow_redirects=True,
    )
    assert login_res.status_code == 200
    assert b"One-Click Payroll" in login_res.data


def test_email_verification_required_and_completes(client):
    reg_csrf = _extract_csrf(client.get("/register").data)
    res = client.post(
        "/register",
        data={
            "csrf_token": reg_csrf,
            "full_name": "Verify User",
            "company_name": "VerifyCo",
            "email": "verify@tinyco.io",
            "password": "StrongPass@123!",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    m = re.search(r"/verify-email/([A-Za-z0-9_\-]+)", res.data.decode("utf-8"))
    assert m
    raw_token = m.group(1)

    # Unverified user cannot sign in yet
    login_csrf = _extract_csrf(client.get("/login").data)
    blocked = client.post(
        "/login",
        data={"csrf_token": login_csrf, "email": "verify@tinyco.io", "password": "StrongPass@123!"},
        follow_redirects=True,
    )
    assert b"verify your email" in blocked.data.lower()

    # Verify via token
    ok = client.get(f"/verify-email/{raw_token}", follow_redirects=True)
    assert ok.status_code == 200
    assert b"Email verified" in ok.data

    # Token cannot be reused
    reuse = client.get(f"/verify-email/{raw_token}", follow_redirects=True)
    assert b"invalid or has expired" in reuse.data

    # Now login succeeds
    login_csrf2 = _extract_csrf(client.get("/login").data)
    success = client.post(
        "/login",
        data={"csrf_token": login_csrf2, "email": "verify@tinyco.io", "password": "StrongPass@123!"},
        follow_redirects=True,
    )
    assert success.status_code == 200
    assert b"One-Click Payroll" in success.data


def test_custom_404_page(client):
    res_html = client.get("/this-page-does-not-exist")
    assert res_html.status_code == 404
    assert b"Page Not Found" in res_html.data
    assert b"404" in res_html.data

    res_api = client.get("/api/nonexistent-endpoint")
    assert res_api.status_code == 404
    assert res_api.get_json()["error"] == "Endpoint not found."


def test_indian_income_tax_new_and_old_regimes_fy_2026_27():
    from payroll_app.indian_payroll import compute_annual_income_tax
    from payroll_app.statutory_rules import DEFAULT_RULES

    tax_rules = DEFAULT_RULES[0]["payload"]

    # New Regime: 12,75,000 gross - 75,000 std ded = 12,00,000 -> 87A rebate -> 0 tax
    r1 = compute_annual_income_tax(1275000, {"tax_regime": "new", "age": 30}, tax_rules, "2026-04")
    assert r1["taxable_income"] == 1200000
    assert r1["annual_tax"] == 0.0

    # New Regime: 18,75,000 gross - 75,000 = 18,00,000 taxable -> 1,60,000 + 4% cess = 1,66,400
    r2 = compute_annual_income_tax(1875000, {"tax_regime": "new", "age": 30}, tax_rules, "2026-04")
    assert r2["slab_tax"] == 160000.0
    assert r2["cess"] == 6400.0
    assert r2["annual_tax"] == 166400.0
    assert r2["monthly_tds"] == round(166400.0 / 12, 2)

    # Old Regime: Senior Citizen (age 65) vs Below 60 on 7,00,000 gross (std ded 50k + 80C 1.5L = 5,00,000 taxable -> 87A rebate -> 0)
    r3 = compute_annual_income_tax(700000, {"tax_regime": "old", "age": 65, "declared_80c": 150000}, tax_rules, "2026-04")
    assert r3["taxable_income"] == 500000.0
    assert r3["annual_tax"] == 0.0

    # Old Regime Super Senior (age 82) on 10,50,000 gross -> 10,00,000 taxable -> 0-5L: 0%, 5-10L: 20% = 1,00,000 + 4% cess = 1,04,000
    r4 = compute_annual_income_tax(1050000, {"tax_regime": "old", "age": 82}, tax_rules, "2026-04")
    assert r4["slab_tax"] == 100000.0
    assert r4["annual_tax"] == 104000.0


def test_indian_statutory_eligibility_50pct_rule_and_overrides(client):
    csrf = register_and_login(client, email="india@tinyco.io")

    # Configure establishment in Uttar Pradesh with EPF & ESI registered + Gratuity opted in
    est_res = client.put(
        "/api/establishment",
        headers={"X-CSRFToken": csrf},
        json={
            "state": "Uttar Pradesh",
            "apply_state_to_all": False,
            "epf_registered": True,
            "esi_registered": True,
            "pt_registered": True,
            "lwf_registered": True,
            "gratuity_applicable": True,
        },
    )
    assert est_res.status_code == 200

    # Worker 1: ₹18,000/mo in UP, Basic ₹6,000 + Allowances ₹12,000 (>50% allowances triggers add-back!)
    r1 = client.post(
        "/api/employees",
        headers={"X-CSRFToken": csrf},
        json={
            "full_name": "Rohan Sharma",
            "role": "Support",
            "monthly_salary": 18000,
            "basic_salary": 6000,
            "hra": 6000,
            "conveyance_allowance": 3000,
            "other_allowances": 3000,
            "state": "Uttar Pradesh",
        },
    )
    assert r1.status_code == 201
    emp1_id = r1.get_json()["id"]

    # Worker 2: Female in Maharashtra earning ₹24,000/mo (PT exempt <= 25k, ESI > 21k not applicable)
    r2 = client.post(
        "/api/employees",
        headers={"X-CSRFToken": csrf},
        json={
            "full_name": "Ananya Joshi",
            "role": "Designer",
            "monthly_salary": 24000,
            "basic_salary": 12000,
            "hra": 6000,
            "conveyance_allowance": 3000,
            "other_allowances": 3000,
            "state": "Maharashtra",
            "gender": "Female",
        },
    )
    assert r2.status_code == 201

    ov = client.get("/api/overview?month=2026-05").get_json()
    w1, w2 = ov["employees"][0], ov["employees"][1]

    # 50% allowance add-back: 12,000 - 9,000 = 3,000 -> statutory_wage = 6,000 + 3,000 = 9,000
    assert w1["allowance_add_back"] == 3000.0
    assert w1["statutory_wage"] == 9000.0
    # EPF 12% of 9,000 = 1,080
    assert w1["epf_employee"] == 1080.0
    # ESI 0.75% of 18,000 = 135
    assert w1["esi_employee"] == 135.0
    # UP has no PT and no LWF
    assert w1["pt_employee"] == 0.0
    assert w1["lwf_employee"] == 0.0
    # Gratuity is accrued as employer liability, NOT deducted from employee net_pay
    assert w1["gratuity_liability"] > 0
    assert w1["net_pay"] == round(18000 - 1080 - 135, 2)

    # Worker 2: Female <= 25k in Maharashtra -> PT = 0, ESI > 21k -> ESI = 0
    assert w2["pt_employee"] == 0.0
    assert w2["esi_employee"] == 0.0

    # Admin override guardrail: non-admin gets 403; admin cannot disable mandatory ESI <= 21k
    ov_block = client.post(
        f"/api/employees/{emp1_id}/overrides",
        headers={"X-CSRFToken": csrf},
        json={"deduction_type": "esi", "action": "force_disable", "reason": "Try bypass"},
    )
    assert ov_block.status_code == 403

    # Promote to admin and verify statutory violation guardrail blocks illegal ESI disable
    conn = sqlite3.connect(str(client.application.test_db_path))
    conn.execute("UPDATE users SET is_admin = 1 WHERE email = 'india@tinyco.io'")
    conn.commit()
    conn.close()

    ov_illegal = client.post(
        f"/api/employees/{emp1_id}/overrides",
        headers={"X-CSRFToken": csrf},
        json={"deduction_type": "esi", "action": "force_disable", "reason": "Invalid bypass"},
    )
    assert ov_illegal.status_code == 400
    assert "Statutory violation" in ov_illegal.get_json()["error"]

    # Compliance CSV endpoint works
    comp = client.get("/api/payroll/compliance-report?month=2026-05")
    assert comp.status_code == 200
    assert b"gratuity_liability" in comp.data


def test_working_days_must_equal_present_plus_leaves(client):
    csrf = register_and_login(client, email="wdays@tinyco.io")
    r = client.post(
        "/api/employees",
        headers={"X-CSRFToken": csrf},
        json={"full_name": "Karan", "role": "Dev", "monthly_salary": 25000, "working_days_per_month": 22},
    )
    emp_id = r.get_json()["id"]

    # Working Day = Present (22) + Paid Leave (0) + Unpaid Leave (3) = 25 -> Per-day = 25000 / 25 = 1000
    ok = client.post(
        "/api/attendance",
        headers={"X-CSRFToken": csrf},
        json={
            "employee_id": emp_id,
            "month": "2026-12",
            "present_days": 22,
            "paid_leave_days": 0,
            "unpaid_leave_days": 3,
        },
    )
    assert ok.status_code == 200
    ov = client.get("/api/overview?month=2026-12").get_json()["employees"][0]
    assert ov["working_days"] == 25.0
    assert ov["daily_rate"] == 1000.0
    assert ov["unpaid_deduction"] == 3000.0

    # Zero total days rejected
    bad = client.post(
        "/api/attendance",
        headers={"X-CSRFToken": csrf},
        json={"employee_id": emp_id, "month": "2026-12", "present_days": 0, "paid_leave_days": 0, "unpaid_leave_days": 0},
    )
    assert bad.status_code == 400

    # Set monthly working days via /api/working-days to 26 (preserves 3 unpaid leaves -> 23 present)
    wd_res = client.post(
        "/api/working-days",
        headers={"X-CSRFToken": csrf},
        json={"employee_id": "all", "month": "2026-12", "working_days": 26},
    )
    assert wd_res.status_code == 200
    ov2 = client.get("/api/overview?month=2026-12").get_json()["employees"][0]
    assert ov2["working_days"] == 26.0
    assert ov2["present_days"] == 23.0
    assert ov2["unpaid_leave_days"] == 3.0


def test_custom_working_hours_per_day_for_overtime(client):
    csrf = register_and_login(client, email="hrs@tinyco.io")
    # 22,000 / 22 working days = 1,000/day; 10 hrs/day => 100/hr; 4 OT hrs @ 1.5x => 600 OT pay
    r = client.post(
        "/api/employees",
        headers={"X-CSRFToken": csrf},
        json={
            "full_name": "Meera",
            "role": "Ops",
            "monthly_salary": 22000,
            "working_days_per_month": 22,
            "working_hours_per_day": 10,
            "overtime_multiplier": 1.5,
        },
    )
    assert r.status_code == 201
    emp_id = r.get_json()["id"]

    client.post(
        "/api/overtime",
        headers={"X-CSRFToken": csrf},
        json={"employee_id": emp_id, "month": "2026-12", "overtime_hours": 4},
    )
    row = client.get("/api/overview?month=2026-12").get_json()["employees"][0]
    assert row["working_hours_per_day"] == 10.0
    assert row["hourly_rate"] == 100.0
    assert row["overtime_pay"] == 600.0


def test_shop_account_hides_tax_system_while_company_shows_it(client):
    # 1. Shop account: no taxes / statutory deductions shown or applied
    shop_csrf = register_and_login(client, email="myshop@tinyco.io", business_type="shop")
    dash_html = client.get("/").data.decode("utf-8")
    assert 'data-business-type="shop"' in dash_html
    assert "Statutory Setup" not in dash_html
    assert "Compliance CSV" not in dash_html

    # High salary (1,50,000/mo) in Maharashtra still has 0 TDS, 0 PT, 0 EPF, 0 ESI, 0 LWF, 0 Gratuity
    r = client.post(
        "/api/employees",
        headers={"X-CSRFToken": shop_csrf},
        json={"full_name": "Shop Helper", "role": "Cashier", "monthly_salary": 150000, "state": "Maharashtra"},
    )
    assert r.status_code == 201
    emp_id = r.get_json()["id"]

    ov = client.get("/api/overview?month=2026-12").get_json()
    assert ov["business_type"] == "shop"
    worker = ov["employees"][0]
    assert worker["tds_monthly"] == 0.0
    assert worker["epf_employee"] == 0.0
    assert worker["esi_employee"] == 0.0
    assert worker["pt_employee"] == 0.0
    assert worker["lwf_employee"] == 0.0
    assert worker["gratuity_liability"] == 0.0
    assert worker["net_pay"] == 150000.0

    # Tax endpoints blocked for Shop accounts
    assert client.get("/api/establishment").status_code == 400
    assert client.get("/api/payroll/compliance-report?month=2026-12").status_code == 400

    # PDF & WhatsApp work without tax details
    pdf_res = client.get(f"/api/payslips/{emp_id}/pdf?month=2026-12")
    assert pdf_res.status_code == 200
    assert pdf_res.data.startswith(b"%PDF-")

    wa_res = client.post(
        f"/api/employees/{emp_id}/whatsapp",
        headers={"X-CSRFToken": shop_csrf},
        json={"month": "2026-12"},
    )
    assert wa_res.status_code == 200
    assert "TDS" not in wa_res.get_json()["message"]

    # 2. Company account: shows tax system and calculates TDS/LWF
    client.get("/logout")
    comp_csrf = register_and_login(client, email="mycorp@tinyco.io", business_type="company")
    comp_html = client.get("/").data.decode("utf-8")
    assert 'data-business-type="company"' in comp_html
    assert "Statutory Setup" in comp_html
    assert "Compliance CSV" in comp_html

    r2 = client.post(
        "/api/employees",
        headers={"X-CSRFToken": comp_csrf},
        json={"full_name": "Corp Engineer", "role": "Engineer", "monthly_salary": 150000, "state": "Maharashtra"},
    )
    assert r2.status_code == 201
    ov_comp = client.get("/api/overview?month=2026-12").get_json()
    assert ov_comp["business_type"] == "company"
    assert ov_comp["employees"][0]["tds_monthly"] > 0
    assert ov_comp["employees"][0]["pt_employee"] == 200.0


def test_contact_us_page_and_consent_required(client):
    register_and_login(client, email="riya@example.com")
    page = client.get("/contact")
    assert page.status_code == 200
    assert b"Contact Us" in page.data
    assert b'name="consent"' in page.data
    csrf = _extract_csrf(page.data)

    # Submitting without consent must fail with 400
    no_consent = client.post(
        "/contact",
        data={
            "csrf_token": csrf,
            "full_name": "Riya Verma",
            "email": "riya@example.com",
            "subject": "Pricing question",
            "message": "Hello team!",
        },
    )
    assert no_consent.status_code == 400
    assert b"consent" in no_consent.data.lower()

    # Submitting with consent succeeds and encrypts PII at rest
    with_consent = client.post(
        "/contact",
        data={
            "csrf_token": csrf,
            "full_name": "Riya Verma",
            "email": "riya@example.com",
            "phone": "+91 9988776655",
            "subject": "Pricing question",
            "message": "Hello team!",
            "consent": "on",
        },
        follow_redirects=True,
    )
    assert with_consent.status_code == 200
    assert b"logged with status: pending" in with_consent.data.lower()

    conn = sqlite3.connect(str(client.application.test_db_path))
    row = conn.execute("SELECT id, email, phone, consent_accepted, status FROM contact_messages ORDER BY id DESC LIMIT 1").fetchone()
    conn.close()
    assert row is not None
    contact_id = row[0]
    assert row[1].startswith("enc::")
    assert row[2].startswith("enc::")
    assert row[3] == 1
    assert row[4] == "Pending"

    # Client sees Pending status in previous contacts on /contact
    after_page = client.get("/contact")
    assert after_page.status_code == 200
    assert b"Pricing question" in after_page.data
    assert b"Pending" in after_page.data
    client.get("/logout")

    # Admin resolves the inquiry with a solution
    admin_csrf = register_and_login(client, email="admin_support@tinyco.io")
    conn = sqlite3.connect(str(client.application.test_db_path))
    conn.execute("UPDATE users SET is_admin = 1 WHERE email = 'admin_support@tinyco.io'")
    conn.commit()
    conn.close()

    res_solve = client.post(
        f"/api/admin/contacts/{contact_id}/resolve",
        headers={"X-CSRFToken": admin_csrf},
        json={"status": "Solved", "solution": "TinyPay AI is free for fewer than 10 workers."},
    )
    assert res_solve.status_code == 200

    # Once Solved, re-answering or reopening is blocked
    res_reanswer = client.post(
        f"/api/admin/contacts/{contact_id}/resolve",
        headers={"X-CSRFToken": admin_csrf},
        json={"status": "Solved", "solution": "Edited answer"},
    )
    assert res_reanswer.status_code == 400
    assert "already Solved" in res_reanswer.get_json()["error"]

    # Admin API lists decrypted contact details + solution
    adm_data = client.get("/api/admin/users").get_json()
    assert any(
        c["id"] == contact_id
        and c["email"] == "riya@example.com"
        and c["status"] == "Solved"
        and "fewer than 10" in c["solution"]
        for c in adm_data["contacts"]
    )
    client.get("/logout")

    # Client signs back in and sees Solved status + Solution on /contact
    l_csrf = _extract_csrf(client.get("/login").data)
    client.post(
        "/login",
        data={"csrf_token": l_csrf, "email": "riya@example.com", "password": "StrongPass@123!"},
        follow_redirects=True,
    )
    solved_page = client.get("/contact")
    assert b"Solved" in solved_page.data
    assert b"TinyPay AI is free for fewer than 10 workers." in solved_page.data


def test_admin_and_client_notifications_for_contact_queries(client):
    # Create an admin user first
    admin_csrf = register_and_login(client, email="notif_admin@tinyco.io")
    conn = sqlite3.connect(str(client.application.test_db_path))
    conn.execute("UPDATE users SET is_admin = 1 WHERE email = 'notif_admin@tinyco.io'")
    conn.commit()
    conn.close()
    client.get("/logout")

    # Client signs in and submits Contact Us query
    client_csrf = register_and_login(client, email="notif_client@tinyco.io")
    c_page = client.get("/contact")
    c_csrf = _extract_csrf(c_page.data)
    sub = client.post(
        "/contact",
        data={
            "csrf_token": c_csrf,
            "full_name": "Client One",
            "email": "notif_client@tinyco.io",
            "subject": "Need TDS help",
            "message": "How is TDS split?",
            "consent": "on",
        },
        follow_redirects=True,
    )
    assert sub.status_code == 200
    client.get("/logout")

    # Admin signs in and sees unread notification for the new client query
    l_csrf = _extract_csrf(client.get("/login").data)
    client.post(
        "/login",
        data={"csrf_token": l_csrf, "email": "notif_admin@tinyco.io", "password": "StrongPass@123!"},
        follow_redirects=True,
    )
    adm_notifs = client.get("/api/notifications").get_json()
    assert adm_notifs["unread_count"] >= 1
    assert any("Need TDS help" in n["message"] and n["role_target"] == "admin" for n in adm_notifs["notifications"])

    # Admin solves the query -> notifies ONLY the client who raised it (not admin, not other clients)
    adm_data = client.get("/api/admin/users").get_json()
    cid = adm_data["contacts"][0]["id"]
    adm_dash_csrf = _extract_csrf(client.get("/admin").data)
    r_solve = client.post(
        f"/api/admin/contacts/{cid}/resolve",
        headers={"X-CSRFToken": adm_dash_csrf},
        json={"status": "Solved", "solution": "TDS is divided across remaining FY months."},
    )
    assert r_solve.status_code == 200

    # Admin must NOT receive the client's Solved notification
    adm_after_notifs = client.get("/api/notifications").get_json()
    assert not any(n["role_target"] == "client" for n in adm_after_notifs["notifications"])
    assert adm_after_notifs["unread_count"] == 0
    client.get("/logout")

    # Another unrelated client must NOT receive Client One's notification
    register_and_login(client, email="other_client@tinyco.io")
    other_notifs = client.get("/api/notifications").get_json()
    assert other_notifs["unread_count"] == 0
    assert other_notifs["notifications"] == []
    client.get("/logout")

    # Client One signs back in and sees ONLY their unread Solved notification, then marks all read
    l2_csrf = _extract_csrf(client.get("/login").data)
    dash_res = client.post(
        "/login",
        data={"csrf_token": l2_csrf, "email": "notif_client@tinyco.io", "password": "StrongPass@123!"},
        follow_redirects=True,
    )
    c_dash_csrf = _extract_csrf(dash_res.data)
    cli_notifs = client.get("/api/notifications").get_json()
    assert cli_notifs["unread_count"] == 1
    assert f"Query #{cid} Solved" == cli_notifs["notifications"][0]["title"]
    assert "remaining FY months" in cli_notifs["notifications"][0]["message"]

    read_all = client.post("/api/notifications/read-all", headers={"X-CSRFToken": c_dash_csrf})
    assert read_all.status_code == 200
    assert client.get("/api/notifications").get_json()["unread_count"] == 0
