"""Round records, recipes, proposal diffs and the improver's allowed view."""

import json
import sqlite3
import uuid
from typing import Any

from fastapi import HTTPException

from backend import improvement, scoring, settings, versions

YES_AT = 0.5


def round_row(conn: sqlite3.Connection, round_id: str) -> sqlite3.Row:
    """Return one round row, or raise 404."""
    row = conn.execute(
        "SELECT * FROM rounds WHERE round_id = ?", (round_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"No round {round_id}")
    return row


def recipe_row(conn: sqlite3.Connection, version: int) -> sqlite3.Row:
    """Return one recipe version row, or raise 404."""
    row = conn.execute(
        "SELECT * FROM recipe_versions WHERE version = ?", (version,)
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"No recipe version {version}")
    return row


def current_recipe_row(conn: sqlite3.Connection) -> sqlite3.Row:
    """Return the newest recipe version."""
    row = conn.execute(
        "SELECT * FROM recipe_versions ORDER BY version DESC LIMIT 1"
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No recipe versions")
    return row


def recipe_public(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    """Build a recipe version's API view with its diff from the one before."""
    previous = conn.execute(
        "SELECT * FROM recipe_versions WHERE version = ?", (row["version"] - 1,)
    ).fetchone()
    diff = (
        []
        if previous is None
        else versions.unified_lines(previous["recipe"], row["recipe"])
    )
    return {
        "version": row["version"],
        "recipe": row["recipe"],
        "reason": row["reason"],
        "proposed_by": row["proposed_by"],
        "approved_by": row["approved_by"],
        "created_at": row["created_at"],
        "approved_at": row["approved_at"],
        "diff": diff,
    }


def recipe_versions(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return every recipe version newest first."""
    rows = conn.execute(
        "SELECT * FROM recipe_versions ORDER BY version DESC"
    ).fetchall()
    return [recipe_public(conn, row) for row in rows]


def create_recipe_version(
    conn: sqlite3.Connection, recipe: str, reason: str, approved_by: str
) -> int:
    """Append a new approved recipe version and return its version number."""
    version = conn.execute(
        "SELECT COALESCE(MAX(version), 0) + 1 FROM recipe_versions"
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO recipe_versions"
        " (version, recipe, reason, proposed_by, approved_by)"
        " VALUES (?, ?, ?, 'Improver', ?)",
        (version, recipe, reason, approved_by),
    )
    return int(version)


def missing_initial_evaluations(conn: sqlite3.Connection, version: int) -> list[str]:
    """Return the whole-set first evaluations the version still needs."""
    counts: dict[str, int] = {}
    for set_name, required in (("evaluation", 1), ("held_out", 2)):
        found = conn.execute(
            "SELECT COUNT(*) AS count FROM runs WHERE kind = 'evaluation'"
            " AND version = ? AND set_name = ? AND tiny = 0"
            " AND status = 'finished' AND round_id IS NOT NULL",
            (version, set_name),
        ).fetchone()["count"]
        counts[set_name] = max(0, required - int(found))
    missing = ["evaluation"] * counts["evaluation"]
    missing += ["held_out"] * counts["held_out"]
    return missing


def create_round(conn: sqlite3.Connection, thread_id: str, started_by: str) -> str:
    """Create an open round, snapshotting settings and its recipe."""
    round_id = f"RND-{uuid.uuid4().hex[:8]}"
    snapshot = settings.values(conn)
    recipe_version = int(current_recipe_row(conn)["version"])
    current = versions.current(conn)
    missing = missing_initial_evaluations(conn, current["version"])
    needed = len(missing)
    stage = "first_evaluations" if needed else "improver_working"
    conn.execute(
        "INSERT INTO rounds"
        " (round_id, recipe_version, settings, stage, status, thread_id,"
        " started_by, first_evaluations_needed, first_evaluations_done)"
        " VALUES (?, ?, ?, ?, 'open', ?, ?, ?, ?)",
        (
            round_id,
            recipe_version,
            json.dumps(snapshot),
            stage,
            thread_id,
            started_by,
            needed,
            max(0, 3 - needed),
        ),
    )
    return round_id


def proposal_view(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any] | None:
    """Turn a stored waiting proposal into its view with a diff from current."""
    if row["proposal"] is None:
        return None
    stored = json.loads(row["proposal"])
    kind = stored["kind"]
    args = stored["args"]
    if kind == "change":
        current = versions.current(conn)
        return {
            "kind": "change",
            "reason": args.get("reason", ""),
            "instructions": args["instructions"],
            "model": args["model"],
            "reasoning_effort": args["reasoning_effort"],
            "instructions_diff": versions.unified_lines(
                current["instructions"], args["instructions"]
            ),
            "model_before": current["model"],
            "model_after": args["model"],
            "reasoning_effort_before": current["reasoning_effort"],
            "reasoning_effort_after": args["reasoning_effort"],
        }
    previous = current_recipe_row(conn)
    return {
        "kind": "recipe",
        "reason": args.get("reason", ""),
        "recipe": args["recipe"],
        "instructions_diff": versions.unified_lines(previous["recipe"], args["recipe"]),
        "model_before": None,
        "model_after": None,
        "reasoning_effort_before": None,
        "reasoning_effort_after": None,
    }


def approval_rows(conn: sqlite3.Connection, round_id: str) -> list[dict[str, Any]]:
    """Return a round's approvals and rejections in order."""
    rows = conn.execute(
        "SELECT * FROM round_approvals WHERE round_id = ? ORDER BY id",
        (round_id,),
    ).fetchall()
    return [
        {
            "proposal_kind": row["proposal_kind"],
            "decision": row["decision"],
            "handler_id": row["handler_id"],
            "handler_name": row["handler_name"],
            "reason": row["reason"],
            "decided_at": row["decided_at"],
        }
        for row in rows
    ]


def round_public(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    """Build one round's API view with its proposals and scores."""
    current = versions.current(conn)
    recipe = recipe_row(conn, row["recipe_version"])
    before = (
        json.loads(row["held_out_before"])
        if row["held_out_before"] is not None
        else None
    )
    after = (
        json.loads(row["held_out_after"]) if row["held_out_after"] is not None else None
    )
    return {
        "round_id": row["round_id"],
        "status": row["status"],
        "stage": row["stage"],
        "recipe_version": row["recipe_version"],
        "recipe": recipe["recipe"],
        "settings": improvement.round_settings(row),
        "tried_version": row["tried_version"],
        "reason": row["reason"],
        "held_out_before": before,
        "held_out_after": after,
        "verdict": row["verdict"],
        "why": row["why"],
        "cost": improvement.round_cost(conn, row["round_id"]),
        "proposal": proposal_view(conn, row),
        "approvals": approval_rows(conn, row["round_id"]),
        "thread_id": row["thread_id"],
        "started_by": row["started_by"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "first_evaluations_done": row["first_evaluations_done"],
        "first_evaluations_needed": row["first_evaluations_needed"],
        "first_evaluations_total": 3,
        "first_evaluations_remaining": missing_initial_evaluations(
            conn, current["version"]
        ),
        "evaluations_done": row["evaluations_done"],
        "evaluations_total": 3,
        "current_version": current["version"],
        "models_allowed": settings.models_list(),
    }


def require_open(row: sqlite3.Row) -> None:
    """Raise 409 unless the round is open."""
    if row["status"] != "open":
        raise HTTPException(409, f"Round {row['round_id']} is {row['status']}.")


def record_progress(
    conn: sqlite3.Connection,
    round_id: str,
    stage: str,
    first_done: int,
    evaluations_done: int,
) -> None:
    """Save a round's stage and progress counts."""
    row = round_row(conn, round_id)
    require_open(row)
    conn.execute(
        "UPDATE rounds SET stage = ?, first_evaluations_done = ?,"
        " evaluations_done = ? WHERE round_id = ?",
        (stage, first_done, evaluations_done, round_id),
    )


def record_proposal(
    conn: sqlite3.Connection,
    round_id: str,
    kind: str,
    proposal: dict[str, Any],
    stage: str,
) -> None:
    """Save a waiting proposal from the improver."""
    row = round_row(conn, round_id)
    require_open(row)
    reason = proposal.get("reason", "")
    if kind == "change" or row["reason"] is None:
        conn.execute(
            "UPDATE rounds SET proposal = ?, stage = ?, reason = ? WHERE round_id = ?",
            (json.dumps({"kind": kind, "args": proposal}), stage, reason, round_id),
        )
    else:
        conn.execute(
            "UPDATE rounds SET proposal = ?, stage = ? WHERE round_id = ?",
            (json.dumps({"kind": kind, "args": proposal}), stage, round_id),
        )


def check_allowed_change(model: str, reasoning_effort: str) -> None:
    """Raise 422 unless the proposed model and effort are allowed."""
    allowed = settings.allowed_models()
    if model not in allowed or (
        reasoning_effort not in allowed[model]["reasoning_efforts"]
    ):
        raise HTTPException(422, f"{model} at {reasoning_effort} is not allowed.")


def approve_proposal(
    conn: sqlite3.Connection,
    round_id: str,
    kind: str,
    record: dict[str, Any],
    handler_name: str,
) -> int | None:
    """Apply an approved proposal, making a config or recipe version."""
    if kind == "change":
        check_allowed_change(record["model"], record["reasoning_effort"])
        created = versions.create(
            conn,
            {
                "instructions": record["instructions"],
                "model": record["model"],
                "reasoning_effort": record["reasoning_effort"],
                "reason": record.get("reason", ""),
                "proposed_by": "Improver",
                "approved_by": handler_name,
            },
            make_current=False,
        )
        conn.execute(
            "UPDATE rounds SET tried_version = ?, reason = ?, stage = 'evaluations',"
            " evaluations_done = 0 WHERE round_id = ?",
            (created["version"], record.get("reason", ""), round_id),
        )
        return int(created["version"])
    create_recipe_version(
        conn, record["recipe"], record.get("reason", ""), handler_name
    )
    conn.execute(
        "UPDATE rounds SET stage = 'improver_working' WHERE round_id = ?",
        (round_id,),
    )
    return None


def record_approval(
    conn: sqlite3.Connection,
    round_id: str,
    body: dict[str, Any],
) -> int | None:
    """Record an approve or reject decision and apply an approved proposal."""
    row = round_row(conn, round_id)
    require_open(row)
    if row["proposal"] is None:
        raise HTTPException(409, f"Round {round_id} has no waiting proposal.")
    stored = json.loads(row["proposal"])
    if stored["kind"] != body["proposal_kind"]:
        raise HTTPException(409, f"No {body['proposal_kind']} proposal is waiting.")
    created_version: int | None = None
    if body["decision"] == "approve":
        created_version = approve_proposal(
            conn,
            round_id,
            stored["kind"],
            stored["args"],
            body["handler_name"],
        )
    else:
        conn.execute(
            "UPDATE rounds SET stage = 'improver_working' WHERE round_id = ?",
            (round_id,),
        )
    conn.execute(
        "INSERT INTO round_approvals"
        " (round_id, proposal_kind, decision, handler_id, handler_name, reason)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            round_id,
            body["proposal_kind"],
            body["decision"],
            body["handler_id"],
            body["handler_name"],
            body["reason"],
        ),
    )
    conn.execute("UPDATE rounds SET proposal = NULL WHERE round_id = ?", (round_id,))
    return created_version


def record_verdict(
    conn: sqlite3.Connection,
    round_id: str,
    tried_version: int,
    evaluations_stopped: bool,
    unaffordable: bool,
) -> None:
    """Keep or roll back a tried version using the round's saved settings."""
    row = round_row(conn, round_id)
    require_open(row)
    snapshot = improvement.round_settings(row)
    current_version = int(versions.current(conn)["version"])
    before = improvement.version_scores(conn, current_version, "held_out")
    after = improvement.version_scores(conn, tried_version, "held_out")
    if evaluations_stopped:
        kept, why = False, "the evaluations were stopped"
    elif unaffordable:
        kept, why = False, "the round could not afford the evaluations"
    else:
        kept, why = improvement.keep_or_roll_back(after, before, snapshot)
    if kept:
        versions.make_current(conn, tried_version)
    conn.execute(
        "UPDATE rounds SET tried_version = ?, held_out_before = ?,"
        " held_out_after = ?, verdict = ?, why = ?, stage = 'verdict'"
        " WHERE round_id = ?",
        (
            tried_version,
            json.dumps(before),
            json.dumps(after),
            "kept" if kept else "rolled_back",
            why,
            round_id,
        ),
    )
    improvement.refresh_round_cost(conn, round_id)


def record_improver_call(
    conn: sqlite3.Connection,
    round_id: str,
    call: dict[str, Any],
) -> None:
    """Record one improver model reply's tokens and cost against its round."""
    row = round_row(conn, round_id)
    require_open(row)
    conn.execute(
        "INSERT INTO improver_calls"
        " (round_id, model, prompt_tokens, completion_tokens, total_tokens, cost)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            round_id,
            call["model"],
            call["prompt_tokens"],
            call["completion_tokens"],
            call["total_tokens"],
            call["cost"],
        ),
    )
    improvement.refresh_round_cost(conn, round_id)


def finish_round(conn: sqlite3.Connection, round_id: str, status: str) -> None:
    """Mark a round finished or stopped and record its end time."""
    row = round_row(conn, round_id)
    if row["status"] == "stopped":
        raise HTTPException(409, f"Round {round_id} is stopped.")
    final = "finished" if status == "finished" else "stopped"
    stage = "finished" if final == "finished" else "stopped"
    conn.execute(
        "UPDATE rounds SET status = ?, stage = ?, finished_at = CURRENT_TIMESTAMP,"
        " proposal = NULL WHERE round_id = ?",
        (final, stage, round_id),
    )
    improvement.refresh_round_cost(conn, round_id)


def stop_round(conn: sqlite3.Connection, round_id: str) -> None:
    """Stop an open round in the backend."""
    row = round_row(conn, round_id)
    require_open(row)
    conn.execute(
        "UPDATE rounds SET status = 'stopped', stage = 'stopped',"
        " finished_at = CURRENT_TIMESTAMP, proposal = NULL WHERE round_id = ?",
        (round_id,),
    )
    improvement.refresh_round_cost(conn, round_id)


def stop_active_rounds(conn: sqlite3.Connection) -> list[str]:
    """Stop rounds that were mid-work, keeping waiting proposals open."""
    rows = conn.execute(
        "SELECT round_id FROM rounds WHERE status = 'open'"
        " AND stage NOT IN ('change_waiting', 'recipe_waiting')"
    ).fetchall()
    ids = [row["round_id"] for row in rows]
    for round_id in ids:
        conn.execute(
            "UPDATE rounds SET status = 'stopped', stage = 'stopped',"
            " finished_at = CURRENT_TIMESTAMP, proposal = NULL WHERE round_id = ?",
            (round_id,),
        )
        improvement.refresh_round_cost(conn, round_id)
    return ids


def evaluation_sources(conn: sqlite3.Connection, set_name: str) -> list[sqlite3.Row]:
    """Return the whole-set sources an evaluation copies."""
    if set_name == "evaluation":
        return conn.execute(
            "SELECT c.claim_id, c.policy_id, c.customer_id, c.data FROM claims c"
            " JOIN eval_decisions ed ON ed.set_name = 'evaluation'"
            " AND ed.claim_id = c.claim_id"
            " WHERE c.evaluation_id IS NULL ORDER BY c.claim_id"
        ).fetchall()
    return conn.execute(
        "SELECT h.claim_id, h.policy_id, h.customer_id, h.data FROM held_out_claims h"
        " JOIN eval_decisions ed ON ed.set_name = 'held_out'"
        " AND ed.claim_id = h.claim_id ORDER BY h.claim_id"
    ).fetchall()


def create_round_evaluation(
    conn: sqlite3.Connection,
    round_id: str,
    version: int,
    set_name: str,
) -> str:
    """Create a whole-set evaluation run for a round, refusing overspend."""
    row = round_row(conn, round_id)
    require_open(row)
    config = versions.row_for(conn, version)
    if config is None:
        raise HTTPException(404, f"No configuration version {version}")
    model, effort = settings.effective_model(
        config["model"], config["reasoning_effort"]
    )
    snapshot = improvement.round_settings(row)
    estimate = improvement.estimate_evaluation_cost(conn, row, set_name, model)
    remaining = float(snapshot["spending_limit"]) - improvement.round_cost(
        conn, round_id
    )
    if estimate > remaining:
        raise HTTPException(
            409,
            f"The evaluation could cost about ${estimate:.4f} and"
            f" ${max(remaining, 0.0):.4f} of the round's spending limit is left.",
        )
    run_id = f"RUN-{uuid.uuid4().hex[:8]}"
    n = int(snapshot["evaluation_concurrency"])
    conn.execute(
        "INSERT INTO runs"
        " (run_id, kind, n, set_name, tiny, model, reasoning_effort, status,"
        " version, round_id) VALUES (?, 'evaluation', ?, ?, 0, ?, ?, 'running',"
        " ?, ?)",
        (run_id, n, set_name, model, effort, version, round_id),
    )
    suffix = run_id.removeprefix("RUN-")
    for position, source in enumerate(evaluation_sources(conn, set_name)):
        copy_id = f"EVAL-{suffix}-{source['claim_id']}"
        data = json.loads(source["data"]) | {"claim_id": copy_id}
        conn.execute(
            "INSERT INTO claims"
            " (claim_id, policy_id, customer_id, status, attempts, data,"
            " original_claim_id, evaluation_id)"
            " VALUES (?, ?, ?, 'waiting', 0, ?, ?, ?)",
            (
                copy_id,
                source["policy_id"],
                source["customer_id"],
                json.dumps(data),
                source["claim_id"],
                run_id,
            ),
        )
        conn.execute(
            "INSERT INTO run_claims (run_id, claim_id, position) VALUES (?, ?, ?)",
            (run_id, copy_id, position),
        )
    return run_id


def claim_entry(row: sqlite3.Row) -> dict[str, Any]:
    """Build one evaluation-set claim in the improver's allowed view."""
    handler = {
        "decision": row["handler_decision"],
        "payout": float(row["handler_payout"]),
        "reason": row["handler_reason"],
        "reference": row["handler_reference"],
    }
    agent = {
        "decision": row["agent_decision"],
        "payout": float(row["agent_payout"] or 0.0),
        "reason": row["agent_reason"],
        "section": row["agent_section"],
    }
    grade = row["grade"]
    return {
        "claim_id": row["original_claim_id"],
        "summary": json.loads(row["data"])["summary"],
        "agent": agent,
        "handler": handler,
        "judge": {
            "grade": round(float(grade), 2) if grade is not None else None,
            "letter": row["letter"],
            "same_grounds": (
                row["same_grounds"] >= YES_AT
                if row["same_grounds"] is not None
                else None
            ),
            "same_section": (
                row["same_section"] >= YES_AT
                if row["same_section"] is not None
                else None
            ),
        },
        "right": scoring.is_right(
            scoring.answer_of(row["agent_decision"], row["agent_payout"]),
            scoring.answer_of(row["handler_decision"], row["handler_payout"]),
        ),
        "grade_value": float(grade) if grade is not None else -1.0,
    }


def evaluation_set_mistakes(
    conn: sqlite3.Connection, version: int
) -> dict[str, list[dict[str, Any]]]:
    """Return the wrong and five least-well-explained right claims, without ids."""
    latest = conn.execute(
        "SELECT run_id FROM runs WHERE kind = 'evaluation' AND version = ?"
        " AND set_name = 'evaluation' AND tiny = 0 AND status = 'finished'"
        " AND round_id IS NOT NULL ORDER BY rowid DESC LIMIT 1",
        (version,),
    ).fetchone()
    empty: dict[str, list[dict[str, Any]]] = {
        "wrong": [],
        "explained_least_well": [],
    }
    if latest is None:
        return empty
    rows = conn.execute(
        "SELECT c.original_claim_id, c.data,"
        " d.decision AS agent_decision, d.payout AS agent_payout,"
        " d.reason AS agent_reason, d.policy_section AS agent_section,"
        " ed.decision AS handler_decision, ed.payout AS handler_payout,"
        " ed.reason AS handler_reason, ed.reference AS handler_reference,"
        " j.grade, j.letter, j.same_grounds, j.same_section"
        " FROM run_claims rc"
        " JOIN claims c ON c.claim_id = rc.claim_id"
        " LEFT JOIN decisions d ON d.claim_id = c.claim_id"
        " JOIN eval_decisions ed ON ed.set_name = 'evaluation'"
        "   AND ed.claim_id = c.original_claim_id"
        " LEFT JOIN judgments j ON j.run_id = rc.run_id AND j.claim_id = c.claim_id"
        " WHERE rc.run_id = ? ORDER BY rc.position",
        (latest["run_id"],),
    ).fetchall()
    wrong: list[dict[str, Any]] = []
    right: list[tuple[float, dict[str, Any]]] = []
    for entry in [claim_entry(row) for row in rows]:
        output = {
            key: value
            for key, value in entry.items()
            if key not in ("right", "grade_value")
        }
        if entry["right"]:
            right.append((float(entry["grade_value"]), output))
        else:
            wrong.append(output)
    right.sort(key=lambda pair: pair[0])
    least = [entry for _, entry in right[:5]]
    return {"wrong": wrong, "explained_least_well": least}


def earlier_rounds(conn: sqlite3.Connection, round_id: str) -> list[dict[str, Any]]:
    """Return summaries of all rounds before this one."""
    rows = conn.execute(
        "SELECT * FROM rounds WHERE round_id != ? ORDER BY rowid", (round_id,)
    ).fetchall()
    summaries = []
    for row in rows:
        summaries.append(
            {
                "round_id": row["round_id"],
                "status": row["status"],
                "recipe_version": row["recipe_version"],
                "tried_version": row["tried_version"],
                "reason": row["reason"],
                "verdict": row["verdict"],
                "why": row["why"],
                "held_out_before": (
                    json.loads(row["held_out_before"])
                    if row["held_out_before"] is not None
                    else None
                ),
                "held_out_after": (
                    json.loads(row["held_out_after"])
                    if row["held_out_after"] is not None
                    else None
                ),
                "cost": improvement.round_cost(conn, row["round_id"]),
                "started_by": row["started_by"],
                "started_at": row["started_at"],
                "finished_at": row["finished_at"],
            }
        )
    return summaries


def improver_view(conn: sqlite3.Connection, round_id: str) -> dict[str, Any]:
    """Build everything the improver may read; held-out only as scores."""
    row = round_row(conn, round_id)
    snapshot = improvement.round_settings(row)
    current = versions.current(conn)
    config = versions.claim_configuration(current)
    return {
        "current_version": {"version": current["version"], **config},
        "scores": {
            "evaluation": improvement.version_scores(
                conn, current["version"], "evaluation"
            ),
            "held_out": improvement.version_scores(
                conn, current["version"], "held_out"
            ),
        },
        "evaluation_set": evaluation_set_mistakes(conn, current["version"]),
        "earlier_rounds": earlier_rounds(conn, round_id),
        "objectives_on_the_held_out_set": snapshot["objectives"],
        "noise": snapshot["noise"],
        "tolerance": snapshot["tolerance"],
        "rule": improvement.RULE,
        "budget_left": round(
            float(snapshot["spending_limit"]) - improvement.round_cost(conn, round_id),
            4,
        ),
        "models_allowed": settings.allowed_models(),
    }
