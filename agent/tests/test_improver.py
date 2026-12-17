from typing import Any
from uuid import uuid4

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import Field

from agent import claim, improver


class ScriptedModel(GenericFakeChatModel):
    responder: Any = None
    seen: list[list[Any]] = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, *args, **kwargs):
        self.seen.append(list(messages))
        reply = self.responder(messages)
        return ChatResult(generations=[ChatGeneration(message=reply)])


def tool_call(name: str, **args: Any) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": uuid4().hex}],
    )


ALLOWED = {
    "openai/gpt-6-luna": {
        "reasoning_efforts": ["none", "low", "medium"],
        "input_price": 0.1,
        "output_price": 0.5,
    }
}


def test_improver_model_settings_default_and_free_mode(monkeypatch):
    monkeypatch.delenv("MODEL_NAME", raising=False)
    assert improver.model_settings() == ("openai/gpt-6-luna", "medium")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    model = improver.improver_model()
    assert model.model_name == "openai/gpt-6-luna"
    assert model.reasoning_effort == "medium"
    assert model.request_timeout == improver.MODEL_TIMEOUT
    assert model.rate_limiter is not None
    assert model.model_kwargs["parallel_tool_calls"] is False

    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    assert improver.model_settings() == ("openrouter/free", "default")
    free = improver.improver_model()
    assert free.model_name == "openrouter/free"
    assert free.reasoning_effort is None


def test_validate_change_checks_models_efforts_claims_and_reason():
    good = {
        "instructions": "Add a general rule about delays.",
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        "reason": "Better decisions.",
    }
    assert improver.validate_change(good, ALLOWED) is None
    assert "isn't allowed" in (
        improver.validate_change(good | {"model": "other/model"}, ALLOWED) or ""
    )
    assert "isn't allowed" in (
        improver.validate_change(good | {"reasoning_effort": "high"}, ALLOWED) or ""
    )
    assert "must not name a claim" in (
        improver.validate_change(
            good | {"instructions": "Fix CLM-1001 by approving it."}, ALLOWED
        )
        or ""
    )
    assert "must not name a claim" in (
        improver.validate_change(
            good | {"instructions": "Fix EVAL-abc-CLM-1001."}, ALLOWED
        )
        or ""
    )
    assert improver.validate_change(good | {"reason": ""}, ALLOWED) is not None


def test_the_four_tools_have_the_lab_names():
    control = claim.RoundControl("RND-1")
    tools = improver.make_tools(
        "RND-1",
        control,
        ALLOWED,
        lambda round_id, ctrl: "ran",
    )
    assert [tool.name for tool in tools] == [
        "read_results",
        "propose_change",
        "run_evaluation",
        "propose_recipe",
    ]


def test_invalid_proposals_go_back_to_the_improver_without_a_handler():
    replies = [
        tool_call(
            "propose_change",
            instructions="A rule.",
            model="other/model",
            reasoning_effort="low",
            reason="Try it.",
        ),
        tool_call(
            "propose_change",
            instructions="Fix CLM-1001.",
            model="openai/gpt-6-luna",
            reasoning_effort="low",
            reason="Try it.",
        ),
        tool_call(
            "propose_change",
            instructions="A general rule about delays.",
            model="openai/gpt-6-luna",
            reasoning_effort="low",
            reason="Try it.",
        ),
    ]

    def responder(messages):
        del messages
        return replies.pop(0)

    model = ScriptedModel(messages=iter([]), responder=responder)
    control = claim.RoundControl("RND-1")
    setup = improver.ImproverSetup(
        recipe="1. Read results.",
        round_id="RND-1",
        control=control,
        models_allowed=ALLOWED,
        run_round_evaluation=lambda round_id, ctrl: "not called",
    )
    graph = improver.make_improver(setup, InMemorySaver(), model)
    config = {"configurable": {"thread_id": "round-test"}}
    result = graph.invoke(
        {"messages": [{"role": "user", "content": "Carry out a round."}]},
        config,
    )
    assert "__interrupt__" in result
    request = result["__interrupt__"][0].value["action_requests"][0]
    assert request["name"] == "propose_change"
    assert request["args"]["model"] == "openai/gpt-6-luna"
    assert request["args"]["instructions"] == "A general rule about delays."
    tool_messages = [
        message
        for seen in model.seen
        for message in seen
        if isinstance(message, ToolMessage)
    ]
    assert any("isn't allowed" in message.text for message in tool_messages)
    assert any("must not name a claim" in message.text for message in tool_messages)


def test_a_rejected_proposal_is_not_executed_and_carries_the_reason():
    replies = [
        tool_call(
            "propose_change",
            instructions="A general rule.",
            model="openai/gpt-6-luna",
            reasoning_effort="low",
            reason="Try it.",
        ),
        AIMessage(content="Finished after the rejection."),
    ]
    model = ScriptedModel(messages=iter([]), responder=lambda _: replies.pop(0))
    called = []
    control = claim.RoundControl("RND-1")
    setup = improver.ImproverSetup(
        recipe="1. Send it to the backend.",
        round_id="RND-1",
        control=control,
        models_allowed=ALLOWED,
        run_round_evaluation=lambda round_id, ctrl: called.append(1) or "ran",
    )
    graph = improver.make_improver(setup, InMemorySaver(), model)
    config = {"configurable": {"thread_id": "round-reject"}}
    first = graph.invoke({"messages": [{"role": "user", "content": "Go."}]}, config)
    assert "__interrupt__" in first
    result = graph.invoke(
        Command(resume={"decisions": [{"type": "reject", "message": "Bad idea"}]}),
        config,
    )
    assert "__interrupt__" not in result
    assert called == []
    tool_messages = [
        message for message in result["messages"] if isinstance(message, ToolMessage)
    ]
    assert any("Bad idea" in message.text for message in tool_messages)


def test_stop_middleware_stops_before_a_model_call():
    model = ScriptedModel(
        messages=iter([]), responder=lambda _: AIMessage(content="never")
    )
    control = claim.RoundControl("RND-1")
    control.stopped.set()
    setup = improver.ImproverSetup(
        recipe="1. Read.",
        round_id="RND-1",
        control=control,
        models_allowed=ALLOWED,
        run_round_evaluation=lambda round_id, ctrl: "ran",
    )
    graph = improver.make_improver(setup, InMemorySaver(), model)
    config = {"configurable": {"thread_id": "round-stop"}}
    with pytest.raises(claim.RoundStopped):
        graph.invoke({"messages": [{"role": "user", "content": "Go."}]}, config)
    assert model.seen == []


def test_usage_recorder_records_tokens_and_cost(monkeypatch):
    recorded = []
    monkeypatch.setattr(
        improver.improver_client,
        "record_call",
        lambda round_id, model, usage: recorded.append((round_id, model, usage)),
    )
    message = AIMessage(
        content="hi",
        response_metadata={
            "token_usage": {
                "prompt_tokens": 10,
                "completion_tokens": 2,
                "total_tokens": 12,
                "cost": 0.001,
            }
        },
    )
    response = type(
        "Response",
        (),
        {
            "generations": [[ChatGeneration(message=message)]],
            "llm_output": None,
        },
    )()
    recorder = improver.UsageRecorder("RND-1", "openai/gpt-6-luna")
    recorder.on_llm_end(response)
    assert recorded == [
        (
            "RND-1",
            "openai/gpt-6-luna",
            {
                "prompt_tokens": 10,
                "completion_tokens": 2,
                "total_tokens": 12,
                "cost": 0.001,
            },
        )
    ]
