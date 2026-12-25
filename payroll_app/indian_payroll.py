from __future__ import annotations

from datetime import date, datetime
from typing import Any


def compute_slab_tax(taxable_income: float, slabs: list[list[Any]]) -> float:
    """Calculate progressive slab tax for a given taxable income."""
    if taxable_income <= 0:
        return 0.0
    tax = 0.0
    prev_limit = 0.0
    for limit, rate in slabs:
        if limit is None:
            tax += max(0.0, taxable_income - prev_limit) * float(rate)
            break
        upper = float(limit)
        if taxable_income > prev_limit:
            band = min(taxable_income, upper) - prev_limit
            tax += band * float(rate)
        prev_limit = upper
        if taxable_income <= upper:
            break
    return round(tax, 2)


def _surcharge_rate(taxable_income: float, surcharge_slabs: list[list[Any]]) -> tuple[float, float]:
    """Return (rate, threshold_exceeded) for surcharge."""
    prev = 0.0
    for limit, rate in surcharge_slabs:
        if limit is None or taxable_income <= float(limit):
            return float(rate), prev
        prev = float(limit)
    return 0.0, 0.0


def apply_surcharge_with_marginal_relief(
    base_tax: float,
    taxable_income: float,
    slabs: list[list[Any]],
    surcharge_slabs: list[list[Any]],
) -> float:
    """Apply surcharge with statutory marginal relief at each threshold."""
    rate, threshold = _surcharge_rate(taxable_income, surcharge_slabs)
    if rate <= 0 or base_tax <= 0:
        return 0.0
    surcharge = base_tax * rate
    if threshold > 0:
        tax_at_thresh = compute_slab_tax(threshold, slabs)
        prev_rate, _ = _surcharge_rate(threshold, surcharge_slabs)
        total_at_thresh = tax_at_thresh * (1.0 + prev_rate)
        excess_income = taxable_income - threshold
        if (base_tax + surcharge - total_at_thresh) > excess_income:
            surcharge = max(0.0, total_at_thresh + excess_income - base_tax)
    return round(surcharge, 2)


def remaining_fy_months(month_str: str) -> int:
    """Return remaining months in Indian FY (April=12 .. March=1)."""
    m = int(month_str.split("-")[1])
    if m >= 4:
        return 16 - m
    return 4 - m


