import pytest
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.util.instrumentation import InstrumentationScope

from agent import tracing


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")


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
