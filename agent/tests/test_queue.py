import json

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from agent import claim, main
from agent.queue import RunState, make_tools, run_queue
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


def decided(claim_id, decision="approve", payout=100):
    return stub(
        tool_call("get_claim", claim_id=claim_id),
        tool_call(
            "record_decision",
            claim_id=claim_id,
            decision=decision,
            payout=payout,
            reason="Covered.",
            policy_section="Section 3, Trip Delay",
        ),
        AIMessage(content=f"{claim_id}: {decision}"),
    )


def undecided():
    return stub(AIMessage(content="I cannot decide this claim."))


def models(*scripts):
    remaining = list(scripts)

    def make():
        if not remaining:
            raise AssertionError("no claim model was scripted")
        return remaining.pop(0)

    return make


def tools_for(limit, *scripts, started=()):
    state = RunState(limit=limit, started=set(started))
    tools = {t.name: t for t in make_tools("RUN-test", state, models(*scripts))}
    return state, tools


def record(claim_id):
    return main.call("GET", f"/api/claims/{claim_id}")


def test_list_waiting_claims_shows_attempts_and_room():
    state, tools = tools_for(2)
    listing = json.loads(tools["list_waiting_claims"].invoke({}))
    assert listing["can_start"] == 2
    assert len(listing["claims"]) == 25
    assert listing["claims"][0] == {
        "claim_id": "CLM-1001",
        "claim_type": "trip_delay",
        "amount_claimed": 420,
        "attempts": 0,
    }
    state.started.add("CLM-1001")
    assert json.loads(tools["list_waiting_claims"].invoke({}))["can_start"] == 1


def test_the_cap_refuses_a_third_claim():
    state, tools = tools_for(2, decided("CLM-1001"), decided("CLM-1002"))
    assert tools["work_claim"].invoke({"claim_id": "CLM-1001"}).startswith("CLM-1001:")
    assert tools["work_claim"].invoke({"claim_id": "CLM-1002"}).startswith("CLM-1002:")
    refused = tools["work_claim"].invoke({"claim_id": "CLM-1003"})
    assert "cap of 2" in refused
    assert state.remaining == 0
    assert record("CLM-1001")["status"] == "decided"
    assert record("CLM-1002")["status"] == "decided"
    assert record("CLM-1003")["status"] == "waiting"
    assert (
        len([c for c in main.call("GET", "/api/claims") if c["status"] == "waiting"])
        == 23
    )


def test_a_failed_claim_goes_back_and_is_tried_again():
    state, tools = tools_for(1, undecided(), decided("CLM-1001"))
    first = tools["work_claim"].invoke({"claim_id": "CLM-1001"})
    assert "back in the queue for one more try" in first
    assert record("CLM-1001")["status"] == "waiting"
    assert record("CLM-1001")["attempts"] == 1

    second = tools["work_claim"].invoke({"claim_id": "CLM-1001"})
    assert "CLM-1001: CLM-1001: approve" in second
    assert record("CLM-1001")["status"] == "decided"
    assert state.remaining == 0


def test_two_failures_are_left_for_a_handler():
    _, tools = tools_for(1, undecided(), undecided())
    assert "one more try" in tools["work_claim"].invoke({"claim_id": "CLM-1001"})
    second = tools["work_claim"].invoke({"claim_id": "CLM-1001"})
    assert "left for a handler" in second
    record_ = record("CLM-1001")
    assert record_["status"] == "decided"
    assert record_["attempts"] == 2
    assert record_["decision"]["decision"] == "refer"
    assert record_["decision"]["payout"] == 0
    assert record_["payment"] is None


def test_the_todo_list_is_stored():
    queue = stub(
        tool_call(
            "write_todos",
            todos=[
                {"task": "Work CLM-1001", "status": "in_progress"},
                {"task": "Write the summary", "status": "pending"},
            ],
        ),
        tool_call("work_claim", claim_id="CLM-1001"),
        tool_call(
            "write_todos",
            todos=[
                {"task": "Work CLM-1001", "status": "done"},
                {"task": "Write the summary", "status": "in_progress"},
            ],
        ),
        AIMessage(content="Worked one claim."),
    )
    summary = run_queue(1, "run-1", queue, models(decided("CLM-1001")))
    assert summary == "Worked one claim."
    current = main.call("GET", "/api/runs/current")
    assert current["todos"] == [
        {"task": "Work CLM-1001", "status": "done"},
        {"task": "Write the summary", "status": "in_progress"},
    ]
    assert current["summary"] == "Worked one claim."
    assert current["finished_at"]


def test_a_failed_claim_does_not_stop_the_run():
    queue = stub(
        tool_call("work_claim", claim_id="CLM-1001"),
        tool_call("work_claim", claim_id="CLM-1002"),
        AIMessage(content="Two claims worked."),
    )
    run_queue(2, "run-2", queue, models(undecided(), decided("CLM-1002")))
    assert record("CLM-1001")["status"] == "waiting"
    assert record("CLM-1001")["attempts"] == 1
    assert record("CLM-1002")["status"] == "decided"
    assert main.call("GET", "/api/runs/current")["summary"] == "Two claims worked."


