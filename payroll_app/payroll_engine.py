from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import pandas as pd

from .indian_payroll import compute_statutory_wage, evaluate_employee_deductions
from .security import decrypt_value
from .statutory_rules import load_rules_for_month


MAX_TINY_TEAM_SIZE = 9  # Designed specifically for businesses with fewer than 10 workers


def get_user_business_type(conn, user_id: int) -> str:
    """Return 'shop' or 'company' for the workspace owner."""
    row = conn.execute("SELECT business_type FROM users WHERE id = ?", (user_id,)).fetchone()
    if row and row["business_type"] in ("company", "shop"):
        return str(row["business_type"])
    return "company"


def get_establishment_settings(conn, user_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM establishment_settings WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    if row:
        return dict(row)
    return {
        "user_id": user_id,
        "state": "Maharashtra",
        "epf_registered": 0,
        "esi_registered": 0,
        "pt_registered": 1,
        "lwf_registered": 1,
        "gratuity_applicable": 0,
    }


def build_payroll_dataframe(conn, user_id: int, month: str, fernet=None) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Compute monthly Indian payroll, statutory deductions, and employer costs using Pandas."""
    year_prefix = f"{month[:4]}-%"
    business_type = get_user_business_type(conn, user_id)
    establishment = get_establishment_settings(conn, user_id)
    rules = load_rules_for_month(conn, month)

    emp_rows = conn.execute(
        """
        SELECT *
        FROM employees
        WHERE user_id = ? AND is_active = 1
        ORDER BY emp_code ASC, id ASC
        """,
        (user_id,),
    ).fetchall()

    columns = [
        "employee_id",
        "emp_code",
        "full_name",
        "role",
        "email",
        "phone",
        "state",
        "age",
        "gender",
        "employment_category",
        "tax_regime",
        "declared_80c",
        "declared_80d",
        "declared_hra_exempt",
        "prior_tds_deducted",
        "is_disabled",
        "existing_epf_member",
        "epf_on_full_basic",
        "join_date",
        "monthly_salary",
        "basic_salary",
        "hra",
        "da",
        "conveyance_allowance",
        "other_allowances",
        "working_days",
        "working_hours_per_day",
        "present_days",
        "paid_leave_days",
        "unpaid_leave_days",
        "effective_unpaid_days",
        "paid_leave_overflow",
        "overtime_hours",
        "overtime_multiplier",
        "arrears",
        "incentives",
        "daily_rate",
        "hourly_rate",
        "overtime_pay",
        "bonus_total",
        "bonus_titles",
        "unpaid_deduction",
        "gross_pay",
        "earned_gross",
        "statutory_wage",
        "allowance_add_back",
        "epf_employee",
        "epf_employer",
        "esi_employee",
        "esi_employer",
        "pt_employee",
        "lwf_employee",
        "lwf_employer",
        "tds_monthly",
        "gratuity_liability",
        "total_employee_statutory",
        "total_deductions",
        "total_employer_contributions",
        "employer_payroll_cost",
        "net_pay",
        "paid_leave_quota",
        "paid_leave_remaining",
        "statutory_items",
        "tax_details",
        "notes",
    ]

    if not emp_rows:
        empty_df = pd.DataFrame(columns=columns)
        return empty_df, {
            "month": month,
            "business_type": business_type,
            "employee_count": 0,
            "total_base": 0.0,
            "total_overtime": 0.0,
            "total_bonus": 0.0,
            "total_gross": 0.0,
            "total_unpaid_deduction": 0.0,
            "total_deductions": 0.0,
            "total_statutory_employee": 0.0,
            "total_employer_contributions": 0.0,
            "total_gratuity_liability": 0.0,
            "total_employer_cost": 0.0,
            "total_net": 0.0,
            "total_overtime_hours": 0.0,
        }

    active_headcount = len(emp_rows)

    # Load all overrides for this user's active employees
    override_rows = conn.execute(
        "SELECT employee_id, deduction_type, action, reason FROM employee_overrides WHERE user_id = ?",
        (user_id,),
    ).fetchall()
    overrides_by_emp: dict[int, dict[str, dict[str, Any]]] = {}
    for ov in override_rows:
        overrides_by_emp.setdefault(int(ov["employee_id"]), {})[ov["deduction_type"]] = dict(ov)

    records = []
    for emp_row in emp_rows:
        emp = dict(emp_row)
        emp_id = emp["id"]
        att = conn.execute(
            """
            SELECT present_days, paid_leave_days, unpaid_leave_days, overtime_hours, arrears, incentives, notes
            FROM attendance
            WHERE employee_id = ? AND month = ?
            """,
            (emp_id, month),
        ).fetchone()

        prior_pl_row = conn.execute(
            """
            SELECT COALESCE(SUM(paid_leave_days), 0) AS used_pl
            FROM attendance
            WHERE employee_id = ? AND month LIKE ? AND month < ?
            """,
            (emp_id, year_prefix, month),
        ).fetchone()
        prior_paid_leave = float(prior_pl_row["used_pl"] if prior_pl_row else 0.0)

        bonus_rows = conn.execute(
            """
            SELECT title, amount
            FROM bonuses
            WHERE employee_id = ? AND month = ?
            ORDER BY id ASC
            """,
            (emp_id, month),
        ).fetchall()

        configured_working_days = int(emp["working_days_per_month"] or 22)
        present_days = float(att["present_days"]) if att else float(configured_working_days)
        paid_leave_days = float(att["paid_leave_days"]) if att else 0.0
        unpaid_leave_days = float(att["unpaid_leave_days"]) if att else 0.0
        # Working Day = Present day + Paid leaves + Unpaid Leaves
        computed_working_days = present_days + paid_leave_days + unpaid_leave_days
        working_days = computed_working_days if (att and computed_working_days > 0) else float(configured_working_days)
        overtime_hours = float(att["overtime_hours"]) if att else 0.0
        arrears = float(att["arrears"] or 0.0) if att else 0.0
        incentives = float(att["incentives"] or 0.0) if att else 0.0
        notes = str(att["notes"] or "") if att else ""

        bonus_total = sum(float(b["amount"]) for b in bonus_rows)
        bonus_titles = ", ".join(b["title"] for b in bonus_rows) if bonus_rows else "None"

        quota = float(emp["paid_leave_quota"] or 12)
        available_paid_leave = max(0.0, quota - prior_paid_leave)
        covered_paid_leave = min(paid_leave_days, available_paid_leave)
        overflow_unpaid = max(0.0, paid_leave_days - covered_paid_leave)
        paid_leave_remaining = max(0.0, available_paid_leave - covered_paid_leave)
        effective_unpaid_days = unpaid_leave_days + overflow_unpaid

        monthly_salary = float(emp["monthly_salary"])
        basic = float(emp.get("basic_salary") or 0.0)
        hra = float(emp.get("hra") or 0.0)
        da = float(emp.get("da") or 0.0)
        conveyance = float(emp.get("conveyance_allowance") or 0.0)
        other_allow = float(emp.get("other_allowances") or 0.0)
        if basic <= 0 and monthly_salary > 0:
            basic = round(monthly_salary * 0.50, 2)
            hra = round(monthly_salary * 0.25, 2)
            conveyance = round(monthly_salary * 0.10, 2)
            other_allow = round(monthly_salary - basic - hra - conveyance, 2)

        daily_rate = round(monthly_salary / working_days, 2)
        working_hours_per_day = float(emp.get("working_hours_per_day") or 8.0)
        hourly_rate = round(daily_rate / working_hours_per_day, 2)
        ot_mult = float(emp["overtime_multiplier"] or 1.5)
        overtime_pay = round(overtime_hours * (monthly_salary / working_days / working_hours_per_day) * ot_mult, 2)
        unpaid_deduction = round(effective_unpaid_days * (monthly_salary / working_days), 2)

        gross_pay = round(monthly_salary + overtime_pay + bonus_total + arrears + incentives, 2)
        earned_gross = round(max(0.0, gross_pay - unpaid_deduction), 2)

        if business_type == "shop":
            wage_info = {"statutory_wage": 0.0, "allowance_add_back": 0.0}
            items = {}
            tax_details = {}
            epf_emp = epf_er = esi_emp = esi_er = pt_emp = lwf_emp = lwf_er = tds_mo = grat_liab = 0.0
            total_emp_stat = 0.0
            total_deductions = unpaid_deduction
            net_pay = earned_gross
            total_er_contrib = 0.0
            employer_cost = earned_gross
        else:
            # Prorate salary components for Loss of Pay when computing statutory wage
            lop_ratio = (earned_gross / gross_pay) if gross_pay > 0 else 1.0
            wage_info = compute_statutory_wage(
                basic=basic * lop_ratio,
                da=da * lop_ratio,
                hra=hra * lop_ratio,
                conveyance=conveyance * lop_ratio,
                other_allowances=other_allow * lop_ratio,
                overtime_pay=overtime_pay,
                bonus_total=bonus_total,
                arrears=arrears,
                incentives=incentives,
            )

            stat = evaluate_employee_deductions(
                emp=emp,
                earnings={"gross_pay": earned_gross, "statutory_wage": wage_info["statutory_wage"]},
                establishment=establishment,
                active_headcount=active_headcount,
                month_str=month,
                rules=rules,
                overrides=overrides_by_emp.get(emp_id),
            )

            items = stat["items"]
            tax_details = stat["tax_details"]
            epf_emp = items["epf"]["employee_amount"]
            epf_er = items["epf"]["employer_amount"]
            esi_emp = items["esi"]["employee_amount"]
            esi_er = items["esi"]["employer_amount"]
            pt_emp = items["pt"]["employee_amount"]
            lwf_emp = items["lwf"]["employee_amount"]
            lwf_er = items["lwf"]["employer_amount"]
            tds_mo = items["tds"]["employee_amount"]
            grat_liab = items["gratuity"]["employer_liability"]
            total_emp_stat = stat["total_employee_statutory"]
            total_deductions = round(unpaid_deduction + total_emp_stat, 2)
            net_pay = round(max(0.0, earned_gross - total_emp_stat), 2)
            total_er_contrib = stat["total_employer_contributions"]
            total_er_liab = stat["total_employer_liabilities"]
            employer_cost = round(earned_gross + total_er_contrib + total_er_liab, 2)

        records.append(
            {
                "employee_id": emp_id,
                "emp_code": emp["emp_code"],
                "full_name": emp["full_name"],
                "role": emp["role"],
                "email": decrypt_value(emp["email"], fernet) if fernet else (emp["email"] or ""),
                "phone": decrypt_value(emp["phone"], fernet) if fernet else (emp["phone"] or ""),
                "state": emp.get("state") or establishment["state"],
                "age": int(emp.get("age") or 30),
                "gender": emp.get("gender") or "Other",
                "employment_category": emp.get("employment_category") or "Permanent",
                "tax_regime": (emp.get("tax_regime") or "new").lower(),
                "declared_80c": float(emp.get("declared_80c") or 0.0),
                "declared_80d": float(emp.get("declared_80d") or 0.0),
                "declared_hra_exempt": float(emp.get("declared_hra_exempt") or 0.0),
                "prior_tds_deducted": float(emp.get("prior_tds_deducted") or 0.0),
                "is_disabled": int(emp.get("is_disabled") or 0),
                "existing_epf_member": int(emp.get("existing_epf_member") or 0),
                "epf_on_full_basic": int(emp.get("epf_on_full_basic") or 0),
                "join_date": emp.get("join_date") or "",
                "monthly_salary": monthly_salary,
                "basic_salary": basic,
                "hra": hra,
                "da": da,
                "conveyance_allowance": conveyance,
                "other_allowances": other_allow,
                "working_days": working_days,
                "working_hours_per_day": working_hours_per_day,
                "present_days": present_days,
                "paid_leave_days": covered_paid_leave,
                "unpaid_leave_days": unpaid_leave_days,
                "effective_unpaid_days": effective_unpaid_days,
                "paid_leave_overflow": overflow_unpaid,
                "overtime_hours": overtime_hours,
                "overtime_multiplier": ot_mult,
                "arrears": arrears,
                "incentives": incentives,
                "daily_rate": daily_rate,
                "hourly_rate": hourly_rate,
                "overtime_pay": overtime_pay,
                "bonus_total": bonus_total,
                "bonus_titles": bonus_titles,
                "unpaid_deduction": unpaid_deduction,
                "gross_pay": gross_pay,
                "earned_gross": earned_gross,
                "statutory_wage": wage_info["statutory_wage"],
                "allowance_add_back": wage_info["allowance_add_back"],
                "epf_employee": epf_emp,
                "epf_employer": epf_er,
                "esi_employee": esi_emp,
                "esi_employer": esi_er,
                "pt_employee": pt_emp,
                "lwf_employee": lwf_emp,
                "lwf_employer": lwf_er,
                "tds_monthly": tds_mo,
                "gratuity_liability": grat_liab,
                "total_employee_statutory": total_emp_stat,
                "total_deductions": total_deductions,
                "total_employer_contributions": total_er_contrib,
                "employer_payroll_cost": employer_cost,
                "net_pay": net_pay,
                "paid_leave_quota": quota,
                "paid_leave_remaining": paid_leave_remaining,
                "statutory_items": items,
                "tax_details": tax_details,
                "notes": notes,
            }
        )

    df = pd.DataFrame(records)[columns]

    summary = {
        "month": month,
        "business_type": business_type,
        "employee_count": int(len(df)),
        "total_base": round(float(df["monthly_salary"].sum()), 2),
        "total_overtime": round(float(df["overtime_pay"].sum()), 2),
        "total_bonus": round(float(df["bonus_total"].sum()), 2),
        "total_gross": round(float(df["gross_pay"].sum()), 2),
        "total_unpaid_deduction": round(float(df["unpaid_deduction"].sum()), 2),
        "total_deductions": round(float(df["total_deductions"].sum()), 2),
        "total_statutory_employee": round(float(df["total_employee_statutory"].sum()), 2),
        "total_employer_contributions": round(float(df["total_employer_contributions"].sum()), 2),
        "total_gratuity_liability": round(float(df["gratuity_liability"].sum()), 2),
        "total_employer_cost": round(float(df["employer_payroll_cost"].sum()), 2),
        "total_net": round(float(df["net_pay"].sum()), 2),
        "total_overtime_hours": round(float(df["overtime_hours"].sum()), 2),
    }
    return df, summary


def run_one_click_payroll(conn, user_id: int, month: str, fernet=None) -> tuple[pd.DataFrame, dict[str, Any], int]:
    """Generate and persist payroll run and individual payslips with statutory snapshots in one click."""
    df, summary = build_payroll_dataframe(conn, user_id, month, fernet=fernet)
    if df.empty:
        raise ValueError("No active employees found. Add at least one employee before running payroll.")

    now = datetime.now(timezone.utc).isoformat()
    existing_run = conn.execute(
        "SELECT id FROM payroll_runs WHERE user_id = ? AND month = ?",
        (user_id, month),
    ).fetchone()

    if existing_run:
        run_id = existing_run["id"]
        conn.execute(
            """
            UPDATE payroll_runs
            SET employee_count = ?, total_gross = ?, total_deductions = ?,
                total_net = ?, status = 'Generated', generated_at = ?
            WHERE id = ?
            """,
            (
                summary["employee_count"],
                summary["total_gross"],
                summary["total_deductions"],
                summary["total_net"],
                now,
                run_id,
            ),
        )
        conn.execute("DELETE FROM payslips WHERE payroll_run_id = ?", (run_id,))
    else:
        cur = conn.execute(
            """
            INSERT INTO payroll_runs (
                user_id, month, employee_count, total_gross, total_deductions,
                total_net, status, generated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'Generated', ?)
            """,
            (
                user_id,
                month,
                summary["employee_count"],
                summary["total_gross"],
                summary["total_deductions"],
                summary["total_net"],
                now,
            ),
        )
        run_id = cur.lastrowid

    for row in df.to_dict(orient="records"):
        snapshot = json.dumps(
            {
                "statutory_wage": row["statutory_wage"],
                "allowance_add_back": row["allowance_add_back"],
                "statutory_items": row["statutory_items"],
                "tax_details": row["tax_details"],
                "total_employer_contributions": row["total_employer_contributions"],
                "gratuity_liability": row["gratuity_liability"],
                "employer_payroll_cost": row["employer_payroll_cost"],
            }
        )
        conn.execute(
            """
            INSERT INTO payslips (
                payroll_run_id, employee_id, month, base_salary, working_days,
                present_days, paid_leave_days, unpaid_leave_days, overtime_hours,
                overtime_pay, bonus_total, unpaid_deduction, gross_pay, net_pay,
                paid_leave_remaining, statutory_breakdown_json, generated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                int(row["employee_id"]),
                month,
                float(row["monthly_salary"]),
                int(row["working_days"]),
                float(row["present_days"]),
                float(row["paid_leave_days"]),
                float(row["effective_unpaid_days"]),
                float(row["overtime_hours"]),
                float(row["overtime_pay"]),
                float(row["bonus_total"]),
                float(row["unpaid_deduction"]),
                float(row["gross_pay"]),
                float(row["net_pay"]),
                float(row["paid_leave_remaining"]),
                snapshot,
                now,
            ),
        )

    conn.commit()
    return df, summary, int(run_id)