def compute_annual_income_tax(
    annual_gross: float,
    emp: dict[str, Any],
    tax_rules: dict[str, Any],
    month_str: str,
) -> dict[str, Any]:
    """Compute FY 2026-27 annual income tax, rebates, surcharge, cess, and monthly TDS."""
    regime = (emp.get("tax_regime") or "new").lower()
    if regime not in ("new", "old"):
        regime = "new"

    cess_rate = float(tax_rules.get("cess_rate", 0.04))
    age = int(emp.get("age") or 30)
    prior_tds = max(0.0, float(emp.get("prior_tds_deducted") or 0.0))

    if regime == "new":
        cfg = tax_rules["new_regime"]
        std_ded = float(cfg["standard_deduction"])
        exemptions_total = std_ded
        taxable_income = max(0.0, annual_gross - exemptions_total)
        slabs = cfg["slabs"]
        slab_tax = compute_slab_tax(taxable_income, slabs)

        rebate_limit = float(cfg["rebate_87a_limit"])
        rebate_max = float(cfg["rebate_87a_max"])
        rebate_87a = 0.0
        if taxable_income <= rebate_limit:
            rebate_87a = min(slab_tax, rebate_max)
            tax_after_rebate = max(0.0, slab_tax - rebate_87a)
        else:
            # Marginal relief above 87A limit
            excess = taxable_income - rebate_limit
            tax_after_rebate = min(slab_tax, excess)
            rebate_87a = max(0.0, slab_tax - tax_after_rebate)

        surcharge = apply_surcharge_with_marginal_relief(
            tax_after_rebate, taxable_income, slabs, cfg["surcharge_slabs"]
        )
    else:
        cfg = tax_rules["old_regime"]
        std_ded = float(cfg["standard_deduction"])
        dec_80c = min(float(emp.get("declared_80c") or 0.0), float(tax_rules.get("max_80c", 150000)))
        dec_80d = min(float(emp.get("declared_80d") or 0.0), float(tax_rules.get("max_80d", 50000)))
        dec_hra = max(0.0, float(emp.get("declared_hra_exempt") or 0.0))
        exemptions_total = std_ded + dec_80c + dec_80d + dec_hra
        taxable_income = max(0.0, annual_gross - exemptions_total)

        if age >= 80:
            slabs = cfg["slabs_80_plus"]
        elif age >= 60:
            slabs = cfg["slabs_60_to_79"]
        else:
            slabs = cfg["slabs_below_60"]

        slab_tax = compute_slab_tax(taxable_income, slabs)
        rebate_limit = float(cfg["rebate_87a_limit"])
        rebate_max = float(cfg["rebate_87a_max"])
        rebate_87a = 0.0
        if taxable_income <= rebate_limit:
            rebate_87a = min(slab_tax, rebate_max)
            tax_after_rebate = max(0.0, slab_tax - rebate_87a)
        else:
            excess = taxable_income - rebate_limit
            tax_after_rebate = min(slab_tax, excess)
            rebate_87a = max(0.0, slab_tax - tax_after_rebate)

        surcharge = apply_surcharge_with_marginal_relief(
            tax_after_rebate, taxable_income, slabs, cfg["surcharge_slabs"]
        )

    cess = round((tax_after_rebate + surcharge) * cess_rate, 2)
    annual_tax = round(tax_after_rebate + surcharge + cess, 2)
    rem_months = remaining_fy_months(month_str)
    remaining_tax = max(0.0, annual_tax - prior_tds)
    monthly_tds = round(remaining_tax / max(rem_months, 1), 2)

    return {
        "regime": regime,
        "annual_gross": round(annual_gross, 2),
        "standard_deduction": round(std_ded, 2),
        "exemptions_total": round(exemptions_total, 2),
        "taxable_income": round(taxable_income, 2),
        "slab_tax": round(slab_tax, 2),
        "rebate_87a": round(rebate_87a, 2),
        "surcharge": round(surcharge, 2),
        "cess": round(cess, 2),
        "annual_tax": annual_tax,
        "prior_tds_deducted": round(prior_tds, 2),
        "remaining_fy_months": rem_months,
        "monthly_tds": monthly_tds,
    }


def compute_statutory_wage(
    basic: float,
    da: float,
    hra: float,
    conveyance: float,
    other_allowances: float,
    overtime_pay: float,
    bonus_total: float,
    arrears: float,
    incentives: float,
) -> dict[str, float]:
    """Compute statutory wage including the 50% allowance add-back rule."""
    total_remuneration = (
        basic + da + hra + conveyance + other_allowances + overtime_pay + bonus_total + arrears + incentives
    )
    excluded_allowances = hra + conveyance + other_allowances
    allowance_cap = 0.50 * total_remuneration
    add_back = max(0.0, excluded_allowances - allowance_cap)
    statutory_wage = round(basic + da + add_back, 2)
    return {
        "total_remuneration": round(total_remuneration, 2),
        "excluded_allowances": round(excluded_allowances, 2),
        "allowance_add_back": round(add_back, 2),
        "statutory_wage": statutory_wage,
    }


def _completed_service_years(join_date_str: str, month_str: str) -> float:
    try:
        jd = date.fromisoformat(join_date_str[:10])
        y, m = map(int, month_str.split("-"))
        ref = date(y, m, 28)
        days = max(0, (ref - jd).days)
        return round(days / 365.25, 2)
    except Exception:
        return 0.0


