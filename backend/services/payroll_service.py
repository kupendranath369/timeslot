"""
Clock-In Stage 3C — Decimal-Safe Configurable Indian Payroll Service (Parts E & F).

All monetary math uses Python's `decimal.Decimal` with `ROUND_HALF_UP` to 2 decimal places.
Statutory rates (EPF, ESI, Professional Tax, TDS) are organisation-configurable and
effective-date based — never hardcoded as guaranteed legal compliance.
Does NOT initiate bank transfers or connect banking services.
"""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Callable, Optional

TWO_PLACES = Decimal("0.01")

DEFAULT_PRORATION_POLICY: dict[str, Any] = {
    "proration_method": "calendar_days",  # "calendar_days" | "working_days" | "fixed_divisor"
    "fixed_divisor_days": 30,
    "rounding_mode": "ROUND_HALF_UP",
    "mid_month_revision_confirmed": False,
    "policy_version": 1,
}

VALID_PRORATION_METHODS = ("calendar_days", "working_days", "fixed_divisor")


def normalize_proration_policy(raw: Optional[dict[str, Any]]) -> dict[str, Any]:
    cfg = {**DEFAULT_PRORATION_POLICY, **(raw or {})}
    method = str(cfg.get("proration_method") or "calendar_days").strip().lower()
    if method not in VALID_PRORATION_METHODS:
        method = "calendar_days"
    try:
        fixed_div = int(cfg.get("fixed_divisor_days") or 30)
    except (TypeError, ValueError):
        fixed_div = 30
    fixed_div = max(20, min(31, fixed_div))
    return {
        **cfg,
        "proration_method": method,
        "fixed_divisor_days": fixed_div,
        "rounding_mode": "ROUND_HALF_UP",
        "mid_month_revision_confirmed": bool(cfg.get("mid_month_revision_confirmed", False)),
        "policy_version": int(cfg.get("policy_version") or 1),
    }


def sum_additional_allowances(structure: dict[str, Any]) -> Decimal:
    total = Decimal("0.00")
    for item in structure.get("additional_allowances") or []:
        if isinstance(item, dict):
            total += money(D(item.get("amount", 0)))
    return money(total)


def _iter_dates(d1: date, d2: date):
    cur = d1
    while cur <= d2:
        yield cur
        cur += timedelta(days=1)


