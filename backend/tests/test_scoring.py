import pytest

from backend import scoring


def test_is_right_matches_decision_and_payout_within_a_dollar():
    approve = {"decision": "approve", "payout": 100.0}
    assert scoring.is_right(approve, {"decision": "approve", "payout": 100.0})
    assert scoring.is_right(approve, {"decision": "approve", "payout": 101.0})
    assert scoring.is_right(approve, {"decision": "approve", "payout": 99.0})
    assert not scoring.is_right(approve, {"decision": "approve", "payout": 101.01})
    assert not scoring.is_right(approve, {"decision": "decline", "payout": 0.0})
    assert scoring.is_right(
        {"decision": "decline", "payout": 0.0},
        {"decision": "decline", "payout": 0.0},
    )
    assert scoring.is_right(
        {"decision": "refer", "payout": 0.0},
        {"decision": "refer", "payout": 0.0},
    )


def test_mistake_cost_covers_every_rule():
    approve = {"decision": "approve", "payout": 100.0}
    decline = {"decision": "decline", "payout": 0.0}
    refer = {"decision": "refer", "payout": 0.0}
    assert scoring.mistake_cost(approve, approve) == 0
    assert scoring.mistake_cost(decline, decline) == 0
    assert scoring.mistake_cost(refer, refer) == 0
    assert scoring.mistake_cost(approve, {"decision": "approve", "payout": 150.0}) == 50
    assert scoring.mistake_cost(decline, approve) == 1500
    assert (
        scoring.mistake_cost({"decision": "approve", "payout": 500.0}, decline) == 500
    )
    assert scoring.mistake_cost(refer, decline) == 50
    assert scoring.mistake_cost(refer, approve) == 50
    assert scoring.mistake_cost(decline, refer) == 1500
    assert scoring.mistake_cost({"decision": "approve", "payout": 400.0}, refer) == 400


def test_answer_of_counts_an_undecided_claim_as_a_referral():
    assert scoring.answer_of(None, None) == {"decision": "refer", "payout": 0.0}
    assert scoring.answer_of("approve", 420) == {"decision": "approve", "payout": 420.0}


def test_score_rows_computes_each_measure_by_hand():
    rows = [
        {
            "handler_decision": "approve",
            "handler_payout": 100.0,
            "agent_decision": "approve",
            "agent_payout": 100.0,
            "cost": 0.01,
            "seconds": 2.0,
        },
        {
            "handler_decision": "approve",
            "handler_payout": 200.0,
            "agent_decision": "approve",
            "agent_payout": 202.0,
            "cost": 0.02,
            "seconds": 4.0,
        },
        {
            "handler_decision": "decline",
            "handler_payout": 0.0,
            "agent_decision": "approve",
            "agent_payout": 50.0,
            "cost": 0.03,
            "seconds": 6.0,
        },
        {
            "handler_decision": "approve",
            "handler_payout": 100.0,
            "agent_decision": "decline",
            "agent_payout": 0.0,
            "cost": 0.04,
            "seconds": 8.0,
        },
        {
            "handler_decision": "decline",
            "handler_payout": 0.0,
            "agent_decision": "refer",
            "agent_payout": 0.0,
            "cost": 0.05,
            "seconds": 10.0,
        },
        {
            "handler_decision": "refer",
            "handler_payout": 0.0,
            "agent_decision": None,
            "agent_payout": None,
            "cost": 0.06,
            "seconds": 12.0,
        },
    ]
    measures = scoring.score_rows(rows, 12.5)
    assert measures["decision_accuracy"] == pytest.approx(3 / 6)
    assert measures["accuracy"] == pytest.approx(2 / 6)
    assert measures["cost_of_mistakes"] == pytest.approx(1602.0)
    assert measures["straight_through"] == pytest.approx(4 / 6)
    assert measures["model_cost_per_claim"] == pytest.approx(0.035)
    assert measures["time_per_claim"] == pytest.approx(7.0)
    assert measures["run_time"] == 12.5
    assert measures["grade"] is None


def test_average_grade_leaves_out_ungraded_claims_and_counts_an_f():
    rows = [
        {
            "handler_decision": "approve",
            "handler_payout": 100.0,
            "agent_decision": "approve",
            "agent_payout": 100.0,
            "grade": 2.0,
            "graded": True,
        },
        {
            "handler_decision": "decline",
            "handler_payout": 0.0,
            "agent_decision": "approve",
            "agent_payout": 50.0,
            "grade": 0.0,
            "graded": True,
        },
        {
            "handler_decision": "decline",
            "handler_payout": 0.0,
            "agent_decision": "decline",
            "agent_payout": 0.0,
            "grade": None,
            "graded": False,
        },
    ]
    measures = scoring.score_rows(rows, 1.0)
    assert measures["grade"] == pytest.approx(1.0)