def generate_ai_insights(df: pd.DataFrame, summary: dict[str, Any], month: str) -> list[dict[str, str]]:
    """Produce actionable AI payroll & Indian tax insights."""
    is_shop = summary.get("business_type") == "shop"
    if df.empty:
        return [
            {
                "type": "info",
                "title": "Team Setup Ready",
                "detail": (
                    "Add up to 9 shop staff to automate monthly salary, leaves, overtime & bonuses."
                    if is_shop
                    else "Add up to 9 team members to unlock automated Indian tax, EPF/ESI/PT/LWF eligibility & one-click payroll."
                ),
            }
        ]

    insights: list[dict[str, str]] = []

    top_ot = df.loc[df["overtime_hours"].idxmax()]
    if float(top_ot["overtime_hours"]) > 0:
        insights.append(
            {
                "type": "warning" if float(top_ot["overtime_hours"]) >= 6 else "info",
                "title": f"Overtime Leader: {top_ot['full_name']}",
                "detail": (
                    f"{top_ot['full_name']} logged {top_ot['overtime_hours']:.1f} OT hrs "
                    f"(+₹{top_ot['overtime_pay']:,.2f} at {top_ot['overtime_multiplier']}x)."
                ),
            }
        )

    if is_shop:
        unpaid_total = float(df["unpaid_deduction"].sum())
        if unpaid_total > 0:
            insights.append(
                {
                    "type": "alert",
                    "title": f"Unpaid Leave Deductions: ₹{unpaid_total:,.2f}",
                    "detail": f"Pro-rata leave deductions applied for {int((df['unpaid_deduction'] > 0).sum())} worker(s).",
                }
            )
        insights.append(
            {
                "type": "success",
                "title": f"Shop Net Payroll: ₹{summary['total_net']:,.2f}",
                "detail": f"{summary['employee_count']} worker(s) calculated automatically without tax deductions.",
            }
        )
        return insights

    tds_total = float(df["tds_monthly"].sum())
    if tds_total > 0:
        insights.append(
            {
                "type": "info",
                "title": f"Monthly TDS Liability: ₹{tds_total:,.2f}",
                "detail": f"FY 2026-27 Income Tax TDS active for {int((df['tds_monthly'] > 0).sum())} worker(s).",
            }
        )

    add_back_df = df[df["allowance_add_back"] > 0]
    if not add_back_df.empty:
        insights.append(
            {
                "type": "warning",
                "title": "50% Allowance Add-Back Triggered",
                "detail": "Statutory wage adjusted for: " + ", ".join(add_back_df["full_name"].tolist()) + ".",
            }
        )

    insights.append(
        {
            "type": "success",
            "title": f"Employer Cost: ₹{summary['total_employer_cost']:,.2f}",
            "detail": (
                f"Includes ₹{summary['total_employer_contributions']:,.2f} employer EPF/ESI/LWF "
                f"& ₹{summary['total_gratuity_liability']:,.2f} Gratuity accrual."
            ),
        }
    )
    return insights