def compute_segmented_employee_payroll(
    *,
    month: str,
    segments: list[dict[str, Any]],
    statutory: dict[str, Any],
    proration_policy: Optional[dict[str, Any]] = None,
    lop_by_date: Optional[dict[str, Decimal]] = None,
    lop_days_override: Optional[Any] = None,
    overtime_by_date: Optional[dict[str, Decimal]] = None,
    overtime_hours_override: Optional[Any] = None,
    bonus: Any = 0,
    incentives: Any = 0,
    is_working_day_fn: Optional[Callable[[date], bool]] = None,
    full_month_employed: bool = True,
) -> dict[str, Any]:
    """
    Effective-dated, decimal-safe segmented payroll engine supporting:
    - calendar_days (28/29/30/31 actual days in month)
    - working_days (institutional working days excluding weekly offs & public holidays)
    - fixed_divisor (explicitly configured divisor 20..31 with full-month exactness)
    Computes each salary revision period separately and reconciles combined earnings & deductions.
    """
    pol = normalize_proration_policy(proration_policy)
    method = pol["proration_method"]
    y, m = map(int, month.split("-"))
    cal_days_in_month = calendar.monthrange(y, m)[1]
    m_start = date(y, m, 1)
    m_end = date(y, m, cal_days_in_month)
    std_days_for_ot = max(1, int(statutory.get("standard_monthly_days", 30)))
    std_hours = max(1, int(statutory.get("standard_daily_hours", 8)))
    ot_mult = D(statutory.get("overtime_hourly_multiplier", "1.50"))

    if is_working_day_fn is None:
        is_working_day_fn = lambda d: True  # noqa: E731

    if method == "calendar_days":
        denominator = cal_days_in_month
    elif method == "working_days":
        denominator = sum(1 for d in _iter_dates(m_start, m_end) if is_working_day_fn(d))
        if denominator <= 0:
            denominator = cal_days_in_month
    else:  # fixed_divisor
        denominator = int(pol["fixed_divisor_days"])

    denom_dec = D(denominator)

    # Calculate eligible units per segment
    raw_seg_units: list[Decimal] = []
    for seg in segments:
        s_d1 = date.fromisoformat(seg["start_date"])
        s_d2 = date.fromisoformat(seg["end_date"])
        if method == "working_days":
            units = D(sum(1 for d in _iter_dates(s_d1, s_d2) if is_working_day_fn(d)))
        else:
            units = D((s_d2 - s_d1).days + 1)
        raw_seg_units.append(units)

    # Fixed-divisor edge-case normalization:
    # - Full-month employment with 1 revision -> exact denominator (1.0x)
    # - Full-month employment with multiple revisions -> scale/absorb last segment so sum(units) == denominator
    # - Partial-month employment (join/exit) -> cap total eligible units at denominator
    seg_units = list(raw_seg_units)
    if method == "fixed_divisor" and seg_units:
        total_raw = sum(seg_units, Decimal("0.00"))
        if full_month_employed:
            if len(seg_units) == 1:
                seg_units[0] = denom_dec
            elif total_raw != denom_dec:
                # Adjust final segment so sum of segments equals fixed_divisor exactly
                diff = denom_dec - total_raw
                seg_units[-1] = max(Decimal("0.00"), seg_units[-1] + diff)
        elif total_raw > denom_dec:
            overflow = total_raw - denom_dec
            seg_units[-1] = max(Decimal("0.00"), seg_units[-1] - overflow)

    total_eligible_days = sum(seg_units, Decimal("0.00"))

    # Allocate LOP days per segment (date-accurate when lop_by_date provided, or proportional/capped for override)
    seg_lop_days: list[Decimal] = []
    if lop_days_override is not None:
        rem_lop = max(Decimal("0.00"), min(D(lop_days_override), total_eligible_days))
        for units in seg_units:
            take = min(rem_lop, units)
            seg_lop_days.append(take)
            rem_lop -= take
    else:
        lmap = lop_by_date or {}
        for idx, seg in enumerate(segments):
            s_d1 = date.fromisoformat(seg["start_date"])
            s_d2 = date.fromisoformat(seg["end_date"])
            s_lop = Decimal("0.00")
            for d in _iter_dates(s_d1, s_d2):
                s_lop += D(lmap.get(d.isoformat(), Decimal("0.00")))
            seg_lop_days.append(min(s_lop, seg_units[idx]))

    total_basic = Decimal("0.00")
    total_hra = Decimal("0.00")
    total_da = Decimal("0.00")
    total_special = Decimal("0.00")
    total_other_earn = Decimal("0.00")
    total_add_allow = Decimal("0.00")
    add_allow_totals: dict[str, dict[str, Any]] = {}
    total_lop_ded = Decimal("0.00")
    total_lop_days = Decimal("0.00")
    total_ot_pay = Decimal("0.00")
    total_ot_hours = Decimal("0.00")
    total_default_inc = Decimal("0.00")
    total_tds = Decimal("0.00")
    total_sal_adv = Decimal("0.00")
    total_other_ded = Decimal("0.00")

    period_breakdowns: list[dict[str, Any]] = []
    ot_map = overtime_by_date or {}

    for idx, seg in enumerate(segments):
        st = seg["structure"]
        units = seg_units[idx]
        s_lop = seg_lop_days[idx]
        s_payable = max(Decimal("0.00"), units - s_lop)
        ratio = (units / denom_dec) if denom_dec > 0 else Decimal("0.00")

        s_basic_full = money(D(st.get("basic", 0)))
        s_hra_full = money(D(st.get("hra", 0)))
        s_da_full = money(D(st.get("da", 0)))
        s_special_full = money(D(st.get("special_allowance", 0)))
        s_other_full = money(D(st.get("other_earnings", 0)))
        s_add_allow_full = sum_additional_allowances(st)
        s_monthly_gross = money(s_basic_full + s_hra_full + s_da_full + s_special_full + s_other_full + s_add_allow_full)

        # Full-month exactness when single segment covers entire denominator
        if len(segments) == 1 and units == denom_dec:
            p_basic = s_basic_full
            p_hra = s_hra_full
            p_da = s_da_full
            p_special = s_special_full
            p_other = s_other_full
            p_add_allow = s_add_allow_full
            for item in st.get("additional_allowances") or []:
                if isinstance(item, dict) and item.get("name"):
                    nm = str(item["name"])
                    amt = money(D(item.get("amount", 0)))
                    cur_entry = add_allow_totals.setdefault(nm, {"name": nm, "amount": Decimal("0.00"), "taxable": bool(item.get("taxable", True))})
                    cur_entry["amount"] += amt
        else:
            p_basic = money(s_basic_full * ratio)
            p_hra = money(s_hra_full * ratio)
            p_da = money(s_da_full * ratio)
            p_special = money(s_special_full * ratio)
            p_other = money(s_other_full * ratio)
            p_add_allow = Decimal("0.00")
            for item in st.get("additional_allowances") or []:
                if isinstance(item, dict) and item.get("name"):
                    nm = str(item["name"])
                    amt = money(money(D(item.get("amount", 0))) * ratio)
                    p_add_allow += amt
                    cur_entry = add_allow_totals.setdefault(nm, {"name": nm, "amount": Decimal("0.00"), "taxable": bool(item.get("taxable", True))})
                    cur_entry["amount"] += amt
            p_add_allow = money(p_add_allow)

        p_gross_before_lop = money(p_basic + p_hra + p_da + p_special + p_other + p_add_allow)
        p_lop_ded = money((s_monthly_gross / denom_dec) * s_lop) if (s_lop > 0 and denom_dec > 0) else Decimal("0.00")

        # Date-accurate overtime pay using the salary structure active on each OT date
        p_ot_h = Decimal("0.00")
        p_ot_pay = Decimal("0.00")
        if overtime_hours_override is None:
            s_d1 = date.fromisoformat(seg["start_date"])
            s_d2 = date.fromisoformat(seg["end_date"])
            for d in _iter_dates(s_d1, s_d2):
                h_d = D(ot_map.get(d.isoformat(), Decimal("0.00")))
                if h_d > 0:
                    p_ot_h += h_d
            if p_ot_h > 0:
                hourly_rate = s_monthly_gross / (D(std_days_for_ot) * D(std_hours))
                p_ot_pay = money(hourly_rate * p_ot_h * ot_mult)

        total_basic += p_basic
        total_hra += p_hra
        total_da += p_da
        total_special += p_special
        total_other_earn += p_other
        total_add_allow += p_add_allow
        total_lop_ded += p_lop_ded
        total_lop_days += s_lop
        total_ot_hours += p_ot_h
        total_ot_pay += p_ot_pay

        total_default_inc += money(D(st.get("default_incentive", 0)) * ratio)
        total_tds += money(D(st.get("tds_monthly", 0)) * ratio)
        total_sal_adv += money(D(st.get("salary_advance_deduction", 0)) * ratio)
        total_other_ded += money(D(st.get("other_deductions", 0)) * ratio)

        period_breakdowns.append({
            "start_date": seg["start_date"],
            "end_date": seg["end_date"],
            "revision_id": seg.get("revision_id"),
            "effective_from": seg.get("effective_from"),
            "revision_reason": seg.get("revision_reason"),
            "salary_source": seg.get("salary_source", "revision"),
            "monthly_gross": str(s_monthly_gross),
            "eligible_days": float(money(units)),
            "denominator_days": denominator,
            "lop_days": float(money(s_lop)),
            "payable_days": float(money(s_payable)),
            "basic": str(p_basic),
            "hra": str(p_hra),
            "da": str(p_da),
            "special_allowance": str(p_special),
            "other_earnings": str(p_other),
            "additional_allowances_total": str(p_add_allow),
            "lop_deduction": str(p_lop_ded),
            "overtime_hours": float(money(p_ot_h)),
            "overtime_pay": str(p_ot_pay),
            "period_gross": str(money(max(Decimal("0.00"), p_gross_before_lop - p_lop_ded + p_ot_pay))),
        })

    # Handle explicit manual overtime_hours_override using latest/active segment monthly gross
    if overtime_hours_override is not None:
        ot_h_ov = max(Decimal("0.00"), D(overtime_hours_override))
        total_ot_hours = ot_h_ov
        if ot_h_ov > 0 and segments:
            last_st = segments[-1]["structure"]
            last_mg = money(
                D(last_st.get("basic", 0))
                + D(last_st.get("hra", 0))
                + D(last_st.get("da", 0))
                + D(last_st.get("special_allowance", 0))
                + D(last_st.get("other_earnings", 0))
                + sum_additional_allowances(last_st)
            )
            hourly_rate = last_mg / (D(std_days_for_ot) * D(std_hours))
            total_ot_pay = money(hourly_rate * ot_h_ov * ot_mult)

    total_basic = money(total_basic)
    total_hra = money(total_hra)
    total_da = money(total_da)
    total_special = money(total_special)
    total_other_earn = money(total_other_earn)
    total_add_allow = money(total_add_allow)
    total_lop_ded = money(total_lop_ded)
    total_ot_pay = money(total_ot_pay)
    bonus_d = money(D(bonus))
    inc_d = money(D(incentives) + total_default_inc)

    prorated_fixed_gross = money(total_basic + total_hra + total_da + total_special + total_other_earn + total_add_allow)
    gross_earnings = money(max(Decimal("0.00"), prorated_fixed_gross - total_lop_ded + total_ot_pay + bonus_d + inc_d))
    payable_days = max(Decimal("0.00"), total_eligible_days - total_lop_days)

    # Statutory deductions (preserving existing institutional statutory rules & rates unchanged)
    active_st = segments[-1]["structure"] if segments else {}
    epf_emp = Decimal("0.00")
    epf_er = Decimal("0.00")
    if statutory.get("epf_enabled", True) and active_st.get("epf_applicable", True):
        pf_base = min(total_basic + total_da, D(statutory.get("epf_wage_ceiling", "15000.00")))
        if total_lop_days > 0 and total_eligible_days > 0:
            pf_base = pf_base * (payable_days / total_eligible_days)
        epf_emp = money(pf_base * D(statutory.get("epf_employee_pct", "12.00")) / D(100))
        epf_er = money(pf_base * D(statutory.get("epf_employer_pct", "12.00")) / D(100))

    esi_emp = Decimal("0.00")
    esi_er = Decimal("0.00")
    if statutory.get("esi_enabled", True) and active_st.get("esi_applicable", True):
        esi_ceil = D(statutory.get("esi_wage_ceiling", "21000.00"))
        if prorated_fixed_gross <= esi_ceil and gross_earnings > Decimal("0.00"):
            esi_emp = money(gross_earnings * D(statutory.get("esi_employee_pct", "0.75")) / D(100))
            esi_er = money(gross_earnings * D(statutory.get("esi_employer_pct", "3.25")) / D(100))

    pt = (
        compute_professional_tax(gross_earnings, statutory)
        if (active_st.get("pt_applicable", True) and gross_earnings > Decimal("0.00"))
        else Decimal("0.00")
    )

    tds = money(total_tds) if statutory.get("tds_enabled", True) else Decimal("0.00")
    sal_adv = money(total_sal_adv)
    other_ded = money(total_other_ded)

    total_deductions = money(epf_emp + esi_emp + pt + tds + sal_adv + other_ded)
    net_pay = money(max(Decimal("0.00"), gross_earnings - total_deductions))

    return {
        "proration_method": method,
        "rounding_mode": "ROUND_HALF_UP",
        "standard_days": denominator,
        "eligible_days": float(money(total_eligible_days)),
        "payable_days": float(money(payable_days)),
        "lop_days": float(money(total_lop_days)),
        "overtime_hours": float(money(total_ot_hours)),
        "salary_periods": period_breakdowns,
        "earnings": {
            "basic": str(total_basic),
            "hra": str(total_hra),
            "da": str(total_da),
            "special_allowance": str(total_special),
            "other_earnings": str(total_other_earn),
            "additional_allowances_total": str(total_add_allow),
            "additional_allowances": [
                {"name": v["name"], "amount": str(money(v["amount"])), "taxable": v["taxable"]}
                for v in add_allow_totals.values()
            ],
            "overtime_pay": str(total_ot_pay),
            "bonus": str(bonus_d),
            "incentives": str(inc_d),
        },
        "deductions": {
            "lop_deduction": str(total_lop_ded),
            "epf_employee": str(epf_emp),
            "esi_employee": str(esi_emp),
            "professional_tax": str(pt),
            "tds": str(tds),
            "salary_advance": str(sal_adv),
            "other_deductions": str(other_ded),
        },
        "employer_contributions": {
            "epf_employer": str(epf_er),
            "esi_employer": str(esi_er),
        },
        "fixed_monthly_gross": str(prorated_fixed_gross),
        "gross_earnings": str(gross_earnings),
        "total_deductions": str(total_deductions),
        "net_pay_str": str(net_pay),
        "gross_pay": float(gross_earnings),
        "net_pay": float(net_pay),
    }


