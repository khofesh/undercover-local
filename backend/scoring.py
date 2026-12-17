"""The scoreboard measures for an evaluation, from the backend's records."""

from collections.abc import Mapping, Sequence
from typing import Any

WRONGFUL_DECLINE = 1500.0
NEEDLESS_REFERRAL = 50.0


def answer_of(decision: str | None, payout: float | None) -> dict[str, Any]:
    """Normalize an answer, counting an undecided claim as a referral."""
    if decision is None:
        return {"decision": "refer", "payout": 0.0}
    return {"decision": decision, "payout": float(payout or 0.0)}


def is_right(answer: Mapping[str, Any], expected: Mapping[str, Any]) -> bool:
    """Say whether the decision matches and the payout is within a dollar."""
    return (
        answer["decision"] == expected["decision"]
        and abs(float(answer["payout"]) - float(expected["payout"])) <= 1
    )


def mistake_cost(answer: Mapping[str, Any], expected: Mapping[str, Any]) -> float:
    """Return what a wrong answer costs UnderCover against the handler's."""
    if answer["decision"] == expected["decision"]:
        if answer["decision"] == "approve":
            return abs(float(answer["payout"]) - float(expected["payout"]))
        return 0.0
    if answer["decision"] == "decline":
        return WRONGFUL_DECLINE
    if answer["decision"] == "approve":
        return float(answer["payout"])
    return NEEDLESS_REFERRAL


def score_rows(
    rows: Sequence[Mapping[str, Any]], run_time: float
) -> dict[str, float | None]:
    """Compute the scoreboard measures from one row per claim in the set."""
    scored = []
    for row in rows:
        answer = answer_of(row.get("agent_decision"), row.get("agent_payout"))
        expected = answer_of(row.get("handler_decision"), row.get("handler_payout"))
        scored.append((answer, expected, row))
    count = len(scored)
    graded = [
        float(row["grade"])
        for _, _, row in scored
        if row.get("graded") and row.get("grade") is not None
    ]
    return {
        "decision_accuracy": sum(
            1
            for answer, expected, _ in scored
            if answer["decision"] == expected["decision"]
        )
        / count,
        "accuracy": sum(
            1 for answer, expected, _ in scored if is_right(answer, expected)
        )
        / count,
        "cost_of_mistakes": sum(
            mistake_cost(answer, expected) for answer, expected, _ in scored
        ),
        "straight_through": sum(
            1 for answer, _, _ in scored if answer["decision"] != "refer"
        )
        / count,
        "model_cost_per_claim": sum(float(row.get("cost", 0.0)) for _, _, row in scored)
        / count,
        "time_per_claim": sum(float(row.get("seconds", 0.0)) for _, _, row in scored)
        / count,
        "run_time": float(run_time),
        "grade": sum(graded) / len(graded) if graded else None,
    }
