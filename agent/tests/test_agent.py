import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain.agents.middleware.model_call_limit import ModelCallLimitExceededError
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import Field

from agent import __main__ as cli
from agent import checkpoints, claim, main
from backend import db
from backend.main import app


class StubModel(GenericFakeChatModel):
    """A chat model that gives scripted replies in place of a real model."""

    def bind_tools(self, tools, **kwargs):
        return self


class FailingModel(StubModel):
    """A chat model that fails."""

    def _generate(self, *args, **kwargs):
        raise RuntimeError("model unavailable")


class FailOnceModel(StubModel):
    """A chat model that fails on its first call."""

    failed: bool = False

    def _generate(self, *args, **kwargs):
        if not self.failed:
            self.failed = True
            raise RuntimeError("model unavailable")
        return super()._generate(*args, **kwargs)


class CrashModel(StubModel):
    """A chat model that is interrupted on its second call."""

    calls: int = 0

    def _generate(self, *args, **kwargs):
        self.calls += 1
        if self.calls == 2:
            raise KeyboardInterrupt
        return super()._generate(*args, **kwargs)


class RecordingModel(StubModel):
    """A chat model that remembers the messages it was given."""

    seen: list[list[Any]] = Field(default_factory=list)

    def _generate(self, messages, *args, **kwargs):
        self.seen.append(list(messages))
        return super()._generate(messages, *args, **kwargs)


@pytest.fixture(autouse=True)
def backend(monkeypatch):
    monkeypatch.setattr(main, "backend", lambda: TestClient(app))


