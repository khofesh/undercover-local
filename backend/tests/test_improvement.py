import json

import pytest

from backend import db, improvement, settings


def round_settings():
    source = json.loads((db.DATA / "settings.json").read_text())
    return {
        "objectives": source["objectives"],
        "noise": source["noise"],
        "tolerance": source["tolerance"],
        "spending_limit": source["spending_limit"],
        "evaluation_concurrency": source["evaluation_concurrency"],
    }


OLD: dict[str, float | None] = {
    "decision_accuracy": 0.8,
    "accuracy": 0.8,
    "cost_of_mistakes": 100.0,
    "grade": 1.5,
    "cost_per_claim": 0.01,
    "seconds_per_claim": 10.0,
}


def new_scores(**overrides: float | None) -> dict[str, float | None]:
    return OLD | overrides


def test_a_version_that_improves_by_more_than_noise_is_kept():
    kept, why = improvement.keep_or_roll_back(
        new_scores(accuracy=0.95), OLD, round_settings()
    )
    assert kept is True
    assert why == "accuracy improved"


def test_accuracy_and_grade_are_compared_as_differences():
    better, worse = improvement.compare(
        new_scores(accuracy=0.91, grade=1.66),
        OLD,
        round_settings()["noise"],
        round_settings()["tolerance"],
    )
    assert set(better) == {"accuracy", "grade"}
    assert worse == []
    not_enough, _ = improvement.compare(
        new_scores(accuracy=0.9, grade=1.65),
        OLD,
        round_settings()["noise"],
        round_settings()["tolerance"],
    )
    assert not_enough == []


def test_cost_and_time_are_compared_as_fractions_of_the_old_value():
    noise = round_settings()["noise"]
    tolerance = round_settings()["tolerance"]
    better, worse = improvement.compare(
        new_scores(cost_per_claim=0.0084, seconds_per_claim=8.4),
        OLD,
        noise,
        tolerance,
    )
    assert set(better) == {"cost_per_claim", "seconds_per_claim"}
    assert worse == []
    _, worse = improvement.compare(
        new_scores(cost_per_claim=0.0201, seconds_per_claim=12.6),
        OLD,
        noise,
        tolerance,
    )
    assert set(worse) == {"cost_per_claim", "seconds_per_claim"}


def test_business_objectives_are_floors_on_held_out_accuracy_and_grade():
    settings_value = round_settings()
    settings_value["objectives"] = {"accuracy": 0.9, "grade": 1.8}
    kept, why = improvement.keep_or_roll_back(
        new_scores(accuracy=0.95, grade=1.7), OLD, settings_value
    )
    assert kept is False
    assert "missed the objectives on grade" in why


def test_a_score_worse_by_more_than_tolerance_rolls_back_even_when_another_improves():
    kept, why = improvement.keep_or_roll_back(
        new_scores(accuracy=0.95, grade=1.3), OLD, round_settings()
    )
    assert kept is False
    assert why == "grade got worse"


def test_no_improvement_beyond_noise_rolls_back():
    kept, why = improvement.keep_or_roll_back(
        new_scores(accuracy=0.85), OLD, round_settings()
    )
    assert kept is False
    assert why == "no score improved by more than the noise"


def test_no_graded_claims_means_no_grade_and_a_rollback():
    kept, why = improvement.keep_or_roll_back(
        new_scores(accuracy=0.95, grade=None), OLD, round_settings()
    )
    assert kept is False
    assert why == "no graded claims"


def test_missing_old_scores_roll_back():
    kept, why = improvement.keep_or_roll_back(
        new_scores(accuracy=0.95), None, round_settings()
    )
    assert kept is False
    assert why == "the current version has no scores"


def test_average_scores_leaves_out_a_missing_grade():
    averaged = improvement.average_scores(
        [
            new_scores(grade=2.0),
            new_scores(grade=None),
            new_scores(grade=1.0),
        ]
    )
    assert averaged is not None
    assert averaged["grade"] == pytest.approx(1.5)
    none_graded = improvement.average_scores([new_scores(grade=None)])
    assert none_graded is not None
    assert none_graded["grade"] is None


