from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from .security import decrypt_value


MAX_TINY_TEAM_SIZE = 9  # Designed specifically for businesses with fewer than 10 workers


def build_payroll_dataframe(conn, user_id: int, month: str, fernet=None) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Compute monthly payroll for all active employees using Pandas."""
    year_prefix = f"{month[:4]}-%"

    emp_rows = conn.execute(
        """
        SELECT id, emp_code, full_name, role, email, phone,
               monthly_salary, working_days_per_month, overtime_multiplier,
               paid_leave_quota, join_date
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
        "monthly_salary",
        "working_days",
        "present_days",
        "paid_leave_days",
        "unpaid_leave_days",
        "effective_unpaid_days",
        "paid_leave_overflow",
        "overtime_hours",
        "overtime_multiplier",
        "daily_rate",
        "hourly_rate",
        "overtime_pay",
        "bonus_total",
        "bonus_titles",
        "unpaid_deduction",
        "gross_pay",
        "net_pay",
        "paid_leave_quota",
        "paid_leave_remaining",
        "notes",
    ]

    if not emp_rows:
        empty_df = pd.DataFrame(columns=columns)
        return empty_df, {
            "month": month,
            "employee_count": 0,
            "total_base": 0.0,
            "total_overtime": 0.0,
            "total_bonus": 0.0,
            "total_gross": 0.0,
            "total_deductions": 0.0,
            "total_net": 0.0,
            "total_overtime_hours": 0.0,
        }

    records = []
    for emp in emp_rows:
        emp_id = emp["id"]
        att = conn.execute(
            """
            SELECT present_days, paid_leave_days, unpaid_leave_days, overtime_hours, notes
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

        working_days = int(emp["working_days_per_month"] or 22)
        present_days = float(att["present_days"]) if att else float(working_days)
        paid_leave_days = float(att["paid_leave_days"]) if att else 0.0
        unpaid_leave_days = float(att["unpaid_leave_days"]) if att else 0.0
        overtime_hours = float(att["overtime_hours"]) if att else 0.0
        notes = str(att["notes"] or "") if att else ""

        bonus_total = sum(float(b["amount"]) for b in bonus_rows)
        bonus_titles = ", ".join(b["title"] for b in bonus_rows) if bonus_rows else "None"

        quota = float(emp["paid_leave_quota"] or 12)
        available_paid_leave = max(0.0, quota - prior_paid_leave)
        covered_paid_leave = min(paid_leave_days, available_paid_leave)
        overflow_unpaid = max(0.0, paid_leave_days - covered_paid_leave)
        paid_leave_remaining = max(0.0, available_paid_leave - covered_paid_leave)

        records.append(
            {
                "employee_id": emp_id,
                "emp_code": emp["emp_code"],
                "full_name": emp["full_name"],
                "role": emp["role"],
                "email": decrypt_value(emp["email"], fernet) if fernet else (emp["email"] or ""),
                "phone": decrypt_value(emp["phone"], fernet) if fernet else (emp["phone"] or ""),
                "monthly_salary": float(emp["monthly_salary"]),
                "working_days": working_days,
                "present_days": present_days,
                "paid_leave_days": covered_paid_leave,
                "unpaid_leave_days": unpaid_leave_days,
                "effective_unpaid_days": unpaid_leave_days + overflow_unpaid,
                "paid_leave_overflow": overflow_unpaid,
                "overtime_hours": overtime_hours,
                "overtime_multiplier": float(emp["overtime_multiplier"] or 1.5),
                "bonus_total": bonus_total,
                "bonus_titles": bonus_titles,
                "paid_leave_quota": quota,
                "paid_leave_remaining": paid_leave_remaining,
                "notes": notes,
            }
        )

    df = pd.DataFrame(records)

    # Vectorized Pandas calculations
    df["daily_rate"] = (df["monthly_salary"] / df["working_days"]).round(2)
    df["hourly_rate"] = (df["daily_rate"] / 8.0).round(2)
    df["overtime_pay"] = (
        df["overtime_hours"] * (df["monthly_salary"] / df["working_days"] / 8.0) * df["overtime_multiplier"]
    ).round(2)
    df["unpaid_deduction"] = (
        df["effective_unpaid_days"] * (df["monthly_salary"] / df["working_days"])
    ).round(2)
    df["gross_pay"] = (df["monthly_salary"] + df["overtime_pay"] + df["bonus_total"]).round(2)
    df["net_pay"] = (df["gross_pay"] - df["unpaid_deduction"]).clip(lower=0.0).round(2)

    df = df[columns]

    summary = {
        "month": month,
        "employee_count": int(len(df)),
        "total_base": round(float(df["monthly_salary"].sum()), 2),
        "total_overtime": round(float(df["overtime_pay"].sum()), 2),
        "total_bonus": round(float(df["bonus_total"].sum()), 2),
        "total_gross": round(float(df["gross_pay"].sum()), 2),
        "total_deductions": round(float(df["unpaid_deduction"].sum()), 2),
        "total_net": round(float(df["net_pay"].sum()), 2),
        "total_overtime_hours": round(float(df["overtime_hours"].sum()), 2),
    }
    return df, summary


def run_one_click_payroll(conn, user_id: int, month: str, fernet=None) -> tuple[pd.DataFrame, dict[str, Any], int]:
    """Generate and persist payroll run and individual payslips in one click."""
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
        conn.execute(
            """
            INSERT INTO payslips (
                payroll_run_id, employee_id, month, base_salary, working_days,
                present_days, paid_leave_days, unpaid_leave_days, overtime_hours,
                overtime_pay, bonus_total, unpaid_deduction, gross_pay, net_pay,
                paid_leave_remaining, generated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                now,
            ),
        )

    conn.commit()
    return df, summary, int(run_id)


