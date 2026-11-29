"""
Precision financial calculation engine for LoanVault Pro.

Uses Decimal arithmetic (ROUND_HALF_UP) for amortization schedules, flat-to-APR/IRR
conversion, prepayment impact simulation, and multi-loan Avalanche vs Snowball payoff.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Tuple


CURRENCY_DECIMALS: Dict[str, int] = {
    "INR": 2,
    "USD": 2,
    "EUR": 2,
    "GBP": 2,
    "AED": 2,
    "SGD": 2,
    "AUD": 2,
    "CAD": 2,
    "CHF": 2,
    "JPY": 0,
}

PERIODS_PER_YEAR: Dict[str, int] = {
    "MONTHLY": 12,
    "BIWEEKLY": 26,
    "WEEKLY": 52,
    "QUARTERLY": 4,
    "BULLET": 1,
}

DEFAULT_FX_TO_INR: Dict[str, float] = {
    "INR": 1.0,
    "USD": 84.50,
    "EUR": 91.20,
    "GBP": 107.80,
    "AED": 23.01,
    "SGD": 63.10,
    "AUD": 55.40,
    "CAD": 60.80,
    "CHF": 96.50,
    "JPY": 0.56,
}


def q_money(val: Any, currency: str = "INR") -> Decimal:
    """Round any numeric input to currency precision using ROUND_HALF_UP."""
    decimals = CURRENCY_DECIMALS.get((currency or "INR").upper(), 2)
    quant = Decimal("1") if decimals == 0 else Decimal("1." + "0" * decimals)
    if isinstance(val, Decimal):
        d = val
    elif val is None or val == "":
        d = Decimal("0")
    else:
        d = Decimal(str(val))
    return d.quantize(quant, rounding=ROUND_HALF_UP)


def to_float(val: Any, currency: str = "INR") -> float:
    return float(q_money(val, currency))


def parse_iso_date(value: Optional[str], fallback: Optional[date] = None) -> date:
    if not value:
        return fallback or date.today()
    return datetime.strptime(value[:10], "%Y-%m-%d").date()


def add_months_anchored(start: date, months: int, anchor_day: Optional[int] = None) -> date:
    """Add calendar months while preserving the anchor day (e.g., 31st -> 28th/30th)."""
    target_day = anchor_day or start.day
    total_months = (start.year * 12 + (start.month - 1)) + months
    year = total_months // 12
    month = (total_months % 12) + 1
    max_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(target_day, max_day))


def advance_due_date(
    first_date: date,
    installment_index: int,
    frequency: str,
    anchor_day: Optional[int] = None,
) -> date:
    """Return due date for 0-based installment_index (0 == first_date)."""
    freq = (frequency or "MONTHLY").upper()
    if installment_index == 0:
        return first_date
    if freq == "MONTHLY":
        return add_months_anchored(first_date, installment_index, anchor_day or first_date.day)
    if freq == "QUARTERLY":
        return add_months_anchored(first_date, installment_index * 3, anchor_day or first_date.day)
    if freq == "BIWEEKLY":
        return first_date + timedelta(days=14 * installment_index)
    if freq == "WEEKLY":
        return first_date + timedelta(days=7 * installment_index)
    return add_months_anchored(first_date, installment_index, anchor_day or first_date.day)


def compute_installment_count(tenure_months: int, frequency: str) -> int:
    freq = (frequency or "MONTHLY").upper()
    months = max(1, int(tenure_months or 1))
    if freq == "MONTHLY":
        return months
    if freq == "QUARTERLY":
        return max(1, round(months / 3))
    if freq == "BIWEEKLY":
        return max(1, round(months * 26 / 12))
    if freq == "WEEKLY":
        return max(1, round(months * 52 / 12))
    if freq == "BULLET":
        return 1
    return months


def periodic_rate(
    annual_rate_pct: float,
    frequency: str,
    interest_type: str,
    day_count_convention: str = "30_360",
) -> Decimal:
    """Calculate periodic interest rate as a Decimal fraction with day-count basis support."""
    rate_dec = Decimal(str(annual_rate_pct or 0)) / Decimal("100")
    itype = (interest_type or "REDUCING_BALANCE").upper()
    if itype == "ZERO_INTEREST" or rate_dec <= 0:
        return Decimal("0")
    dcc = (day_count_convention or "30_360").upper()
    year_basis = Decimal("360") if dcc == "ACTUAL_360" else Decimal("365")
    periods = PERIODS_PER_YEAR.get((frequency or "MONTHLY").upper(), 12)
    if itype == "COMPOUND_DAILY":
        daily = Decimal("1") + (rate_dec / year_basis)
        exponent = year_basis / Decimal(str(periods))
        eff = float(daily) ** float(exponent) - 1.0
        return Decimal(str(eff))
    if itype == "COMPOUND_MONTHLY" and periods != 12:
        monthly = Decimal("1") + (rate_dec / Decimal("12"))
        exponent = Decimal("12") / Decimal(str(periods))
        eff = float(monthly) ** float(exponent) - 1.0
        return Decimal(str(eff))
    if dcc == "ACTUAL_360":
        return (rate_dec * Decimal("365") / Decimal("360")) / Decimal(str(periods))
    return rate_dec / Decimal(str(periods))


def calculate_standard_pmt(
    principal: Decimal,
    periodic_r: Decimal,
    n_periods: int,
    currency: str = "INR",
) -> Decimal:
    if n_periods <= 0:
        return q_money(principal, currency)
    if periodic_r <= 0:
        return q_money(principal / Decimal(str(n_periods)), currency)
    r_f = float(periodic_r)
    p_f = float(principal)
    factor = (1.0 + r_f) ** n_periods
    pmt = p_f * r_f * factor / (factor - 1.0)
    return q_money(Decimal(str(pmt)), currency)


def estimate_effective_apr(
    principal: float,
    emi: float,
    n_periods: int,
    periods_per_year: int = 12,
    upfront_fees: float = 0.0,
) -> float:
    """Compute true annualized IRR / APR (%) accounting for flat rate & upfront fees."""
    net_proceeds = principal - max(0.0, upfront_fees)
    if net_proceeds <= 0 or emi <= 0 or n_periods <= 0:
        return 0.0
    total_paid = emi * n_periods
    if total_paid <= net_proceeds:
        return 0.0

    # Bisection on periodic IRR r in [0, 2.0]
    lo, hi = 0.0, 2.0
    for _ in range(70):
        mid = (lo + hi) / 2.0
        if mid == 0:
            pv = total_paid
        else:
            pv = emi * (1.0 - (1.0 + mid) ** (-n_periods)) / mid
        if pv > net_proceeds:
            lo = mid
        else:
            hi = mid
    periodic_irr = (lo + hi) / 2.0
    return round(periodic_irr * periods_per_year * 100.0, 2)


def generate_amortization_schedule(
    principal: float,
    annual_rate_pct: float,
    tenure_months: int,
    start_date_str: str,
    first_emi_date_str: Optional[str] = None,
    frequency: str = "MONTHLY",
    interest_type: str = "REDUCING_BALANCE",
    emi_override: Optional[float] = None,
    moratorium_months: int = 0,
    emi_day: Optional[int] = None,
    currency: str = "INR",
    upfront_fees: float = 0.0,
    start_installment_no: int = 1,
    day_count_convention: str = "30_360",
) -> Dict[str, Any]:
    """
    Generate a complete installment-by-installment amortization schedule.

    Returns dict with calculated_emi, effective_apr, total_interest, total_payable,
    maturity_date, and schedule list.
    """
    p_dec = q_money(principal, currency)
    if p_dec <= 0:
        today_str = parse_iso_date(first_emi_date_str or start_date_str).isoformat()
        return {
            "calculated_emi": 0.0,
            "effective_apr": 0.0,
            "total_interest": 0.0,
            "total_principal": 0.0,
            "total_payable": 0.0,
            "maturity_date": today_str,
            "schedule": [],
        }

    freq = (frequency or "MONTHLY").upper()
    itype = (interest_type or "REDUCING_BALANCE").upper()
    n_total = compute_installment_count(tenure_months, freq)
    moratorium_n = max(0, min(int(moratorium_months or 0), max(0, n_total - 1)))

    start_d = parse_iso_date(start_date_str)
    if first_emi_date_str:
        first_d = parse_iso_date(first_emi_date_str)
    else:
        first_d = advance_due_date(start_d, 1, freq, emi_day or start_d.day)
        if emi_day and freq in ("MONTHLY", "QUARTERLY"):
            max_day = calendar.monthrange(first_d.year, first_d.month)[1]
            first_d = date(first_d.year, first_d.month, min(int(emi_day), max_day))

    anchor = int(emi_day) if emi_day else first_d.day
    r_per = periodic_rate(annual_rate_pct, freq, itype, day_count_convention)
    periods_yr = PERIODS_PER_YEAR.get(freq, 12)

    schedule: List[Dict[str, Any]] = []
    balance = p_dec
    total_interest = Decimal("0")
    total_principal = Decimal("0")

    if itype == "FLAT_RATE":
        years = Decimal(str(max(1, int(tenure_months or 1)))) / Decimal("12")
        flat_total_int = q_money(p_dec * (Decimal(str(annual_rate_pct or 0)) / Decimal("100")) * years, currency)
        amort_n = max(1, n_total)
        per_p = q_money(p_dec / Decimal(str(amort_n)), currency)
        per_i = q_money(flat_total_int / Decimal(str(amort_n)), currency)
        calc_emi = per_p + per_i
        if emi_override and float(emi_override) > float(per_i):
            calc_emi = q_money(emi_override, currency)
        for idx in range(amort_n):
            due_d = advance_due_date(first_d, idx, freq, anchor)
            opening = balance
            if idx == amort_n - 1:
                prin_part = opening
                int_part = max(Decimal("0"), flat_total_int - total_interest)
            else:
                prin_part = min(opening, per_p)
                int_part = per_i
            inst_amt = prin_part + int_part
            closing = max(Decimal("0"), opening - prin_part)
            total_interest += int_part
            total_principal += prin_part
            balance = closing
            schedule.append({
                "installment_no": start_installment_no + idx,
                "due_date": due_d.isoformat(),
                "opening_balance": float(opening),
                "installment_amount": float(inst_amt),
                "principal_component": float(prin_part),
                "interest_component": float(int_part),
                "closing_balance": float(closing),
            })
        eff_apr = estimate_effective_apr(
            float(p_dec), float(calc_emi), amort_n, periods_yr, float(upfront_fees or 0)
        )
    elif itype == "INTEREST_ONLY" or freq == "BULLET":
        calc_emi = q_money(p_dec * r_per, currency)
        for idx in range(n_total):
            due_d = advance_due_date(first_d, idx, freq, anchor)
            opening = balance
            int_part = q_money(opening * r_per, currency)
            prin_part = opening if idx == n_total - 1 else Decimal("0")
            inst_amt = prin_part + int_part
            closing = max(Decimal("0"), opening - prin_part)
            total_interest += int_part
            total_principal += prin_part
            balance = closing
            schedule.append({
                "installment_no": start_installment_no + idx,
                "due_date": due_d.isoformat(),
                "opening_balance": float(opening),
                "installment_amount": float(inst_amt),
                "principal_component": float(prin_part),
                "interest_component": float(int_part),
                "closing_balance": float(closing),
            })
        eff_apr = round(float(annual_rate_pct or 0), 2)
    else:
        # REDUCING_BALANCE, COMPOUND_DAILY, COMPOUND_MONTHLY, ZERO_INTEREST
        amort_n = max(1, n_total - moratorium_n)
        calc_emi = calculate_standard_pmt(p_dec, r_per, amort_n, currency)
        if emi_override and float(emi_override) > 0:
            min_viable = q_money(p_dec * r_per, currency) + Decimal("1")
            if Decimal(str(emi_override)) >= min_viable or r_per == 0:
                calc_emi = q_money(emi_override, currency)

        # Moratorium installments (interest-only service)
        for idx in range(moratorium_n):
            due_d = advance_due_date(first_d, idx, freq, anchor)
            opening = balance
            int_part = q_money(opening * r_per, currency)
            prin_part = Decimal("0")
            inst_amt = int_part
            total_interest += int_part
            schedule.append({
                "installment_no": start_installment_no + idx,
                "due_date": due_d.isoformat(),
                "opening_balance": float(opening),
                "installment_amount": float(inst_amt),
                "principal_component": 0.0,
                "interest_component": float(int_part),
                "closing_balance": float(opening),
            })

        idx_offset = moratorium_n
        max_guard = max(amort_n * 3, 600)
        step = 0
        while balance > Decimal("0") and step < max_guard:
            due_d = advance_due_date(first_d, idx_offset + step, freq, anchor)
            opening = balance
            int_part = q_money(opening * r_per, currency)

            # Force close on final scheduled installment when using calculated EMI
            is_last_default = (not emi_override) and (step == amort_n - 1)
            if is_last_default or (opening + int_part <= calc_emi):
                prin_part = opening
                inst_amt = prin_part + int_part
            else:
                prin_part = calc_emi - int_part
                if prin_part <= 0:
                    prin_part = opening
                    inst_amt = prin_part + int_part
                else:
                    inst_amt = calc_emi

            closing = max(Decimal("0"), opening - prin_part)
            total_interest += int_part
            total_principal += prin_part
            balance = closing
            schedule.append({
                "installment_no": start_installment_no + idx_offset + step,
                "due_date": due_d.isoformat(),
                "opening_balance": float(opening),
                "installment_amount": float(inst_amt),
                "principal_component": float(prin_part),
                "interest_component": float(int_part),
                "closing_balance": float(closing),
            })
            step += 1

        eff_apr = estimate_effective_apr(
            float(p_dec), float(calc_emi), max(1, len(schedule) - moratorium_n), periods_yr, float(upfront_fees or 0)
        )

    maturity_date = schedule[-1]["due_date"] if schedule else first_d.isoformat()
    return {
        "calculated_emi": float(calc_emi),
        "effective_apr": eff_apr,
        "total_interest": float(q_money(total_interest, currency)),
        "total_principal": float(q_money(total_principal, currency)),
        "total_payable": float(q_money(total_principal + total_interest, currency)),
        "maturity_date": maturity_date,
        "installment_count": len(schedule),
        "schedule": schedule,
    }


def simulate_prepayment(
    outstanding_principal: float,
    annual_rate_pct: float,
    current_emi: float,
    remaining_installments: int,
    lump_sum_prepay: float = 0.0,
    extra_per_period: float = 0.0,
    prepay_penalty_pct: float = 0.0,
    frequency: str = "MONTHLY",
    interest_type: str = "REDUCING_BALANCE",
    currency: str = "INR",
    start_date_str: Optional[str] = None,
) -> Dict[str, Any]:
    """Compare baseline payoff vs lump-sum and/or recurring extra payment."""
    bal_base = max(0.0, float(outstanding_principal or 0))
    if bal_base <= 0:
        return {
            "baseline_interest": 0.0,
            "simulated_interest": 0.0,
            "prepayment_penalty": 0.0,
            "gross_interest_saved": 0.0,
            "net_savings": 0.0,
            "periods_saved": 0,
            "baseline_periods": 0,
            "simulated_periods": 0,
            "baseline_payoff_date": date.today().isoformat(),
            "simulated_payoff_date": date.today().isoformat(),
            "comparison_curve": [],
        }

    freq = (frequency or "MONTHLY").upper()
    r_per = periodic_rate(annual_rate_pct, freq, interest_type)
    start_d = parse_iso_date(start_date_str)
    rem_n = max(1, int(remaining_installments or 1))
    emi = q_money(current_emi, currency)
    if emi <= 0:
        emi = calculate_standard_pmt(q_money(bal_base, currency), r_per, rem_n, currency)

    def run_path(start_bal: Decimal, period_payment: Decimal) -> Tuple[List[float], Decimal, int]:
        b = start_bal
        tot_i = Decimal("0")
        curve = [float(b)]
        steps = 0
        min_step = q_money(b * r_per, currency)
        eff_pay = period_payment
        if eff_pay <= min_step and r_per > 0:
            eff_pay = calculate_standard_pmt(b, r_per, rem_n, currency)
        while b > Decimal("0") and steps < 600:
            interest = q_money(b * r_per, currency)
            if b + interest <= eff_pay:
                prin = b
            else:
                prin = eff_pay - interest
                if prin <= 0:
                    prin = b
            b = max(Decimal("0"), b - prin)
            tot_i += interest
            steps += 1
            curve.append(float(b))
        return curve, q_money(tot_i, currency), steps

    base_curve, base_int, base_steps = run_path(q_money(bal_base, currency), emi)

    lump = min(q_money(bal_base, currency), max(Decimal("0"), q_money(lump_sum_prepay, currency)))
    penalty = q_money(lump * (Decimal(str(prepay_penalty_pct or 0)) / Decimal("100")), currency)
    sim_start = max(Decimal("0"), q_money(bal_base, currency) - lump)
    extra = max(Decimal("0"), q_money(extra_per_period, currency))
    if sim_start <= 0:
        sim_curve, sim_int, sim_steps = [float(bal_base), 0.0], Decimal("0"), 0
    else:
        sim_curve, sim_int, sim_steps = run_path(sim_start, emi + extra)
        sim_curve[0] = float(bal_base)

    gross_saved = max(Decimal("0"), base_int - sim_int)
    net_saved = gross_saved - penalty
    base_payoff = advance_due_date(start_d, max(0, base_steps - 1), freq).isoformat()
    sim_payoff = start_d.isoformat() if sim_steps == 0 else advance_due_date(start_d, max(0, sim_steps - 1), freq).isoformat()

    # Sample up to 36 points for clean charting
    max_len = max(len(base_curve), len(sim_curve))
    stride = max(1, max_len // 36)
    comparison_curve = []
    for i in range(0, max_len, stride):
        comparison_curve.append({
            "period": i,
            "baseline_balance": base_curve[i] if i < len(base_curve) else 0.0,
            "simulated_balance": sim_curve[i] if i < len(sim_curve) else 0.0,
        })
    if (max_len - 1) % stride != 0:
        i = max_len - 1
        comparison_curve.append({
            "period": i,
            "baseline_balance": base_curve[i] if i < len(base_curve) else 0.0,
            "simulated_balance": sim_curve[i] if i < len(sim_curve) else 0.0,
        })

    return {
        "baseline_interest": float(base_int),
        "simulated_interest": float(sim_int),
        "prepayment_penalty": float(penalty),
        "gross_interest_saved": float(gross_saved),
        "net_savings": float(net_saved),
        "periods_saved": max(0, base_steps - sim_steps),
        "baseline_periods": base_steps,
        "simulated_periods": sim_steps,
        "baseline_payoff_date": base_payoff,
        "simulated_payoff_date": sim_payoff,
        "comparison_curve": comparison_curve,
    }


def simulate_debt_strategies(
    loans_list: List[Dict[str, Any]],
    extra_monthly_budget: float = 0.0,
    fx_rates: Optional[Dict[str, float]] = None,
    base_currency: str = "INR",
) -> Dict[str, Any]:
    """
    Compare Baseline vs Debt Avalanche (highest APR first) vs Debt Snowball (lowest balance first)
    across all active borrowed loans converted to base_currency.
    """
    rates = fx_rates or DEFAULT_FX_TO_INR
    base_fx = float(rates.get(base_currency, 1.0) or 1.0)

    def to_base(amt: float, curr: str) -> float:
        c_fx = float(rates.get(curr, 1.0) or 1.0)
        return amt * c_fx / base_fx

    active_items = []
    for ln in loans_list:
        bal = to_base(float(ln.get("outstanding_principal") or 0), ln.get("currency", base_currency))
        if bal <= 0.01:
            continue
        emi = to_base(float(ln.get("emi_amount") or 0), ln.get("currency", base_currency))
        rate = float(ln.get("interest_rate_annual") or 0)
        if emi <= 0:
            emi = max(1.0, bal / max(1, int(ln.get("remaining_installments") or 12)))
        active_items.append({
            "id": ln["id"],
            "loan_code": ln.get("loan_code", ""),
            "title": ln.get("title", "Loan"),
            "balance": bal,
            "emi": emi,
            "rate": rate,
        })

    if not active_items:
        return {
            "loan_count": 0,
            "total_debt_base": 0.0,
            "baseline": {"months": 0, "total_interest": 0.0, "payoff_order": []},
            "avalanche": {"months": 0, "total_interest": 0.0, "interest_saved": 0.0, "months_saved": 0, "payoff_order": []},
            "snowball": {"months": 0, "total_interest": 0.0, "interest_saved": 0.0, "months_saved": 0, "payoff_order": []},
        }

    def run_strategy(mode: str, extra_budget: float) -> Dict[str, Any]:
        state = [dict(x) for x in active_items]
        if mode == "AVALANCHE":
            state.sort(key=lambda x: (-x["rate"], x["balance"]))
        elif mode == "SNOWBALL":
            state.sort(key=lambda x: (x["balance"], -x["rate"]))

        total_interest = 0.0
        months = 0
        payoff_order = []
        total_monthly_commitment = sum(x["emi"] for x in state) + max(0.0, float(extra_budget or 0))

        while any(x["balance"] > 0.01 for x in state) and months < 600:
            months += 1
            # Accrue monthly interest and pay minimum EMIs
            pool = total_monthly_commitment if mode != "BASELINE" else sum(
                x["emi"] for x in state if x["balance"] > 0.01
            )
            spent = 0.0
            for item in state:
                if item["balance"] <= 0.01:
                    continue
                m_int = item["balance"] * (item["rate"] / 100.0 / 12.0)
                total_interest += m_int
                item["balance"] += m_int
                due = min(item["balance"], item["emi"])
                item["balance"] -= due
                spent += due
                if item["balance"] <= 0.01:
                    item["balance"] = 0.0
                    if item["id"] not in [p["id"] for p in payoff_order]:
                        payoff_order.append({
                            "id": item["id"],
                            "loan_code": item["loan_code"],
                            "title": item["title"],
                            "rate": item["rate"],
                            "payoff_month": months,
                        })

            if mode != "BASELINE":
                surplus = max(0.0, pool - spent)
                for item in state:
                    if surplus <= 0.01:
                        break
                    if item["balance"] <= 0.01:
                        continue
                    pay = min(item["balance"], surplus)
                    item["balance"] -= pay
                    surplus -= pay
                    if item["balance"] <= 0.01:
                        item["balance"] = 0.0
                        if item["id"] not in [p["id"] for p in payoff_order]:
                            payoff_order.append({
                                "id": item["id"],
                                "loan_code": item["loan_code"],
                                "title": item["title"],
                                "rate": item["rate"],
                                "payoff_month": months,
                            })

        return {
            "months": months,
            "total_interest": round(total_interest, 2),
            "payoff_order": payoff_order,
        }

    baseline = run_strategy("BASELINE", 0.0)
    avalanche = run_strategy("AVALANCHE", extra_monthly_budget)
    snowball = run_strategy("SNOWBALL", extra_monthly_budget)

    for strat in (avalanche, snowball):
        strat["interest_saved"] = round(max(0.0, baseline["total_interest"] - strat["total_interest"]), 2)
        strat["months_saved"] = max(0, baseline["months"] - strat["months"])

    return {
        "loan_count": len(active_items),
        "total_debt_base": round(sum(x["balance"] for x in active_items), 2),
        "base_currency": base_currency,
        "extra_monthly_budget": round(float(extra_monthly_budget or 0), 2),
        "baseline": baseline,
        "avalanche": avalanche,
        "snowball": snowball,
    }
