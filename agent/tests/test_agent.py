from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from agent import __main__ as cli
from agent import main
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
        tool_call("get_policy_wording"),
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


def claim():
    return main.call("GET", "/api/claims/CLM-1001")


def test_approve_under_the_limit_and_pay():
    reply = main.run(
        "CLM-1001",
        "t1",
        decide("approve", 420, tool_call("pay_claim", claim_id="CLM-1001", amount=420)),
    )
    assert reply == "Decided: approve."
    record = claim()
    assert record["status"] == "decided"
    assert record["payment"]["amount"] == 420


def test_over_the_limit_payment_is_refused():
    main.run(
        "CLM-1001",
        "t1",
        decide(
            "approve", 1500, tool_call("pay_claim", claim_id="CLM-1001", amount=1500)
        ),
    )
    record = claim()
    assert record["status"] == "awaiting_signoff"
    assert record["payment"] is None
    refusal = record["steps"][-2]
    assert refusal["kind"] == "tool_result"
    assert "sign-off" in refusal["text"]


def test_decline():
    main.run("CLM-1001", "t1", decide("decline", 0))
    record = claim()
    assert record["status"] == "decided"
    assert record["decision"]["decision"] == "decline"
    assert record["payment"] is None


def test_every_step_is_recorded_in_order():
    main.run("CLM-1001", "t1", decide("decline", 0))
    steps = [
        (s["kind"], s["text"].split("(")[0].split(":")[0]) for s in claim()["steps"]
    ]
    names = ["get_claim", "get_policy", "get_claim_history", "get_policy_wording"]
    expected = [
        step
        for name in [*names, "record_decision"]
        for step in (("tool_call", name), ("tool_result", name))
    ]
    assert steps == [*expected, ("message", "Decided")]


def test_model_error_returns_the_claim_to_the_queue():
    with pytest.raises(RuntimeError, match="model unavailable"):
        main.run("CLM-1001", "t1", FailingModel(messages=iter([])))
    record = claim()
    assert record["status"] == "waiting"
    assert record["steps"][-1]["kind"] == "error"


def test_finishing_without_a_decision_returns_the_claim_to_the_queue():
    main.run("CLM-1001", "t1", stub(AIMessage(content="I am not sure.")))
    record = claim()
    assert record["status"] == "waiting"
    assert "without recording a decision" in record["steps"][-1]["text"]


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
    main.run("CLM-1001", "t1", model)
    assert seen == ["Served instructions."]


def test_tool_errors_go_back_to_the_model():
    assert main.get_claim.invoke({"claim_id": "CLM-0000"}).startswith("Error 404")


def test_agent_never_reads_data():
    for source in Path(main.__file__).parent.glob("*.py"):
        assert "data/" not in source.read_text()
        assert "evals" not in source.read_text()


def test_model_name(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    assert main.model().model_name == "openai/gpt-6-luna"
    assert main.model().reasoning_effort == "low"
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    assert main.model().model_name == "openrouter/free"


def test_run_agent_route(client, monkeypatch):
    calls = []

    def fake_run(claim_id, thread_id):
        calls.append((claim_id, thread_id))
        client.post(f"/api/claims/{claim_id}/start")

    monkeypatch.setattr(main, "run", fake_run)
    response = client.post("/api/claims/CLM-1001/run")
    assert response.status_code == 202
    assert calls == [("CLM-1001", response.json()["thread_id"])]
    assert client.get("/api/claims/CLM-1001").json()["status"] == "in_progress"
    assert client.post("/api/claims/CLM-1001/run").status_code == 409


def test_cli_one_claim(monkeypatch, capsys):
    monkeypatch.setattr(cli, "run", lambda claim_id, thread_id: "Approved.")
    cli.main(["CLM-1001"])
    assert capsys.readouterr().out == "CLM-1001: Approved.\n"


def test_cli_all_waiting(monkeypatch, capsys):
    monkeypatch.setattr(cli, "run", lambda claim_id, thread_id: "Done.")
    cli.main(["--all"])
    assert capsys.readouterr().out.count("Done.") == 25
