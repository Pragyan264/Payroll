from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any


DEFAULT_RULES: list[dict[str, Any]] = [
    {
        "effective_from": "2026-04-01",
        "effective_to": None,
        "rule_type": "income_tax",
        "rule_key": "fy_2026_27",
        "description": "Income Tax Slabs & Rules for FY 2026-27 (New & Old Regimes)",
        "payload": {
            "new_regime": {
                "standard_deduction": 75000,
                "rebate_87a_limit": 1200000,
                "rebate_87a_max": 60000,
                "slabs": [
                    [400000, 0.0],
                    [800000, 0.05],
                    [1200000, 0.10],
                    [1600000, 0.15],
                    [2000000, 0.20],
                    [2400000, 0.25],
                    [None, 0.30],
                ],
                "surcharge_slabs": [
                    [5000000, 0.0],
                    [10000000, 0.10],
                    [20000000, 0.15],
                    [None, 0.25],
                ],
            },
            "old_regime": {
                "standard_deduction": 50000,
                "rebate_87a_limit": 500000,
                "rebate_87a_max": 12500,
                "slabs_below_60": [
                    [250000, 0.0],
                    [500000, 0.05],
                    [1000000, 0.20],
                    [None, 0.30],
                ],
                "slabs_60_to_79": [
                    [300000, 0.0],
                    [500000, 0.05],
                    [1000000, 0.20],
                    [None, 0.30],
                ],
                "slabs_80_plus": [
                    [500000, 0.0],
                    [1000000, 0.20],
                    [None, 0.30],
                ],
                "surcharge_slabs": [
                    [5000000, 0.0],
                    [10000000, 0.10],
                    [20000000, 0.15],
                    [50000000, 0.25],
                    [None, 0.37],
                ],
            },
            "cess_rate": 0.04,
            "max_80c": 150000,
            "max_80d": 50000,
        },
    },
    {
        "effective_from": "2026-04-01",
        "effective_to": None,
        "rule_type": "epf",
        "rule_key": "epf_standard",
        "description": "Employees' Provident Fund (EPF) statutory rates and wage ceiling",
        "payload": {
            "employee_rate": 0.12,
            "employer_rate": 0.12,
            "employer_epf_share": 0.0367,
            "employer_eps_share": 0.0833,
            "wage_ceiling": 15000,
            "mandatory_headcount": 20,
        },
    },
    {
        "effective_from": "2026-04-01",
        "effective_to": None,
        "rule_type": "esi",
        "rule_key": "esi_standard",
        "description": "Employees' State Insurance (ESI) rates and wage ceiling",
        "payload": {
            "employee_rate": 0.0075,
            "employer_rate": 0.0325,
            "wage_ceiling": 21000,
            "disability_wage_ceiling": 25000,
            "mandatory_headcount": 10,
        },
    },
    {
        "effective_from": "2026-04-01",
        "effective_to": None,
        "rule_type": "pt_states",
        "rule_key": "pt_state_rules",
        "description": "State-wise Professional Tax (PT) slabs and exemptions",
        "payload": {
            "Uttar Pradesh": {"applicable": False, "reason": "Professional Tax is not levied in Uttar Pradesh."},
            "Delhi": {"applicable": False, "reason": "Professional Tax is not levied in Delhi."},
            "Haryana": {"applicable": False, "reason": "Professional Tax is not levied in Haryana."},
            "Rajasthan": {"applicable": False, "reason": "Professional Tax is not levied in Rajasthan."},
            "Maharashtra": {
                "applicable": True,
                "frequency": "monthly",
                "female_exempt_up_to": 25000,
                "feb_amount": 300,
                "slabs": [
                    {"max": 7500, "amount": 0},
                    {"max": 10000, "amount": 175},
                    {"max": None, "amount": 200},
                ],
            },
            "Karnataka": {
                "applicable": True,
                "frequency": "monthly",
                "slabs": [
                    {"max": 24999, "amount": 0},
                    {"max": None, "amount": 200},
                ],
            },
            "Gujarat": {
                "applicable": True,
                "frequency": "monthly",
                "slabs": [
                    {"max": 12000, "amount": 0},
                    {"max": None, "amount": 200},
                ],
            },
            "Telangana": {
                "applicable": True,
                "frequency": "monthly",
                "slabs": [
                    {"max": 15000, "amount": 0},
                    {"max": 20000, "amount": 150},
                    {"max": None, "amount": 200},
                ],
            },
            "West Bengal": {
                "applicable": True,
                "frequency": "monthly",
                "slabs": [
                    {"max": 10000, "amount": 0},
                    {"max": 15000, "amount": 110},
                    {"max": 25000, "amount": 130},
                    {"max": 40000, "amount": 150},
                    {"max": None, "amount": 200},
                ],
            },
            "Tamil Nadu": {
                "applicable": True,
                "frequency": "half_yearly",
                "due_months": [3, 9],
                "slabs": [
                    {"max": 21000, "amount": 0},
                    {"max": 30000, "amount": 135},
                    {"max": 45000, "amount": 315},
                    {"max": 60000, "amount": 690},
                    {"max": 75000, "amount": 1025},
                    {"max": None, "amount": 1250},
                ],
            },
        },
    },
    {
        "effective_from": "2026-04-01",
        "effective_to": None,
        "rule_type": "lwf_states",
        "rule_key": "lwf_state_rules",
        "description": "State-wise Labour Welfare Fund (LWF) rules",
        "payload": {
            "Uttar Pradesh": {"applicable": False, "reason": "No mandatory monthly LWF deduction for tiny establishments in Uttar Pradesh."},
            "Rajasthan": {"applicable": False, "reason": "LWF is not applicable."},
            "Maharashtra": {"applicable": True, "frequency": "half_yearly", "due_months": [6, 12], "employee": 25, "employer": 75},
            "Karnataka": {"applicable": True, "frequency": "annual", "due_months": [12], "employee": 20, "employer": 40},
            "Gujarat": {"applicable": True, "frequency": "half_yearly", "due_months": [6, 12], "employee": 6, "employer": 12},
            "Tamil Nadu": {"applicable": True, "frequency": "annual", "due_months": [12], "employee": 20, "employer": 40},
            "Haryana": {"applicable": True, "frequency": "monthly", "employee": 31, "employer": 62},
            "Delhi": {"applicable": True, "frequency": "half_yearly", "due_months": [6, 12], "employee": 0.75, "employer": 2.25},
        },
    },
    {
        "effective_from": "2026-04-01",
        "effective_to": None,
        "rule_type": "gratuity",
        "rule_key": "gratuity_standard",
        "description": "Payment of Gratuity Act employer liability accrual rule",
        "payload": {
            "days_numerator": 15,
            "days_denominator": 26,
            "min_service_years": 5,
            "mandatory_headcount": 10,
            "monthly_accrual_rate": 15.0 / 26.0 / 12.0,
        },
    },
]


