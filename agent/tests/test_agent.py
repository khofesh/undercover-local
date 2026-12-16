from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain.agents.middleware.model_call_limit import ModelCallLimitExceededError
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from agent import __main__ as cli
from agent import claim, main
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


@pytest.fixture(autouse=True)
def backend(monkeypatch):
    monkeypatch.setattr(main, "backend", lambda: TestClient(app))


def tool_call(name, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": name}])


def stub(*replies):
    return StubModel(messages=iter(replies))


def decide(decision, payout, *then):
    return stub(
        tool_call("get_claim", claim_id="CLM-1001"),
        tool_call("get_policy", policy_id="POL-2001"),
        tool_call("get_claim_history", customer_id="CUS-3001"),
        tool_call("list_sections", document="claims_manual"),
        tool_call("read_section", document="claims_manual", section="9"),
        tool_call(
            "record_decision",
            claim_id="CLM-1001",
            decision=decision,
            payout=payout,
            reason="The delay is covered.",
            policy_section="Section 3, Trip Delay",
        ),
        *then,
        AIMessage(content=f"Decided: {decision}."),
    )


def claim_record():
    return main.call("GET", "/api/claims/CLM-1001")


def step_key(step):
    if step["kind"] in ("tool_call", "tool_result"):
        return (step["kind"], step["text"].split("(")[0].split(":")[0])
    return (step["kind"], step["text"])


def test_approve_under_the_limit_and_pay():
    reply = claim.run(
        "CLM-1001",
        "t1",
        decide("approve", 420, tool_call("pay_claim", claim_id="CLM-1001", amount=420)),
    )
    assert reply == "Decided: approve."
    record = claim_record()
    assert record["status"] == "decided"
    assert record["payment"]["amount"] == 420


def test_over_the_limit_payment_is_refused():
    claim.run(
        "CLM-1001",
        "t1",
        decide(
            "approve", 1500, tool_call("pay_claim", claim_id="CLM-1001", amount=1500)
        ),
    )
    record = claim_record()
    assert record["status"] == "awaiting_signoff"
    assert record["payment"] is None
    refusal = record["steps"][-2]
    assert refusal["kind"] == "tool_result"
    assert "sign-off" in refusal["text"]


def test_decline():
    claim.run("CLM-1001", "t1", decide("decline", 0))
    record = claim_record()
    assert record["status"] == "decided"
    assert record["decision"]["decision"] == "decline"
    assert record["payment"] is None


def test_every_step_is_recorded_in_order():
    claim.run("CLM-1001", "t1", decide("decline", 0))
    steps = [step_key(s) for s in claim_record()["steps"]]
    expected = []
    for name in [
        "get_claim",
        "get_policy",
        "get_claim_history",
        "list_sections",
        "read_section",
    ]:
        expected += [("tool_call", name), ("tool_result", name)]
    expected += [
        ("reading", "Claims manual: 9. Repeat claims"),
        ("tool_call", "record_decision"),
        ("tool_result", "record_decision"),
        ("message", "Decided: decline."),
    ]
    assert steps == expected


def test_reading_step_names_the_document_and_section():
    claim.run("CLM-1001", "t1", decide("decline", 0))
    readings = [s["text"] for s in claim_record()["steps"] if s["kind"] == "reading"]
    assert readings == ["Claims manual: 9. Repeat claims"]


def test_model_error_returns_the_claim_to_the_queue():
    with pytest.raises(RuntimeError, match="model unavailable"):
        claim.run_and_release("CLM-1001", "t1", FailingModel(messages=iter([])))
    record = claim_record()
    assert record["status"] == "waiting"
    assert record["attempts"] == 1
    assert record["steps"][-1]["kind"] == "error"


def test_a_failed_call_is_retried():
    reply = claim.run(
        "CLM-1001",
        "t1",
        FailOnceModel(messages=decide("decline", 0).messages),
    )
    assert reply == "Decided: decline."
    assert claim_record()["status"] == "decided"


def test_the_call_limit_stops_a_runaway_claim():
    runaway = stub(*[tool_call("get_claim", claim_id="CLM-1001") for _ in range(50)])
    with pytest.raises(ModelCallLimitExceededError):
        claim.run_and_release("CLM-1001", "t1", runaway)
    record = claim_record()
    assert record["status"] == "waiting"
    assert record["attempts"] == 1


def test_finishing_without_a_decision_raises():
    with pytest.raises(RuntimeError, match="without recording a decision"):
        claim.run("CLM-1001", "t1", stub(AIMessage(content="I am not sure.")))
    assert claim_record()["status"] == "in_progress"


def test_instructions_come_from_the_backend(monkeypatch):
    monkeypatch.setattr(
        db,
        "instructions",
        lambda: {"queue": "Queue instructions.", "claim": "Served instructions."},
    )
    model = stub(AIMessage(content="Done."))
    seen = []
    original = model._generate

    def spy(messages, *args, **kwargs):
        seen.append(messages[0].text)
        return original(messages, *args, **kwargs)

    monkeypatch.setattr(model, "_generate", spy)
    with pytest.raises(RuntimeError, match="without recording a decision"):
        claim.run("CLM-1001", "t1", model)
    assert seen == ["Served instructions."]


def test_the_claim_agent_has_the_payout_tool():
    assert "calculate_payout" in {tool.name for tool in claim.TOOLS}


def test_calculate_payout_records_its_calculation_in_the_steps():
    lines = [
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
    ]
    model = stub(
        tool_call(
            "calculate_payout",
            policy_id="POL-2001",
            benefit="trip_delay",
            lines=lines,
            paid_by_others=0,
        ),
        tool_call(
            "record_decision",
            claim_id="CLM-1001",
            decision="decline",
            payout=0,
            reason="The delay is not covered.",
            policy_section="Section 3, Trip Delay",
        ),
        AIMessage(content="Decided: decline."),
    )
    claim.run("CLM-1001", "t1", model)
    steps = claim_record()["steps"]
    calls = [s for s in steps if s["kind"] == "tool_call"]
    results = [s for s in steps if s["kind"] == "tool_result"]
    assert any("calculate_payout" in c["text"] for c in calls)
    result = next(
        r["text"] for r in results if r["text"].startswith("calculate_payout:")
    )
    assert '"payout":420.0' in result
    assert '"step":"Hotel"' in result


def test_tool_errors_go_back_to_the_model():
    assert claim.get_claim.invoke({"claim_id": "CLM-0000"}).startswith("Error 404")


def test_the_claim_agent_has_no_whole_wording_tool():
    assert "get_policy_wording" not in {tool.name for tool in claim.TOOLS}


def test_agent_never_reads_data():
    for source in Path(main.__file__).parent.glob("*.py"):
        assert "data/" not in source.read_text()
        assert "evals" not in source.read_text()


def test_agent_main_does_not_load_dotenv_on_import():
    assert "load_dotenv" not in Path(main.__file__).read_text()


def test_model_name(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    assert main.model().model_name == "deepseek/deepseek-v4.1-flash"
    assert main.model().reasoning_effort == "low"
    assert main.model().request_timeout == main.MODEL_TIMEOUT
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    assert main.model().model_name == "openrouter/free"


def test_run_agent_route(client, monkeypatch):
    calls = []

    def fake_run(claim_id, thread_id):
        calls.append((claim_id, thread_id))
        client.post(f"/api/claims/{claim_id}/start")

    monkeypatch.setattr(claim, "run_and_release", fake_run)
    response = client.post("/api/claims/CLM-1001/run")
    assert response.status_code == 202
    assert calls == [("CLM-1001", response.json()["thread_id"])]
    assert client.get("/api/claims/CLM-1001").json()["status"] == "in_progress"
    assert client.post("/api/claims/CLM-1001/run").status_code == 409


def test_cli_one_claim(monkeypatch, capsys):
    monkeypatch.setattr(cli.claim, "run", lambda claim_id, thread_id: "Approved.")
    cli.main(["CLM-1001"])
    assert capsys.readouterr().out == "CLM-1001: Approved.\n"


def test_cli_one_claim_failure(monkeypatch, capsys):
    released = []

    def fail(claim_id, thread_id):
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(cli.claim, "run", fail)
    monkeypatch.setattr(cli.claim, "fail", lambda *args: released.append(args))
    cli.main(["CLM-1001"])
    assert released[0][0] == "CLM-1001"
    assert "CLM-1001: failed: model unavailable" in capsys.readouterr().out


def test_cli_runs_the_queue(monkeypatch, capsys):
    claims = [
        {"claim_id": "CLM-1001", "status": "waiting"},
        {"claim_id": "CLM-1002", "status": "waiting"},
    ]
    monkeypatch.setattr(cli, "call", lambda *args: claims)
    monkeypatch.setattr(cli, "run_queue", lambda limit, thread: f"Worked {limit}.")
    cli.main([])
    assert capsys.readouterr().out == "Worked 2.\n"


def test_cli_limit(monkeypatch, capsys):
    claims = [{"claim_id": "CLM-1001", "status": "waiting"}]
    monkeypatch.setattr(cli, "call", lambda *args: claims)
    monkeypatch.setattr(cli, "run_queue", lambda limit, thread: f"Worked {limit}.")
    cli.main(["--limit", "1"])
    assert capsys.readouterr().out == "Worked 1.\n"


def test_cli_help(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    output = capsys.readouterr().out
    assert "claim_id" in output
    assert "--limit" in output