def D(val: Any) -> Decimal:
    if val is None or val == "":
        return Decimal("0.00")
    return Decimal(str(val))


def money(val: Decimal) -> Decimal:
    return val.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


DEFAULT_STATUTORY_CONFIG: dict[str, Any] = {
    "effective_from": "2026-04-01",
    "statutory_validated": False,
    "epf_enabled": True,
    "epf_employee_pct": "12.00",
    "epf_employer_pct": "12.00",
    "epf_wage_ceiling": "15000.00",
    "esi_enabled": True,
    "esi_employee_pct": "0.75",
    "esi_employer_pct": "3.25",
    "esi_wage_ceiling": "21000.00",
    "pt_enabled": True,
    "pt_slabs": [
        {"min_gross": "0.00", "max_gross": "15000.00", "tax": "0.00"},
        {"min_gross": "15000.01", "max_gross": "25000.00", "tax": "150.00"},
        {"min_gross": "25000.01", "max_gross": "99999999.00", "tax": "200.00"},
    ],
    "tds_enabled": True,
    "overtime_hourly_multiplier": "1.50",
    "standard_monthly_days": 30,
    "standard_daily_hours": 8,
    "compliance_notice": (
        "Statutory rates are configurable templates and must be validated against "
        "applicable Indian labour, EPF, ESI, PT, and Income Tax regulations before production use."
    ),
}


