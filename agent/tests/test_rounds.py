import contextvars
import json
import sqlite3
from contextlib import contextmanager
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

from agent import claim, dispatcher, improver, improver_client, main, service, tracing
from backend import db, improvement
from backend.main import app as backend_app


class ScriptedModel(GenericFakeChatModel):
    responder: Any = None
    seen: list[list[Any]] = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, *args, **kwargs):
        self.seen.append(list(messages))
        reply = self.responder(messages)
        if reply is None:
            reply = AIMessage(content="Done.")
        return ChatResult(generations=[ChatGeneration(message=reply)])


def tool_call(name: str, **args: Any) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": uuid4().hex}],
    )


def reply_with_usage(content: str, cost: float = 0.001) -> AIMessage:
    return AIMessage(
        content=content,
        response_metadata={
            "token_usage": {
                "prompt_tokens": 20,
                "completion_tokens": 5,
                "total_tokens": 25,
                "cost": cost,
            }
        },
    )


@pytest.fixture(autouse=True)
def backend(monkeypatch):
    monkeypatch.setattr(main, "backend", lambda: TestClient(backend_app))
    monkeypatch.setattr(service, "recover_with_retry", lambda: None)
    service._active_run["run_id"] = None
    service._active_run["label"] = None
    service._round_controls.clear()


def connect() -> sqlite3.Connection:
    return db.connect()