def seed_statutory_rules(conn) -> None:
    """Insert default versioned statutory rules if table is empty."""
    existing = conn.execute("SELECT id FROM statutory_rule_versions LIMIT 1").fetchone()
    if existing:
        return
    now = datetime.now(timezone.utc).isoformat()
    for r in DEFAULT_RULES:
        conn.execute(
            """
            INSERT INTO statutory_rule_versions (
                effective_from, effective_to, rule_type, rule_key, description, payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                r["effective_from"],
                r["effective_to"],
                r["rule_type"],
                r["rule_key"],
                r["description"],
                json.dumps(r["payload"]),
                now,
            ),
        )


def load_rules_for_month(conn, month: str) -> dict[str, dict[str, Any]]:
    """Load active statutory rules effective for the given YYYY-MM payroll period."""
    target_date = f"{month}-01"
    rows = conn.execute(
        """
        SELECT rule_type, rule_key, effective_from, payload_json
        FROM statutory_rule_versions
        WHERE effective_from <= ? AND (effective_to IS NULL OR effective_to >= ?)
        ORDER BY effective_from DESC, id DESC
        """,
        (target_date, target_date),
    ).fetchall()

    rules: dict[str, dict[str, Any]] = {}
    for row in rows:
        rtype = row["rule_type"]
        if rtype not in rules:
            rules[rtype] = json.loads(row["payload_json"])

    # Fallback to defaults for any missing rule type (e.g. historical month before 2026-04)
    for d in DEFAULT_RULES:
        if d["rule_type"] not in rules:
            rules[d["rule_type"]] = d["payload"]

    return rules
