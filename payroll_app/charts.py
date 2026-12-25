from __future__ import annotations

import base64
import io
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd


def _fig_to_base64(fig: plt.Figure) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    buf.seek(0)
    return "data:image/png;base64," + base64.b64encode(buf.read()).decode("ascii")


def generate_payroll_charts(df: pd.DataFrame, summary: dict[str, Any], history_rows: list[dict[str, Any]]) -> dict[str, str]:
    """Generate Matplotlib charts as base64-encoded PNG data URIs."""
    bg_color = "#F1EEE3"
    ax_color = "#FAF8F2"
    text_color = "#242E27"
    muted_color = "#5C6B61"
    grid_color = "#DFDBD0"

    charts: dict[str, str] = {}

    # 1. Stacked Bar: Employee Salary Breakdown (Base + Overtime + Bonus - Deductions)
    fig, ax = plt.subplots(figsize=(7.2, 3.8), facecolor=bg_color)
    ax.set_facecolor(ax_color)
    if df.empty:
        ax.text(0.5, 0.5, "No employee data for this month", color=muted_color, ha="center", va="center", fontsize=11)
        ax.axis("off")
    else:
        names = [n.split()[0] for n in df["full_name"].tolist()]
        base = df["monthly_salary"].tolist()
        ot = df["overtime_pay"].tolist()
        bonus = df["bonus_total"].tolist()
        ded = [-d for d in df["unpaid_deduction"].tolist()]

        x = range(len(names))
        ax.bar(x, base, label="Base Salary", color="#4B5A50", width=0.55)
        ax.bar(x, ot, bottom=base, label="Overtime", color="#748A7B", width=0.55)
        bottom_bonus = [b + o for b, o in zip(base, ot)]
        ax.bar(x, bonus, bottom=bottom_bonus, label="Festival Bonus", color="#E34234", width=0.55)
        if any(d < 0 for d in ded):
            ax.bar(x, ded, label="Unpaid Deduction", color="#A62A20", width=0.55)

        ax.axhline(0, color="#9BA89E", linewidth=0.9)
        ax.set_xticks(list(x))
        ax.set_xticklabels(names, color=text_color, fontsize=9)
        ax.tick_params(axis="y", colors=muted_color, labelsize=8.5)
        ax.set_title(f"Employee Compensation Breakdown ({summary['month']})", color=text_color, fontsize=11, pad=10, fontweight="bold")
        ax.grid(axis="y", color=grid_color, linestyle="--", linewidth=0.7)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["left"].set_color("#B8B4A7")
        ax.spines["bottom"].set_color("#B8B4A7")
        ax.legend(frameon=False, labelcolor=text_color, fontsize=8, loc="upper right", ncol=2)

    charts["breakdown"] = _fig_to_base64(fig)

    # 2. Donut Chart: Payroll Cost Mix
    fig2, ax2 = plt.subplots(figsize=(4.6, 3.8), facecolor=bg_color)
    ax2.set_facecolor(ax_color)
    values = [
        max(summary["total_base"], 0.0),
        max(summary["total_overtime"], 0.0),
        max(summary["total_bonus"], 0.0),
    ]
    labels = ["Base", "Overtime", "Bonuses"]
    colors = ["#4B5A50", "#748A7B", "#E34234"]

    if sum(values) <= 0:
        ax2.text(0.5, 0.5, "No payroll cost data", color=muted_color, ha="center", va="center", fontsize=11)
        ax2.axis("off")
    else:
        wedges, texts, autotexts = ax2.pie(
            values,
            labels=labels,
            colors=colors,
            autopct="%1.1f%%",
            startangle=140,
            pctdistance=0.76,
            wedgeprops={"width": 0.42, "edgecolor": bg_color, "linewidth": 2},
            textprops={"color": text_color, "fontsize": 8.5},
        )
        for at in autotexts:
            at.set_color("#F1EEE3")
            at.set_fontsize(8)
            at.set_fontweight("bold")
        ax2.text(0, 0.05, "Net Total", ha="center", va="center", color=muted_color, fontsize=8)
        ax2.text(0, -0.13, f"Rs.{summary['total_net']:,.0f}", ha="center", va="center", color=text_color, fontsize=11, fontweight="bold")
        ax2.set_title("Payroll Cost Mix", color=text_color, fontsize=11, pad=10, fontweight="bold")

    charts["mix"] = _fig_to_base64(fig2)

    # 3. Monthly Trend (if history exists, otherwise current month)
    fig3, ax3 = plt.subplots(figsize=(5.5, 3.2), facecolor=bg_color)
    ax3.set_facecolor(ax_color)
    if history_rows:
        months = [r["month"] for r in history_rows]
        nets = [float(r["total_net"]) for r in history_rows]
        grosses = [float(r["total_gross"]) for r in history_rows]
        ax3.plot(months, grosses, marker="o", color="#E34234", linewidth=2.2, label="Gross")
        ax3.plot(months, nets, marker="s", color="#4B5A50", linewidth=2.2, label="Net")
        ax3.fill_between(months, nets, color="#4B5A50", alpha=0.14)
        ax3.tick_params(axis="x", colors=text_color, labelsize=8.5)
        ax3.tick_params(axis="y", colors=muted_color, labelsize=8.5)
        ax3.grid(color=grid_color, linestyle="--", linewidth=0.7)
        ax3.spines["top"].set_visible(False)
        ax3.spines["right"].set_visible(False)
        ax3.spines["left"].set_color("#B8B4A7")
        ax3.spines["bottom"].set_color("#B8B4A7")
        ax3.legend(frameon=False, labelcolor=text_color, fontsize=8.5)
        ax3.set_title("Finalized Payroll Runs Trend", color=text_color, fontsize=10.5, pad=8, fontweight="bold")
    else:
        ax3.text(
            0.5,
            0.5,
            "Run One-Click Payroll to record\nmonthly trend history",
            color=muted_color,
            ha="center",
            va="center",
            fontsize=10,
        )
        ax3.axis("off")

    charts["trend"] = _fig_to_base64(fig3)
    return charts
