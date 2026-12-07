"""
Clock-In Stage 3C — Decimal-Safe Configurable Indian Payroll Service (Parts E & F).

All monetary math uses Python's `decimal.Decimal` with `ROUND_HALF_UP` to 2 decimal places.
Statutory rates (EPF, ESI, Professional Tax, TDS) are organisation-configurable and
effective-date based — never hardcoded as guaranteed legal compliance.
Does NOT initiate bank transfers or connect banking services.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

TWO_PLACES = Decimal("0.01")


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