def answer_ai_question(df: pd.DataFrame, summary: dict[str, Any], month: str, question: str) -> str:
    """Answer natural-language Indian payroll & tax questions."""
    is_shop = summary.get("business_type") == "shop"
    q = (question or "").strip().lower()
    if df.empty:
        return "Your team currently has no active employees. Add a worker first, and I can analyze salaries, leaves, and overtime."

    bonus_match = re.search(r"(\d+(?:\.\d+)?)", q)
    if ("what if" in q or "simulate" in q) and "bonus" in q and bonus_match:
        per_person = float(bonus_match.group(1))
        extra = per_person * len(df)
        new_gross = summary["total_gross"] + extra
        return (
            f"If you add a ₹{per_person:,.2f} festival bonus for each of your {len(df)} workers, "
            f"gross payroll increases by ₹{extra:,.2f}, from ₹{summary['total_gross']:,.2f} to ₹{new_gross:,.2f}."
        )

    if not is_shop and ("tds" in q or "tax" in q or "income" in q):
        tds_sum = float(df["tds_monthly"].sum())
        return (
            f"Total monthly TDS for {month} is ₹{tds_sum:,.2f} across "
            f"{int((df['tds_monthly'] > 0).sum())} taxable workers (FY 2026-27 New/Old regimes)."
        )

    if not is_shop and ("epf" in q or "esi" in q or "pt" in q or "lwf" in q or "gratuity" in q):
        return (
            f"Monthly statutory summary ({month}): Employee EPF ₹{df['epf_employee'].sum():,.2f}, "
            f"ESI ₹{df['esi_employee'].sum():,.2f}, PT ₹{df['pt_employee'].sum():,.2f}, "
            f"LWF ₹{df['lwf_employee'].sum():,.2f}; Employer Contributions ₹{summary['total_employer_contributions']:,.2f}; "
            f"Gratuity Liability ₹{summary['total_gratuity_liability']:,.2f}."
        )

    if "overtime" in q or "ot" in q:
        top = df.loc[df["overtime_hours"].idxmax()]
        return (
            f"Total overtime for {month} is {summary['total_overtime_hours']:.1f} hours "
            f"(₹{summary['total_overtime']:,.2f}). Highest overtime: {top['full_name']} with "
            f"{top['overtime_hours']:.1f} hrs (₹{top['overtime_pay']:,.2f})."
        )

    if is_shop:
        return (
            f"For {month} ({summary['employee_count']} workers): Base ₹{summary['total_base']:,.2f}, "
            f"Overtime ₹{summary['total_overtime']:,.2f}, Bonuses ₹{summary['total_bonus']:,.2f}, "
            f"Unpaid Deductions -₹{summary['total_unpaid_deduction']:,.2f}, "
            f"Net Take-Home ₹{summary['total_net']:,.2f}."
        )

    return (
        f"For {month} ({summary['employee_count']} workers): Gross ₹{summary['total_gross']:,.2f}, "
        f"Total Deductions -₹{summary['total_deductions']:,.2f} (incl. TDS/EPF/ESI/PT/LWF/LOP), "
        f"Net Take-Home ₹{summary['total_net']:,.2f}, Employer Cost ₹{summary['total_employer_cost']:,.2f}."
    )


