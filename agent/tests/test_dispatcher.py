import threading
import time
from collections.abc import Mapping
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.exceptions import ModelRateLimitError
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.types import RetryPolicy

from agent import checkpoints, claim, dispatcher, main, service
from backend import db
from backend.main import app


class RespondingModel(GenericFakeChatModel):
    responder: Any = None

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, *args, **kwargs):
        reply = self.responder(messages)
        return ChatResult(generations=[ChatGeneration(message=reply)])


class RateLimitAfterFirst(RespondingModel):
    calls: int = 0

    def _generate(self, messages, *args, **kwargs):
        self.calls += 1
        if self.calls > 1:
            raise ModelRateLimitError("rate limited")
        return super()._generate(messages, *args, **kwargs)


class AlwaysRateLimited(RespondingModel):
    def _generate(self, messages, *args, **kwargs):
        raise ModelRateLimitError("rate limited")


def tool_call(name, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": name}])


def with_usage(message, prompt=10, completion=2, total=12, cost=0.001):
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


def stub(*replies):
    pending = list(replies)
    return RespondingModel(messages=iter([]), responder=lambda _: pending.pop(0))


def claim_id_of(messages: list[BaseMessage]) -> str:
    for message in messages:
        if isinstance(message, HumanMessage):
            return str(message.content).split()[-1].rstrip(".")
    raise AssertionError("no human message")


def responder_for(outcomes: Mapping[str, tuple[str, float]]):
    def responder(messages: list[BaseMessage]) -> AIMessage:
        claim_id = claim_id_of(messages)
        decision, payout = outcomes[claim_id]
        if not any(isinstance(m, AIMessage) for m in messages):
            return with_usage(
                tool_call(
                    "record_decision",
                    claim_id=claim_id,
                    decision=decision,
                    payout=payout,
                    reason="Covered.",
                    policy_section="Section 3, Trip Delay",
                )
            )
        return with_usage(AIMessage(content=f"Decided {claim_id}."), 5, 1, 6, 0.0005)

    return responder


def model_for(outcomes: Mapping[str, tuple[str, float]]):
    return RespondingModel(messages=iter([]), responder=responder_for(outcomes))


@pytest.fixture(autouse=True)
def backend(monkeypatch):
    monkeypatch.setattr(main, "backend", lambda: TestClient(app))
    monkeypatch.setattr(
        dispatcher,
        "RETRY_POLICY",
        RetryPolicy(
            max_attempts=3,
            initial_interval=0.01,
            jitter=False,
            retry_on=dispatcher.RATE_LIMIT_ERRORS,
        ),
    )


def create_dispatch(n=3):
    return main.call(
        "POST",
        "/api/runs",
        {
            "kind": "dispatch",
            "n": n,
            "set_name": None,
            "tiny": False,
            "model": "openai/gpt-6-luna",
            "reasoning_effort": "low",
        },
    )


def record(claim_id):
    return main.call("GET", f"/api/claims/{claim_id}")


def query(sql, params=()):
    conn = db.connect()
    try:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def choose(monkeypatch, *claim_ids):
    monkeypatch.setattr(dispatcher, "dispatch_claims", lambda: list(claim_ids))


def test_dispatch_chooses_waiting_and_in_progress_claims_oldest_first(
    client, monkeypatch
):
    main.call("POST", "/api/claims/CLM-1002/start")
    main.call("POST", "/api/claims/CLM-1003/start")
    main.call(
        "POST",
        "/api/claims/CLM-1003/decision",
        {
            "decision": "decline",
            "payout": 0,
            "reason": "Excluded.",
            "policy_section": "Section 4, General Exclusions",
        },
    )
    worked: list[str] = []
    monkeypatch.setattr(
        claim,
        "work_claim",
        lambda cid, run_id=None, llm=None, version=None: worked.append(cid),
    )
    run = create_dispatch(n=25)
    dispatcher.run(run["run_id"], 25)

    expected = [
        c["claim_id"]
        for c in sorted(
            (
                c
                for c in main.call("GET", "/api/claims")
                if c["status"] in ("waiting", "in_progress")
            ),
            key=lambda c: (c["submitted_on"], c["claim_id"]),
        )
    ]
    saved = [
        row["claim_id"]
        for row in query(
            "SELECT claim_id FROM run_claims WHERE run_id = ? ORDER BY position",
            (run["run_id"],),
        )
    ]
    assert expected[:2] == ["CLM-1001", "CLM-1008"]
    assert saved == expected
    assert len(saw := worked) == 24
    assert "CLM-1002" in saw
    assert "CLM-1003" not in saw


def test_never_more_than_n_claims_work_at_once(client, monkeypatch):
    monkeypatch.setattr(
        main,
        "model",
        lambda: model_for({f"CLM-10{n:02d}": ("approve", 420) for n in range(1, 26)}),
    )
    active = 0
    most = 0
    starts: list[float] = []
    lock = threading.Lock()

    def fake_work(claim_id, run_id=None, llm=None, version=None):
        del llm, version
        nonlocal active, most
        with lock:
            active += 1
            most = max(most, active)
            starts.append(time.monotonic())
        time.sleep(0.02)
        with lock:
            active -= 1
        return ""

    monkeypatch.setattr(claim, "work_claim", fake_work)
    run = create_dispatch(n=3)
    dispatcher.run(run["run_id"], 3)
    assert len(starts) == 25
    assert most == 3


def test_rate_limit_carries_on_the_same_attempt_with_one_decision(client, monkeypatch):
    choose(monkeypatch, "CLM-1001")
    first = RateLimitAfterFirst(
        messages=iter([]),
        responder=lambda messages: with_usage(
            tool_call("get_claim", claim_id="CLM-1001")
        ),
    )
    continuation = stub(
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
    models = iter([first, continuation])
    monkeypatch.setattr(main, "model", lambda *args, **kwargs: next(models))
    run = create_dispatch(n=1)
    dispatcher.run(run["run_id"], 1)

    current = record("CLM-1001")
    assert current["status"] == "decided"
    assert current["attempts"] == 0
    assert current["payment"]["amount"] == 420
    tool_calls = [
        step["text"] for step in current["steps"] if step["kind"] == "tool_call"
    ]
    assert sum(text.startswith("get_claim") for text in tool_calls) == 1
    assert any(text.startswith("record_decision") for text in tool_calls)
    assert current["steps"][-1]["kind"] == "message"
    assert len(query("SELECT * FROM decisions")) == 1
    assert len(query("SELECT * FROM payments")) == 1
    with checkpoints.opened() as checkpointer:
        graph = claim.build_graph(
            stub(AIMessage(content="unused")), "Instructions.", checkpointer
        )
        saved = graph.get_state({"configurable": {"thread_id": current["thread_id"]}})
    assert not saved.next
    tool_names = [
        message.name
        for message in saved.values["messages"]
        if isinstance(message, ToolMessage)
    ]
    assert tool_names == ["get_claim", "record_decision"]

    calls = query("SELECT run_id, prompt_tokens, cost FROM model_calls ORDER BY rowid")
    assert [row["run_id"] for row in calls] == [run["run_id"]] * 3
    assert [row["prompt_tokens"] for row in calls] == [10, 20, 30]
    assert [row["cost"] for row in calls] == pytest.approx([0.001, 0.002, 0.003])
    works = query("SELECT run_id FROM claim_work")
    assert len(works) == 2
    assert all(row["run_id"] == run["run_id"] for row in works)


def test_rate_limit_retries_running_out_leave_claim_in_progress(client, monkeypatch):
    choose(monkeypatch, "CLM-1001")
    limited = AlwaysRateLimited(messages=iter([]), responder=lambda _: AIMessage())
    calls = 0

    def model():
        nonlocal calls
        calls += 1
        return limited

    monkeypatch.setattr(main, "model", lambda *args, **kwargs: model())
    run = create_dispatch(n=1)
    dispatcher.run(run["run_id"], 1)

    current = record("CLM-1001")
    assert current["status"] == "in_progress"
    assert current["attempts"] == 0
    assert current["decision"] is None
    assert current["payment"] is None
    assert calls == 3
    works = query("SELECT run_id FROM claim_work")
    assert len(works) == 3
    assert all(row["run_id"] == run["run_id"] for row in works)


def test_parallel_rate_limit_exhaustion_does_not_fail_the_dispatch(client, monkeypatch):
    choose(monkeypatch, "CLM-1001", "CLM-1002")
    limited = AlwaysRateLimited(messages=iter([]), responder=lambda _: AIMessage())
    calls = 0

    def model():
        nonlocal calls
        calls += 1
        return limited

    monkeypatch.setattr(main, "model", lambda *args, **kwargs: model())
    run = create_dispatch(n=2)
    dispatcher.run(run["run_id"], 2)
    for claim_id in ("CLM-1001", "CLM-1002"):
        current = record(claim_id)
        assert current["status"] == "in_progress"
        assert current["attempts"] == 0
        assert current["decision"] is None
    assert calls == 6
    works = query("SELECT claim_id FROM claim_work")
    assert len(works) == 6
    assert all(
        row["run_id"] == run["run_id"] for row in query("SELECT run_id FROM claim_work")
    )


def test_a_bad_claim_is_retried_once_referred_and_never_stops_the_dispatch(
    client, monkeypatch
):
    choose(monkeypatch, "CLM-1001", "CLM-1002")
    outcomes = {"CLM-1001": ("decline", 0.0), "CLM-1002": ("approve", 420.0)}

    def responder(messages):
        if claim_id_of(messages) == "CLM-1001":
            raise RuntimeError("model unavailable")
        return responder_for(outcomes)(messages)

    monkeypatch.setattr(
        main,
        "model",
        lambda *args, **kwargs: RespondingModel(messages=iter([]), responder=responder),
    )
    run = create_dispatch(n=2)
    dispatcher.run(run["run_id"], 2)

    bad = record("CLM-1001")
    assert bad["status"] == "decided"
    assert bad["attempts"] == 2
    assert bad["decision"]["decision"] == "refer"
    assert bad["decision"]["payout"] == 0
    assert bad["decision"]["policy_section"] == "Left for a handler"
    assert bad["payment"] is None
    assert bad["steps"][-1]["kind"] == "error"
    good = record("CLM-1002")
    assert good["status"] == "decided"
    assert good["decision"]["decision"] == "approve"
    assert good["payment"]["amount"] == 420
    assert len(query("SELECT * FROM payments")) == 1
    assert len(query("SELECT * FROM decisions")) == 2


def test_a_claim_that_fails_once_is_tried_again_in_the_same_dispatch(
    client, monkeypatch
):
    choose(monkeypatch, "CLM-1001")
    answer = responder_for({"CLM-1001": ("approve", 420.0)})
    responses = iter(
        [
            RuntimeError("model unavailable"),
            RuntimeError("model unavailable"),
            RuntimeError("model unavailable"),
            answer,
            answer,
        ]
    )

    def responder(messages):
        result = next(responses)
        if isinstance(result, Exception):
            raise result
        return result(messages)

    monkeypatch.setattr(
        main,
        "model",
        lambda *args, **kwargs: RespondingModel(messages=iter([]), responder=responder),
    )
    run = create_dispatch(n=1)
    dispatcher.run(run["run_id"], 1)
    current = record("CLM-1001")
    assert current["status"] == "decided"
    assert current["attempts"] == 1
    assert current["payment"]["amount"] == 420
    assert len(query("SELECT * FROM decisions")) == 1
    assert len(query("SELECT * FROM payments")) == 1
    assert len(query("SELECT * FROM model_calls")) == 2


def test_a_stopped_dispatch_claim_is_carried_on_with_usage_in_the_new_run(
    client, monkeypatch
):
    choose(monkeypatch, "CLM-1001")
    old_run = create_dispatch(n=1)

    class CrashAfterFirst(RespondingModel):
        calls: int = 0

        def _generate(self, messages, *args, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return ChatResult(
                    generations=[
                        ChatGeneration(
                            message=with_usage(
                                tool_call("get_claim", claim_id="CLM-1001"),
                                10,
                                2,
                                12,
                                0.001,
                            )
                        )
                    ]
                )
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        claim.work_claim(
            "CLM-1001",
            old_run["run_id"],
            CrashAfterFirst(messages=iter([]), responder=lambda _: AIMessage()),
        )
    crashed = record("CLM-1001")
    assert crashed["status"] == "in_progress"
    assert crashed["attempts"] == 0
    main.call("POST", f"/api/runs/{old_run['run_id']}/finish", {"status": "stopped"})

    continuation = stub(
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
    monkeypatch.setattr(main, "model", lambda *args, **kwargs: continuation)
    new_run = create_dispatch(n=1)
    dispatcher.run(new_run["run_id"], 1)

    current = record("CLM-1001")
    assert current["status"] == "decided"
    assert current["attempts"] == 0
    assert current["thread_id"] == crashed["thread_id"]
    assert current["payment"]["amount"] == 420
    assert len(query("SELECT * FROM decisions")) == 1
    assert len(query("SELECT * FROM payments")) == 1
    calls = query("SELECT run_id FROM model_calls ORDER BY rowid")
    assert [row["run_id"] for row in calls] == [
        old_run["run_id"],
        new_run["run_id"],
        new_run["run_id"],
    ]
    works = query("SELECT run_id FROM claim_work ORDER BY rowid")
    assert [row["run_id"] for row in works] == [old_run["run_id"], new_run["run_id"]]


def test_a_held_approval_does_not_block_the_dispatch(client, monkeypatch):
    choose(monkeypatch, "CLM-1001", "CLM-1002")
    outcomes = {"CLM-1001": ("approve", 1500.0), "CLM-1002": ("approve", 420.0)}
    monkeypatch.setattr(main, "model", lambda *args, **kwargs: model_for(outcomes))
    run = create_dispatch(n=2)
    dispatcher.run(run["run_id"], 2)

    held = record("CLM-1001")
    assert held["status"] == "awaiting_signoff"
    assert held["payment"] is None
    paid = record("CLM-1002")
    assert paid["status"] == "decided"
    assert paid["payment"]["amount"] == 420
    assert len(query("SELECT * FROM payments")) == 1


def test_a_dispatch_skips_a_claim_the_service_is_resuming(client, monkeypatch):
    worked: list[str] = []
    monkeypatch.setattr(
        claim,
        "work_claim",
        lambda cid, run_id=None, llm=None, version=None: worked.append(cid),
    )
    run = create_dispatch(n=25)
    with service.resuming("CLM-1001"):
        dispatcher.run(run["run_id"], 25)
    assert "CLM-1001" not in worked
    assert len(worked) == 24
    saved = {
        row["claim_id"]
        for row in query(
            "SELECT claim_id FROM run_claims WHERE run_id = ?", (run["run_id"],)
        )
    }
    assert "CLM-1001" not in saved


def test_a_concurrent_swarm_has_no_database_locked(client, monkeypatch):
    outcomes = {
        c["claim_id"]: ("approve", 420.0) for c in main.call("GET", "/api/claims")
    }
    monkeypatch.setattr(main, "model", lambda *args, **kwargs: model_for(outcomes))
    run = create_dispatch(n=25)
    dispatcher.run(run["run_id"], 25)
    claims = main.call("GET", "/api/claims")
    assert {c["status"] for c in claims} == {"decided"}
    payments = query("SELECT amount FROM payments")
    assert len(payments) == 25
    assert all(row["amount"] == 420 for row in payments)
    assert len(query("SELECT * FROM decisions")) == 25
    for saved_claim in claims:
        assert not any(
            "database is locked" in step["text"]
            for step in record(saved_claim["claim_id"])["steps"]
        )
