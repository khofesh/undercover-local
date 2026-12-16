from typing import Any

import pytest

from backend import db
from backend.models import PayoutLine
from backend.payout import work_out_payout


def policy(
    plan: str = "premium",
    add_ons: tuple[str, ...] = (),
    travelers: tuple[str, ...] = ("Maya Patel",),
    trip_cost: float = 3100.0,
) -> dict[str, Any]:
    return {
        "policy_id": "POL-TEST",
        "plan": plan,
        "add_ons": list(add_ons),
        "travelers": list(travelers),
        "trip": {"trip_cost": trip_cost},
    }


def line(
    kind: str = "expense",
    amount: float = 100.0,
    **extra: Any,
) -> PayoutLine:
    return PayoutLine(
        description=extra.get("description", "Line"),
        amount=amount,
        quantity=extra.get("quantity", 1),
        kind=kind,  # type: ignore[arg-type]
        nights=extra.get("nights", 0),
        hours=extra.get("hours", 0.0),
    )


def payout(
    benefit: str = "trip_delay",
    lines: list[PayoutLine] | None = None,
    paid_by_others: float = 0.0,
    **kwargs: Any,
) -> Any:
    return work_out_payout(
        policy(**kwargs),
        benefit,  # type: ignore[arg-type]
        lines or [line()],
        paid_by_others,
    )


def test_item_limit_applies_to_each_item_and_quantity():
    result = payout("baggage", [line("item", 1500, quantity=2)], plan="first")
    assert result.payout == 1000.0
    assert result.calculation[0].model_dump() == {
        "step": "Line, limited to $1,000.00",
        "amount": 1000.0,
    }


def test_electronics_add_on_raises_the_item_limit():
    without = payout("baggage", [line("electronics", 1000, quantity=1)], plan="first")
    with_add_on = payout(
        "baggage",
        [line("electronics", 1000, quantity=1)],
        plan="first",
        add_ons=("electronics_plus",),
    )
    assert without.payout == 500.0
    assert with_add_on.payout == 1000.0


def test_hotel_limit_covers_rooms_and_nights():
    result = payout(
        "trip_delay",
        [line("hotel", 1000, nights=1)],
        plan="first",
        travelers=("A", "B", "C"),
    )
    assert result.payout == 700.0
    assert result.calculation[0].amount == 700.0


def test_meals_without_receipts_uses_travelers_and_days():
    result = payout(
        "trip_delay",
        [line("meals_without_receipts", 500, hours=25)],
        plan="first",
        travelers=("A", "B"),
    )
    assert result.payout == 140.0
    assert result.calculation[0].amount == 140.0


def test_cash_is_capped_in_total():
    result = payout("trip_delay", [line("cash", 70), line("cash", 70)], plan="first")
    assert result.payout == 100.0
    assert [s.model_dump() for s in result.calculation] == [
        {"step": "Cash, up to $100 in all", "amount": 100.0}
    ]


def test_expense_is_paid_in_full_below_the_maximum():
    result = payout("trip_delay", [line("expense", 420)], plan="first")
    assert result.payout == 420.0
    assert [s.model_dump() for s in result.calculation] == [
        {"step": "Line", "amount": 420.0}
    ]


def test_paid_by_others_is_taken_off():
    result = payout(
        "trip_delay", [line("expense", 500)], paid_by_others=120, plan="first"
    )
    assert result.payout == 380.0
    assert result.calculation[-1].model_dump() == {
        "step": "Less what others have paid or refunded",
        "amount": -120.0,
    }


def test_deductible_is_taken_once_for_baggage():
    result = payout("baggage", [line("expense", 400)], plan="premium")
    assert result.payout == 350.0
    assert result.calculation[-1].model_dump() == {
        "step": "Less the deductible",
        "amount": -50.0,
    }


def test_deductible_does_not_take_more_than_is_left():
    result = payout("baggage", [line("expense", 30)], plan="premium")
    assert result.payout == 0.0
    assert result.calculation[-1].model_dump() == {
        "step": "Less the deductible",
        "amount": -30.0,
    }


def test_deductible_applies_to_emergency_medical():
    result = payout("emergency_medical", [line("expense", 1000)], plan="premium")
    assert result.payout == 950.0


def test_deductible_does_not_apply_to_trip_delay():
    result = payout("trip_delay", [line("expense", 400)], plan="premium")
    assert result.payout == 400.0