def compute_professional_tax(gross: Decimal, cfg: dict[str, Any]) -> Decimal:
    if not cfg.get("pt_enabled", True):
        return Decimal("0.00")
    for slab in cfg.get("pt_slabs") or []:
        lo = D(slab.get("min_gross", 0))
        hi = D(slab.get("max_gross", 0))
        if lo <= gross <= hi:
            return money(D(slab.get("tax", 0)))
    return Decimal("0.00")


def compute_employee_payroll_decimal(
    *,
    structure: dict[str, Any],
    statutory: dict[str, Any],
    lop_days: Any = 0,
    overtime_hours: Any = 0,
    bonus: Any = 0,
    incentives: Any = 0,
    salary_advance: Any = 0,
    other_deductions: Any = 0,
    tds_override: Optional[Any] = None,
) -> dict[str, Any]:
    """
    Compute complete decimal-safe monthly payroll breakdown for a single employee.
    Returns both string-formatted exact decimals and float values for JSON compatibility.
    """
    std_days = max(1, int(statutory.get("standard_monthly_days", 30)))
    std_days_for_ot = max(1, int(statutory.get("standard_monthly_days", 30)))
    std_hours = max(1, int(statutory.get("standard_daily_hours", 8)))

    basic = money(D(structure.get("basic", 0)))
    hra = money(D(structure.get("hra", 0)))
    da = money(D(structure.get("da", 0)))
    special = money(D(structure.get("special_allowance", 0)))
    other_earn = money(D(structure.get("other_earnings", 0)))

    fixed_monthly_gross = money(basic + hra + da + special + other_earn)
    lop_d = max(Decimal("0.00"), min(D(lop_days), D(std_days)))
    payable_days = D(std_days) - lop_d

    # Proration / Loss-of-Pay deduction
    per_day_rate = fixed_monthly_gross / D(std_days)
    lop_deduction = money(per_day_rate * lop_d)

    # Overtime payment
    ot_h = max(Decimal("0.00"), D(overtime_hours))
    ot_mult = D(statutory.get("overtime_hourly_multiplier", "1.50"))
    hourly_rate = fixed_monthly_gross / (D(std_days) * D(std_hours))
    overtime_pay = money(hourly_rate * ot_h * ot_mult)

    bonus_d = money(D(bonus))
    inc_d = money(D(incentives) + D(structure.get("default_incentive", 0)))

    gross_earnings = money(fixed_monthly_gross - lop_deduction + overtime_pay + bonus_d + inc_d)
    if gross_earnings < Decimal("0.00"):
        gross_earnings = Decimal("0.00")

    # Statutory deductions (all configurable)
    epf_emp = Decimal("0.00")
    epf_er = Decimal("0.00")
    if statutory.get("epf_enabled", True) and structure.get("epf_applicable", True):
        pf_base = min(basic + da, D(statutory.get("epf_wage_ceiling", "15000.00")))
        if lop_d > 0 and std_days > 0:
            pf_base = pf_base * (payable_days / D(std_days))
        epf_emp = money(pf_base * D(statutory.get("epf_employee_pct", "12.00")) / D(100))
        epf_er = money(pf_base * D(statutory.get("epf_employer_pct", "12.00")) / D(100))

    esi_emp = Decimal("0.00")
    esi_er = Decimal("0.00")
    if statutory.get("esi_enabled", True) and structure.get("esi_applicable", True):
        esi_ceil = D(statutory.get("esi_wage_ceiling", "21000.00"))
        if fixed_monthly_gross <= esi_ceil:
            esi_emp = money(gross_earnings * D(statutory.get("esi_employee_pct", "0.75")) / D(100))
            esi_er = money(gross_earnings * D(statutory.get("esi_employer_pct", "3.25")) / D(100))

    pt = compute_professional_tax(gross_earnings, statutory) if structure.get("pt_applicable", True) else Decimal("0.00")

    tds = Decimal("0.00")
    if statutory.get("tds_enabled", True):
        tds = money(D(tds_override if tds_override is not None else structure.get("tds_monthly", 0)))

    sal_adv = money(D(salary_advance) + D(structure.get("salary_advance_deduction", 0)))
    other_ded = money(D(other_deductions) + D(structure.get("other_deductions", 0)))

    total_deductions = money(epf_emp + esi_emp + pt + tds + sal_adv + other_ded)
    net_pay = money(max(Decimal("0.00"), gross_earnings - total_deductions))

    return {
        "standard_days": std_days,
        "payable_days": float(money(payable_days)),
        "lop_days": float(money(lop_d)),
        "overtime_hours": float(money(ot_h)),
        "earnings": {
            "basic": str(basic),
            "hra": str(hra),
            "da": str(da),
            "special_allowance": str(special),
            "other_earnings": str(other_earn),
            "overtime_pay": str(overtime_pay),
            "bonus": str(bonus_d),
            "incentives": str(inc_d),
        },
        "deductions": {
            "lop_deduction": str(lop_deduction),
            "epf_employee": str(epf_emp),
            "esi_employee": str(esi_emp),
            "professional_tax": str(pt),
            "tds": str(tds),
            "salary_advance": str(sal_adv),
            "other_deductions": str(other_ded),
        },
        "employer_contributions": {
            "epf_employer": str(epf_er),
            "esi_employer": str(esi_er),
        },
        "fixed_monthly_gross": str(fixed_monthly_gross),
        "gross_earnings": str(gross_earnings),
        "total_deductions": str(total_deductions),
        "net_pay_str": str(net_pay),
        "gross_pay": float(gross_earnings),
        "net_pay": float(net_pay),
    }


