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


def format_indian_currency(value: Any) -> str:
    """Format a numeric or Decimal value using Indian digit grouping with exactly 2 decimal places."""
    d = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    neg = d < 0
    s = f"{abs(d):.2f}"
    int_part, dec_part = s.split(".")
    if len(int_part) > 3:
        last3 = int_part[-3:]
        rest = int_part[:-3]
        groups: list[str] = []
        while len(rest) > 2:
            groups.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.append(rest)
        grouped = ",".join(reversed(groups)) + "," + last3
    else:
        grouped = int_part
    return f"{'-' if neg else ''}{grouped}.{dec_part}"


def financial_year_for_month(ym: Optional[str]) -> str:
    """Return Indian Financial Year string (e.g. '2027-03' -> 'FY 2026-27', '2027-04' -> 'FY 2027-28')."""
    if not ym or len(str(ym)) < 7:
        return "FY —"
    try:
        year = int(str(ym)[:4])
        month = int(str(ym)[5:7])
        start_yr = year if month >= 4 else year - 1
        end_short = str(start_yr + 1)[-2:]
        return f"FY {start_yr}-{end_short}"
    except (TypeError, ValueError):
        return "FY —"


def _parse_required_decimal(raw: Any) -> Optional[Decimal]:
    """Parse a required monetary value, preserving legitimate 0 / '0.00' and returning None when missing."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, str) and not raw.strip():
        return None
    try:
        d = Decimal(str(raw).strip())
        if not d.is_finite():
            return None
        return d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except Exception:
        return None


def validate_payslip_financial_completeness(slip: dict[str, Any]) -> tuple[bool, list[str], dict[str, Optional[Decimal]]]:
    """Validate that required authoritative financial totals exist without coercing missing fields to 0."""
    raw_gross = slip.get("gross")
    if raw_gross is None:
        raw_gross = slip.get("gross_earnings")
    if raw_gross is None:
        raw_gross = slip.get("gross_pay")
    gross = _parse_required_decimal(raw_gross)

    total_ded = _parse_required_decimal(slip.get("total_deductions"))

    raw_net = slip.get("net_pay_str")
    if raw_net is None:
        raw_net = slip.get("net_pay")
    net_pay = _parse_required_decimal(raw_net)

    missing: list[str] = []
    if gross is None:
        missing.append("gross_earnings")
    if total_ded is None:
        missing.append("total_deductions")
    if net_pay is None:
        missing.append("net_pay")
    return (len(missing) == 0, missing, {"gross": gross, "total_deductions": total_ded, "net_pay": net_pay})


def _extract_payslip_line_items(slip: dict[str, Any]) -> tuple[list[tuple[str, Decimal]], list[tuple[str, Decimal]]]:
    """Extract (label, Decimal) line items from either canonical dict or legacy list payslips."""
    earnings_items: list[tuple[str, Decimal]] = []
    earn = slip.get("earnings")
    if isinstance(earn, list):
        for item in earn:
            if isinstance(item, dict):
                amt = _parse_required_decimal(item.get("amount"))
                if amt is not None:
                    earnings_items.append((str(item.get("label") or "Earning"), amt))
    elif isinstance(earn, dict):
        for key, label in [
            ("basic", "Basic Salary"),
            ("hra", "House Rent Allowance (HRA)"),
            ("da", "Dearness Allowance (DA)"),
            ("special_allowance", "Special Allowance"),
            ("other_earnings", "Other Earnings"),
            ("overtime_pay", "Overtime Pay"),
            ("bonus", "Bonus"),
            ("incentives", "Incentives"),
        ]:
            amt = _parse_required_decimal(earn.get(key))
            if amt is not None and (amt > Decimal("0.00") or key == "basic"):
                earnings_items.append((label, amt))
        add_list = earn.get("additional_allowances")
        if isinstance(add_list, list) and add_list:
            for al in add_list:
                if isinstance(al, dict):
                    amt = _parse_required_decimal(al.get("amount"))
                    if amt is not None and amt > Decimal("0.00"):
                        earnings_items.append((str(al.get("name") or "Additional Allowance"), amt))
        else:
            add_tot = _parse_required_decimal(earn.get("additional_allowances_total"))
            if add_tot is not None and add_tot > Decimal("0.00"):
                earnings_items.append(("Additional Allowances", add_tot))

    deductions_items: list[tuple[str, Decimal]] = []
    ded = slip.get("deductions")
    if isinstance(ded, list):
        for item in ded:
            if isinstance(item, dict):
                amt = _parse_required_decimal(item.get("amount"))
                if amt is not None:
                    deductions_items.append((str(item.get("label") or "Deduction"), amt))
    elif isinstance(ded, dict):
        for key, label in [
            ("epf_employee", "Employee Provident Fund (EPF)"),
            ("esi_employee", "Employee State Insurance (ESI)"),
            ("professional_tax", "Professional Tax (PT)"),
            ("tds", "Tax Deducted at Source (TDS)"),
            ("lop_deduction", "Loss of Pay (LOP)"),
            ("salary_advance", "Salary Advance"),
            ("other_deductions", "Other Deductions"),
        ]:
            amt = _parse_required_decimal(ded.get(key))
            if amt is not None and amt > Decimal("0.00"):
                deductions_items.append((label, amt))

    return earnings_items, deductions_items


def render_payslip_pdf_bytes(slip: dict[str, Any], org_name: str) -> bytes:
    """
    Generate a professional, standards-compliant A4 PDF payslip (595.28 x 841.89 pt)
    with vector Indian Rupee (₹) glyphs + /ActualText U+20B9, two-decimal Indian
    currency formatting, automatic line wrapping for long names/allowances, and
    support for both canonical dict-based and legacy list-based payslips.
    Raises ValueError if required financial totals are missing.
    """
    is_complete, missing, totals = validate_payslip_financial_completeness(slip)
    if not is_complete:
        raise ValueError(f"Payslip financial data is incomplete ({', '.join(missing)}); PDF cannot be generated.")

    gross_dec = totals["gross"]
    ded_dec = totals["total_deductions"]
    net_dec = totals["net_pay"]
    assert gross_dec is not None and ded_dec is not None and net_dec is not None

    earn_items, ded_items = _extract_payslip_line_items(slip)

    # Format month label and financial year
    ym = str(slip.get("month") or "")
    month_label = str(slip.get("month_label") or "").strip()
    if not month_label:
        try:
            from datetime import datetime as _dt
            month_label = _dt.strptime(ym[:7], "%Y-%m").strftime("%B %Y")
        except Exception:
            month_label = ym or "Payslip"
    fy_label = financial_year_for_month(ym)

    def _ascii_safe(txt: Any) -> str:
        s = str(txt if txt is not None else "")
        s = s.replace("\u2013", "-").replace("\u2014", "-").replace("\u2018", "'").replace("\u2019", "'")
        s = s.replace("\u201c", '"').replace("\u201d", '"').replace("\u00b7", "|")
        return s.encode("latin-1", errors="replace").decode("latin-1")

    def _esc(txt: Any) -> str:
        return _ascii_safe(txt).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    def _wrap(txt: str, max_chars: int) -> list[str]:
        words = _ascii_safe(txt).split()
        if not words:
            return ["-"]
        out_lines: list[str] = []
        cur = ""
        for w in words:
            if len(w) > max_chars:
                if cur:
                    out_lines.append(cur)
                    cur = ""
                for i in range(0, len(w), max_chars):
                    out_lines.append(w[i : i + max_chars])
            elif not cur:
                cur = w
            elif len(cur) + 1 + len(w) <= max_chars:
                cur = f"{cur} {w}"
            else:
                out_lines.append(cur)
                cur = w
        if cur:
            out_lines.append(cur)
        return out_lines or ["-"]

    def _approx_width(text: str, font_size: float, bold: bool = False) -> float:
        factor = 0.56 if bold else 0.52
        return len(_ascii_safe(text)) * font_size * factor

    # Draw a crisp vector Indian Rupee (₹) glyph at (x, baseline_y) scaled to font_size,
    # wrapped in /Span << /ActualText <FEFF20B9> >> BDC ... EMC for Unicode copy/extraction.
    def _rupee_glyph_ops(x: float, y: float, size: float, rgb: tuple[float, float, float]) -> list[str]:
        s = size / 10.0
        lw = max(0.75, 0.85 * s)
        r, g, b = rgb
        x0 = x
        x_end = x + 5.6 * s
        y_top = y + 7.2 * s
        y_mid = y + 4.9 * s
        y_curve_bot = y + 2.6 * s
        x_curve = x + 4.2 * s
        return [
            "/Span << /ActualText <FEFF20B9> >> BDC",
            "q",
            f"{r:.3f} {g:.3f} {b:.3f} RG",
            f"{lw:.2f} w 1 J 1 j",
            # Top horizontal bar
            f"{x0:.2f} {y_top:.2f} m {x_end:.2f} {y_top:.2f} l S",
            # Middle horizontal bar
            f"{x0:.2f} {y_mid:.2f} m {x_end:.2f} {y_mid:.2f} l S",
            # Upper curved loop + diagonal stem to bottom-right
            f"{x0 + 0.6 * s:.2f} {y_top:.2f} m "
            f"{x_curve:.2f} {y_top:.2f} {x_curve:.2f} {y_curve_bot:.2f} {x0 + 0.4 * s:.2f} {y_curve_bot:.2f} c "
            f"{x0 + 4.4 * s:.2f} {y:.2f} l S",
            "Q",
            "EMC",
        ]

    # A4 dimensions in points
    PAGE_W = 595.28
    PAGE_H = 841.89
    M = 40.0
    CONTENT_W = PAGE_W - 2 * M

    ops: list[str] = []

    def rect(x: float, y: float, w: float, h: float, fill: Optional[tuple[float, float, float]] = None,
             stroke: Optional[tuple[float, float, float]] = None, lw: float = 0.6):
        ops.append("q")
        if fill:
            ops.append(f"{fill[0]:.3f} {fill[1]:.3f} {fill[2]:.3f} rg")
        if stroke:
            ops.append(f"{stroke[0]:.3f} {stroke[1]:.3f} {stroke[2]:.3f} RG {lw:.2f} w")
        op = "B" if (fill and stroke) else ("f" if fill else "S")
        ops.append(f"{x:.2f} {y:.2f} {w:.2f} {h:.2f} re {op}")
        ops.append("Q")

    def draw_text(x: float, y: float, txt: str, size: float = 10.0, bold: bool = False,
                  rgb: tuple[float, float, float] = (0.06, 0.09, 0.16)):
        font = "/F2" if bold else "/F1"
        ops.append(f"BT {font} {size:.1f} Tf {rgb[0]:.3f} {rgb[1]:.3f} {rgb[2]:.3f} rg 1 0 0 1 {x:.2f} {y:.2f} Tm ({_esc(txt)}) Tj ET")

    def draw_right_inr(right_x: float, y: float, amount: Decimal, size: float = 9.5, bold: bool = False,
                       rgb: tuple[float, float, float] = (0.06, 0.09, 0.16), prefix: str = ""):
        num_str = format_indian_currency(amount)
        num_w = _approx_width(num_str, size, bold=bold)
        rupee_w = size * 0.68
        prefix_w = _approx_width(prefix, size, bold=bold) if prefix else 0.0
        num_x = right_x - num_w
        rupee_x = num_x - rupee_w - 1.0
        if prefix:
            draw_text(rupee_x - prefix_w - 1.5, y, prefix, size=size, bold=bold, rgb=rgb)
        ops.extend(_rupee_glyph_ops(rupee_x, y, size, rgb))
        draw_text(num_x, y, num_str, size=size, bold=bold, rgb=rgb)

    # Palette (Aqua Crystal Navy + Royal Blue)
    NAVY = (0.059, 0.090, 0.165)
    BLUE = (0.114, 0.306, 0.847)
    SLATE = (0.392, 0.455, 0.545)
    WHITE = (1.0, 1.0, 1.0)
    LIGHT_BG = (0.961, 0.976, 0.992)
    AQUA_BG = (0.867, 0.973, 0.961)
    BORDER = (0.820, 0.867, 0.918)
    ERR_RED = (0.725, 0.110, 0.110)

    # 1. Header Banner
    org_lines = _wrap(org_name or "Clock-In", 46)[:2]
    banner_h = 68.0 if len(org_lines) == 1 else 82.0
    y_top = PAGE_H - M
    rect(M, y_top - banner_h, CONTENT_W, banner_h, fill=BLUE)
    for idx, oline in enumerate(org_lines):
        draw_text(M + 16, y_top - 26 - idx * 16, oline, size=14.0, bold=True, rgb=WHITE)
    draw_text(M + 16, y_top - banner_h + 14, f"SALARY SLIP  |  {month_label} ({fy_label})", size=10.0, bold=False, rgb=(0.86, 0.92, 1.0))

    # 2. Employee & Institution Details Card
    y = y_top - banner_h - 14.0
    emp_name_lines = _wrap(str(slip.get("employee_name") or "Employee"), 34)[:2]
    dept_lines = _wrap(str(slip.get("department") or "General"), 34)[:2]
    desig_lines = _wrap(str(slip.get("designation") or "Staff"), 30)[:2]
    paid_days = slip.get("paid_days", slip.get("payable_days", 0))
    total_days = slip.get("total_days", slip.get("standard_days", 30))
    lop_days = slip.get("lop_days", 0)
    ot_hours = slip.get("overtime_hours", 0)
    pan_val = str(slip.get("pan") or "Not Provided")
    uan_val = str(slip.get("uan") or "Not Provided")

    info_rows = max(len(emp_name_lines) + len(dept_lines) + 1, len(desig_lines) + 3)
    info_h = max(78.0, 20.0 + info_rows * 14.5)
    rect(M, y - info_h, CONTENT_W, info_h, fill=LIGHT_BG, stroke=BORDER)

    ly = y - 18.0
    draw_text(M + 12, ly, "EMPLOYEE NAME:", size=8.0, bold=True, rgb=SLATE)
    for nl in emp_name_lines:
        ly -= 13.0
        draw_text(M + 12, ly, nl, size=10.0, bold=True, rgb=NAVY)
    ly -= 14.0
    draw_text(M + 12, ly, f"Employee ID: {slip.get('employee_code', '-')}", size=9.0, bold=False, rgb=NAVY)
    ly -= 13.0
    draw_text(M + 12, ly, f"Department: {dept_lines[0]}", size=9.0, bold=False, rgb=NAVY)

    rx = M + CONTENT_W * 0.52
    ry = y - 18.0
    draw_text(rx, ry, "PAY PERIOD & ATTENDANCE:", size=8.0, bold=True, rgb=SLATE)
    ry -= 13.0
    draw_text(rx, ry, f"Designation: {desig_lines[0]}", size=9.0, bold=False, rgb=NAVY)
    if len(desig_lines) > 1:
        ry -= 12.0
        draw_text(rx, ry, desig_lines[1], size=9.0, bold=False, rgb=NAVY)
    ry -= 13.0
    draw_text(rx, ry, f"Paid Days: {paid_days}/{total_days}  |  LOP: {lop_days}  |  OT: {ot_hours}h", size=9.0, bold=False, rgb=NAVY)
    ry -= 13.0
    draw_text(rx, ry, f"PAN: {pan_val}  |  UAN: {uan_val}", size=8.5, bold=False, rgb=SLATE)

    y -= info_h + 14.0

    # Helper to render a clean bordered table section (Earnings / Deductions)
    def render_table(title: str, items: list[tuple[str, Decimal]], total_label: str, total_val: Decimal,
                     is_deduction: bool = False) -> float:
        nonlocal y
        header_h = 22.0
        row_h = 19.0
        # Precompute wrapped rows
        wrapped_rows: list[tuple[list[str], Decimal]] = []
        for lbl, amt in items:
            wrapped_rows.append((_wrap(lbl, 52)[:2], amt))
        if not wrapped_rows:
            wrapped_rows.append((["None"], Decimal("0.00")))

        body_h = sum(row_h if len(ls) == 1 else (row_h + 11.0) for ls, _ in wrapped_rows)
        total_h = 24.0
        box_h = header_h + body_h + total_h

        rect(M, y - box_h, CONTENT_W, box_h, fill=WHITE, stroke=BORDER)
        rect(M, y - header_h, CONTENT_W, header_h, fill=NAVY)
        draw_text(M + 12, y - 14.5, title, size=9.5, bold=True, rgb=WHITE)
        draw_text(M + CONTENT_W - 88, y - 14.5, "AMOUNT (INR)", size=8.5, bold=True, rgb=WHITE)

        cy = y - header_h
        for idx, (lbl_lines, amt) in enumerate(wrapped_rows):
            rh = row_h if len(lbl_lines) == 1 else (row_h + 11.0)
            if idx % 2 == 1:
                rect(M + 0.5, cy - rh, CONTENT_W - 1.0, rh, fill=LIGHT_BG)
            for li, ltxt in enumerate(lbl_lines):
                draw_text(M + 12, cy - 13.0 - li * 11.0, ltxt, size=9.5, bold=False, rgb=NAVY)
            if not (len(items) == 0 and lbl_lines == ["None"]):
                draw_right_inr(
                    M + CONTENT_W - 12,
                    cy - 13.0,
                    amt,
                    size=9.5,
                    bold=False,
                    rgb=ERR_RED if is_deduction else NAVY,
                    prefix="- " if is_deduction else "",
                )
            cy -= rh

        # Total row
        rect(M + 0.5, cy - total_h, CONTENT_W - 1.0, total_h, fill=AQUA_BG if not is_deduction else (0.996, 0.949, 0.949))
        ops.append(f"q {BORDER[0]:.3f} {BORDER[1]:.3f} {BORDER[2]:.3f} RG 0.7 w {M:.2f} {cy:.2f} m {M + CONTENT_W:.2f} {cy:.2f} l S Q")
        draw_text(M + 12, cy - 15.5, total_label, size=10.0, bold=True, rgb=NAVY)
        draw_right_inr(
            M + CONTENT_W - 12,
            cy - 15.5,
            total_val,
            size=10.0,
            bold=True,
            rgb=ERR_RED if is_deduction else NAVY,
        )
        y -= box_h + 14.0
        return y

    # 3. Earnings & Deductions Tables
    render_table("EARNINGS", earn_items, "Gross Earnings", gross_dec, is_deduction=False)
    render_table("DEDUCTIONS", ded_items, "Total Deductions", ded_dec, is_deduction=True)

    # 4. Net Salary Payable Highlight Box
    net_h = 48.0
    rect(M, y - net_h, CONTENT_W, net_h, fill=BLUE)
    draw_text(M + 16, y - 20.0, "NET SALARY PAYABLE", size=10.0, bold=True, rgb=(0.86, 0.92, 1.0))
    draw_text(M + 16, y - 35.0, f"{month_label} ({fy_label})  |  Authoritative Published Payroll", size=8.5, bold=False, rgb=(0.86, 0.92, 1.0))
    draw_right_inr(M + CONTENT_W - 16, y - 29.0, net_dec, size=15.0, bold=True, rgb=WHITE)

    # 5. Footer
    footer_y = M + 14.0
    ops.append(f"q {BORDER[0]:.3f} {BORDER[1]:.3f} {BORDER[2]:.3f} RG 0.5 w {M:.2f} {footer_y + 12:.2f} m {M + CONTENT_W:.2f} {footer_y + 12:.2f} l S Q")
    draw_text(M, footer_y, "System-generated payslip from Clock-In. Values reflect the immutable published payroll record.", size=8.0, bold=False, rgb=SLATE)
    draw_text(M, footer_y - 11.0, "No bank transfer is initiated automatically. All amounts are in Indian Rupees (INR).", size=8.0, bold=False, rgb=SLATE)

    stream = "\n".join(ops).encode("latin-1", errors="replace")

    objs: list[bytes] = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595.28 841.89] /Contents 4 0 R /Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(stream)} >> stream\n".encode("latin-1") + stream + b"\nendstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        b"6 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >> endobj\n",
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