def add_eval_run(conn: sqlite3.Connection, run_id: str, **options: Any) -> None:
    version = options.get("version", 1)
    set_name = options.get("set_name", "held_out")
    round_id = options.get("round_id", "RND-base")
    cost_per_claim = options.get("cost_per_claim", 0.01)
    seconds_per_claim = options.get("seconds_per_claim", 10.0)
    grade = options.get("grade", 1.5)
    judge_cost = options.get("judge_cost", 0.0)
    handler = conn.execute(
        "SELECT * FROM eval_decisions WHERE set_name = ? ORDER BY claim_id LIMIT 1",
        (set_name,),
    ).fetchone()
    copy_id = f"EVAL-{run_id}"
    conn.execute(
        "INSERT INTO runs (run_id, kind, n, set_name, tiny, model,"
        " reasoning_effort, status, version, round_id, judge_cost)"
        " VALUES (?, 'evaluation', 1, ?, 0, 'openai/gpt-6-luna', 'low',"
        " 'finished', ?, ?, ?)",
        (run_id, set_name, version, round_id, judge_cost),
    )
    conn.execute(
        "INSERT INTO claims (claim_id, policy_id, customer_id, status, attempts,"
        " data, original_claim_id, evaluation_id)"
        " VALUES (?, 'POL-2001', 'CUS-3001', 'decided', 0, ?, ?, ?)",
        (
            copy_id,
            json.dumps({"claim_id": copy_id, "summary": "Baseline claim"}),
            handler["claim_id"],
            run_id,
        ),
    )
    conn.execute(
        "INSERT INTO run_claims (run_id, claim_id, position) VALUES (?, ?, 0)",
        (run_id, copy_id),
    )
    conn.execute(
        "INSERT INTO decisions (claim_id, decision, payout, reason, policy_section,"
        " needs_signoff, approval_limit)"
        " VALUES (?, ?, ?, 'Agent reason.', 'Section 3, Trip Delay', 0, 1000)",
        (copy_id, handler["decision"], handler["payout"]),
    )
    conn.execute(
        "INSERT INTO judgments (run_id, claim_id, grade, letter, same_grounds,"
        " same_section, graded, judge_cost)"
        " VALUES (?, ?, ?, 'B', 0.8, 0.2, 1, 0)",
        (run_id, copy_id, grade),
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


def add_baseline(
    *,
    evaluation: int = 1,
    heldout: int = 2,
    cost_per_claim: float = 0.01,
    grade: float = 1.5,
) -> None:
    conn = connect()
    try:
        with db.immediate(conn):
            for index in range(evaluation):
                add_eval_run(
                    conn,
                    f"RUN-base-eval-{index}",
                    version=1,
                    set_name="evaluation",
                    round_id="RND-base",
                    cost_per_claim=cost_per_claim,
                    grade=grade,
                )
            for index in range(heldout):
                add_eval_run(
                    conn,
                    f"RUN-base-held-{index}",
                    version=1,
                    set_name="held_out",
                    round_id="RND-base",
                    cost_per_claim=cost_per_claim,
                    grade=grade,
                )
    finally:
        conn.close()


def setup_model(monkeypatch, replies: list[AIMessage | None]):
    queue = list(replies)
    model = ScriptedModel(
        messages=iter([]), responder=lambda _: queue.pop(0) if queue else None
    )
    monkeypatch.setattr(improver, "improver_model", lambda control=None: model)
    return model


def start_round(service_client, handler_name: str = "Dana Whitfield") -> str:
    response = service_client.post(
        "/rounds", json={"handler_id": "HND-01", "handler_name": handler_name}
    )
    assert response.status_code == 202, response.text
    return str(response.json()["round_id"])


def decide(
    service_client,
    round_id: str,
    kind: str,
    decision: str,
    reason: str = "",
):
    return service_client.post(
        f"/rounds/{round_id}/decisions",
        json={
            "kind": kind,
            "decision": decision,
            "reason": reason,
            "handler_id": "HND-01",
            "handler_name": "Dana Whitfield",
        },
    )


def test_first_evaluations_run_all_three_and_count_within_the_round(
    client, monkeypatch
):
    ran: list[str] = []

    def fake_run(run_id, n, claim_ids, version, control):
        del n, claim_ids, version, control
        ran.append(run_id)
        improver_client.finish_run(run_id, "finished")
        return "finished"

    monkeypatch.setattr(service, "run_round_dispatcher", fake_run)
    setup_model(monkeypatch, [AIMessage(content="No proposal this round.")])
    with TestClient(service.app) as service_client:
        round_id = start_round(service_client)
    record = main.call("GET", f"/api/rounds/{round_id}")
    assert record["status"] == "finished"
    assert record["stage"] == "finished"
    assert record["tried_version"] is None
    assert record["first_evaluations_done"] == 3
    assert len(ran) == 3
    conn = connect()
    try:
        runs = conn.execute(
            "SELECT set_name, version, status FROM runs WHERE round_id = ?"
            " ORDER BY rowid",
            (round_id,),
        ).fetchall()
        assert [row["set_name"] for row in runs] == [
            "evaluation",
            "held_out",
            "held_out",
        ]
        assert all(row["version"] == 1 for row in runs)
        assert all(row["status"] == "finished" for row in runs)
        evaluation_scores = improvement.version_scores(conn, 1, "evaluation")
        held_scores = improvement.version_scores(conn, 1, "held_out")
        assert evaluation_scores is not None
        assert held_scores is not None
    finally:
        conn.close()
    assert service._active_run["run_id"] is None


def test_first_evaluations_run_only_the_missing_ones(client, monkeypatch):
    add_baseline(evaluation=1, heldout=1)
    monkeypatch.setattr(
        service,
        "run_round_dispatcher",
        lambda *args: improver_client.finish_run(args[0], "finished") or "finished",
    )
    setup_model(monkeypatch, [AIMessage(content="Done.")])
    with TestClient(service.app) as service_client:
        round_id = start_round(service_client)
    conn = connect()
    try:
        runs = conn.execute(
            "SELECT set_name, version FROM runs WHERE round_id = ? ORDER BY rowid",
            (round_id,),
        ).fetchall()
        assert [(row["set_name"], row["version"]) for row in runs] == [("held_out", 1)]
    finally:
        conn.close()
    record = main.call("GET", f"/api/rounds/{round_id}")
    assert record["first_evaluations_done"] == 3


def test_rejection_reason_reaches_improver_then_approval_and_recipe(
    client, monkeypatch
):
    add_baseline()
    change = {
        "instructions": "Add a rule for delays.",
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "reason": "Improve delays.",
    }
    model = setup_model(
        monkeypatch,
        [
            tool_call("propose_change", **change),
            tool_call(
                "propose_change",
                **(change | {"instructions": "Add a clearer rule for delays."}),
            ),
            tool_call(
                "propose_recipe",
                recipe="1. Read results and improve.",
                reason="This round showed delays need clearer rules.",
            ),
            AIMessage(content="All done."),
        ],
    )
    with TestClient(service.app) as service_client:
        round_id = start_round(service_client)
        waiting = main.call("GET", f"/api/rounds/{round_id}")
        assert waiting["stage"] == "change_waiting"
        assert waiting["proposal"]["kind"] == "change"
        assert waiting["current_version"] == 1
        assert len(main.call("GET", "/api/config/versions")) == 1
        assert service._active_run["run_id"] is None

        rejected = decide(
            service_client,
            round_id,
            "change",
            "reject",
            "Please make the rule general.",
        )
        assert rejected.status_code == 202, rejected.text
        after_reject = main.call("GET", f"/api/rounds/{round_id}")
        assert after_reject["stage"] == "change_waiting"
        assert after_reject["approvals"][0]["decision"] == "reject"
        assert after_reject["approvals"][0]["reason"] == "Please make the rule general."
        assert after_reject["proposal"]["instructions"] == (
            "Add a clearer rule for delays."
        )
        assert len(main.call("GET", "/api/config/versions")) == 1
        tool_messages = [
            message
            for seen in model.seen
            for message in seen
            if isinstance(message, ToolMessage)
        ]
        assert any(
            "Please make the rule general." in message.text for message in tool_messages
        )

        approved = decide(service_client, round_id, "change", "approve")
        assert approved.status_code == 202, approved.text
        after_approve = main.call("GET", f"/api/rounds/{round_id}")
        assert after_approve["tried_version"] == 2
        assert after_approve["stage"] == "recipe_waiting"
        assert after_approve["proposal"]["kind"] == "recipe"
        assert (
            "+1. Read results and improve."
            in (after_approve["proposal"]["instructions_diff"])
        )
        config_versions = main.call("GET", "/api/config/versions")
        assert [v["version"] for v in config_versions] == [2, 1]
        assert config_versions[0]["current"] is False
        assert config_versions[0]["approved_by"] == "Dana Whitfield"
        assert after_approve["approvals"][1]["decision"] == "approve"

        approved_recipe = decide(service_client, round_id, "recipe", "approve")
        assert approved_recipe.status_code == 202, approved_recipe.text
        finished = main.call("GET", f"/api/rounds/{round_id}")
        assert finished["status"] == "finished"
        assert finished["stage"] == "finished"
        assert finished["verdict"] is None
        assert len(finished["approvals"]) == 3
        recipes = main.call("GET", "/api/recipes")
        assert [r["version"] for r in recipes] == [2, 1]
        assert recipes[0]["recipe"] == "1. Read results and improve."
        assert service._active_run["run_id"] is None


def test_outside_allowed_model_proposal_goes_back_without_a_handler(
    client, monkeypatch
):
    add_baseline()
    model = setup_model(
        monkeypatch,
        [
            tool_call(
                "propose_change",
                instructions="A rule.",
                model="other/model",
                reasoning_effort="low",
                reason="Try it.",
            ),
            tool_call(
                "propose_change",
                instructions="A general rule.",
                model="openai/gpt-6-luna",
                reasoning_effort="low",
                reason="Try it.",
            ),
        ],
    )
    with TestClient(service.app) as service_client:
        round_id = start_round(service_client)
    record = main.call("GET", f"/api/rounds/{round_id}")
    assert record["stage"] == "change_waiting"
    assert record["proposal"]["model"] == "openai/gpt-6-luna"
    assert record["approvals"] == []
    tool_messages = [
        message
        for seen in model.seen
        for message in seen
        if isinstance(message, ToolMessage)
    ]
    assert any("isn't allowed" in message.text for message in tool_messages)


def test_waiting_proposal_survives_a_restart_and_is_approved(client, monkeypatch):
    add_baseline()
    change = {
        "instructions": "A rule from before the restart.",
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "reason": "Try it.",
    }
    setup_model(
        monkeypatch,
        [
            tool_call("propose_change", **change),
            AIMessage(content="Finished after restart."),
        ],
    )
    with TestClient(service.app) as service_client:
        round_id = start_round(service_client)
    waiting = main.call("GET", f"/api/rounds/{round_id}")
    assert waiting["status"] == "open"
    assert waiting["stage"] == "change_waiting"
    threads_before = main.call("GET", f"/api/rounds/{round_id}")["thread_id"]
    service.recover_with_retry()
    after_recovery = main.call("GET", f"/api/rounds/{round_id}")
    assert after_recovery["status"] == "open"
    assert after_recovery["stage"] == "change_waiting"
    assert after_recovery["proposal"]["instructions"] == change["instructions"]
    assert after_recovery["thread_id"] == threads_before
    with TestClient(service.app) as restarted:
        approved = decide(restarted, round_id, "change", "approve")
        assert approved.status_code == 202, approved.text
    finished = main.call("GET", f"/api/rounds/{round_id}")
    assert finished["status"] == "finished"
    assert finished["tried_version"] == 2
    assert main.call("GET", "/api/config/current")["version"] == 1


def test_running_work_refuses_start_and_decisions_with_its_name(client, monkeypatch):
    add_baseline()
    setup_model(
        monkeypatch,
        [
            tool_call(
                "propose_change",
                instructions="Rule.",
                model="openai/gpt-6-luna",
                reasoning_effort="low",
                reason="Reason.",
            )
        ],
    )
    with TestClient(service.app) as service_client:
        round_id = start_round(service_client)
        service._active_run["run_id"] = "RUN-active"
        service._active_run["label"] = "dispatch RUN-active"
        try:
            refused = decide(service_client, round_id, "change", "approve")
            assert refused.status_code == 409
            assert (
                "Dispatch RUN-active is already running." in (refused.json()["detail"])
            )
            refused_start = service_client.post(
                "/rounds",
                json={"handler_id": "HND-01", "handler_name": "Dana Whitfield"},
            )
            assert refused_start.status_code == 409
            assert (
                "Dispatch RUN-active is already running."
                in (refused_start.json()["detail"])
            )
            refused_stop = service_client.post(f"/rounds/{round_id}/stop")
            assert refused_stop.status_code == 409
            assert (
                "Dispatch RUN-active is already running."
                in (refused_stop.json()["detail"])
            )
        finally:
            service._active_run["run_id"] = None
            service._active_run["label"] = None
    record = main.call("GET", f"/api/rounds/{round_id}")
    assert record["status"] == "open"
    assert record["proposal"] is not None
    assert record["approvals"] == []
    assert len(main.call("GET", "/api/config/versions")) == 1


def test_unaffordable_evaluation_rolls_back_the_approved_change(client, monkeypatch):
    add_baseline(cost_per_claim=0.03)
    change = {
        "instructions": "An expensive change.",
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "reason": "Try it.",
    }
    model = setup_model(
        monkeypatch,
        [
            tool_call("propose_change", **change),
            tool_call("run_evaluation"),
            AIMessage(content="Rolled back."),
        ],
    )
    with TestClient(service.app) as service_client:
        round_id = start_round(service_client)
        response = decide(service_client, round_id, "change", "approve")
        assert response.status_code == 202, response.text
    record = main.call("GET", f"/api/rounds/{round_id}")
    assert record["status"] == "finished"
    assert record["verdict"] == "rolled_back"
    assert record["why"] == "the round could not afford the evaluations"
    assert record["tried_version"] == 2
    assert record["current_version"] == 1
    assert main.call("GET", "/api/config/current")["version"] == 1
    assert record["cost"] == 0.0
    tool_messages = [
        message
        for seen in model.seen
        for message in seen
        if isinstance(message, ToolMessage)
    ]
    assert any(
        "could not afford the evaluations" in message.text for message in tool_messages
    )


def test_stopping_mid_improver_starts_no_more_model_calls_and_releases_lock(
    client, monkeypatch
):
    add_baseline()
    holder: dict[str, Any] = {}

    def responder(messages):
        del messages
        control = holder["control"]
        control.stopped.set()
        conn = connect()
        try:
            with db.immediate(conn):
                conn.execute(
                    "UPDATE rounds SET status = 'stopped', stage = 'stopped',"
                    " finished_at = CURRENT_TIMESTAMP WHERE round_id = ?",
                    (control.round_id,),
                )
        finally:
            conn.close()
        return tool_call(
            "propose_change",
            instructions="A rule.",
            model="openai/gpt-6-luna",
            reasoning_effort="low",
            reason="Reason.",
        )

    model = ScriptedModel(messages=iter([]), responder=responder)

    def model_for(control):
        holder["control"] = control
        return model

    monkeypatch.setattr(improver, "improver_model", model_for)
    with TestClient(service.app) as service_client:
        round_id = start_round(service_client)
        assert len(model.seen) == 1
        record = main.call("GET", f"/api/rounds/{round_id}")
        assert record["status"] == "stopped"
        assert record["proposal"] is None
        assert record["tried_version"] is None
        assert main.call("GET", "/api/config/current")["version"] == 1
        assert service._active_run["run_id"] is None
        follow = service_client.post(
            f"/rounds/{round_id}/decisions",
            json={
                "kind": "change",
                "decision": "approve",
                "reason": "",
                "handler_id": "HND-01",
                "handler_name": "Dana Whitfield",
            },
        )
        assert follow.status_code == 409


def test_stopped_round_control_keeps_the_claim_agent_from_starting(client):
    control = claim.RoundControl("RND-stop")
    control.stopped.set()
    model = ScriptedModel(
        messages=iter([]), responder=lambda _: AIMessage(content="never")
    )
    with pytest.raises(claim.RoundStopped):
        claim.work_claim("CLM-1001", None, model, control=control)
    assert model.seen == []
    assert main.call("GET", "/api/claims/CLM-1001")["status"] == "waiting"


def test_run_round_dispatcher_runs_in_a_fresh_context_and_marks_stopped(
    client, monkeypatch
):
    var = contextvars.ContextVar("fresh_test", default="fresh")
    var.set("caller")
    seen = []
    monkeypatch.setattr(
        dispatcher,
        "run",
        lambda run_id, n, claim_ids, version, control: seen.append(var.get()),
    )
    monkeypatch.setattr(
        improver_client, "get_run", lambda run_id: {"status": "running"}
    )
    finished = []
    monkeypatch.setattr(
        improver_client,
        "finish_run",
        lambda run_id, status: finished.append((run_id, status)) or {},
    )
    control = claim.RoundControl("RND-ctx")
    status = service.run_round_dispatcher("RUN-ctx", 5, [], 1, control)
    assert seen == ["fresh"]
    assert status == "finished"
    assert finished == [("RUN-ctx", "finished")]

    control.stopped.set()
    status = service.run_round_dispatcher("RUN-ctx2", 5, [], 1, control)
    assert status == "stopped"
    assert finished[-1] == ("RUN-ctx2", "stopped")


def test_improver_traces_use_one_session_named_after_the_round(client, monkeypatch):
    add_baseline()
    setup_model(monkeypatch, [AIMessage(content="Done.")])
    calls = []

    @contextmanager
    def fake_agent(name, input, *, session=None, **metadata):
        calls.append((name, input, session, metadata))
        yield tracing.Observation()

    monkeypatch.setattr(tracing, "agent", fake_agent)
    monkeypatch.setattr(
        tracing,
        "config",
        lambda thread_id, graph: {"configurable": {"thread_id": thread_id}},
    )
    with TestClient(service.app) as service_client:
        round_id = start_round(service_client)
    assert calls
    assert calls[0][0] == "improver"
    assert calls[0][2] == round_id
    assert calls[0][3] == {"round_id": round_id}


def test_improver_model_usage_is_recorded_against_the_round(client, monkeypatch):
    add_baseline()
    setup_model(monkeypatch, [reply_with_usage("Done.", cost=0.0125)])
    with TestClient(service.app) as service_client:
        round_id = start_round(service_client)
    record = main.call("GET", f"/api/rounds/{round_id}")
    assert record["cost"] == pytest.approx(0.0125)


def test_approval_is_refused_for_stopped_round_without_recording(client, monkeypatch):
    add_baseline()
    setup_model(
        monkeypatch,
        [
            tool_call(
                "propose_change",
                instructions="Rule.",
                model="openai/gpt-6-luna",
                reasoning_effort="low",
                reason="Reason.",
            )
        ],
    )
    with TestClient(service.app) as service_client:
        round_id = start_round(service_client)
    conn = connect()
    try:
        with db.immediate(conn):
            conn.execute(
                "UPDATE rounds SET status = 'stopped', stage = 'stopped'"
                " WHERE round_id = ?",
                (round_id,),
            )
    finally:
        conn.close()
    with TestClient(service.app) as service_client:
        refused = decide(service_client, round_id, "change", "approve")
        assert refused.status_code == 409
    assert main.call("GET", f"/api/rounds/{round_id}")["approvals"] == []
    assert len(main.call("GET", "/api/config/versions")) == 1
