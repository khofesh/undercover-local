"""Langfuse tracing for the UnderCover Agent, on when Langfuse's keys are set."""

import os
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from functools import cache
from typing import Any

from langchain_core.runnables import RunnableConfig
from langchain_core.runnables.config import var_child_runnable_config
from langfuse import Langfuse, propagate_attributes
from langfuse.langchain import CallbackHandler
from langfuse.span_filter import is_default_export_span
from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.sdk.trace import ReadableSpan

MIDDLEWARE_HOOKS = (".before_model", ".after_model")


def enabled() -> bool:
    """Trace when Langfuse's keys are set, unless LANGFUSE_TRACING_ENABLED is false."""
    keys = os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY")
    switch = os.getenv("LANGFUSE_TRACING_ENABLED", "true").lower()
    return bool(keys) and switch != "false"


def exported(span: ReadableSpan) -> bool:
    """Send Langfuse's default spans, but not the middleware's hooks around the model.

    Each hook is a span that repeats the whole conversation as its input and output,
    and has no children, so dropping it leaves the trace tree whole.
    """
    return is_default_export_span(span) and not span.name.endswith(MIDDLEWARE_HOOKS)


@cache
def client() -> Langfuse:
    """Return the Langfuse client, made once with the span filter.

    The CallbackHandler finds this same client by its public key.
    """
    return Langfuse(should_export_span=exported)


class Observation:
    """The agent's observation in Langfuse, or a stand-in when tracing is off."""

    def __init__(self, observation: Any = None):
        self.observation = observation

    def finish(self, output: Any) -> None:
        """Record what the agent produced."""
        if self.observation is not None:
            self.observation.update(output=output)


@contextmanager
def agent(
    name: str, input: Any, *, session: str | None = None, **metadata: Any
) -> Iterator[Observation]:
    """Trace one agent's run as an agent observation, with the run's metadata.

    A queue run opens the trace for the run. Claim work opens a trace of its own
    in the claim's session, clear of a queue run's trace, so one claim's work
    stays together and never mixes with another claim's. Nested under another
    agent without a session, as a claim agent used to be in a queue run, it
    leaves the trace's own attributes alone, and starts clear of the outer
    agent's LangChain run, so the outer agent's handler does not record the
    inner agent's steps a second time.
    """
    if not enabled():
        yield Observation()
        return
    outer_run = var_child_runnable_config.set(None)
    with ExitStack() as stack:
        stack.callback(var_child_runnable_config.reset, outer_run)
        if session is not None:
            token = otel_context.attach(Context())
            stack.callback(otel_context.detach, token)
        if (
            session is not None
            or not trace.get_current_span().get_span_context().is_valid
        ):
            stack.enter_context(
                propagate_attributes(
                    trace_name=name,
                    session_id=session,
                    metadata=metadata,
                    tags=metadata.get("langfuse_tags"),
                )
            )
        observation = stack.enter_context(
            client().start_as_current_observation(
                as_type="agent", name=name, input=input, metadata=metadata
            )
        )
        yield Observation(observation)


def config(thread_id: str, graph: str) -> RunnableConfig:
    """Return the config to stream an agent with: its thread and the Langfuse handler.

    The graph's run name keeps the queue's and the claim's LangGraph runs apart in
    the trace.
    """
    result: RunnableConfig = {"configurable": {"thread_id": thread_id}}
    if enabled():
        client()
        result["callbacks"] = [CallbackHandler()]
        result["run_name"] = graph
    return result


def flush() -> None:
    """Send any traces still queued, before a short-lived process exits."""
    if enabled():
        client().flush()