def test_benefit_maximum_caps_the_payout():
    result = payout("trip_delay", [line("expense", 1200)], plan="premium")
    assert result.payout == 800.0
    assert result.calculation[-1].model_dump() == {
        "step": "Less the amount over the maximum of $800",
        "amount": -400.0,
    }


@pytest.mark.parametrize("benefit", ["trip_cancellation", "trip_interruption"])
def test_trip_cost_caps_cancellation_and_interruption(benefit):
    result = payout(benefit, [line("expense", 4000)], plan="premium", trip_cost=3100)
    assert result.payout == 3100.0


def test_payout_floors_at_zero():
    result = payout(
        "trip_delay", [line("expense", 100)], paid_by_others=150, plan="first"
    )
    assert result.payout == 0.0
    assert result.calculation[-1].model_dump() == {
        "step": "Nothing is left to pay",
        "amount": 50.0,
    }


def test_amounts_round_to_the_cent():
    result = payout(
        "trip_delay",
        [line("expense", 10.126), line("expense", 20.234)],
        plan="first",
    )
    assert result.payout == 30.36
    assert [s.model_dump() for s in result.calculation] == [
        {"step": "Line", "amount": 10.13},
        {"step": "Line", "amount": 20.23},
    ]


def test_sign_off_uses_the_company_limit_from_the_data_loader(monkeypatch):
    monkeypatch.setattr(db, "company", lambda: {"payout_approval_limit": 500.0})
    assert payout("trip_delay", [line("expense", 600)], plan="first").needs_sign_off
    assert not payout("trip_delay", [line("expense", 500)], plan="first").needs_sign_off


def test_payout_operation_matches_the_example(client):
    response = client.post(
        "/api/payout",
        json={
            "policy_id": "POL-2001",
            "benefit": "trip_delay",
            "lines": [
                {
                    "description": "Hotel",
                    "amount": 245,
                    "quantity": 1,
                    "kind": "expense",
                    "nights": 0,
                    "hours": 0,
                },
                {
                    "description": "Meals",
                    "amount": 95,
                    "quantity": 1,
                    "kind": "expense",
                    "nights": 0,
                    "hours": 0,
                },
                {
                    "description": "Taxi",
                    "amount": 80,
                    "quantity": 1,
                    "kind": "expense",
                    "nights": 0,
                    "hours": 0,
                },
            ],
            "paid_by_others": 0,
        },
    )
    assert response.status_code == 200
    assert response.json()["payout"] == 420.0
    assert response.json()["needs_sign_off"] is False
    assert response.json()["calculation"] == [
        {"step": "Hotel", "amount": 245.0},
        {"step": "Meals", "amount": 95.0},
        {"step": "Taxi", "amount": 80.0},
    ]


def test_payout_operation_sign_off_flag_follows_company_settings(client, monkeypatch):
    monkeypatch.setattr(db, "company", lambda: {"payout_approval_limit": 400.0})
    response = client.post(
        "/api/payout",
        json={
            "policy_id": "POL-2001",
            "benefit": "trip_delay",
            "lines": [
                {
                    "description": "Hotel",
                    "amount": 420,
                    "quantity": 1,
                    "kind": "expense",
                    "nights": 0,
                    "hours": 0,
                }
            ],
            "paid_by_others": 0,
        },
    )
    assert response.json()["needs_sign_off"] is True


def test_payout_operation_unknown_policy(client):
    response = client.post(
        "/api/payout",
        json={
            "policy_id": "POL-0000",
            "benefit": "trip_delay",
            "lines": [],
            "paid_by_others": 0,
        },
    )
    assert response.status_code == 404


def test_payout_operation_validates_benefit_and_line_kind(client):
    body = {
        "policy_id": "POL-2001",
        "benefit": "trip_delay",
        "lines": [
            {
                "description": "Hotel",
                "amount": 245,
                "quantity": 1,
                "kind": "expense",
                "nights": 0,
                "hours": 0,
            }
        ],
        "paid_by_others": 0,
    }
    assert (
        client.post("/api/payout", json=body | {"benefit": "other"}).status_code == 422
    )
    bad_kind = {
        **body,
        "lines": [body["lines"][0] | {"kind": "other"}],
    }
    assert client.post("/api/payout", json=bad_kind).status_code == 422
    missing = {k: v for k, v in body["lines"][0].items() if k != "quantity"}
    assert (
        client.post("/api/payout", json=body | {"lines": [missing]}).status_code == 422
    )


def test_claim_instructions_use_the_payout_tool(client):
    assert "calculate_payout" in client.get("/api/instructions").json()["claim"]
