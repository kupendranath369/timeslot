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


def amount_to_indian_words(value: Any) -> str:
    """Convert a Decimal/numeric INR amount to Indian English words (Crore/Lakh/Thousand/Hundred + Paise)."""
    d = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    neg = d < 0
    d = abs(d)
    rupees = int(d)
    paise = int((d - Decimal(rupees)) * 100)

    ones = [
        "", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
        "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen",
        "Seventeen", "Eighteen", "Nineteen",
    ]
    tens = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]

    def _two_digits(n: int) -> str:
        if n < 20:
            return ones[n]
        t, o = divmod(n, 10)
        return f"{tens[t]}-{ones[o]}" if o else tens[t]

    def _three_digits(n: int) -> str:
        h, rem = divmod(n, 100)
        parts: list[str] = []
        if h:
            parts.append(f"{ones[h]} Hundred")
        if rem:
            parts.append(_two_digits(rem))
        return " ".join(parts)

    def _indian_int(n: int) -> str:
        if n == 0:
            return "Zero"
        parts: list[str] = []
        crore, n = divmod(n, 10_000_000)
        lakh, n = divmod(n, 100_000)
        thousand, n = divmod(n, 1_000)
        if crore:
            parts.append(f"{_indian_int(crore)} Crore")
        if lakh:
            parts.append(f"{_two_digits(lakh)} Lakh")
        if thousand:
            parts.append(f"{_two_digits(thousand)} Thousand")
        if n:
            parts.append(_three_digits(n))
        return " ".join(parts)

    prefix = "Minus " if neg else ""
    words = f"{prefix}Rupees {_indian_int(rupees)}"
    if paise > 0:
        words += f" and {_two_digits(paise)} Paise"
    return f"{words} Only"