def test_a_failed_claim_is_tried_again_in_the_run():
    queue = stub(
        tool_call("work_claim", claim_id="CLM-1001"),
        tool_call("work_claim", claim_id="CLM-1001"),
        AIMessage(content="Decided after a retry."),
    )
    run_queue(1, "run-retry", queue, models(undecided(), decided("CLM-1001")))
    record_ = record("CLM-1001")
    assert record_["status"] == "decided"
    assert record_["attempts"] == 1


def test_the_cap_applies_to_a_whole_run():
    queue = stub(
        tool_call("work_claim", claim_id="CLM-1001"),
        tool_call("work_claim", claim_id="CLM-1002"),
        tool_call("work_claim", claim_id="CLM-1003"),
        AIMessage(content="Worked two claims."),
    )
    run_queue(
        2,
        "run-cap",
        queue,
        models(decided("CLM-1001"), decided("CLM-1002")),
    )
    statuses = [c["status"] for c in main.call("GET", "/api/claims")]
    assert statuses.count("decided") == 2
    assert statuses.count("waiting") == 23


def test_the_missed_claims_check_sends_the_agent_back():
    queue = stub(
        tool_call("work_claim", claim_id="CLM-1001"),
        AIMessage(content="All done."),
        tool_call("work_claim", claim_id="CLM-1002"),
        AIMessage(content="All done."),
    )
    summary = run_queue(
        2,
        "run-missed",
        queue,
        models(decided("CLM-1001"), decided("CLM-1002")),
    )
    assert summary == "All done."
    assert record("CLM-1001")["status"] == "decided"
    assert record("CLM-1002")["status"] == "decided"


def test_two_reminders_then_the_agent_is_let_go():
    queue = stub(
        tool_call("work_claim", claim_id="CLM-1001"),
        AIMessage(content="Try 1."),
        AIMessage(content="Try 2."),
        AIMessage(content="Try 3."),
    )
    summary = run_queue(2, "run-reminders", queue, models(decided("CLM-1001")))
    assert summary == "Try 3."
    assert record("CLM-1002")["status"] == "waiting"


def test_a_queue_error_finishes_the_run_and_releases_claims(client):
    client.post("/api/claims/CLM-1009/start")
    summary = run_queue(5, "run-error", FailingModel(messages=iter([])), models())
    assert "stopped with an error" in summary
    record_ = record("CLM-1009")
    assert record_["status"] == "waiting"
    assert record_["attempts"] == 1
    current = main.call("GET", "/api/runs/current")
    assert "stopped with an error" in current["summary"]
    assert current["finished_at"]
    assert not [
        c for c in main.call("GET", "/api/claims") if c["status"] == "in_progress"
    ]


def test_a_queue_run_recovers_in_progress_and_finishes_the_stopped_run():
    old_run = main.call("POST", "/api/runs", {"limit": 2})
    main.call(
        "PUT",
        f"/api/runs/{old_run['run_id']}/todos",
        {"todos": [{"task": "Work CLM-1001", "status": "pending"}]},
    )
    claim.run(
        "CLM-1001",
        stub(
            tool_call(
                "record_decision",
                claim_id="CLM-1001",
                decision="approve",
                payout=1500,
                reason="Covered.",
                policy_section="Section 3, Trip Delay",
            ),
            AIMessage(content="Decided: approve."),
        ),
    )
    paused = record("CLM-1001")
    assert paused["status"] == "awaiting_signoff"
    signed = main.call(
        "POST", "/api/claims/CLM-1001/sign-off", {"handler_id": "HND-01"}
    )
    assert signed["status"] == "in_progress"
    assert signed["payment"] is None

    queue = stub(
        tool_call("work_claim", claim_id="CLM-1002"),
        AIMessage(content="Worked one claim."),
    )
    summary = run_queue(
        1,
        "run-new",
        queue,
        models(StubModel(messages=iter([])), decided("CLM-1002")),
    )
    assert summary == "Worked one claim."

    conn = db.connect()
    try:
        old = conn.execute(
            "SELECT finished_at, summary FROM runs WHERE run_id = ?",
            (old_run["run_id"],),
        ).fetchone()
    finally:
        conn.close()
    assert old["finished_at"]
    assert "stopped" in old["summary"]
    assert "picked up by the next run" in old["summary"]

    current = main.call("GET", "/api/runs/current")
    assert current["run_id"] != old_run["run_id"]
    assert current["limit"] == 1
    assert current["summary"] == "Worked one claim."
    assert current["finished_at"]

    recovered = record("CLM-1001")
    assert recovered["status"] == "decided"
    assert recovered["thread_id"] == paused["thread_id"]
    assert recovered["attempts"] == 0
    assert recovered["payment"]["amount"] == 1500
    assert recovered["payment"]["handler_name"] == "Dana Whitfield"

    started = record("CLM-1002")
    assert started["status"] == "decided"
    assert started["payment"]["amount"] == 100
    assert started["attempts"] == 0
    statuses = [c["status"] for c in main.call("GET", "/api/claims")]
    assert statuses.count("decided") == 2
    assert statuses.count("waiting") == 23
    assert statuses.count("in_progress") == 0
