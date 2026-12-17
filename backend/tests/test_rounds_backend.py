import json
import sqlite3
from typing import Any

import pytest
from fastapi import HTTPException

from backend import agent_service, db, improvement, rounds, seed


def connect() -> sqlite3.Connection:
    conn = db.connect()
    conn.row_factory = sqlite3.Row
    return conn


def handler_rows(
    conn: sqlite3.Connection, set_name: str, count: int
) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM eval_decisions WHERE set_name = ? ORDER BY claim_id LIMIT ?",
        (set_name, count),
    ).fetchall()


def add_eval_run(conn: sqlite3.Connection, run_id: str, **options: Any) -> str:
    version: int = options.get("version", 1)
    set_name: str = options.get("set_name", "held_out")
    tiny: int = options.get("tiny", 0)
    round_id: str | None = options.get("round_id", "RND-test")
    status: str = options.get("status", "finished")
    entries: list[tuple[bool, float | None]] = options.get("entries", [(True, 2.0)])
    cost_per_claim: float = options.get("cost_per_claim", 0.01)
    seconds_per_claim: float = options.get("seconds_per_claim", 4.0)
    judge_cost: float = options.get("judge_cost", 0.0)
    handlers = handler_rows(conn, set_name, len(entries))
    conn.execute(
        "INSERT INTO runs (run_id, kind, n, set_name, tiny, model,"
        " reasoning_effort, status, version, round_id, judge_cost)"
        " VALUES (?, 'evaluation', ?, ?, ?, 'openai/gpt-6-luna', 'low', ?, ?, ?, ?)",
        (run_id, len(entries), set_name, tiny, status, version, round_id, judge_cost),
    )
    for index, ((right, grade), handler) in enumerate(
        zip(entries, handlers, strict=True)
    ):
        copy_id = f"EVAL-{run_id}-{index}"
        conn.execute(
            "INSERT INTO claims (claim_id, policy_id, customer_id, status, attempts,"
            " data, original_claim_id, evaluation_id)"
            " VALUES (?, 'POL-2001', 'CUS-3001', 'decided', 0, ?, ?, ?)",
            (
                copy_id,
                json.dumps({"claim_id": copy_id, "summary": f"Claim {index}"}),
                handler["claim_id"],
                run_id,
            ),
        )
        conn.execute(
            "INSERT INTO run_claims (run_id, claim_id, position) VALUES (?, ?, ?)",
            (run_id, copy_id, index),
        )
        if right:
            decision, payout = handler["decision"], handler["payout"]
        else:
            decision = "refer" if handler["decision"] != "refer" else "decline"
            payout = 0.0
        conn.execute(
            "INSERT INTO decisions (claim_id, decision, payout, reason,"
            " policy_section, needs_signoff, approval_limit)"
            " VALUES (?, ?, ?, 'Agent reason.', 'Section 3, Trip Delay', 0, 1000)",
            (copy_id, decision, payout),
        )
        letter = (
            ["F", "C", "B", "A"][min(3, int(round(grade)))]
            if grade is not None
            else None
        )
        conn.execute(
            "INSERT INTO judgments (run_id, claim_id, grade, letter, same_grounds,"
            " same_section, graded, judge_cost)"
            " VALUES (?, ?, ?, ?, 0.8, 0.2, ?, 0)",
            (run_id, copy_id, grade, letter, int(grade is not None)),
        )
        conn.execute(
            "INSERT INTO model_calls (claim_id, run_id, model, prompt_tokens,"
            " completion_tokens, total_tokens, cost)"
            " VALUES (?, ?, 'openai/gpt-6-luna', 10, 2, 12, ?)",
            (copy_id, run_id, cost_per_claim),
        )
        conn.execute(
            "INSERT INTO claim_work (claim_id, run_id, seconds) VALUES (?, ?, ?)",
            (copy_id, run_id, seconds_per_claim),
        )
    return run_id


