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

from agent import claim, main, tracing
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


def test_claim_work_in_a_run_tags_the_trace_and_alone_has_no_run_tag(
    tracing_on,
    fake,
    monkeypatch,
):
    client, propagated, attached = fake
    monkeypatch.setattr(main, "backend", lambda: TestClient(app))

    def decline(claim_id: str) -> StubModel:
        return StubModel(
            messages=iter(
                [
                    tool_call(
                        "record_decision",
                        claim_id=claim_id,
                        decision="decline",
                        payout=0,
                        reason="Excluded.",
                        policy_section="Section 4, General Exclusions",
                    ),
                    AIMessage(content="Decided: decline."),
                ]
            )
        )

    claim.work_claim("CLM-1001", "RUN-12345678", decline("CLM-1001"))
    claim.work_claim("CLM-1002", None, decline("CLM-1002"))

    claim_calls = [
        entry for entry in propagated if entry["trace_name"] == "claim-agent"
    ]
    assert len(claim_calls) == 2
    run_entry, alone_entry = claim_calls
    assert len({entry["session_id"] for entry in claim_calls}) == 2
    assert run_entry["session_id"].startswith("CLM-1001-")
    assert run_entry["metadata"]["claim_id"] == "CLM-1001"
    assert run_entry["metadata"]["thread_id"] == run_entry["session_id"]
    assert run_entry["metadata"]["run_id"] == "RUN-12345678"
    assert run_entry["metadata"]["langfuse_tags"] == ["RUN-12345678"]
    assert run_entry["tags"] == ["RUN-12345678"]
    assert alone_entry["session_id"].startswith("CLM-1002-")
    assert "run_id" not in alone_entry["metadata"]
    assert "langfuse_tags" not in alone_entry["metadata"]
    assert alone_entry["tags"] is None
    assert len(attached) == 2
    assert all(
        not trace.get_current_span(context).get_span_context().is_valid
        for context in attached
    )
    assert [entry["name"] for entry in client.started] == [
        "claim-agent",
        "claim-agent",
    ]


def test_claim_work_in_a_round_is_tagged_with_both_run_and_round(
    tracing_on, fake, monkeypatch
):
    client, propagated, attached = fake
    del attached
    monkeypatch.setattr(main, "backend", lambda: TestClient(app))

    model = StubModel(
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
    )
    control = claim.RoundControl("RND-round1")
    claim.work_claim("CLM-1001", "RUN-12345678", model, control=control)
    claim_calls = [
        entry for entry in propagated if entry["trace_name"] == "claim-agent"
    ]
    assert len(claim_calls) == 1
    entry = claim_calls[0]
    assert entry["session_id"].startswith("CLM-1001-")
    assert entry["metadata"]["run_id"] == "RUN-12345678"
    assert entry["metadata"]["round_id"] == "RND-round1"
    assert entry["metadata"]["langfuse_tags"] == ["RUN-12345678", "RND-round1"]
    assert entry["tags"] == ["RUN-12345678", "RND-round1"]
    assert [item["name"] for item in client.started] == ["claim-agent"]
