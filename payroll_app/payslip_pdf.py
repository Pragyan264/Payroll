from __future__ import annotations

import io
from datetime import datetime
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _inr(val: Any) -> str:
    return f"Rs. {float(val or 0):,.2f}"


def generate_payslip_pdf(company_name: str, row: dict[str, Any], month: str, business_type: str = "company") -> bytes:
    """Render a PDF payslip using ReportLab (full statutory for Company, simplified for Shop)."""
    is_shop = business_type == "shop"
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        rightMargin=16 * mm,
        leftMargin=16 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "TitleStyle",
        parent=styles["Heading1"],
        fontSize=17,
        textColor=colors.HexColor("#242E27"),
        spaceAfter=4,
    )
    subtitle_style = ParagraphStyle(
        "SubStyle",
        parent=styles["Normal"],
        fontSize=9.5,
        textColor=colors.HexColor("#5C6B61"),
        spaceAfter=10,
    )
    section_style = ParagraphStyle(
        "SectionStyle",
        parent=styles["Heading3"],
        fontSize=10.5,
        textColor=colors.HexColor("#242E27"),
        spaceBefore=8,
        spaceAfter=5,
    )

    subtitle_text = (
        f"Pay Period: <b>{month}</b> &nbsp;|&nbsp; Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        if is_shop
        else (
            f"Pay Period: <b>{month}</b> &nbsp;|&nbsp; State: <b>{row.get('state', 'Maharashtra')}</b> "
            f"&nbsp;|&nbsp; Tax Regime: <b>{str(row.get('tax_regime', 'new')).upper()}</b> "
            f"&nbsp;|&nbsp; Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        )
    )
    elements = [
        Paragraph(f"{company_name} — {'Shop ' if is_shop else 'Indian '}Payroll Payslip", title_style),
        Paragraph(subtitle_text, subtitle_style),
    ]

    emp_data = [
        ["Employee Name", str(row["full_name"]), "Employee Code", str(row["emp_code"])],
        ["Role / Title", str(row["role"]), "Category", str(row.get("employment_category", "Permanent"))],
        ["Working Days", str(int(row["working_days"])), "Present Days", f"{float(row['present_days']):.1f}"],
        ["Per-Day Salary (Working Days)", _inr(row.get("daily_rate")), "Overtime Hours", f"{float(row['overtime_hours']):.1f} hrs"],
        ["Paid Leave Used", f"{float(row['paid_leave_days']):.1f} days", "Paid Leave Left", f"{float(row['paid_leave_remaining']):.1f} days"],
        ["Unpaid Leave (LOP)", f"{float(row['effective_unpaid_days']):.1f} days", "Hourly Rate", _inr(row.get("hourly_rate"))],
    ]
    emp_table = Table(emp_data, colWidths=[35 * mm, 53 * mm, 35 * mm, 55 * mm])
    emp_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F1EEE3")),
                ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#F1EEE3")),
                ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor("#242E27")),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#C5C2B6")),
                ("PADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    elements.append(emp_table)
    elements.append(Spacer(1, 6))

    if is_shop:
        elements.append(Paragraph("Earnings & Deductions Breakdown (INR)", section_style))
        earnings_data = [
            ["Component", "Calculation / Details", "Amount (INR)"],
            ["Monthly Base Salary", f"{int(row['working_days'])} working days", _inr(row.get("monthly_salary"))],
            ["Overtime Pay", f"{float(row['overtime_hours']):.1f} hrs @ {float(row['overtime_multiplier']):.2f}x", _inr(row.get("overtime_pay"))],
            ["Festival Bonus / Arrears / Incentives", str(row.get("bonus_titles") or "None"), _inr(float(row.get("bonus_total") or 0) + float(row.get("arrears") or 0) + float(row.get("incentives") or 0))],
            ["Gross Pay", "", _inr(row.get("gross_pay"))],
            ["Loss of Pay (Unpaid Leave)", f"{float(row['effective_unpaid_days']):.1f} unpaid days", "-" + _inr(row.get("unpaid_deduction"))],
            ["NET TAKE-HOME SALARY", "Gross - Unpaid Leave Deduction", _inr(row.get("net_pay"))],
        ]
        pay_table = Table(earnings_data, colWidths=[62 * mm, 76 * mm, 40 * mm])
        pay_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#4B5A50")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#F1EEE3")),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                    ("ALIGN", (2, 0), (2, -1), "RIGHT"),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#C5C2B6")),
                    ("BACKGROUND", (0, 4), (-1, 4), colors.HexColor("#F1EEE3")),
                    ("FONTNAME", (0, 4), (-1, 4), "Helvetica-Bold"),
                    ("TEXTCOLOR", (2, 5), (2, 5), colors.HexColor("#E34234")),
                    ("BACKGROUND", (0, 6), (-1, 6), colors.HexColor("#4B5A50")),
                    ("TEXTCOLOR", (0, 6), (-1, 6), colors.HexColor("#F1EEE3")),
                    ("FONTNAME", (0, 6), (-1, 6), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 6), (-1, 6), 10),
                    ("PADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        elements.append(pay_table)
        elements.append(Spacer(1, 8))
    else:
        elements.append(Paragraph("Earnings, Statutory Deductions & Net Take-Home (INR)", section_style))

        earnings_data = [
            ["Component", "Calculation / Details", "Amount (INR)"],
            ["Basic Salary", "Fixed monthly basic", _inr(row.get("basic_salary"))],
            ["HRA", "House Rent Allowance", _inr(row.get("hra"))],
            ["Dearness Allowance (DA)", "Monthly DA", _inr(row.get("da"))],
            ["Conveyance & Other Allowances", "Fixed allowances", _inr(float(row.get("conveyance_allowance") or 0) + float(row.get("other_allowances") or 0))],
            ["Overtime Pay", f"{float(row['overtime_hours']):.1f} hrs @ {float(row['overtime_multiplier']):.2f}x", _inr(row.get("overtime_pay"))],
            ["Festival Bonus / Arrears / Incentives", str(row.get("bonus_titles") or "None"), _inr(float(row.get("bonus_total") or 0) + float(row.get("arrears") or 0) + float(row.get("incentives") or 0))],
            ["Loss of Pay (Unpaid Leave)", f"{float(row['effective_unpaid_days']):.1f} unpaid days", "-" + _inr(row.get("unpaid_deduction"))],
            ["Earned Gross Salary", f"Statutory Wage: {_inr(row.get('statutory_wage'))}", _inr(row.get("earned_gross"))],
            ["EPF (Employee 12%)", row.get("statutory_items", {}).get("epf", {}).get("status", "—"), "-" + _inr(row.get("epf_employee"))],
            ["ESI (Employee 0.75%)", row.get("statutory_items", {}).get("esi", {}).get("status", "—"), "-" + _inr(row.get("esi_employee"))],
            ["Professional Tax (PT)", row.get("statutory_items", {}).get("pt", {}).get("status", "—"), "-" + _inr(row.get("pt_employee"))],
            ["Labour Welfare Fund (LWF)", row.get("statutory_items", {}).get("lwf", {}).get("status", "—"), "-" + _inr(row.get("lwf_employee"))],
            ["Income Tax (Monthly TDS)", row.get("statutory_items", {}).get("tds", {}).get("status", "—"), "-" + _inr(row.get("tds_monthly"))],
            ["NET TAKE-HOME SALARY", "Gross - Employee Deductions", _inr(row.get("net_pay"))],
        ]

        pay_table = Table(earnings_data, colWidths=[62 * mm, 76 * mm, 40 * mm])
        pay_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#4B5A50")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#F1EEE3")),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                    ("ALIGN", (2, 0), (2, -1), "RIGHT"),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#C5C2B6")),
                    ("BACKGROUND", (0, 8), (-1, 8), colors.HexColor("#F1EEE3")),
                    ("FONTNAME", (0, 8), (-1, 8), "Helvetica-Bold"),
                    ("TEXTCOLOR", (2, 9), (2, 13), colors.HexColor("#E34234")),
                    ("BACKGROUND", (0, 14), (-1, 14), colors.HexColor("#4B5A50")),
                    ("TEXTCOLOR", (0, 14), (-1, 14), colors.HexColor("#F1EEE3")),
                    ("FONTNAME", (0, 14), (-1, 14), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 14), (-1, 14), 10),
                    ("PADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        elements.append(pay_table)
        elements.append(Spacer(1, 8))

        elements.append(Paragraph("Employer Contributions & Liabilities (Not Deducted from Employee)", section_style))
        er_data = [
            ["Employer EPF", _inr(row.get("epf_employer")), "Employer ESI", _inr(row.get("esi_employer"))],
            ["Employer LWF", _inr(row.get("lwf_employer")), "Gratuity Liability Accrual", _inr(row.get("gratuity_liability"))],
            ["Total Employer Cost", _inr(row.get("employer_payroll_cost")), "Allowance Add-Back (50% Rule)", _inr(row.get("allowance_add_back"))],
        ]
        er_table = Table(er_data, colWidths=[45 * mm, 44 * mm, 49 * mm, 40 * mm])
        er_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F1EEE3")),
                    ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#F1EEE3")),
                    ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                    ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8.2),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#C5C2B6")),
                    ("PADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        elements.append(er_table)
        elements.append(Spacer(1, 8))

    elements.append(
        Paragraph(
            "Generated automatically by TinyPay AI Indian Payroll Engine. System-generated payslip.",
            ParagraphStyle("Footer", parent=styles["Normal"], fontSize=8, textColor=colors.HexColor("#5C6B61")),
        )
    )

    doc.build(elements)
    buf.seek(0)
    return buf.read()