def create_round(client, started_by: str = "Dana Whitfield") -> dict[str, Any]:
    response = client.post(
        "/api/rounds/service",
        json={"thread_id": "thread-test", "started_by": started_by},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_recipe_version_1_and_config_version_1_seed_from_files(client):
    recipes = client.get("/api/recipes").json()
    assert len(recipes) == 1
    assert recipes[0]["version"] == 1
    assert recipes[0]["recipe"] == (db.INSTRUCTIONS / "recipe.md").read_text(
        encoding="utf-8"
    )
    assert "read_results" in recipes[0]["recipe"]
    assert "propose_recipe" in recipes[0]["recipe"]
    assert recipes[0]["diff"] == []
    config = client.get("/api/config/current").json()
    assert config["version"] == 1
    assert config["model"] == "openai/gpt-6-luna"
    assert config["reasoning_effort"] == "low"


def test_round_start_snapshots_settings_and_keeps_them_when_settings_change(
    client, sign_in
):
    created = create_round(client)
    assert created["status"] == "open"
    assert created["stage"] == "first_evaluations"
    assert created["recipe_version"] == 1
    assert created["settings"]["evaluation_concurrency"] == 25
    assert created["settings"]["objectives"] == {"accuracy": 0.6, "grade": 1.0}
    assert created["settings"]["approval_limit"] == 1000.0
    assert created["first_evaluations_needed"] == 3
    assert created["first_evaluations_done"] == 0
    assert created["first_evaluations_remaining"] == [
        "evaluation",
        "held_out",
        "held_out",
    ]
    assert created["current_version"] == 1
    assert [m["model"] for m in created["models_allowed"]] == [
        "openai/gpt-6-luna",
        "google/gemini-3.5-flash-lite",
        "deepseek/deepseek-v4.1-flash",
    ]

    sign_in()
    assert (
        client.post("/api/settings/spending_limit", json={"value": 0.75}).status_code
        == 200
    )
    later = client.get(f"/api/rounds/{created['round_id']}").json()
    assert later["settings"]["spending_limit"] == 0.5
    conn = connect()
    try:
        stored = conn.execute(
            "SELECT settings FROM rounds WHERE round_id = ?",
            (created["round_id"],),
        ).fetchone()
        assert json.loads(stored["settings"])["spending_limit"] == 0.5
    finally:
        conn.close()


def test_missing_initial_evaluations_counts_only_whole_set_round_runs(client):
    conn = connect()
    try:
        assert rounds.missing_initial_evaluations(conn, 1) == [
            "evaluation",
            "held_out",
            "held_out",
        ]
        with db.immediate(conn):
            add_eval_run(conn, "RUN-init-eval", set_name="evaluation")
            add_eval_run(conn, "RUN-init-held", set_name="held_out")
            add_eval_run(conn, "RUN-tiny", set_name="held_out", tiny=1)
            add_eval_run(conn, "RUN-other", set_name="held_out", round_id=None)
            add_eval_run(conn, "RUN-stopped", set_name="held_out", status="stopped")
        assert rounds.missing_initial_evaluations(conn, 1) == ["held_out"]
        with db.immediate(conn):
            add_eval_run(conn, "RUN-init-held2", set_name="held_out")
        assert rounds.missing_initial_evaluations(conn, 1) == []
        created = create_round(client)
        assert created["first_evaluations_remaining"] == []
        assert created["first_evaluations_done"] == 3
        assert created["stage"] == "improver_working"
    finally:
        conn.close()


def test_version_scores_average_only_finished_whole_set_round_evaluations(client):
    conn = connect()
    try:
        with db.immediate(conn):
            add_eval_run(
                conn,
                "RUN-v1-a",
                version=1,
                round_id="RND-a",
                entries=[(True, 2.0), (True, 2.0)],
                cost_per_claim=0.01,
                seconds_per_claim=4.0,
            )
            add_eval_run(
                conn,
                "RUN-v1-b",
                version=1,
                round_id="RND-b",
                entries=[(True, 1.0)],
                cost_per_claim=0.03,
                seconds_per_claim=6.0,
            )
            add_eval_run(conn, "RUN-tiny-ignored", version=1, tiny=1)
            add_eval_run(conn, "RUN-plain-ignored", version=1, round_id=None)
            add_eval_run(conn, "RUN-stopped-ignored", version=1, status="stopped")
            add_eval_run(conn, "RUN-v2-ignored", version=2)
        scores = improvement.version_scores(conn, 1, "held_out")
        assert scores is not None
        assert scores["accuracy"] == pytest.approx(1.0)
        assert scores["grade"] == pytest.approx(1.5)
        assert scores["cost_per_claim"] == pytest.approx(0.02)
        assert scores["seconds_per_claim"] == pytest.approx(5.0)
        assert improvement.version_scores(conn, 1, "evaluation") is None
    finally:
        conn.close()


def test_round_handlers_require_sign_in_and_authority(client, sign_in):
    for method, path, body in [
        ("POST", "/api/rounds", None),
        ("POST", "/api/rounds/RND-x/stop", None),
        (
            "POST",
            "/api/rounds/RND-x/decisions",
            {"kind": "change", "decision": "approve", "reason": ""},
        ),
    ]:
        response = client.request(method, path, json=body)
        assert response.status_code == 401, path

    sign_in("marcus.oyelaran@undercover.example")
    for method, path, body in [
        ("POST", "/api/rounds", None),
        ("POST", "/api/rounds/RND-x/stop", None),
        (
            "POST",
            "/api/rounds/RND-x/decisions",
            {"kind": "change", "decision": "approve", "reason": ""},
        ),
    ]:
        response = client.request(method, path, json=body)
        assert response.status_code == 403, path
        assert "Marcus Oyelaran" in response.json()["detail"]
    assert client.get("/api/rounds").json() == []


def test_open_round_blocks_another_round_start(client, sign_in):
    created = create_round(client)
    sign_in()
    response = client.post("/api/rounds")
    assert response.status_code == 409
    assert created["round_id"] in response.json()["detail"]


def test_proposal_nothing_changes_until_approved_and_versions_and_diffs(client):
    created = create_round(client)
    round_id = created["round_id"]
    proposal = {
        "instructions": "Line one.\nNew rule for delays.",
        "model": "google/gemini-3.5-flash-lite",
        "reasoning_effort": "minimal",
        "reason": "A clearer cheaper prompt.",
    }
    saved = client.post(
        f"/api/rounds/service/{round_id}/proposal",
        json={
            "proposal_kind": "change",
            "proposal": proposal,
            "stage": "change_waiting",
        },
    )
    assert saved.status_code == 200
    view = saved.json()
    assert view["stage"] == "change_waiting"
    assert view["proposal"]["kind"] == "change"
    assert "+New rule for delays." in view["proposal"]["instructions_diff"]
    assert view["proposal"]["model_before"] == "openai/gpt-6-luna"
    assert view["proposal"]["model_after"] == "google/gemini-3.5-flash-lite"
    assert view["proposal"]["reasoning_effort_before"] == "low"
    assert view["proposal"]["reasoning_effort_after"] == "minimal"
    assert view["reason"] == "A clearer cheaper prompt."
    assert len(client.get("/api/config/versions").json()) == 1
    assert client.get("/api/settings").json()["approval_limit"] == 1000.0

    approved = client.post(
        f"/api/rounds/service/{round_id}/approval",
        json={
            "proposal_kind": "change",
            "decision": "approve",
            "handler_id": "HND-01",
            "handler_name": "Dana Whitfield",
            "reason": "",
        },
    )
    assert approved.status_code == 200, approved.text
    after = approved.json()
    assert after["tried_version"] == 2
    assert after["stage"] == "evaluations"
    assert after["proposal"] is None
    assert after["approvals"][0]["decision"] == "approve"
    assert after["approvals"][0]["handler_name"] == "Dana Whitfield"
    versions_list = client.get("/api/config/versions").json()
    assert [v["version"] for v in versions_list] == [2, 1]
    version2 = versions_list[0]
    assert version2["model"] == "google/gemini-3.5-flash-lite"
    assert version2["reasoning_effort"] == "minimal"
    assert version2["approved_by"] == "Dana Whitfield"
    assert version2["proposed_by"] == "Improver"
    assert version2["current"] is False
    assert version2["reason"] == "A clearer cheaper prompt."
    assert "+New rule for delays." in version2["diff"]["instructions"]


def test_recipe_proposal_approval_rejection_and_another_proposal(client):
    created = create_round(client)
    round_id = created["round_id"]
    proposal = {
        "instructions": "A change.",
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "reason": "A reason.",
    }
    recipe_saved = client.post(
        f"/api/rounds/service/{round_id}/proposal",
        json={
            "proposal_kind": "recipe",
            "proposal": {"recipe": "A new recipe.", "reason": "Better recipe."},
            "stage": "recipe_waiting",
        },
    )
    assert recipe_saved.status_code == 200
    recipe_view = recipe_saved.json()["proposal"]
    assert recipe_view["kind"] == "recipe"
    assert "+A new recipe." in recipe_view["instructions_diff"]
    assert recipe_view["recipe"] == "A new recipe."
    approved_recipe = client.post(
        f"/api/rounds/service/{round_id}/approval",
        json={
            "proposal_kind": "recipe",
            "decision": "approve",
            "handler_id": "HND-01",
            "handler_name": "Dana Whitfield",
            "reason": "",
        },
    )
    assert approved_recipe.status_code == 200
    recipes = client.get("/api/recipes").json()
    assert [r["version"] for r in recipes] == [2, 1]
    assert recipes[0]["recipe"] == "A new recipe."
    assert recipes[0]["approved_by"] == "Dana Whitfield"
    assert "+A new recipe." in recipes[0]["diff"]

    client.post(
        f"/api/rounds/service/{round_id}/proposal",
        json={
            "proposal_kind": "change",
            "proposal": proposal | {"instructions": "Rejected change."},
            "stage": "change_waiting",
        },
    )
    rejected = client.post(
        f"/api/rounds/service/{round_id}/approval",
        json={
            "proposal_kind": "change",
            "decision": "reject",
            "handler_id": "HND-01",
            "handler_name": "Dana Whitfield",
            "reason": "Not clear enough.",
        },
    )
    assert rejected.status_code == 200
    assert rejected.json()["proposal"] is None
    assert rejected.json()["approvals"][-1]["decision"] == "reject"
    assert rejected.json()["approvals"][-1]["reason"] == "Not clear enough."
    assert len(client.get("/api/config/versions").json()) == 1

    again = client.post(
        f"/api/rounds/service/{round_id}/proposal",
        json={
            "proposal_kind": "change",
            "proposal": proposal | {"instructions": "Another change."},
            "stage": "change_waiting",
        },
    )
    assert again.status_code == 200
    assert again.json()["proposal"]["kind"] == "change"


def test_stopping_a_round_marks_it_stopped_and_refuses_further_records(client, sign_in):
    created = create_round(client)
    round_id = created["round_id"]
    sign_in()
    stopped = client.post(f"/api/rounds/{round_id}/stop")
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["status"] == "stopped"
    assert stopped.json()["stage"] == "stopped"
    assert stopped.json()["finished_at"]
    assert seeded_round_exists(round_id)
    calls = [
        (
            "progress",
            {"stage": "verdict", "first_evaluations_done": 3, "evaluations_done": 3},
        ),
        (
            "proposal",
            {
                "proposal_kind": "change",
                "proposal": {
                    "instructions": "x",
                    "model": "openai/gpt-6-luna",
                    "reasoning_effort": "low",
                    "reason": "r",
                },
                "stage": "change_waiting",
            },
        ),
        (
            "approval",
            {
                "proposal_kind": "change",
                "decision": "approve",
                "handler_id": "HND-01",
                "handler_name": "Dana Whitfield",
                "reason": "",
            },
        ),
        (
            "verdict",
            {"tried_version": 2, "evaluations_stopped": False, "unaffordable": False},
        ),
        ("finish", {"status": "finished"}),
        (
            "improver-calls",
            {
                "model": "openai/gpt-6-luna",
                "prompt_tokens": 1,
                "completion_tokens": 1,
                "total_tokens": 2,
                "cost": 0.01,
            },
        ),
        ("evaluations", {"version": 1, "set_name": "evaluation"}),
    ]
    for suffix, body in calls:
        response = client.post(f"/api/rounds/service/{round_id}/{suffix}", json=body)
        assert response.status_code == 409, (suffix, response.text)
        assert "stopped" in response.json()["detail"]
    conn = connect()
    try:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM improver_calls WHERE round_id = ?", (round_id,)
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM round_approvals WHERE round_id = ?", (round_id,)
            ).fetchone()[0]
            == 0
        )
    finally:
        conn.close()
    assert client.post(f"/api/rounds/{round_id}/stop").status_code == 409