def test_highest_cost_per_claim_and_scaled_estimate_for_a_new_model(client):
    conn = db.connect()
    try:
        with db.immediate(conn):
            conn.execute(
                "INSERT INTO runs (run_id, kind, n, set_name, tiny, model,"
                " reasoning_effort, status, version)"
                " VALUES ('RUN-cost-a', 'evaluation', 2, 'evaluation', 0,"
                " 'openai/gpt-6-luna', 'low', 'finished', 1)"
            )
            conn.execute(
                "INSERT INTO run_claims (run_id, claim_id, position)"
                " VALUES ('RUN-cost-a', 'CLM-1001', 0)"
            )
            conn.execute(
                "INSERT INTO run_claims (run_id, claim_id, position)"
                " VALUES ('RUN-cost-a', 'CLM-1002', 1)"
            )
            conn.execute(
                "INSERT INTO model_calls (claim_id, run_id, model, prompt_tokens,"
                " completion_tokens, total_tokens, cost)"
                " VALUES ('CLM-1001', 'RUN-cost-a', 'openai/gpt-6-luna', 1, 1, 2, 0.01)"
            )
            conn.execute(
                "INSERT INTO model_calls (claim_id, run_id, model, prompt_tokens,"
                " completion_tokens, total_tokens, cost)"
                " VALUES ('CLM-1002', 'RUN-cost-a', 'openai/gpt-6-luna', 1, 1, 2, 0.01)"
            )
        assert improvement.highest_model_cost(
            conn, "openai/gpt-6-luna"
        ) == pytest.approx(0.01)
        assert (
            improvement.highest_model_cost(conn, "deepseek/deepseek-v4.1-flash") is None
        )
        ratio = improvement.price_ratio(
            "google/gemini-3.5-flash-lite", "openai/gpt-6-luna"
        )
        assert ratio == pytest.approx(5.0)
        assert improvement.cost_per_claim_estimate(
            conn, "google/gemini-3.5-flash-lite", "openai/gpt-6-luna"
        ) == pytest.approx(0.05)
        assert improvement.claims_in_set(conn, "evaluation") == 25
        assert improvement.claims_in_set(conn, "held_out") == 25
    finally:
        conn.close()


def test_round_cost_counts_claim_calls_judge_and_improver_calls(client):
    conn = db.connect()
    try:
        with db.immediate(conn):
            round_id = "RND-cost"
            conn.execute(
                "INSERT INTO rounds (round_id, recipe_version, settings, stage,"
                " status, thread_id, started_by) VALUES"
                " (?, 1, ?, 'improver_working', 'open', 't-c', 'Dana Whitfield')",
                (round_id, json.dumps(round_settings())),
            )
            conn.execute(
                "INSERT INTO runs (run_id, kind, n, set_name, tiny, model,"
                " reasoning_effort, status, version, round_id, judge_cost)"
                " VALUES ('RUN-round', 'evaluation', 1, 'evaluation', 0,"
                " 'openai/gpt-6-luna', 'low', 'finished', 1, 'RND-cost', 0.02)"
            )
            conn.execute(
                "INSERT INTO model_calls (claim_id, run_id, model, prompt_tokens,"
                " completion_tokens, total_tokens, cost)"
                " VALUES ('CLM-1001', 'RUN-round', 'openai/gpt-6-luna', 1, 1, 2, 0.03)"
            )
            conn.execute(
                "INSERT INTO model_calls (claim_id, run_id, model, prompt_tokens,"
                " completion_tokens, total_tokens, cost)"
                " VALUES ('CLM-1001', 'RUN-other', 'openai/gpt-6-luna', 1, 1, 2, 9.0)"
            )
            conn.execute(
                "INSERT INTO runs (run_id, kind, n, tiny, model,"
                " reasoning_effort, status) VALUES ('RUN-other', 'dispatch', 1, 0,"
                " 'openai/gpt-6-luna', 'low', 'finished')"
            )
            conn.execute(
                "INSERT INTO improver_calls (round_id, model, prompt_tokens,"
                " completion_tokens, total_tokens, cost)"
                " VALUES ('RND-cost', 'openai/gpt-6-luna', 10, 2, 12, 0.04)"
            )
            conn.execute(
                "INSERT INTO rounds (round_id, recipe_version, settings, stage,"
                " status, thread_id, started_by) VALUES"
                " ('RND-other', 1, ?, 'improver_working', 'open', 't-o', 'Dana')",
                (json.dumps(round_settings()),),
            )
            conn.execute(
                "INSERT INTO improver_calls (round_id, model, prompt_tokens,"
                " completion_tokens, total_tokens, cost)"
                " VALUES ('RND-other', 'openai/gpt-6-luna', 10, 2, 12, 5.0)"
            )
        assert improvement.round_cost(conn, "RND-cost") == pytest.approx(0.09)
        assert improvement.refresh_round_cost(conn, "RND-cost") == pytest.approx(0.09)
        assert conn.execute(
            "SELECT cost FROM rounds WHERE round_id = 'RND-cost'"
        ).fetchone()[0] == pytest.approx(0.09)
    finally:
        conn.close()


def test_free_model_prices_are_zero(client, monkeypatch):
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    assert settings.allowed_models()["openrouter/free"] == {
        "reasoning_efforts": ["default"],
        "input_price": 0.0,
        "output_price": 0.0,
    }
