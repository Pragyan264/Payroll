from __future__ import annotations

import io
from datetime import datetime
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Spacer, Table, TableStyle, Paragraph
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle


def generate_payslip_pdf(company_name: str, row: dict[str, Any], month: str) -> bytes:
    """Render a clean corporate PDF payslip using ReportLab and return PDF bytes."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "TitleStyle",
        parent=styles["Heading1"],
        fontSize=18,
        textColor=colors.HexColor("#0f172a"),
        spaceAfter=4,
    )
    subtitle_style = ParagraphStyle(
        "SubStyle",
        parent=styles["Normal"],
        fontSize=10,
        textColor=colors.HexColor("#475569"),
        spaceAfter=12,
    )
    section_style = ParagraphStyle(
        "SectionStyle",
        parent=styles["Heading3"],
        fontSize=11,
        textColor=colors.HexColor("#1e293b"),
        spaceBefore=10,
        spaceAfter=6,
    )

    elements = [
        Paragraph(f"{company_name} — Employee Payslip", title_style),
        Paragraph(
            f"Pay Period: <b>{month}</b> &nbsp;&nbsp;|&nbsp;&nbsp; Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            subtitle_style,
        ),
    ]

    # Employee Info Table
    emp_data = [
        ["Employee Name", str(row["full_name"]), "Employee Code", str(row["emp_code"])],
        ["Role / Title", str(row["role"]), "Email", str(row.get("email") or "—")],
        ["Working Days", str(int(row["working_days"])), "Present Days", f"{float(row['present_days']):.1f}"],
        ["Paid Leave Used", f"{float(row['paid_leave_days']):.1f} days", "Paid Leave Left", f"{float(row['paid_leave_remaining']):.1f} days"],
        ["Unpaid Leave", f"{float(row['effective_unpaid_days']):.1f} days", "Overtime Hours", f"{float(row['overtime_hours']):.1f} hrs"],
    ]
    emp_table = Table(emp_data, colWidths=[34 * mm, 52 * mm, 34 * mm, 54 * mm])
    emp_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F1EEE3")),
                ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#F1EEE3")),
                ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor("#242E27")),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#C5C2B6")),
                ("PADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    elements.append(emp_table)
    elements.append(Spacer(1, 8))

    elements.append(Paragraph("Earnings & Deductions Breakdown", section_style))

    earnings_data = [
        ["Description", "Details", "Amount (USD)"],
        ["Base Monthly Salary", f"{int(row['working_days'])} working days", f"${float(row['monthly_salary']):,.2f}"],
        [
            "Overtime Pay",
            f"{float(row['overtime_hours']):.1f} hrs @ {float(row['overtime_multiplier']):.2f}x",
            f"${float(row['overtime_pay']):,.2f}",
        ],
        [
            "Festival Bonus & Incentives",
            str(row.get("bonus_titles") or "None"),
            f"${float(row['bonus_total']):,.2f}",
        ],
        ["Gross Pay", "", f"${float(row['gross_pay']):,.2f}"],
        [
            "Unpaid Leave Deduction",
            f"{float(row['effective_unpaid_days']):.1f} unpaid days",
            f"-${float(row['unpaid_deduction']):,.2f}",
        ],
        ["NET PAYABLE SALARY", "One-Click Verified", f"${float(row['net_pay']):,.2f}"],
    ]

    pay_table = Table(earnings_data, colWidths=[60 * mm, 74 * mm, 40 * mm])
    pay_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#4B5A50")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#F1EEE3")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9.5),
                ("ALIGN", (2, 0), (2, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#C5C2B6")),
                ("BACKGROUND", (0, 4), (-1, 4), colors.HexColor("#F1EEE3")),
                ("FONTNAME", (0, 4), (-1, 4), "Helvetica-Bold"),
                ("TEXTCOLOR", (2, 5), (2, 5), colors.HexColor("#E34234")),
                ("BACKGROUND", (0, 6), (-1, 6), colors.HexColor("#4B5A50")),
                ("TEXTCOLOR", (0, 6), (-1, 6), colors.HexColor("#F1EEE3")),
                ("FONTNAME", (0, 6), (-1, 6), "Helvetica-Bold"),
                ("FONTSIZE", (0, 6), (-1, 6), 11),
                ("PADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    elements.append(pay_table)
    elements.append(Spacer(1, 14))

    note_text = str(row.get("notes") or "").strip()
    if note_text:
        elements.append(Paragraph(f"<b>Attendance Notes:</b> {note_text}", subtitle_style))

    elements.append(
        Paragraph(
            "Generated automatically by TinyPay AI Payroll SaaS. This is a system-generated payslip.",
            ParagraphStyle("Footer", parent=styles["Normal"], fontSize=8, textColor=colors.HexColor("#64748b")),
        )
    )

    doc.build(elements)
    buf.seek(0)
    return buf.read()