def test_handler_routes_pass_the_signed_in_handler_to_the_service(
    client, sign_in, monkeypatch
):
    captured = []

    def start_round(handler):
        captured.append(("start", handler["handler_id"], handler["name"]))
        return {"round_id": "RND-remote"}

    monkeypatch.setattr(agent_service, "start_round", start_round)
    sign_in()
    started = client.post("/api/rounds")
    assert started.status_code == 202
    assert started.json() == {"round_id": "RND-remote"}
    assert captured == [("start", "HND-01", "Dana Whitfield")]
    assert client.get("/api/rounds").json() == []

    created = create_round(client)
    round_id = created["round_id"]
    client.post(
        f"/api/rounds/service/{round_id}/proposal",
        json={
            "proposal_kind": "change",
            "proposal": {
                "instructions": "A rule.",
                "model": "openai/gpt-6-luna",
                "reasoning_effort": "low",
                "reason": "Reason.",
            },
            "stage": "change_waiting",
        },
    )

    def decide_proposal(round_id_arg, kind, decision, reason, handler):
        captured.append(
            (
                "decide",
                round_id_arg,
                kind,
                decision,
                reason,
                handler["handler_id"],
            )
        )
        return {"round_id": round_id_arg}

    monkeypatch.setattr(agent_service, "decide_proposal", decide_proposal)
    response = client.post(
        f"/api/rounds/{round_id}/decisions",
        json={"kind": "change", "decision": "reject", "reason": "Not it."},
    )
    assert response.status_code == 202
    assert captured[-1] == (
        "decide",
        round_id,
        "change",
        "reject",
        "Not it.",
        "HND-01",
    )
    assert client.get(f"/api/rounds/{round_id}").json()["approvals"] == []