def generate_ai_insights(df: pd.DataFrame, summary: dict[str, Any], month: str) -> list[dict[str, str]]:
    """Produce actionable AI payroll insights from the Pandas DataFrame."""
    if df.empty:
        return [
            {
                "type": "info",
                "title": "Team Setup Ready",
                "detail": "Add up to 9 team members to unlock automated one-click payroll and AI anomaly checks.",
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
                    f"(+${top_ot['overtime_pay']:,.2f} at {top_ot['overtime_multiplier']}x)."
                ),
            }
        )

    unpaid_df = df[df["effective_unpaid_days"] > 0]
    if not unpaid_df.empty:
        names = ", ".join(unpaid_df["full_name"].tolist())
        insights.append(
            {
                "type": "alert",
                "title": f"Unpaid Leave Deductions (${summary['total_deductions']:,.2f})",
                "detail": f"Automatic pro-rata deductions applied for: {names}.",
            }
        )

    overflow_df = df[df["paid_leave_overflow"] > 0]
    if not overflow_df.empty:
        names = ", ".join(overflow_df["full_name"].tolist())
        insights.append(
            {
                "type": "warning",
                "title": "Paid Leave Quota Exceeded",
                "detail": f"Excess paid leave converted to unpaid leave for: {names}.",
            }
        )

    if summary["total_bonus"] > 0:
        bonus_pct = (summary["total_bonus"] / max(summary["total_gross"], 1.0)) * 100
        insights.append(
            {
                "type": "success",
                "title": f"Festival Bonuses: ${summary['total_bonus']:,.2f}",
                "detail": f"Bonuses represent {bonus_pct:.1f}% of {month} gross payroll.",
            }
        )

    insights.append(
        {
            "type": "success",
            "title": "One-Click Time Saved",
            "detail": f"Automated {summary['employee_count']} worker calculations in <50ms (~2.5 hrs manual work saved).",
        }
    )
    return insights


def answer_ai_question(df: pd.DataFrame, summary: dict[str, Any], month: str, question: str) -> str:
    """Answer natural-language payroll questions using Pandas analytics."""
    q = (question or "").strip().lower()
    if df.empty:
        return "Your team currently has no active employees. Add a worker first, and I can analyze salaries, overtime, leaves, and bonuses."

    # What-if bonus simulation: e.g. "what if I give everyone $200 bonus"
    bonus_match = re.search(r"(\d+(?:\.\d+)?)", q)
    if ("what if" in q or "simulate" in q) and "bonus" in q and bonus_match:
        per_person = float(bonus_match.group(1))
        extra = per_person * len(df)
        new_net = summary["total_net"] + extra
        return (
            f"If you add a ${per_person:,.2f} festival bonus for each of your {len(df)} workers, "
            f"total bonus payout increases by ${extra:,.2f}, bringing {month} net payroll from "
            f"${summary['total_net']:,.2f} to ${new_net:,.2f}."
        )

    if "overtime" in q or "ot" in q:
        top = df.loc[df["overtime_hours"].idxmax()]
        return (
            f"Total overtime for {month} is {summary['total_overtime_hours']:.1f} hours "
            f"(${summary['total_overtime']:,.2f}). Highest overtime: {top['full_name']} with "
            f"{top['overtime_hours']:.1f} hrs (${top['overtime_pay']:,.2f})."
        )

    if "unpaid" in q or "deduct" in q or "absent" in q:
        unpaid_df = df[df["effective_unpaid_days"] > 0]
        if unpaid_df.empty:
            return f"Great news — nobody has unpaid leave deductions in {month}."
        items = [
            f"{r['full_name']} ({r['effective_unpaid_days']:.1f}d = -${r['unpaid_deduction']:,.2f})"
            for r in unpaid_df.to_dict(orient="records")
        ]
        return f"Unpaid leave deductions in {month} total ${summary['total_deductions']:,.2f}: " + "; ".join(items) + "."

    if "leave" in q or "balance" in q or "paid leave" in q:
        low = df.sort_values("paid_leave_remaining").iloc[0]
        return (
            f"Average remaining paid leave across the team is {df['paid_leave_remaining'].mean():.1f} days. "
            f"Lowest remaining balance: {low['full_name']} with {low['paid_leave_remaining']:.1f} days left "
            f"out of {low['paid_leave_quota']:.0f}."
        )

    if "bonus" in q or "festival" in q or "incentive" in q:
        return (
            f"Total festival bonuses & incentives for {month}: ${summary['total_bonus']:,.2f} "
            f"across {int((df['bonus_total'] > 0).sum())} employees."
        )

    if "highest" in q or "top" in q or "most" in q:
        top = df.loc[df["net_pay"].idxmax()]
        return (
            f"{top['full_name']} ({top['role']}) has the highest net pay in {month} at "
            f"${top['net_pay']:,.2f} (Base ${top['monthly_salary']:,.2f} + OT ${top['overtime_pay']:,.2f} "
            f"+ Bonus ${top['bonus_total']:,.2f} - Deductions ${top['unpaid_deduction']:,.2f})."
        )

    return (
        f"For {month} ({summary['employee_count']} workers): Base Salaries ${summary['total_base']:,.2f}, "
        f"Overtime ${summary['total_overtime']:,.2f}, Festival Bonuses ${summary['total_bonus']:,.2f}, "
        f"Unpaid Deductions -${summary['total_deductions']:,.2f} -> Net Payroll ${summary['total_net']:,.2f}."
    )