def evaluate_employee_deductions(
    emp: dict[str, Any],
    earnings: dict[str, float],
    establishment: dict[str, Any],
    active_headcount: int,
    month_str: str,
    rules: dict[str, Any],
    overrides: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Intelligent Self-Adjustment Engine for EPF, ESI, PT, LWF, TDS, and Gratuity."""
    overrides = overrides or {}
    emp_state = (emp.get("state") or establishment.get("state") or "Maharashtra").strip()
    emp_category = (emp.get("employment_category") or "Permanent").strip()
    gross_monthly = float(earnings["gross_pay"])
    statutory_wage = float(earnings["statutory_wage"])
    month_num = int(month_str.split("-")[1])

    results: dict[str, dict[str, Any]] = {}

    # 1. EPF
    epf_rule = rules["epf"]
    epf_ceiling = float(epf_rule["wage_ceiling"])
    epf_mandatory_hc = int(epf_rule["mandatory_headcount"])
    epf_est_covered = bool(establishment.get("epf_registered")) or active_headcount >= epf_mandatory_hc
    existing_epf = bool(emp.get("existing_epf_member"))
    epf_on_full = bool(emp.get("epf_on_full_basic"))

    if emp_category == "Intern":
        epf_eligible = False
        epf_reason = "Interns/trainees are exempt from mandatory EPF."
    elif not epf_est_covered:
        epf_eligible = False
        epf_reason = f"Establishment has {active_headcount} workers (< {epf_mandatory_hc}) and is not voluntarily EPF-registered."
    elif statutory_wage > epf_ceiling and not existing_epf and not epf_on_full:
        epf_eligible = False
        epf_reason = f"Statutory wage ₹{statutory_wage:,.0f} exceeds ₹{epf_ceiling:,.0f} ceiling and worker is not an existing EPF member."
    else:
        epf_eligible = True
        epf_reason = (
            f"EPF applicable on {'full statutory wage' if epf_on_full else f'capped wage ₹{min(statutory_wage, epf_ceiling):,.0f}'}."
        )

    epf_ov = overrides.get("epf")
    if epf_ov:
        if epf_ov["action"] == "force_enable":
            epf_eligible = True
            epf_reason = f"Admin override (enabled): {epf_ov['reason']}"
        elif epf_ov["action"] == "force_disable" and not (epf_est_covered and statutory_wage <= epf_ceiling):
            epf_eligible = False
            epf_reason = f"Admin override (disabled): {epf_ov['reason']}"

    if epf_eligible:
        epf_base = statutory_wage if epf_on_full else min(statutory_wage, epf_ceiling)
        epf_emp = round(epf_base * float(epf_rule["employee_rate"]), 2)
        epf_er = round(epf_base * float(epf_rule["employer_rate"]), 2)
        epf_method = f"12% of ₹{epf_base:,.0f} statutory wage"
    else:
        epf_emp = 0.0
        epf_er = 0.0
        epf_method = "Not deducted"

    results["epf"] = {
        "name": "EPF (Provident Fund)",
        "eligible": epf_eligible,
        "status": "Overridden" if epf_ov else ("Applied" if epf_eligible else "Not Applicable"),
        "employee_amount": epf_emp,
        "employer_amount": epf_er,
        "employer_liability": 0.0,
        "calculation_method": epf_method,
        "reason": epf_reason,
    }

    # 2. ESI
    esi_rule = rules["esi"]
    esi_ceiling = float(
        esi_rule["disability_wage_ceiling"] if emp.get("is_disabled") else esi_rule["wage_ceiling"]
    )
    esi_mandatory_hc = int(esi_rule["mandatory_headcount"])
    esi_est_covered = bool(establishment.get("esi_registered")) or active_headcount >= esi_mandatory_hc

    if not esi_est_covered:
        esi_eligible = False
        esi_reason = f"Establishment has {active_headcount} workers (< {esi_mandatory_hc}) and is not ESI-registered."
    elif gross_monthly > esi_ceiling:
        esi_eligible = False
        esi_reason = f"Monthly gross ₹{gross_monthly:,.0f} exceeds ₹{esi_ceiling:,.0f} ESI ceiling."
    else:
        esi_eligible = True
        esi_reason = f"Monthly gross ₹{gross_monthly:,.0f} is within ₹{esi_ceiling:,.0f} ESI ceiling."

    esi_ov = overrides.get("esi")
    if esi_ov and esi_ov["action"] == "force_disable" and gross_monthly > esi_ceiling:
        esi_eligible = False
        esi_reason = f"Admin override (disabled): {esi_ov['reason']}"

    if esi_eligible:
        esi_emp = round(gross_monthly * float(esi_rule["employee_rate"]), 2)
        esi_er = round(gross_monthly * float(esi_rule["employer_rate"]), 2)
        esi_method = f"0.75% Emp / 3.25% Er of ₹{gross_monthly:,.0f}"
    else:
        esi_emp = 0.0
        esi_er = 0.0
        esi_method = "Not deducted"

    results["esi"] = {
        "name": "ESI (State Insurance)",
        "eligible": esi_eligible,
        "status": "Overridden" if esi_ov else ("Applied" if esi_eligible else "Not Applicable"),
        "employee_amount": esi_emp,
        "employer_amount": esi_er,
        "employer_liability": 0.0,
        "calculation_method": esi_method,
        "reason": esi_reason,
    }

    # 3. Professional Tax (PT)
    pt_states = rules["pt_states"]
    pt_cfg = pt_states.get(emp_state)
    pt_amount = 0.0
    if not establishment.get("pt_registered", 1):
        pt_eligible = False
        pt_reason = "Establishment has Professional Tax disabled."
    elif not pt_cfg or not pt_cfg.get("applicable"):
        pt_eligible = False
        pt_reason = pt_cfg.get("reason") if pt_cfg else f"Professional Tax is not applicable in {emp_state}."
    else:
        freq = pt_cfg.get("frequency", "monthly")
        female_exempt = float(pt_cfg.get("female_exempt_up_to") or 0.0)
        if emp.get("gender") == "Female" and female_exempt > 0 and gross_monthly <= female_exempt:
            pt_eligible = False
            pt_reason = f"{emp_state}: Female employees earning <= ₹{female_exempt:,.0f}/mo are exempt."
        elif freq == "half_yearly" and month_num not in pt_cfg.get("due_months", []):
            pt_eligible = False
            pt_reason = f"{emp_state} PT is collected half-yearly (due in months {pt_cfg.get('due_months')})."
        else:
            for slab in pt_cfg.get("slabs", []):
                if slab["max"] is None or gross_monthly <= float(slab["max"]):
                    pt_amount = float(slab["amount"])
                    break
            if emp_state == "Maharashtra" and month_num == 2 and pt_amount > 0:
                pt_amount = float(pt_cfg.get("feb_amount", 300))
            pt_eligible = pt_amount > 0
            pt_reason = (
                f"{emp_state} slab applied ({freq}) for gross ₹{gross_monthly:,.0f}."
                if pt_eligible
                else f"{emp_state}: Gross ₹{gross_monthly:,.0f} falls in ₹0 exempt slab."
            )

    results["pt"] = {
        "name": "Professional Tax (PT)",
        "eligible": pt_eligible,
        "status": "Applied" if pt_eligible else ("Exempt" if pt_cfg and pt_cfg.get("applicable") else "Not Applicable"),
        "employee_amount": round(pt_amount, 2),
        "employer_amount": 0.0,
        "employer_liability": 0.0,
        "calculation_method": f"{emp_state} state slab" if pt_eligible else "Not deducted",
        "reason": pt_reason,
    }

    # 4. Labour Welfare Fund (LWF)
    lwf_states = rules["lwf_states"]
    lwf_cfg = lwf_states.get(emp_state)
    if not establishment.get("lwf_registered", 1):
        lwf_eligible = False
        lwf_emp = 0.0
        lwf_er = 0.0
        lwf_reason = "Establishment LWF registration is disabled."
    elif not lwf_cfg or not lwf_cfg.get("applicable"):
        lwf_eligible = False
        lwf_emp = 0.0
        lwf_er = 0.0
        lwf_reason = lwf_cfg.get("reason") if lwf_cfg else f"LWF is not applicable in {emp_state}."
    else:
        freq = lwf_cfg.get("frequency", "monthly")
        due_months = lwf_cfg.get("due_months", list(range(1, 13)))
        if freq != "monthly" and month_num not in due_months:
            lwf_eligible = False
            lwf_emp = 0.0
            lwf_er = 0.0
            lwf_reason = f"{emp_state} LWF ({freq}) is due in months {due_months}, not month {month_num}."
        else:
            lwf_eligible = True
            lwf_emp = float(lwf_cfg["employee"])
            lwf_er = float(lwf_cfg["employer"])
            lwf_reason = f"{emp_state} LWF ({freq}) applied."

    results["lwf"] = {
        "name": "Labour Welfare Fund (LWF)",
        "eligible": lwf_eligible,
        "status": "Applied" if lwf_eligible else "Not Applicable",
        "employee_amount": round(lwf_emp, 2),
        "employer_amount": round(lwf_er, 2),
        "employer_liability": 0.0,
        "calculation_method": f"Emp ₹{lwf_emp:.2f} / Er ₹{lwf_er:.2f}" if lwf_eligible else "Not deducted",
        "reason": lwf_reason,
    }

    # 5. Income Tax (TDS)
    annual_projected = gross_monthly * 12.0
    tax_info = compute_annual_income_tax(annual_projected, emp, rules["income_tax"], month_str)
    monthly_tds = float(tax_info["monthly_tds"])
    tds_eligible = monthly_tds > 0
    if tds_eligible:
        tds_reason = (
            f"{tax_info['regime'].title()} Regime FY 2026-27: Annual taxable ₹{tax_info['taxable_income']:,.0f}, "
            f"Annual tax ₹{tax_info['annual_tax']:,.0f} (incl. 4% cess) / {tax_info['remaining_fy_months']} mos."
        )
    else:
        tds_reason = (
            f"{tax_info['regime'].title()} Regime: Taxable income ₹{tax_info['taxable_income']:,.0f} "
            f"qualifies for 0 tax / Section 87A rebate."
        )

    results["tds"] = {
        "name": "Income Tax (TDS)",
        "eligible": tds_eligible,
        "status": "Applied" if tds_eligible else "Exempt",
        "employee_amount": monthly_tds,
        "employer_amount": 0.0,
        "employer_liability": 0.0,
        "calculation_method": f"{tax_info['regime'].title()} Regime + 4% Cess",
        "reason": tds_reason,
        "tax_details": tax_info,
    }

    # 6. Gratuity (Employer Liability ONLY - never deducted from employee take-home)
    grat_rule = rules["gratuity"]
    service_years = _completed_service_years(str(emp.get("join_date") or ""), month_str)
    grat_covered = bool(establishment.get("gratuity_applicable")) or active_headcount >= int(grat_rule["mandatory_headcount"])
    if emp_category == "Intern" or not grat_covered:
        grat_eligible = False
        grat_liability = 0.0
        grat_reason = (
            f"Not mandatory for < {grat_rule['mandatory_headcount']} workers unless opted in."
            if not grat_covered
            else "Interns are not eligible for Gratuity."
        )
    else:
        grat_eligible = True
        grat_wage = float(emp.get("basic_salary") or 0.0) + float(emp.get("da") or 0.0)
        grat_liability = round(grat_wage * float(grat_rule["monthly_accrual_rate"]), 2)
        grat_reason = (
            f"Employer accrual (15/26 × ₹{grat_wage:,.0f} / 12). Service: {service_years:.1f} yrs. "
            "Never deducted from employee take-home."
        )

    results["gratuity"] = {
        "name": "Gratuity Liability",
        "eligible": grat_eligible,
        "status": "Employer Liability" if grat_eligible else "Not Applicable",
        "employee_amount": 0.0,
        "employer_amount": 0.0,
        "employer_liability": grat_liability,
        "calculation_method": "15/26 × (Basic+DA) / 12" if grat_eligible else "Not accrued",
        "reason": grat_reason,
    }

    total_employee_deductions = round(
        epf_emp + esi_emp + pt_amount + lwf_emp + monthly_tds, 2
    )
    total_employer_contributions = round(epf_er + esi_er + lwf_er, 2)
    total_employer_liabilities = round(grat_liability, 2)

    return {
        "items": results,
        "tax_details": tax_info,
        "total_employee_statutory": total_employee_deductions,
        "total_employer_contributions": total_employer_contributions,
        "total_employer_liabilities": total_employer_liabilities,
    }