def test_handler_stop_propagates_service_refusal_with_nothing_recorded(
    client, sign_in, monkeypatch
):
    created = create_round(client)
    round_id = created["round_id"]
    sign_in()

    def refuse(_round_id):
        raise HTTPException(409, "Dispatch RUN-1 is already running.")

    monkeypatch.setattr(agent_service, "stop_round", refuse)
    refused = client.post(f"/api/rounds/{round_id}/stop")
    assert refused.status_code == 409
    assert refused.json()["detail"] == "Dispatch RUN-1 is already running."
    assert client.get(f"/api/rounds/{round_id}").json()["status"] == "open"


def seeded_round_exists(round_id: str) -> bool:
    conn = connect()
    try:
        return (
            conn.execute(
                "SELECT COUNT(*) FROM rounds WHERE round_id = ?", (round_id,)
            ).fetchone()[0]
            == 1
        )
    finally:
        conn.close()


def test_stop_active_rounds_keeps_waiting_proposals_open(client):
    waiting = create_round(client)
    client.post(
        f"/api/rounds/service/{waiting['round_id']}/proposal",
        json={
            "proposal_kind": "change",
            "proposal": {
                "instructions": "x",
                "model": "openai/gpt-6-luna",
                "reasoning_effort": "low",
                "reason": "r",
            },
            "stage": "change_waiting",
        },
    )
    conn = connect()
    try:
        with db.immediate(conn):
            conn.execute(
                "INSERT INTO rounds (round_id, recipe_version, settings, stage,"
                " status, thread_id, started_by) VALUES"
                " ('RND-active', 1, '{}', 'improver_working', 'open', 't-a', 'Dana')"
            )
    finally:
        conn.close()
    stopped = client.post("/api/rounds/service/stop-active").json()
    assert [round_item["round_id"] for round_item in stopped] == ["RND-active"]
    conn = connect()
    try:
        statuses = {
            row["round_id"]: row["status"]
            for row in conn.execute("SELECT round_id, status FROM rounds").fetchall()
        }
    finally:
        conn.close()
    assert statuses["RND-active"] == "stopped"
    assert statuses[waiting["round_id"]] == "open"


