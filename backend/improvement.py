"""Improvement rules, version scores, spending estimates and round costs."""

import json
import sqlite3
from collections.abc import Sequence
from typing import Any

from backend import scoring, settings, versions

SCORE_KEYS = (
    "decision_accuracy",
    "accuracy",
    "cost_of_mistakes",
    "grade",
    "cost_per_claim",
    "seconds_per_claim",
)
RULE = (
    "A new version is kept when it meets the objectives, at least one score"
    " improves by more than the noise and none gets worse by more than the"
    " tolerance"
)


def score_dict(measures: dict[str, Any]) -> dict[str, float | None]:
    """Convert evaluation measures to the scores used to compare versions."""
    grade = measures.get("grade")
    return {
        "decision_accuracy": float(measures["decision_accuracy"]),
        "accuracy": float(measures["accuracy"]),
        "cost_of_mistakes": float(measures["cost_of_mistakes"]),
        "grade": float(grade) if grade is not None else None,
        "cost_per_claim": float(measures["model_cost_per_claim"]),
        "seconds_per_claim": float(measures["time_per_claim"]),
    }


def average_scores(
    rows: Sequence[dict[str, float | None]],
) -> dict[str, float | None] | None:
    """Average a version's runs; leave out a missing grade."""
    if not rows:
        return None
    result: dict[str, float | None] = {}
    for key in SCORE_KEYS:
        values: list[float] = []
        for row in rows:
            value = row.get(key)
            if value is not None:
                values.append(float(value))
        result[key] = sum(values) / len(values) if values else None
    return result


def run_scores(conn: sqlite3.Connection, run: sqlite3.Row) -> dict[str, float | None]:
    """Compute one evaluation run's score dict from the backend's records."""
    rows = conn.execute(
        "SELECT d.decision AS agent_decision, d.payout AS agent_payout,"
        " ed.decision AS handler_decision, ed.payout AS handler_payout,"
        " j.grade, COALESCE(j.graded, 0) AS graded,"
        " COALESCE((SELECT SUM(mc.cost) FROM model_calls mc"
        "   WHERE mc.claim_id = c.claim_id AND mc.run_id = ?), 0) AS cost,"
        " COALESCE((SELECT SUM(cw.seconds) FROM claim_work cw"
        "   WHERE cw.claim_id = c.claim_id AND cw.run_id = ?), 0) AS seconds"
        " FROM run_claims rc"
        " JOIN claims c ON c.claim_id = rc.claim_id"
        " LEFT JOIN decisions d ON d.claim_id = c.claim_id"
        " JOIN eval_decisions ed ON ed.set_name = ?"
        "   AND ed.claim_id = c.original_claim_id"
        " LEFT JOIN judgments j ON j.run_id = rc.run_id AND j.claim_id = c.claim_id"
        " WHERE rc.run_id = ? ORDER BY rc.position",
        (run["run_id"], run["run_id"], run["set_name"], run["run_id"]),
    ).fetchall()
    return score_dict(scoring.score_rows([dict(row) for row in rows], 0.0))


def version_scores(
    conn: sqlite3.Connection, version: int, set_name: str
) -> dict[str, float | None] | None:
    """Average a version's finished whole-set evaluation runs from rounds."""
    runs = conn.execute(
        "SELECT * FROM runs WHERE kind = 'evaluation' AND version = ?"
        " AND set_name = ? AND tiny = 0 AND status = 'finished'"
        " AND round_id IS NOT NULL ORDER BY rowid",
        (version, set_name),
    ).fetchall()
    return average_scores([run_scores(conn, run) for run in runs])


def compare(
    new: dict[str, float | None],
    old: dict[str, float | None],
    noise: dict[str, float],
    tolerance: dict[str, float],
) -> tuple[list[str], list[str]]:
    """Say which scores got better beyond noise and worse beyond tolerance."""
    better: list[str] = []
    worse: list[str] = []
    for name in ("accuracy", "grade"):
        new_value = new.get(name)
        old_value = old.get(name)
        if new_value is None or old_value is None:
            continue
        if new_value > old_value + noise[name]:
            better.append(name)
        if new_value < old_value - tolerance[name]:
            worse.append(name)
    for name in ("cost_per_claim", "seconds_per_claim"):
        new_value = new.get(name)
        old_value = old.get(name)
        if new_value is None or old_value is None:
            continue
        if new_value < old_value * (1 - noise[name]):
            better.append(name)
        if new_value > old_value * (1 + tolerance[name]):
            worse.append(name)
    return better, worse


