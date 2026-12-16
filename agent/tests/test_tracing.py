import contextlib
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.util.instrumentation import InstrumentationScope

from agent import main, tracing
from agent.queue import run_queue
from backend.main import app


class FakeClient:
    def __init__(self) -> None:
        self.started: list[dict[str, Any]] = []
        self.outputs: list[Any] = []

    @contextlib.contextmanager
    def start_as_current_observation(self, **kwargs: Any) -> Iterator[Any]:
        self.started.append(kwargs)

        class FakeObservation:
            def update(self, output: Any = None, **rest: Any) -> None:
                self_client.outputs.append(output)

        self_client = self
        yield FakeObservation()


@pytest.fixture
def fake(monkeypatch):
    client = FakeClient()
    propagated: list[dict[str, Any]] = []
    attached: list[Any] = []

    @contextlib.contextmanager
    def fake_propagate(**kwargs: Any) -> Iterator[None]:
        propagated.append(kwargs)
        yield

    original_attach = tracing.otel_context.attach

    def attach(context: Any) -> Any:
        attached.append(context)
        return original_attach(context)

    monkeypatch.setattr(tracing, "client", lambda: client)
    monkeypatch.setattr(tracing, "propagate_attributes", fake_propagate)
    monkeypatch.setattr(tracing, "CallbackHandler", BaseCallbackHandler)
    monkeypatch.setattr(tracing.otel_context, "attach", attach)
    return client, propagated, attached


class StubModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def tool_call(name, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": name}])


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")


@pytest.fixture
def tracing_on(keys, monkeypatch):
    monkeypatch.setenv("LANGFUSE_TRACING_ENABLED", "true")


def span(name, scope="langfuse-sdk"):
    return ReadableSpan(name=name, instrumentation_scope=InstrumentationScope(scope))


def test_tracing_is_off_without_keys(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_TRACING_ENABLED", raising=False)
    assert not tracing.enabled()


def test_tracing_is_on_with_keys(keys, monkeypatch):
    monkeypatch.delenv("LANGFUSE_TRACING_ENABLED")
    assert tracing.enabled()


def test_the_switch_turns_tracing_off(keys):
    assert not tracing.enabled()


def test_without_tracing_the_config_has_only_the_thread():
    assert tracing.config("CLM-1001-abc", "claim-graph") == {
        "configurable": {"thread_id": "CLM-1001-abc"}
    }


def test_without_tracing_the_agent_records_nothing():
    with tracing.agent("claim-agent", {"claim_id": "CLM-1001"}) as observation:
        observation.finish({"status": "decided"})
    assert observation.observation is None


def test_the_middleware_hooks_are_not_sent():
    assert not tracing.exported(span("ModelCallLimitMiddleware.before_model"))
    assert not tracing.exported(span("MissedClaims.after_model"))


def test_the_agents_steps_are_sent():
    assert tracing.exported(span("claim-agent"))
    assert tracing.exported(span("read_section"))


def test_other_libraries_spans_are_not_sent():
    assert not tracing.exported(span("GET /api/claims", scope="httpx"))


def test_without_tracing_no_client_is_created(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.setenv("LANGFUSE_TRACING_ENABLED", "false")

    def no_client():
        raise AssertionError("the Langfuse client must not be created")

    monkeypatch.setattr(tracing, "client", no_client)
    with tracing.agent(
        "claim-agent",
        {"claim_id": "CLM-1001"},
        session="CLM-1001-abc",
        claim_id="CLM-1001",
        thread_id="CLM-1001-abc",
        run_id="RUN-1",
    ) as observation:
        observation.finish({"status": "decided"})
    assert observation.observation is None
    assert tracing.config("CLM-1001-abc", "claim-graph") == {
        "configurable": {"thread_id": "CLM-1001-abc"}
    }
    tracing.flush()


def test_claim_work_uses_the_thread_as_its_session_and_keeps_metadata(tracing_on, fake):
    client, propagated, attached = fake
    metadata = {
        "claim_id": "CLM-1001",
        "thread_id": "CLM-1001-abc",
        "run_id": "RUN-1",
    }
    with tracing.agent(
        "claim-agent",
        {"claim_id": "CLM-1001"},
        session="CLM-1001-abc",
        **metadata,
    ) as observation:
        observation.finish({"status": "decided"})
    with tracing.agent(
        "claim-agent",
        {"claim_id": "CLM-1001"},
        session="CLM-1001-abc",
        **metadata,
    ):
        pass

    assert [entry["session_id"] for entry in propagated] == [
        "CLM-1001-abc",
        "CLM-1001-abc",
    ]
    assert propagated[0]["trace_name"] == "claim-agent"
    assert propagated[0]["metadata"] == metadata
    assert client.started[0]["metadata"] == metadata
    assert client.outputs == [{"status": "decided"}]
    assert len(attached) == 2
    assert not trace.get_current_span(attached[0]).get_span_context().is_valid


def test_a_queue_run_keeps_claim_sessions_separate(tracing_on, fake, monkeypatch):
    client, propagated, attached = fake
    monkeypatch.setattr(main, "backend", lambda: TestClient(app))

    queue_model = StubModel(
        messages=iter(
            [
                tool_call("work_claim", claim_id="CLM-1001"),
                tool_call("work_claim", claim_id="CLM-1002"),
                AIMessage(content="Worked two claims."),
            ]
        )
    )
    claim_models = iter(
        [
            StubModel(
                messages=iter(
                    [
                        tool_call(
                            "record_decision",
                            claim_id="CLM-1001",
                            decision="decline",
                            payout=0,
                            reason="Excluded.",
                            policy_section="Section 4, General Exclusions",
                        ),
                        AIMessage(content="Decided: decline."),
                    ]
                )
            ),
            StubModel(
                messages=iter(
                    [
                        tool_call(
                            "record_decision",
                            claim_id="CLM-1002",
                            decision="decline",
                            payout=0,
                            reason="Excluded.",
                            policy_section="Section 4, General Exclusions",
                        ),
                        AIMessage(content="Decided: decline."),
                    ]
                )
            ),
        ]
    )

    summary = run_queue(2, "run-trace", queue_model, lambda: next(claim_models))
    assert summary == "Worked two claims."

    queue_calls = [
        entry for entry in propagated if entry["trace_name"] == "queue-agent"
    ]
    claim_calls = [
        entry for entry in propagated if entry["trace_name"] == "claim-agent"
    ]
    assert len(queue_calls) == 1
    assert queue_calls[0]["session_id"] is None
    assert queue_calls[0]["metadata"]["run_id"].startswith("RUN-")
    assert len(claim_calls) == 2
    sessions = [entry["session_id"] for entry in claim_calls]
    assert len(set(sessions)) == 2
    assert all(session and session.startswith("CLM-100") for session in sessions)
    for entry in claim_calls:
        assert entry["metadata"]["run_id"] == queue_calls[0]["metadata"]["run_id"]
        assert entry["metadata"]["thread_id"] == entry["session_id"]
        assert entry["metadata"]["claim_id"] in entry["session_id"]
    assert len(attached) == 2
    assert all(
        not trace.get_current_span(context).get_span_context().is_valid
        for context in attached
    )
    assert [entry["name"] for entry in client.started] == [
        "queue-agent",
        "claim-agent",
        "claim-agent",
    ]