def test_verdict_keeps_or_rolls_back_and_stopping_after_verdict_keeps_it(
    client, sign_in
):
    conn = connect()
    try:
        with db.immediate(conn):
            add_eval_run(
                conn,
                "RUN-base-eval",
                version=1,
                set_name="evaluation",
                entries=[(True, 1.5)],
            )
            add_eval_run(
                conn,
                "RUN-base-h1",
                version=1,
                round_id=None,
                entries=[(True, 1.5)],
                cost_per_claim=0.01,
                seconds_per_claim=10.0,
            )
            add_eval_run(
                conn,
                "RUN-base-h2",
                version=1,
                round_id=None,
                entries=[(True, 1.5)],
                cost_per_claim=0.01,
                seconds_per_claim=10.0,
            )
        # Baseline held-out runs must be round runs to count; set their round ids.
        with db.immediate(conn):
            add_eval_run(
                conn,
                "RUN-base-h3",
                version=1,
                round_id="RND-base",
                entries=[(True, 1.5)],
                cost_per_claim=0.01,
                seconds_per_claim=10.0,
            )
            add_eval_run(
                conn,
                "RUN-base-h4",
                version=1,
                round_id="RND-base",
                entries=[(True, 1.5)],
                cost_per_claim=0.01,
                seconds_per_claim=10.0,
            )
        # Mark baseline runs as belonging to a closed round.
        with db.immediate(conn):
            conn.execute(
                "INSERT INTO rounds (round_id, recipe_version, settings, stage,"
                " status, thread_id, started_by) VALUES"
                " ('RND-base', 1, '{}', 'finished', 'finished', 't-b', 'Dana')"
            )
            conn.execute(
                "UPDATE runs SET round_id = 'RND-base' WHERE run_id LIKE 'RUN-base-h%'"
            )
            # Old accuracy was not set by the helper default (accuracy is 1.0);
            # add two wrong claims so old accuracy is lower.
        created = create_round(client)
        round_id = created["round_id"]
    finally:
        conn.close()

    proposal = {
        "instructions": "Better rules.",
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "reason": "Improve accuracy.",
    }
    client.post(
        f"/api/rounds/service/{round_id}/proposal",
        json={
            "proposal_kind": "change",
            "proposal": proposal,
            "stage": "change_waiting",
        },
    )
    approved = client.post(
        f"/api/rounds/service/{round_id}/approval",
        json={
            "proposal_kind": "change",
            "decision": "approve",
            "handler_id": "HND-01",
            "handler_name": "Dana Whitfield",
            "reason": "",
        },
    ).json()
    assert approved["tried_version"] == 2
    conn = connect()
    try:
        with db.immediate(conn):
            add_eval_run(
                conn,
                "RUN-v2-h1",
                version=2,
                round_id=round_id,
                entries=[(True, 2.0)],
                cost_per_claim=0.01,
                seconds_per_claim=10.0,
            )
            add_eval_run(
                conn,
                "RUN-v2-h2",
                version=2,
                round_id=round_id,
                entries=[(True, 2.0)],
                cost_per_claim=0.01,
                seconds_per_claim=10.0,
            )
    finally:
        conn.close()
    verdict = client.post(
        f"/api/rounds/service/{round_id}/verdict",
        json={"tried_version": 2, "evaluations_stopped": False, "unaffordable": False},
    ).json()
    assert verdict["verdict"] == "kept"
    assert verdict["why"] == "grade improved"
    assert verdict["held_out_after"]["grade"] == pytest.approx(2.0)
    assert verdict["current_version"] == 2
    sign_in()
    stopped = client.post(f"/api/rounds/{round_id}/stop").json()
    assert stopped["status"] == "stopped"
    assert stopped["verdict"] == "kept"
    assert client.get("/api/config/current").json()["version"] == 2