def tool_call(name, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": name}])


def stub(*replies):
    return StubModel(messages=iter(replies))


def decide(decision, payout, *then, calculate=True):
    calls = [
        tool_call("get_claim", claim_id="CLM-1001"),
        tool_call("get_policy", policy_id="POL-2001"),
        tool_call("get_claim_history", customer_id="CUS-3001"),
        tool_call("list_sections", document="claims_manual"),
        tool_call("read_section", document="claims_manual", section="9"),
    ]
    if calculate:
        calls.append(
            tool_call(
                "calculate_payout",
                policy_id="POL-2001",
                benefit="trip_delay",
                lines=[
                    {
                        "description": "Hotel",
                        "amount": payout,
                        "quantity": 1,
                        "kind": "expense",
                        "nights": 0,
                        "hours": 0,
                    }
                ],
                paid_by_others=0,
            )
        )
    calls.append(
        tool_call(
            "record_decision",
            claim_id="CLM-1001",
            decision=decision,
            payout=payout,
            reason="The delay is covered.",
            policy_section="Section 3, Trip Delay",
        )
    )
    calls.extend(then)
    calls.append(AIMessage(content=f"Decided: {decision}."))
    return stub(*calls)


def claim_record(claim_id="CLM-1001"):
    return main.call("GET", f"/api/claims/{claim_id}")


def step_key(step):
    if step["kind"] in ("tool_call", "tool_result"):
        return (step["kind"], step["text"].split("(")[0].split(":")[0])
    return (step["kind"], step["text"])


def saved_state(claim_id="CLM-1001"):
    record = claim_record(claim_id)
    with checkpoints.opened() as checkpointer:
        graph = claim.build_graph(
            StubModel(messages=iter([])), "Instructions.", checkpointer
        )
        return graph.get_state({"configurable": {"thread_id": record["thread_id"]}})


def test_approval_within_the_limit_is_decided_and_paid_once():
    reply = claim.work_claim("CLM-1001", None, decide("approve", 420))
    assert reply == "Decided: approve."
    record = claim_record()
    assert record["status"] == "decided"
    assert record["decision"]["payout"] == 420
    assert record["payment"]["amount"] == 420
    conn = db.connect()
    assert conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 1
    conn.close()
    assert not any(
        step["kind"] == "tool_call" and "pay_claim" in step["text"]
        for step in record["steps"]
    )


def test_approval_over_the_limit_stops_at_the_interrupt_without_payment():
    reply = claim.work_claim("CLM-1001", None, decide("approve", 1500))
    assert reply == "Decided: approve."
    record = claim_record()
    assert record["status"] == "awaiting_signoff"
    assert record["payment"] is None
    state = saved_state()
    assert state.interrupts
    assert state.interrupts[0].value == {
        "claim_id": "CLM-1001",
        "payout": 1500.0,
        "reason": "The delay is covered.",
    }
    assert "approval" in state.next


@pytest.mark.parametrize("decision", ["decline", "refer"])
def test_decline_and_refer_are_decided_with_no_payment(decision):
    reply = claim.work_claim("CLM-1001", None, decide(decision, 300))
    assert reply == f"Decided: {decision}."
    record = claim_record()
    assert record["status"] == "decided"
    assert record["decision"]["decision"] == decision
    assert record["decision"]["payout"] == 0
    assert record["payment"] is None


def test_every_step_is_recorded_in_order_including_calculate_payout():
    claim.work_claim("CLM-1001", None, decide("decline", 0))
    steps = [step_key(s) for s in claim_record()["steps"]]
    expected = []
    for name in [
        "get_claim",
        "get_policy",
        "get_claim_history",
        "list_sections",
        "read_section",
        "calculate_payout",
    ]:
        expected += [("tool_call", name), ("tool_result", name)]
        if name == "read_section":
            expected.append(("reading", "Claims manual: 9. Repeat claims"))
    expected += [
        ("tool_call", "record_decision"),
        ("tool_result", "record_decision"),
        ("message", "Decided: decline."),
    ]
    assert steps == expected
    result = next(
        s["text"]
        for s in claim_record()["steps"]
        if s["kind"] == "tool_result" and s["text"].startswith("calculate_payout:")
    )
    assert '"calculation":[' in result
    assert '"payout":0.0' in result


def test_reading_step_names_the_document_and_section():
    claim.work_claim("CLM-1001", None, decide("decline", 0))
    readings = [s["text"] for s in claim_record()["steps"] if s["kind"] == "reading"]
    assert readings == ["Claims manual: 9. Repeat claims"]


def test_tool_errors_and_refused_decisions_go_back_to_the_model():
    model = stub(
        tool_call("get_claim", claim_id="CLM-0000"),
        tool_call(
            "record_decision",
            claim_id="CLM-1001",
            decision="approve",
            payout=420,
            reason="Covered.",
            policy_section="Section 3, Trip Delay",
        ),
        tool_call(
            "record_decision",
            claim_id="CLM-1001",
            decision="decline",
            payout=0,
            reason="Changed mind.",
            policy_section="Section 4, General Exclusions",
        ),
        AIMessage(content="Decided: approve."),
    )
    claim.work_claim("CLM-1001", None, model)
    record = claim_record()
    assert record["status"] == "decided"
    assert record["payment"]["amount"] == 420
    results = [s["text"] for s in record["steps"] if s["kind"] == "tool_result"]
    assert any(text.startswith("get_claim: Error 404") for text in results)
    assert any(
        text.startswith("record_decision: Error 409")
        and "already has a decision" in text
        for text in results
    )
    state = saved_state()
    tool_errors = [
        m.text
        for m in state.values["messages"]
        if isinstance(m, ToolMessage) and m.name in {"get_claim", "record_decision"}
    ]
    assert any("Error 404" in text for text in tool_errors)
    assert any("Error 409" in text for text in tool_errors)


def test_a_failed_model_call_is_retried():
    reply = claim.work_claim(
        "CLM-1001",
        None,
        FailOnceModel(messages=decide("decline", 0).messages),
    )
    assert reply == "Decided: decline."
    assert claim_record()["status"] == "decided"


def test_the_call_limit_stops_a_runaway_claim_after_30_calls():
    runaway = stub(*[tool_call("get_claim", claim_id="CLM-1001") for _ in range(50)])
    with pytest.raises(ModelCallLimitExceededError):
        claim.work_claim("CLM-1001", None, runaway)
    record = claim_record()
    assert record["status"] == "waiting"
    assert record["attempts"] == 1
    calls = [s for s in record["steps"] if s["kind"] == "tool_call"]
    assert len(calls) == 30


def test_finishing_without_a_decision_raises_and_releases():
    with pytest.raises(RuntimeError, match="without recording a decision"):
        claim.work_claim("CLM-1001", None, stub(AIMessage(content="I am not sure.")))
    record = claim_record()
    assert record["status"] == "waiting"
    assert record["attempts"] == 1
    assert record["steps"][-1]["kind"] == "error"
    assert "without recording a decision" in record["steps"][-1]["text"]


def test_crash_and_resume_continues_on_the_same_thread():
    crash = CrashModel(messages=iter([tool_call("get_claim", claim_id="CLM-1001")]))
    with pytest.raises(KeyboardInterrupt):
        claim.work_claim("CLM-1001", None, crash)
    crashed = claim_record()
    assert crashed["status"] == "in_progress"
    assert crashed["attempts"] == 0
    thread_id = crashed["thread_id"]
    before = [step_key(s) for s in crashed["steps"]]
    assert before == [
        ("tool_call", "get_claim"),
        ("tool_result", "get_claim"),
    ]

    continuation = stub(
        tool_call(
            "record_decision",
            claim_id="CLM-1001",
            decision="approve",
            payout=420,
            reason="Covered.",
            policy_section="Section 3, Trip Delay",
        ),
        AIMessage(content="Decided: approve."),
    )
    reply = claim.work_claim("CLM-1001", None, continuation)
    assert reply == "Decided: approve."
    record = claim_record()
    assert record["status"] == "decided"
    assert record["thread_id"] == thread_id
    assert record["attempts"] == 0
    assert record["payment"]["amount"] == 420
    steps = [step_key(s) for s in record["steps"]]
    assert steps.count(("tool_call", "get_claim")) == 1
    assert steps.count(("tool_call", "record_decision")) == 1
    conn = db.connect()
    assert conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1
    conn.close()


def test_a_failed_claim_starts_fresh_on_a_new_thread():
    with pytest.raises(RuntimeError, match="model unavailable"):
        claim.work_claim("CLM-1001", None, FailingModel(messages=iter([])))
    failed = claim_record()
    assert failed["status"] == "waiting"
    assert failed["attempts"] == 1
    old_thread = failed["thread_id"]
    assert old_thread

    fresh = RecordingModel(
        messages=iter(
            [
                tool_call(
                    "record_decision",
                    claim_id="CLM-1001",
                    decision="decline",
                    payout=0,
                    reason="Not covered.",
                    policy_section="Section 4, General Exclusions",
                ),
                AIMessage(content="Decided: decline."),
            ]
        )
    )
    claim.work_claim("CLM-1001", None, fresh)
    record = claim_record()
    assert record["status"] == "decided"
    assert record["attempts"] == 1
    assert record["thread_id"] != old_thread
    first_messages = fresh.seen[0]
    assert [type(m) for m in first_messages] == [SystemMessage, HumanMessage]
    assert all(not isinstance(m, ToolMessage) for m in first_messages)


def test_checkpoints_use_undercover_checkpoints_and_stay_in_tmp_path(
    tmp_path, sqlite_only
):
    assert checkpoints.path() == str(tmp_path / "checkpoints.db")
    conn = checkpoints.connect()
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 30000
    finally:
        conn.close()
    claim.work_claim("CLM-1001", None, decide("decline", 0))
    assert (tmp_path / "checkpoints.db").exists()


def test_the_claim_agent_has_no_pay_claim_tool_and_instructions_match():
    names = {tool.name for tool in claim.TOOLS}
    assert "pay_claim" not in names
    assert "calculate_payout" in names
    assert "record_decision" in names
    instructions = main.configuration()["instructions"]
    assert "pay_claim" not in instructions
    assert "sign-off" in instructions
    assert "system pays" in instructions


def test_instructions_come_from_the_backend(monkeypatch):
    monkeypatch.setattr(
        main,
        "configuration",
        lambda version=None: {
            "instructions": "Served instructions.",
            "model": "openai/gpt-6-luna",
            "reasoning_effort": "low",
        },
    )
    model = stub(AIMessage(content="Done."))
    seen = []
    original = model._generate

    def spy(messages, *args, **kwargs):
        seen.append(messages[0].text)
        return original(messages, *args, **kwargs)

    monkeypatch.setattr(model, "_generate", spy)
    with pytest.raises(RuntimeError, match="without recording a decision"):
        claim.work_claim("CLM-1001", None, model)
    assert seen == ["Served instructions."]


def test_tool_errors_go_back_to_the_model():
    assert claim.get_claim.invoke({"claim_id": "CLM-0000"}).startswith("Error 404")


def test_the_claim_agent_has_no_whole_wording_tool():
    assert "get_policy_wording" not in {tool.name for tool in claim.TOOLS}


def test_agent_never_reads_data():
    for source in Path(main.__file__).parent.glob("*.py"):
        assert "data/" not in source.read_text()
        assert "evals" not in source.read_text()


def test_the_claim_agent_cant_read_the_scoreboard():
    source = Path(main.__file__).read_text()
    for forbidden in (
        "/api/evaluations",
        "/api/rounds",
        "/api/settings",
        "/api/handlers",
        "eval_decisions",
        "held_out",
        "judgments",
    ):
        assert forbidden not in source
    claim_source = Path(claim.__file__).read_text()
    for forbidden in ("eval_decisions", "held_out", "judgments"):
        assert forbidden not in claim_source


def test_agent_main_does_not_load_dotenv_on_import():
    assert "load_dotenv" not in Path(main.__file__).read_text()


def test_model_name(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    assert main.model_settings() == ("openai/gpt-6-luna", "low")
    assert main.model().model_name == "openai/gpt-6-luna"
    assert main.model().reasoning_effort == "low"
    assert main.model().request_timeout == main.MODEL_TIMEOUT
    assert main.model().rate_limiter is main.RATE_LIMITER
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    assert main.model_settings() == ("openrouter/free", "default")
    assert main.model().model_name == "openrouter/free"
    assert main.model().reasoning_effort is None
    monkeypatch.delenv("MODEL_NAME")
    configured = {
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "none",
    }
    assert main.model(configured).model_name == "openai/gpt-6-luna"
    assert main.model(configured).reasoning_effort == "none"
    assert main.model({"model": "x", "reasoning_effort": ""}).reasoning_effort is None
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    assert main.model(configured).model_name == "openrouter/free"
    assert main.model(configured).reasoning_effort is None


def with_usage(message, prompt: int, completion: int, total: int, cost: float):
    return message.model_copy(
        update={
            "response_metadata": {
                "token_usage": {
                    "prompt_tokens": prompt,
                    "completion_tokens": completion,
                    "total_tokens": total,
                    "cost": cost,
                }
            }
        }
    )


def work_rows() -> list[dict[str, Any]]:
    conn = db.connect()
    try:
        return [
            dict(row)
            for row in conn.execute(
                "SELECT run_id, seconds FROM claim_work ORDER BY rowid"
            ).fetchall()
        ]
    finally:
        conn.close()


def test_model_calls_record_exact_tokens_and_cost_with_no_run_id():
    model = stub(
        with_usage(tool_call("get_claim", claim_id="CLM-1001"), 10, 2, 12, 0.001),
        with_usage(
            tool_call(
                "record_decision",
                claim_id="CLM-1001",
                decision="approve",
                payout=420,
                reason="Covered.",
                policy_section="Section 3, Trip Delay",
            ),
            20,
            3,
            23,
            0.002,
        ),
        with_usage(AIMessage(content="Decided: approve."), 30, 4, 34, 0.003),
    )
    assert claim.work_claim("CLM-1001", None, model) == "Decided: approve."
    conn = db.connect()
    try:
        rows = [
            dict(row)
            for row in conn.execute(
                "SELECT claim_id, run_id, model, prompt_tokens, completion_tokens,"
                " total_tokens, cost FROM model_calls ORDER BY rowid"
            ).fetchall()
        ]
    finally:
        conn.close()
    assert len(rows) == 3
    assert all(row["claim_id"] == "CLM-1001" for row in rows)
    assert all(row["run_id"] is None for row in rows)
    assert all(row["model"] == "openai/gpt-6-luna" for row in rows)
    assert [
        (r["prompt_tokens"], r["completion_tokens"], r["total_tokens"]) for r in rows
    ] == [(10, 2, 12), (20, 3, 23), (30, 4, 34)]
    assert [r["cost"] for r in rows] == pytest.approx([0.001, 0.002, 0.003])


def test_work_time_excludes_the_signoff_wait_and_records_resume_with_no_run(
    client,
):
    model = stub(
        with_usage(
            tool_call(
                "record_decision",
                claim_id="CLM-1001",
                decision="approve",
                payout=1500,
                reason="Covered.",
                policy_section="Section 3, Trip Delay",
            ),
            10,
            2,
            12,
            0.001,
        ),
        with_usage(AIMessage(content="Decided: approve."), 20, 3, 23, 0.002),
    )
    claim.work_claim("CLM-1001", "RUN-time", model)
    assert claim_record()["status"] == "awaiting_signoff"
    assert len(work_rows()) == 1
    assert work_rows()[0]["run_id"] == "RUN-time"
    assert work_rows()[0]["seconds"] > 0

    time.sleep(1)
    assert (
        client.post(
            "/api/sign-in",
            json={
                "email": "dana.whitfield@undercover.example",
                "password": "test-handler-password",
            },
        ).status_code
        == 200
    )
    assert client.post("/api/claims/CLM-1001/sign-off").status_code == 200
    assert claim_record()["status"] == "in_progress"
    claim.work_claim("CLM-1001", None, stub(AIMessage(content="unused")))
    record = claim_record()
    assert record["status"] == "decided"
    assert record["payment"]["amount"] == 1500
    rows = work_rows()
    assert len(rows) == 2
    assert rows[0]["run_id"] == "RUN-time"
    assert rows[1]["run_id"] is None
    assert sum(row["seconds"] for row in rows) < 0.75


def test_a_failed_attempt_records_its_seconds_with_its_run():
    with pytest.raises(RuntimeError, match="model unavailable"):
        claim.work_claim(
            "CLM-1001",
            "RUN-failed",
            FailingModel(messages=iter([])),
        )
    rows = work_rows()
    assert len(rows) == 1
    assert rows[0]["run_id"] == "RUN-failed"
    assert rows[0]["seconds"] > 0
    assert claim_record()["status"] == "waiting"


def test_run_agent_route(client, monkeypatch):
    calls = []

    def fake(claim_id, run_id=None):
        calls.append((claim_id, run_id))

    monkeypatch.setattr(claim, "work_claim", fake)
    response = client.post("/api/claims/CLM-1001/run")
    assert response.status_code == 202
    thread_id = response.json()["thread_id"]
    assert calls == [("CLM-1001", None)]
    record = client.get("/api/claims/CLM-1001").json()
    assert record["status"] == "in_progress"
    assert record["thread_id"] == thread_id
    assert client.post("/api/claims/CLM-1001/run").status_code == 409


def test_cli_one_claim(monkeypatch, capsys):
    monkeypatch.setattr(
        cli.claim, "work_claim", lambda claim_id, run_id=None: "Approved."
    )
    cli.main(["CLM-1001"])
    assert capsys.readouterr().out == "CLM-1001: Approved.\n"


def test_cli_one_claim_failure(monkeypatch, capsys):
    def fail(claim_id, run_id=None):
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(cli.claim, "work_claim", fail)
    cli.main(["CLM-1001"])
    assert "CLM-1001: failed: model unavailable" in capsys.readouterr().out


def test_cli_requires_a_claim_id(capsys):
    with pytest.raises(SystemExit):
        cli.main([])
    assert "claim_id" in capsys.readouterr().err


def test_cli_help(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    output = capsys.readouterr().out
    assert "claim_id" in output