def keep_or_roll_back(
    new: dict[str, float | None] | None,
    old: dict[str, float | None] | None,
    round_settings: dict[str, Any],
) -> tuple[bool, str]:
    """Apply the business rule to held-out scores and return keep and why."""
    if new is None or new.get("grade") is None:
        return False, "no graded claims"
    if old is None:
        return False, "the current version has no scores"
    objectives = round_settings["objectives"]
    missed = [
        name for name, floor in objectives.items() if (new.get(name) or 0) < floor
    ]
    if missed:
        return False, f"it missed the objectives on {', '.join(missed)}"
    better, worse = compare(
        new, old, round_settings["noise"], round_settings["tolerance"]
    )
    if worse:
        return False, f"{', '.join(worse)} got worse"
    if not better:
        return False, "no score improved by more than the noise"
    return True, f"{', '.join(better)} improved"


def highest_model_cost(conn: sqlite3.Connection, model: str) -> float | None:
    """Return the highest cost per claim seen in an evaluation for a model."""
    rows = conn.execute(
        "SELECT r.run_id, r.model,"
        " COALESCE((SELECT SUM(mc.cost) FROM model_calls mc"
        "   WHERE mc.run_id = r.run_id), 0) AS cost,"
        " (SELECT COUNT(*) FROM run_claims rc"
        "   WHERE rc.run_id = r.run_id) AS claims"
        " FROM runs r WHERE r.kind = 'evaluation' AND r.model = ?",
        (model,),
    ).fetchall()
    costs = [
        float(row["cost"]) / int(row["claims"])
        for row in rows
        if int(row["claims"]) > 0
    ]
    return max(costs) if costs else None


def price_ratio(target: str, source: str) -> float:
    """Return the larger input/output price ratio between two allowed models."""
    models = settings.allowed_models()
    target_price = models.get(target)
    source_price = models.get(source)
    if target_price is None or source_price is None:
        return 1.0
    ratios: list[float] = []
    for field in ("input_price", "output_price"):
        source_value = float(source_price[field])
        target_value = float(target_price[field])
        if source_value > 0:
            ratios.append(target_value / source_value)
    return max(ratios) if ratios else 1.0


def cost_per_claim_estimate(
    conn: sqlite3.Connection, model: str, current_model: str
) -> float:
    """Estimate one claim's cost for a model from runs or the current model."""
    seen = highest_model_cost(conn, model)
    if seen is not None:
        return seen
    if model == current_model:
        return 0.0
    current = highest_model_cost(conn, current_model)
    if current is None:
        return 0.0
    return current * price_ratio(model, current_model)


def claims_in_set(conn: sqlite3.Connection, set_name: str) -> int:
    """Return the whole-set claim count for an evaluation set."""
    row = conn.execute(
        "SELECT COUNT(*) AS count FROM eval_decisions WHERE set_name = ?",
        (set_name,),
    ).fetchone()
    return int(row["count"])


def estimate_evaluation_cost(
    conn: sqlite3.Connection,
    round_row: sqlite3.Row,
    set_name: str,
    model: str,
) -> float:
    """Estimate an evaluation's cost from the round's settings and model."""
    current = versions.current(conn)
    current_model, _ = settings.effective_model(
        current["model"], current["reasoning_effort"]
    )
    per_claim = cost_per_claim_estimate(conn, model, current_model)
    return per_claim * claims_in_set(conn, set_name)


def round_settings(round_row: sqlite3.Row) -> dict[str, Any]:
    """Return a round's saved settings snapshot."""
    return json.loads(round_row["settings"])


def round_cost(conn: sqlite3.Connection, round_id: str) -> float:
    """Return everything a round has spent: claim calls, judge and improver."""
    row = conn.execute(
        "SELECT"
        " (SELECT COALESCE(SUM(mc.cost), 0) FROM model_calls mc"
        "   JOIN runs r ON r.run_id = mc.run_id"
        "   WHERE r.round_id = ?) +"
        " (SELECT COALESCE(SUM(r.judge_cost), 0) FROM runs r"
        "   WHERE r.round_id = ?) +"
        " (SELECT COALESCE(SUM(cost), 0) FROM improver_calls"
        "   WHERE round_id = ?) AS cost",
        (round_id, round_id, round_id),
    ).fetchone()
    return float(row["cost"])


def refresh_round_cost(conn: sqlite3.Connection, round_id: str) -> float:
    """Store and return a round's current cost."""
    cost = round_cost(conn, round_id)
    conn.execute("UPDATE rounds SET cost = ? WHERE round_id = ?", (cost, round_id))
    return cost
