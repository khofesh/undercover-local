from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from agent import checkpoints, dispatcher, main
from backend import db
from backend.main import app


class RespondingModel(GenericFakeChatModel):
    responder: Any = None

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, *args, **kwargs):
        reply = self.responder(messages)
        return ChatResult(generations=[ChatGeneration(message=reply)])


def tool_call(name, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": name}])


def claim_id_of(messages: list[BaseMessage]) -> str:
    for message in messages:
        if isinstance(message, HumanMessage):
            return str(message.content).split()[-1].rstrip(".")
    raise AssertionError("no human message")


@pytest.fixture(autouse=True)
def backend(monkeypatch):
    monkeypatch.setattr(main, "backend", lambda: TestClient(app))


def create_evaluation(tiny=True, n=5):
    return main.call(
        "POST",
        "/api/runs",
        {
            "kind": "evaluation",
            "n": n,
            "set_name": "evaluation",
            "tiny": tiny,
            "model": "openai/gpt-6-luna",
            "reasoning_effort": "low",
        },
    )


def query(sql, params=()):
    conn = db.connect()
    try:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def test_copies_are_not_selected_by_a_dispatch():
    create_evaluation()
    chosen = dispatcher.dispatch_claims()
    assert len(chosen) == 25
    assert not any(claim_id.startswith("EVAL-") for claim_id in chosen)


def test_held_approval_copy_finishes_with_its_checkpoint_thread_cleared(monkeypatch):
    run = create_evaluation()

    def responder(messages):
        claim_id = claim_id_of(messages)
        if not any(isinstance(message, AIMessage) for message in messages):
            return tool_call(
                "record_decision",
                claim_id=claim_id,
                decision="approve",
                payout=1500,
                reason="Covered.",
                policy_section="Section 3, Trip Delay",
            )
        return AIMessage(content="Decided: approve.")

    monkeypatch.setattr(
        main,
        "model",
        lambda *args, **kwargs: RespondingModel(messages=iter([]), responder=responder),
    )
    dispatcher.run(run["run_id"], 5, run["claim_ids"])
    main.call("POST", f"/api/runs/{run['run_id']}/finish", {"status": "finished"})

    assert len(query("SELECT * FROM decisions")) == 5
    assert query("SELECT * FROM payments") == []
    thread_ids = []
    for copy_id in run["claim_ids"]:
        copy = main.call("GET", f"/api/claims/{copy_id}")
        assert copy["status"] == "awaiting_signoff"
        assert copy["decision"]["decision"] == "approve"
        assert copy["decision"]["payout"] == 1500
        assert copy["payment"] is None
        assert copy["thread_id"]
        thread_ids.append(copy["thread_id"])
    conn = checkpoints.connect()
    try:
        for thread_id in thread_ids:
            assert (
                conn.execute(
                    "SELECT COUNT(*) FROM checkpoints WHERE thread_id = ?",
                    (thread_id,),
                ).fetchone()[0]
                == 0
            )
    finally:
        conn.close()

    evaluation = main.call("GET", f"/api/evaluations/{run['run_id']}")
    assert evaluation["status"] == "finished"
    assert len(evaluation["claims"]) == 5
    assert all(
        row["agent_decision"] == "approve" and row["agent_payout"] == 1500
        for row in evaluation["claims"]
    )


def test_a_failed_copy_behaves_as_a_dispatch_failure(monkeypatch):
    run = create_evaluation()
    copy_id = run["claim_ids"][0]

    def responder(messages):
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(
        main,
        "model",
        lambda *args, **kwargs: RespondingModel(messages=iter([]), responder=responder),
    )
    dispatcher.run(run["run_id"], 1, [copy_id])
    copy = main.call("GET", f"/api/claims/{copy_id}")
    assert copy["status"] == "decided"
    assert copy["attempts"] == 2
    assert copy["decision"]["decision"] == "refer"
    assert copy["decision"]["payout"] == 0
    assert copy["decision"]["policy_section"] == "Left for a handler"
    assert copy["payment"] is None
    assert len(query("SELECT * FROM decisions")) == 1
    assert query("SELECT * FROM payments") == []
    works = query(
        "SELECT run_id, seconds FROM claim_work WHERE claim_id = ? ORDER BY rowid",
        (copy_id,),
    )
    assert len(works) == 2
    assert all(row["run_id"] == run["run_id"] for row in works)
    assert all(row["seconds"] > 0 for row in works)
    main.call("POST", f"/api/runs/{run['run_id']}/finish", {"status": "finished"})
    detail = main.call("GET", f"/api/evaluations/{run['run_id']}")
    scored = next(row for row in detail["claims"] if row["claim_id"] == copy_id)
    assert scored["seconds"] == pytest.approx(sum(row["seconds"] for row in works))
    assert scored["cost"] == 0