def format_whatsapp_payroll_message(
    company_name: str, row: dict[str, Any], month: str, business_type: str = "company"
) -> str:
    """Format a clear WhatsApp salary summary in INR."""
    lines = [
        f"*{company_name} — Salary Summary ({month})*",
        f"Hi {row['full_name']} ({row['emp_code']}), here are your payroll details:",
        "",
        f"• *Base Salary:* ₹{float(row['monthly_salary']):,.2f}",
        (
            f"• *Leaves & Attendance:* {float(row['present_days']):.1f} Present | "
            f"{float(row['paid_leave_days']):.1f} Paid Leave (Left: {float(row['paid_leave_remaining']):.1f}d) | "
            f"{float(row['effective_unpaid_days']):.1f} Unpaid Leave"
        ),
        (
            f"• *Overtime:* {float(row['overtime_hours']):.1f} hrs @ {float(row['overtime_multiplier']):.2f}x "
            f"(+₹{float(row['overtime_pay']):,.2f})"
        ),
    ]
    if float(row.get("bonus_total") or 0) > 0:
        lines.append(f"• *Festival Bonus:* +₹{float(row['bonus_total']):,.2f}")
    if business_type == "shop":
        if float(row.get("unpaid_deduction") or 0) > 0:
            lines.append(f"• *Unpaid Leave Deduction:* -₹{float(row['unpaid_deduction']):,.2f}")
    elif float(row.get("total_deductions") or 0) > 0:
        lines.append(
            f"• *Deductions:* LOP ₹{float(row['unpaid_deduction']):,.2f} | "
            f"EPF ₹{float(row['epf_employee']):,.2f} | ESI ₹{float(row['esi_employee']):,.2f} | "
            f"PT ₹{float(row['pt_employee']):,.2f} | TDS ₹{float(row['tds_monthly']):,.2f}"
        )
    lines.extend(["", f"*Net Take-Home Salary:* ₹{float(row['net_pay']):,.2f}"])
    return "\n".join(lines)


def build_whatsapp_share_url(phone: str, message: str) -> str:
    """Build a wa.me click-to-chat URL with pre-filled salary notification."""
    digits = re.sub(r"\D", "", phone or "")
    encoded = quote(message)
    if digits:
        return f"https://wa.me/{digits}?text={encoded}"
    return f"https://wa.me/?text={encoded}"