def test_stopped_or_unaffordable_evaluations_roll_back(client):
    created = create_round(client)
    round_id = created["round_id"]
    proposal = {
        "instructions": "A risky change.",
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "reason": "Try it.",
    }
    client.post(
        f"/api/rounds/service/{round_id}/proposal",
        json={
            "proposal_kind": "change",
            "proposal": proposal,
            "stage": "change_waiting",
        },
    )
    client.post(
        f"/api/rounds/service/{round_id}/approval",
        json={
            "proposal_kind": "change",
            "decision": "approve",
            "handler_id": "HND-01",
            "handler_name": "Dana Whitfield",
            "reason": "",
        },
    )
    for field, why in (
        ("evaluations_stopped", "the evaluations were stopped"),
        ("unaffordable", "the round could not afford the evaluations"),
    ):
        body = {
            "tried_version": 2,
            "evaluations_stopped": field == "evaluations_stopped",
            "unaffordable": field == "unaffordable",
        }
        verdict = client.post(f"/api/rounds/service/{round_id}/verdict", json=body)
        assert verdict.status_code == 200
        assert verdict.json()["verdict"] == "rolled_back"
        assert verdict.json()["why"] == why
        assert client.get("/api/config/current").json()["version"] == 1
        # Reset the waiting proposal to test the other refusal kind.
        conn = connect()
        try:
            with db.immediate(conn):
                conn.execute(
                    "UPDATE rounds SET proposal = ?, stage = 'improver_working'"
                    " WHERE round_id = ?",
                    (
                        json.dumps({"kind": "change", "args": proposal}),
                        round_id,
                    ),
                )
        finally:
            conn.close()


