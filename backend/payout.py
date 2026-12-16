"""UnderCover's payout rules for an approved claim."""

from math import ceil, inf
from typing import Any

from backend import db
from backend.models import Benefit, CalculationStep, PayoutLine, PayoutResult

CASH_LIMIT = 100.0
HOTEL_NIGHT_LIMIT = 350.0
MEALS_PER_TRAVELER_PER_DAY = 35.0

BENEFIT_MAXIMUM = {
    "trip_cancellation": "trip_cancellation_max",
    "trip_interruption": "trip_cancellation_max",
    "trip_delay": "trip_delay_max",
    "baggage_delay": "baggage_delay_max",
    "baggage": "baggage_max",
    "passport": "passport_max",
    "emergency_medical": "emergency_medical_max",
}


def step(description: str, amount: float) -> CalculationStep:
    """Make one line of the calculation, rounded to the cent."""
    return CalculationStep(step=description, amount=round(amount, 2))


def limit_for(
    line: PayoutLine, policy: dict[str, Any], catalog: dict[str, Any]
) -> float:
    """Return the most UnderCover pays for one line of a claim."""
    plans = {plan["plan"]: plan for plan in catalog["plans"]}
    add_ons = {add_on["add_on"]: add_on for add_on in catalog["add_ons"]}
    plan = plans[policy["plan"]]
    travelers = len(policy["travelers"])
    match line.kind:
        case "item":
            return plan["per_item_limit"] * line.quantity
        case "electronics":
            per_item = (
                add_ons["electronics_plus"]["electronics_per_item_limit"]
                if "electronics_plus" in policy["add_ons"]
                else plan["per_item_limit"]
            )
            return per_item * line.quantity
        case "hotel":
            rooms = ceil(travelers / 2)
            return HOTEL_NIGHT_LIMIT * rooms * line.nights
        case "meals_without_receipts":
            days = ceil(line.hours / 24)
            return MEALS_PER_TRAVELER_PER_DAY * travelers * days
        case _:
            return inf


def eligible_amount(
    line: PayoutLine, policy: dict[str, Any], catalog: dict[str, Any]
) -> CalculationStep:
    """Return the eligible amount of one line of a claim."""
    limit = limit_for(line, policy, catalog)
    if line.amount > limit:
        return step(f"{line.description}, limited to ${limit:,.2f}", limit)
    return step(line.description, line.amount)


def benefit_maximum(
    policy: dict[str, Any], benefit: Benefit, catalog: dict[str, Any]
) -> float:
    """Return the most the plan pays for a benefit."""
    plans = {plan["plan"]: plan for plan in catalog["plans"]}
    maximum = plans[policy["plan"]][BENEFIT_MAXIMUM[benefit]]
    if benefit in ("trip_cancellation", "trip_interruption"):
        return min(maximum, policy["trip"]["trip_cost"])
    return maximum


def work_out_payout(
    policy: dict[str, Any],
    benefit: Benefit,
    lines: list[PayoutLine],
    paid_by_others: float = 0.0,
) -> PayoutResult:
    """Work out the payout on an approved claim, following section 10 of the wording."""
    catalog = db.plans()
    plans = {plan["plan"]: plan for plan in catalog["plans"]}
    calculation = [
        eligible_amount(line, policy, catalog) for line in lines if line.kind != "cash"
    ]
    cash = sum(line.amount for line in lines if line.kind == "cash")
    if cash:
        calculation.append(
            step(f"Cash, up to ${CASH_LIMIT:,.0f} in all", min(cash, CASH_LIMIT))
        )
    total = sum(entry.amount for entry in calculation)

    if paid_by_others:
        calculation.append(
            step("Less what others have paid or refunded", -paid_by_others)
        )
        total -= paid_by_others

    if benefit in catalog["deductible_applies_to"] and total > 0:
        deductible = min(plans[policy["plan"]]["deductible"], total)
        if deductible:
            calculation.append(step("Less the deductible", -deductible))
            total -= deductible

    maximum = benefit_maximum(policy, benefit, catalog)
    if total > maximum:
        calculation.append(
            step(
                f"Less the amount over the maximum of ${maximum:,.0f}", maximum - total
            )
        )
        total = maximum

    if total < 0:
        calculation.append(step("Nothing is left to pay", -total))
        total = 0.0

    payout = round(total, 2)
    return PayoutResult(
        calculation=calculation,
        payout=payout,
        needs_sign_off=payout > db.company()["payout_approval_limit"],
    )