def render_payslip_pdf_bytes(slip: dict[str, Any], org_name: str) -> bytes:
    """
    Generate a standards-compliant, self-contained single-page PDF payslip
    without requiring external paid APIs or native C libraries.
    """
    def _esc(txt: str) -> str:
        return str(txt).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    earn = slip.get("earnings") or {}
    ded = slip.get("deductions") or {}
    lines = [
        f"{org_name} - SALARY SLIP ({slip.get('month', '')})",
        "--------------------------------------------------------------------",
        f"Employee: {slip.get('employee_name', '')} ({slip.get('employee_code', '')})",
        f"Department: {slip.get('department', '')} | Designation: {slip.get('designation', '')}",
        f"Payable Days: {slip.get('payable_days', 30)} | LOP Days: {slip.get('lop_days', 0)} | OT Hours: {slip.get('overtime_hours', 0)}",
        "--------------------------------------------------------------------",
        "EARNINGS (INR):",
        f"  Basic Salary:      {earn.get('basic', '0.00')}",
        f"  HRA:               {earn.get('hra', '0.00')}",
        f"  DA:                {earn.get('da', '0.00')}",
        f"  Special Allowance: {earn.get('special_allowance', '0.00')}",
        f"  Other Earnings:    {earn.get('other_earnings', '0.00')}",
        f"  Overtime Pay:      {earn.get('overtime_pay', '0.00')}",
        f"  Bonus/Incentives:  {earn.get('bonus', '0.00')} / {earn.get('incentives', '0.00')}",
        f"  GROSS EARNINGS:    {slip.get('gross_earnings', slip.get('gross_pay', '0.00'))}",
        "--------------------------------------------------------------------",
        "DEDUCTIONS (INR):",
        f"  LOP Deduction:     {ded.get('lop_deduction', '0.00')}",
        f"  EPF (Employee):    {ded.get('epf_employee', '0.00')}",
        f"  ESI (Employee):    {ded.get('esi_employee', '0.00')}",
        f"  Professional Tax:  {ded.get('professional_tax', '0.00')}",
        f"  TDS:               {ded.get('tds', '0.00')}",
        f"  Advance / Other:   {ded.get('salary_advance', '0.00')} / {ded.get('other_deductions', '0.00')}",
        f"  TOTAL DEDUCTIONS:  {slip.get('total_deductions', '0.00')}",
        "--------------------------------------------------------------------",
        f"NET SALARY PAYABLE (INR): {slip.get('net_pay_str', slip.get('net_pay', '0.00'))}",
        "--------------------------------------------------------------------",
        "System-generated payslip from Clock-In. No bank transfer initiated automatically.",
    ]

    content_parts = ["BT", "/F1 10 Tf", "50 760 Td", "15 TL"]
    for i, line in enumerate(lines):
        if i == 0:
            content_parts.append(f"({_esc(line)}) Tj")
        else:
            content_parts.append(f"T* ({_esc(line)}) Tj")
    content_parts.append("ET")
    stream = "\n".join(content_parts).encode("latin-1", errors="replace")

    objs: list[bytes] = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(stream)} >> stream\n".encode("latin-1") + stream + b"\nendstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Courier >> endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1"))
    return bytes(out)