def test_evaluation_is_refused_over_the_remaining_limit_and_stops_when_spent(
    client,
):
    created = create_round(client)
    round_id = created["round_id"]
    conn = connect()
    try:
        with db.immediate(conn):
            # A seen cost per claim of $1 for the current model.
            add_eval_run(
                conn,
                "RUN-expensive",
                version=1,
                round_id="RND-old",
                status="finished",
                entries=[(True, 2.0)],
                cost_per_claim=1.0,
            )
            settings_row = conn.execute(
                "SELECT settings FROM rounds WHERE round_id = ?", (round_id,)
            ).fetchone()
            snapshot = json.loads(settings_row["settings"])
            snapshot["spending_limit"] = 5.0
            conn.execute(
                "UPDATE rounds SET settings = ? WHERE round_id = ?",
                (json.dumps(snapshot), round_id),
            )
    finally:
        conn.close()
    refused = client.post(
        f"/api/rounds/service/{round_id}/evaluations",
        json={"version": 1, "set_name": "evaluation"},
    )
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert "could cost about $25.0000" in detail
    assert "spending limit is left" in detail

    # Raise the round's snapshot slightly so one evaluation fits, then spend it.
    conn = connect()
    try:
        with db.immediate(conn):
            snapshot["spending_limit"] = 30.0
            conn.execute(
                "UPDATE rounds SET settings = ? WHERE round_id = ?",
                (json.dumps(snapshot), round_id),
            )
    finally:
        conn.close()
    run = client.post(
        f"/api/rounds/service/{round_id}/evaluations",
        json={"version": 1, "set_name": "evaluation"},
    )
    assert run.status_code == 200, run.text
    run_id = run.json()["run_id"]
    assert run.json()["n"] == 25
    assert run.json()["round_id"] == round_id
    copies = run.json()["claim_ids"]
    first, second = copies[0], copies[1]
    assert client.post(f"/api/claims/{first}/start").status_code == 200
    client.post(
        f"/api/claims/{first}/decision",
        json={
            "decision": "decline",
            "payout": 0,
            "reason": "Not covered.",
            "policy_section": "Section 4, General Exclusions",
        },
    )
    assert (
        client.post(
            f"/api/claims/{first}/model-calls",
            json={
                "run_id": run_id,
                "model": "openai/gpt-6-luna",
                "prompt_tokens": 10,
                "completion_tokens": 2,
                "total_tokens": 12,
                "cost": 35.0,
            },
        ).status_code
        == 200
    )
    cost_conn = connect()
    try:
        assert improvement.round_cost(cost_conn, round_id) == pytest.approx(35.0)
    finally:
        cost_conn.close()
    after = client.post(f"/api/claims/{second}/start")
    assert after.status_code == 409
    assert after.json()["detail"] == "The round's spending limit is spent."
    saved_run = client.get(f"/api/runs/{run_id}").json()
    assert saved_run["status"] == "stopped"


