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


def register_and_login(client, email="owner@tinyco.io", password="StrongPass@123!"):
    page = client.get("/register")
    csrf = _extract_csrf(page.data)
    res = client.post(
        "/register",
        data={
            "csrf_token": csrf,
            "full_name": "Test Owner",
            "company_name": "TinyCo",
            "email": email,
            "password": password,
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    return _extract_csrf(res.data)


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
    secret = setup_res.get_json()["secret"]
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
    assert row["net_pay"] == 4450.0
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
    assert res.get_json()["summary"]["total_net"] == 4450.0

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