def render_payslip_pdf_bytes(
    slip: dict[str, Any],
    org_name: str,
    org_info: Optional[dict[str, Any]] = None,
    user_info: Optional[dict[str, Any]] = None,
) -> bytes:
    """
    Generate a professional, institutional-grade, multi-page A4 PDF payslip (595.28 x 841.89 pt)
    with side-by-side Earnings & Deductions, vector Indian Rupee (₹) glyphs + /ActualText U+20B9,
    two-decimal Indian currency formatting, Net Payable in Words, automatic multi-page pagination
    with page numbers, and support for both canonical dict-based and legacy list-based payslips.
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
    org_info = org_info or {}
    user_info = user_info or {}

    ym = str(slip.get("month") or "")
    month_label = str(slip.get("month_label") or "").strip()
    if not month_label:
        try:
            from datetime import datetime as _dt
            month_label = _dt.strptime(ym[:7], "%Y-%m").strftime("%B %Y")
        except Exception:
            month_label = ym or "Payslip"
    fy_label = financial_year_for_month(ym)

    # Assemble registered address only from real org fields (never invent)
    addr_parts = [
        str(org_info.get("registered_address") or org_info.get("address") or "").strip(),
        str(org_info.get("city") or "").strip(),
        str(org_info.get("state") or "").strip(),
        str(org_info.get("pincode") or "").strip(),
    ]
    org_address = ", ".join(p for p in addr_parts if p)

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
            f"{x0:.2f} {y_top:.2f} m {x_end:.2f} {y_top:.2f} l S",
            f"{x0:.2f} {y_mid:.2f} m {x_end:.2f} {y_mid:.2f} l S",
            f"{x0 + 0.6 * s:.2f} {y_top:.2f} m "
            f"{x_curve:.2f} {y_top:.2f} {x_curve:.2f} {y_curve_bot:.2f} {x0 + 0.4 * s:.2f} {y_curve_bot:.2f} c "
            f"{x0 + 4.4 * s:.2f} {y:.2f} l S",
            "Q",
            "EMC",
        ]

    # A4 dimensions in points
    PAGE_W = 595.28
    PAGE_H = 841.89
    M = 38.0
    CONTENT_W = PAGE_W - 2 * M
    HALF_W = CONTENT_W / 2.0
    FOOTER_SAFE_Y = 72.0

    # Palette
    NAVY = (0.059, 0.090, 0.165)
    BLUE = (0.114, 0.306, 0.847)
    SLATE = (0.392, 0.455, 0.545)
    WHITE = (1.0, 1.0, 1.0)
    LIGHT_BG = (0.965, 0.980, 0.996)
    AQUA_BG = (0.867, 0.973, 0.961)
    RED_TINT = (0.996, 0.949, 0.949)
    BORDER = (0.800, 0.855, 0.910)
    ERR_RED = (0.725, 0.110, 0.110)

    pages_ops: list[list[str]] = []
    ops: list[str] = []

    def start_page():
        nonlocal ops
        ops = []
        pages_ops.append(ops)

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

    def line(x1: float, y1: float, x2: float, y2: float, stroke: tuple[float, float, float] = BORDER, lw: float = 0.6):
        ops.append(f"q {stroke[0]:.3f} {stroke[1]:.3f} {stroke[2]:.3f} RG {lw:.2f} w {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S Q")

    def draw_text(x: float, y: float, txt: str, size: float = 9.5, bold: bool = False,
                  rgb: tuple[float, float, float] = NAVY):
        font = "/F2" if bold else "/F1"
        ops.append(f"BT {font} {size:.1f} Tf {rgb[0]:.3f} {rgb[1]:.3f} {rgb[2]:.3f} rg 1 0 0 1 {x:.2f} {y:.2f} Tm ({_esc(txt)}) Tj ET")

    def draw_right_inr(right_x: float, y: float, amount: Decimal, size: float = 9.0, bold: bool = False,
                       rgb: tuple[float, float, float] = NAVY, prefix: str = ""):
        num_str = format_indian_currency(amount)
        num_w = _approx_width(num_str, size, bold=bold)
        rupee_w = size * 0.68
        prefix_w = _approx_width(prefix, size, bold=bold) if prefix else 0.0
        num_x = right_x - num_w
        rupee_x = num_x - rupee_w - 1.0
        if prefix:
            draw_text(rupee_x - prefix_w - 1.2, y, prefix, size=size, bold=bold, rgb=rgb)
        ops.extend(_rupee_glyph_ops(rupee_x, y, size, rgb))
        draw_text(num_x, y, num_str, size=size, bold=bold, rgb=rgb)

    # ---------------- PAGE 1 HEADER ----------------
    start_page()
    y_top = PAGE_H - M
    org_clean = (org_name or "Clock-In").strip()
    org_initials = "".join(w[0].upper() for w in org_clean.split()[:2] if w) or "CI"
    org_lines = _wrap(org_clean, 44)[:2]
    addr_lines = _wrap(org_address, 68)[:2] if org_address else []
    banner_h = 64.0 + (14.0 if len(org_lines) > 1 else 0.0) + (len(addr_lines) * 11.0)
    rect(M, y_top - banner_h, CONTENT_W, banner_h, fill=BLUE)

    # Institution monogram emblem badge on left of banner
    badge_size = 34.0
    badge_x = M + 14.0
    badge_y = y_top - 16.0 - badge_size
    rect(badge_x, badge_y, badge_size, badge_size, fill=WHITE)
    draw_text(badge_x + (7.5 if len(org_initials) == 2 else 12.0), badge_y + 11.5, org_initials, size=13.0, bold=True, rgb=BLUE)

    tx = badge_x + badge_size + 12.0
    ty = y_top - 25.0
    for idx, oline in enumerate(org_lines):
        draw_text(tx, ty - idx * 15.0, oline, size=13.5, bold=True, rgb=WHITE)
    sub_y = ty - len(org_lines) * 15.0 + 1.0
    for al in addr_lines:
        draw_text(tx, sub_y, al, size=8.0, bold=False, rgb=(0.86, 0.92, 1.0))
        sub_y -= 11.0
    draw_text(tx, y_top - banner_h + 10.0, f"SALARY SLIP - {month_label}  |  {fy_label}", size=9.5, bold=True, rgb=(0.90, 0.96, 1.0))

    # ---------------- EMPLOYEE INFORMATION CARD ----------------
    y = y_top - banner_h - 12.0
    emp_name_lines = _wrap(str(slip.get("employee_name") or "Employee"), 34)[:2]
    dept_str = str(slip.get("department") or "General")
    desig_str = str(slip.get("designation") or "Staff")
    emp_code = str(slip.get("employee_code") or "-")
    join_date = str(user_info.get("joining_date") or slip.get("joining_date") or "").strip()
    pan_val = str(user_info.get("masked_pan") or slip.get("pan") or "Not Provided").strip()
    uan_val = str(user_info.get("masked_uan") or slip.get("uan") or "Not Provided").strip()
    bank_val = str(user_info.get("masked_bank") or slip.get("bank") or "Not Provided").strip()

    left_info: list[tuple[str, list[str]]] = [
        ("Employee Name", _wrap(str(slip.get("employee_name") or "Employee"), 30)[:2]),
        ("Employee ID", [emp_code]),
        ("Department", _wrap(dept_str, 30)[:2]),
        ("Designation", _wrap(desig_str, 30)[:2]),
    ]
    right_info: list[tuple[str, list[str]]] = []
    if join_date:
        right_info.append(("Joining Date", [join_date]))
    right_info.extend([
        ("Bank Account", _wrap(bank_val, 30)[:2]),
        ("PAN", [pan_val]),
        ("UAN", [uan_val]),
    ])

    left_total_lines = sum(len(ls) for _, ls in left_info)
    right_total_lines = sum(len(ls) for _, ls in right_info)
    info_h = 26.0 + max(left_total_lines, right_total_lines) * 13.5
    rect(M, y - info_h, CONTENT_W, info_h, fill=LIGHT_BG, stroke=BORDER)
    draw_text(M + 10, y - 14.0, "EMPLOYEE INFORMATION", size=8.0, bold=True, rgb=SLATE)
    line(M, y - 19.0, M + CONTENT_W, y - 19.0, BORDER, 0.5)

    ly = y - 32.0
    for idx, (k, v_lines) in enumerate(left_info):
        draw_text(M + 10, ly, f"{k}:", size=8.5, bold=True, rgb=SLATE)
        for li, vline in enumerate(v_lines):
            draw_text(M + 86, ly - li * 11.5, vline, size=8.5, bold=(idx == 0), rgb=NAVY)
        ly -= len(v_lines) * 11.5 + 3.0

    rx = M + HALF_W + 6.0
    ry = y - 32.0
    for k, v_lines in right_info:
        draw_text(rx, ry, f"{k}:", size=8.5, bold=True, rgb=SLATE)
        for li, vline in enumerate(v_lines):
            draw_text(rx + 72, ry - li * 11.5, vline, size=8.5, bold=False, rgb=NAVY)
        ry -= len(v_lines) * 11.5 + 3.0

    # ---------------- ATTENDANCE SUMMARY STRIP ----------------
    y -= info_h + 10.0
    cal_days = slip.get("total_days", slip.get("standard_days", 30))
    pay_days = slip.get("paid_days", slip.get("payable_days", 0))
    lop_days = slip.get("lop_days", 0)
    ot_hours = slip.get("overtime_hours", 0)

    att_h = 40.0
    rect(M, y - att_h, CONTENT_W, att_h, fill=WHITE, stroke=BORDER)
    col_w = CONTENT_W / 4.0
    att_metrics = [
        ("CALENDAR DAYS", str(cal_days)),
        ("PAYABLE DAYS", str(pay_days)),
        ("LOSS OF PAY (LOP)", str(lop_days)),
        ("OVERTIME HOURS", f"{ot_hours} h"),
    ]
    for i, (lbl, val) in enumerate(att_metrics):
        cx = M + i * col_w
        if i > 0:
            line(cx, y - att_h, cx, y, BORDER, 0.5)
        draw_text(cx + 10, y - 14.0, lbl, size=7.5, bold=True, rgb=SLATE)
        draw_text(cx + 10, y - 30.0, val, size=10.5, bold=True, rgb=NAVY)

    y -= att_h + 12.0

    # ---------------- SIDE-BY-SIDE EARNINGS & DEDUCTIONS (MULTI-PAGE SAFE) ----------------
    def draw_table_header(cur_y: float) -> float:
        hh = 22.0
        rect(M, cur_y - hh, CONTENT_W, hh, fill=NAVY)
        line(M + HALF_W, cur_y - hh, M + HALF_W, cur_y, (0.25, 0.32, 0.45), 0.7)
        draw_text(M + 10, cur_y - 14.5, "EARNINGS", size=8.5, bold=True, rgb=WHITE)
        draw_text(M + HALF_W - 62, cur_y - 14.5, "AMOUNT (INR)", size=7.5, bold=True, rgb=WHITE)
        draw_text(M + HALF_W + 10, cur_y - 14.5, "DEDUCTIONS", size=8.5, bold=True, rgb=WHITE)
        draw_text(M + CONTENT_W - 62, cur_y - 14.5, "AMOUNT (INR)", size=7.5, bold=True, rgb=WHITE)
        return cur_y - hh

    def start_continuation_page() -> float:
        start_page()
        cy = PAGE_H - M
        rect(M, cy - 26.0, CONTENT_W, 26.0, fill=BLUE)
        draw_text(M + 12, cy - 16.5, f"{org_clean}  |  Salary Slip - {month_label} ({fy_label}) (Continued)", size=9.0, bold=True, rgb=WHITE)
        return draw_table_header(cy - 36.0)

    # Prepare paired rows (Earnings on left, Deductions on right)
    e_rows = earn_items if earn_items else [("None", Decimal("0.00"))]
    d_rows = ded_items if ded_items else [("None", Decimal("0.00"))]
    total_pairs = max(len(e_rows), len(d_rows))

    y = draw_table_header(y)
    table_top_y = y

    for idx in range(total_pairs):
        e_pair = e_rows[idx] if idx < len(e_rows) else None
        d_pair = d_rows[idx] if idx < len(d_rows) else None
        e_lbls = _wrap(e_pair[0], 27)[:2] if e_pair else []
        d_lbls = _wrap(d_pair[0], 27)[:2] if d_pair else []
        max_lines = max(len(e_lbls), len(d_lbls), 1)
        rh = 18.0 if max_lines == 1 else 28.0

        # Check page overflow before drawing row (reserve room for footer)
        if y - rh < FOOTER_SAFE_Y + 30.0:
            # Close outer border on current page
            line(M, y, M + CONTENT_W, y, BORDER, 0.6)
            line(M, y, M, table_top_y, BORDER, 0.6)
            line(M + HALF_W, y, M + HALF_W, table_top_y, BORDER, 0.6)
            line(M + CONTENT_W, y, M + CONTENT_W, table_top_y, BORDER, 0.6)
            y = start_continuation_page()
            table_top_y = y

        if idx % 2 == 1:
            rect(M + 0.5, y - rh, CONTENT_W - 1.0, rh, fill=LIGHT_BG)

        if e_pair:
            for li, ltxt in enumerate(e_lbls):
                draw_text(M + 10, y - 12.5 - li * 10.0, ltxt, size=8.5, bold=False, rgb=NAVY)
            if not (len(earn_items) == 0 and e_pair[0] == "None"):
                draw_right_inr(M + HALF_W - 10, y - 12.5, e_pair[1], size=8.5, bold=False, rgb=NAVY)

        if d_pair:
            for li, ltxt in enumerate(d_lbls):
                draw_text(M + HALF_W + 10, y - 12.5 - li * 10.0, ltxt, size=8.5, bold=False, rgb=NAVY)
            if not (len(ded_items) == 0 and d_pair[0] == "None"):
                draw_right_inr(M + CONTENT_W - 10, y - 12.5, d_pair[1], size=8.5, bold=False, rgb=ERR_RED, prefix="- ")

        y -= rh

    # Totals row (Gross Earnings | Total Deductions)
    tot_h = 24.0
    if y - tot_h < FOOTER_SAFE_Y + 90.0:
        line(M, y, M + CONTENT_W, y, BORDER, 0.6)
        line(M, y, M, table_top_y, BORDER, 0.6)
        line(M + HALF_W, y, M + HALF_W, table_top_y, BORDER, 0.6)
        line(M + CONTENT_W, y, M + CONTENT_W, table_top_y, BORDER, 0.6)
        y = start_continuation_page()
        table_top_y = y

    rect(M + 0.5, y - tot_h, HALF_W - 0.5, tot_h, fill=AQUA_BG)
    rect(M + HALF_W, y - tot_h, HALF_W - 0.5, tot_h, fill=RED_TINT)
    line(M, y, M + CONTENT_W, y, BORDER, 0.7)
    draw_text(M + 10, y - 15.5, "Gross Earnings", size=9.5, bold=True, rgb=NAVY)
    draw_right_inr(M + HALF_W - 10, y - 15.5, gross_dec, size=9.5, bold=True, rgb=NAVY)
    draw_text(M + HALF_W + 10, y - 15.5, "Total Deductions", size=9.5, bold=True, rgb=NAVY)
    draw_right_inr(M + CONTENT_W - 10, y - 15.5, ded_dec, size=9.5, bold=True, rgb=ERR_RED)
    y -= tot_h

    # Close outer & center vertical borders for final table segment
    line(M, y, M + CONTENT_W, y, BORDER, 0.6)
    line(M, y, M, table_top_y, BORDER, 0.6)
    line(M + HALF_W, y, M + HALF_W, table_top_y, BORDER, 0.6)
    line(M + CONTENT_W, y, M + CONTENT_W, table_top_y, BORDER, 0.6)

    # ---------------- NET SALARY PAYABLE HIGHLIGHT + IN WORDS ----------------
    y -= 14.0
    words_str = amount_to_indian_words(net_dec)
    words_lines = _wrap(f"In Words: {words_str}", 96)[:2]
    net_h = 50.0 + len(words_lines) * 12.0
    if y - net_h < FOOTER_SAFE_Y:
        start_page()
        y = PAGE_H - M - 10.0

    rect(M, y - net_h, CONTENT_W, net_h, fill=BLUE)
    draw_text(M + 14, y - 19.0, "NET SALARY PAYABLE", size=10.0, bold=True, rgb=(0.88, 0.94, 1.0))
    draw_text(M + 14, y - 33.0, f"{month_label} ({fy_label})  |  Authoritative Published Payroll", size=8.0, bold=False, rgb=(0.86, 0.92, 1.0))
    draw_right_inr(M + CONTENT_W - 14, y - 27.0, net_dec, size=15.0, bold=True, rgb=WHITE)
    line(M + 14, y - 41.0, M + CONTENT_W - 14, y - 41.0, (0.35, 0.52, 0.92), 0.5)
    for wi, wl in enumerate(words_lines):
        draw_text(M + 14, y - 53.0 - wi * 11.5, wl, size=8.5, bold=False, rgb=WHITE)

    # ---------------- FOOTER ON EVERY PAGE (WITH PAGE NUMBERS) ----------------
    total_pages = len(pages_ops)
    for p_idx, p_ops in enumerate(pages_ops, start=1):
        ops = p_ops
        fy = M + 14.0
        line(M, fy + 12.0, M + CONTENT_W, fy + 12.0, BORDER, 0.5)
        draw_text(M, fy, "This is a computer-generated salary slip from Clock-In and does not require a physical signature.", size=7.8, bold=False, rgb=SLATE)
        draw_text(M, fy - 10.5, "No bank transfer is initiated automatically. All monetary values are in Indian Rupees (INR).", size=7.8, bold=False, rgb=SLATE)
        draw_text(M + CONTENT_W - 58.0, fy, f"Page {p_idx} of {total_pages}", size=8.0, bold=True, rgb=SLATE)

    # ---------------- ASSEMBLE MULTI-PAGE PDF 1.4 ----------------
    # Objects:
    # 1: Catalog, 2: Pages, 3: Helvetica (/F1), 4: Helvetica-Bold (/F2)
    # Then for each page i: (5 + 2*i) = Page obj, (6 + 2*i) = Content stream obj
    page_obj_ids = [5 + 2 * i for i in range(total_pages)]
    kids_str = " ".join(f"{pid} 0 R" for pid in page_obj_ids)

    objs: list[bytes] = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        f"2 0 obj << /Type /Pages /Kids [{kids_str}] /Count {total_pages} >> endobj\n".encode("latin-1"),
        b"3 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >> endobj\n",
    ]
    for i, p_ops in enumerate(pages_ops):
        pid = 5 + 2 * i
        cid = 6 + 2 * i
        stream = "\n".join(p_ops).encode("latin-1", errors="replace")
        objs.append(
            f"{pid} 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595.28 841.89] "
            f"/Contents {cid} 0 R /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >> endobj\n".encode("latin-1")
        )
        objs.append(
            f"{cid} 0 obj << /Length {len(stream)} >> stream\n".encode("latin-1")
            + stream
            + b"\nendstream endobj\n"
        )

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