def test_improver_view_has_evaluation_set_answers_but_held_out_only_scores(
    client,
):
    created = create_round(client)
    round_id = created["round_id"]
    conn = connect()
    try:
        entries = [(False, 1.0)] * 3 + [
            (True, 0.25),
            (True, 0.5),
            (True, 1.0),
            (True, 1.5),
            (True, 2.0),
            (True, 2.5),
            (True, 3.0),
        ]
        with db.immediate(conn):
            add_eval_run(
                conn,
                "RUN-view-eval",
                version=1,
                set_name="evaluation",
                round_id="RND-view",
                entries=entries,
            )
            add_eval_run(
                conn,
                "RUN-view-held",
                version=1,
                set_name="held_out",
                round_id="RND-view",
                entries=[(True, 2.0)],
                judge_cost=0.01,
            )
        with db.immediate(conn):
            conn.execute(
                "INSERT INTO rounds (round_id, recipe_version, settings, stage,"
                " status, thread_id, started_by, held_out_before, held_out_after,"
                " verdict, why) VALUES ('RND-past', 1, '{}', 'finished',"
                " 'finished', 't-p', 'Dana', '{\"accuracy\": 0.8}',"
                " '{\"accuracy\": 0.9}', 'kept', 'accuracy improved')"
            )
    finally:
        conn.close()

    view = client.get(f"/api/rounds/{round_id}/view").json()
    evaluation_set = view["evaluation_set"]
    assert len(evaluation_set["wrong"]) == 3
    assert len(evaluation_set["explained_least_well"]) == 5
    assert [
        entry["judge"]["grade"] for entry in evaluation_set["explained_least_well"]
    ] == [
        0.25,
        0.5,
        1.0,
        1.5,
        2.0,
    ]
    for entry in evaluation_set["wrong"] + evaluation_set["explained_least_well"]:
        assert entry["handler"]["reason"]
        assert entry["handler"]["reference"]
        assert entry["agent"]["reason"]
        assert "same_grounds" in entry["judge"]
        assert "same_section" in entry["judge"]
    assert view["current_version"]["version"] == 1
    assert "instructions" in view["current_version"]
    assert view["objectives_on_the_held_out_set"] == {"accuracy": 0.6, "grade": 1.0}
    assert view["models_allowed"]["openai/gpt-6-luna"]["reasoning_efforts"] == [
        "none",
        "low",
        "medium",
    ]
    assert view["rule"]
    assert view["scores"]["held_out"]["grade"] == pytest.approx(2.0)
    assert view["scores"]["evaluation"] is not None
    assert view["budget_left"] == pytest.approx(0.5)
    serialized = json.dumps(view)
    conn = connect()
    try:
        held_out_answers = conn.execute(
            "SELECT claim_id, reason, reference FROM eval_decisions"
            " WHERE set_name = 'held_out'"
        ).fetchall()
        evaluation_answers = conn.execute(
            "SELECT reason, reference FROM eval_decisions WHERE set_name = 'evaluation'"
        ).fetchall()
    finally:
        conn.close()
    evaluation_text = {
        value
        for row in evaluation_answers
        for value in (row["reason"], row["reference"])
    }
    for row in held_out_answers:
        assert row["claim_id"] not in serialized
        for value in (row["reason"], row["reference"]):
            if value not in evaluation_text:
                assert value not in serialized
    held_entries = view["scores"]["held_out"]
    assert all(
        value is None or isinstance(value, (int, float))
        for value in held_entries.values()
    )
    assert any(
        round_item["round_id"] == "RND-past" for round_item in view["earlier_rounds"]
    )


def test_improver_call_and_judge_cost_count_toward_round_cost(client):
    created = create_round(client)
    round_id = created["round_id"]
    response = client.post(
        f"/api/rounds/service/{round_id}/improver-calls",
        json={
            "model": "openai/gpt-6-luna",
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "total_tokens": 120,
            "cost": 0.0125,
        },
    )
    assert response.status_code == 200
    assert response.json()["cost"] == pytest.approx(0.0125)
    conn = connect()
    try:
        with db.immediate(conn):
            conn.execute(
                "INSERT INTO runs (run_id, kind, n, set_name, tiny, model,"
                " reasoning_effort, status, version, round_id, judge_cost)"
                " VALUES ('RUN-jc', 'evaluation', 1, 'evaluation', 0,"
                " 'openai/gpt-6-luna', 'low', 'finished', 1, ?, 0.0025)",
                (round_id,),
            )
            conn.execute(
                "INSERT INTO model_calls (claim_id, run_id, model, prompt_tokens,"
                " completion_tokens, total_tokens, cost)"
                " VALUES ('CLM-1001', 'RUN-jc', 'openai/gpt-6-luna', 1, 1, 2, 0.005)"
            )
        view = client.get(f"/api/rounds/{round_id}").json()
        assert view["cost"] == pytest.approx(0.02)
    finally:
        conn.close()


def test_reseed_restores_versions_and_empties_rounds(client):
    created = create_round(client)
    client.post(
        f"/api/rounds/service/{created['round_id']}/improver-calls",
        json={
            "model": "openai/gpt-6-luna",
            "prompt_tokens": 1,
            "completion_tokens": 1,
            "total_tokens": 2,
            "cost": 0.01,
        },
    )
    seed.run()
    assert client.get("/api/rounds").json() == []
    assert len(client.get("/api/config/versions").json()) == 1
    assert len(client.get("/api/recipes").json()) == 1
    assert client.get("/api/rounds/RND-none").status_code == 404
