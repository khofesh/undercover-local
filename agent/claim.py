"""The claim agent: a LangGraph graph that works one claim and saves its progress."""

import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any, Literal, TypedDict, cast

from langchain.agents.middleware.model_call_limit import ModelCallLimitExceededError
from langchain_core.exceptions import ModelRateLimitError, ModelTimeoutError
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import tool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field

from agent import checkpoints, main, tracing

DOCUMENTS = {
    "policy_wording": "Policy wording",
    "claims_manual": "Claims manual",
}
MODEL_CALL_LIMIT = 30
RATE_LIMIT_ERRORS = (ModelRateLimitError, ModelTimeoutError)


class RoundStopped(Exception):
    """Raised when work in a stopped round must not start a model call."""


class RoundControl:
    """The service's stop flag for one round's work."""

    def __init__(self, round_id: str):
        self.round_id = round_id
        self.stopped = threading.Event()

    def check(self) -> None:
        """Stop work in hand when a handler has stopped the round."""
        if self.stopped.is_set():
            raise RoundStopped()


Benefit = Literal[
    "trip_cancellation",
    "trip_interruption",
    "trip_delay",
    "baggage_delay",
    "baggage",
    "passport",
    "emergency_medical",
]
LineKind = Literal[
    "item",
    "electronics",
    "cash",
    "expense",
    "hotel",
    "meals_without_receipts",
]


class PayoutLine(BaseModel):
    """One covered item or expense on a claim."""

    description: str = Field(description="What the item or expense is")
    amount: float = Field(
        description=(
            "The total claimed for the line in US dollars, before any limits. "
            "For several items, the total for all of them"
        )
    )
    quantity: int = Field(
        default=1,
        ge=1,
        description=(
            "How many separate items the line holds, such as 3 for three shirts. "
            "A pair or a set is one item"
        ),
    )
    kind: LineKind = Field(
        description=(
            "item: a belonging, or a pair or set that counts as one item. "
            "electronics: only a phone, tablet, laptop, camera or its lens, "
            "e-reader or smartwatch; any other device is an item. "
            "cash: cash that was lost or stolen. "
            "expense: any other cost with a receipt, such as a medical bill, "
            "a meal, a taxi, a fee or a prepaid trip cost. "
            "hotel: a hotel during a trip delay. "
            "meals_without_receipts: meals during a trip delay with no receipts."
        )
    )
    nights: int = Field(default=0, description="For a hotel, the number of nights")
    hours: float = Field(
        default=0,
        description="For meals without receipts, the length of the delay in hours",
    )


@tool
def get_claim(claim_id: str) -> str:
    """Get a claim: the customer's story, the items claimed and the documents."""
    return main.api("GET", f"/api/claims/{claim_id}")


@tool
def get_policy(policy_id: str) -> str:
    """Get a policy with its plan's limits, add-ons, trip dates and travelers."""
    return main.api("GET", f"/api/policies/{policy_id}")


@tool
def get_claim_history(customer_id: str) -> str:
    """Get a customer's earlier claims."""
    return main.api("GET", f"/api/customers/{customer_id}/claims")


@tool
def list_sections(document: Literal["policy_wording", "claims_manual"]) -> str:
    """List a document's sections, with each section's number and title."""
    return main.api("GET", f"/api/documents/{document}/sections")


@tool
def read_section(
    document: Literal["policy_wording", "claims_manual"], section: str
) -> str:
    """Read one section of a document as markdown, by its number."""
    result = main.api("GET", f"/api/documents/{document}/sections/{section}")
    return result if result.startswith("Error ") else json.loads(result)["text"]


@tool
def calculate_payout(
    policy_id: str,
    benefit: Benefit,
    lines: list[PayoutLine],
    paid_by_others: float = 0.0,
) -> str:
    """Work out the payout on an approved claim with UnderCover's payout rules."""
    body = {
        "policy_id": policy_id,
        "benefit": benefit,
        "lines": [line.model_dump() for line in lines],
        "paid_by_others": paid_by_others,
    }
    return main.api("POST", "/api/payout", body)


@tool
def record_decision(
    claim_id: str,
    decision: Literal["approve", "decline", "refer"],
    payout: float,
    reason: str,
    policy_section: str,
) -> str:
    """Record the decision on a claim, with the payout, reason and policy section."""
    body = {
        "decision": decision,
        "payout": payout,
        "reason": reason,
        "policy_section": policy_section,
    }
    return main.api("POST", f"/api/claims/{claim_id}/decision", body)


TOOLS = [
    get_claim,
    get_policy,
    get_claim_history,
    list_sections,
    read_section,
    calculate_payout,
    record_decision,
]
TOOLS_BY_NAME = {tool.name: tool for tool in TOOLS}


class ClaimState(TypedDict):
    """What the graph keeps for one claim."""

    messages: Annotated[list[AnyMessage], add_messages]
    claim_id: str
    model_calls: int
    run_id: str | None


def release(claim_id: str, reason: str) -> dict[str, Any]:
    """Return a claim to the queue after a failed run, and return the claim."""
    return main.call("POST", f"/api/claims/{claim_id}/release", {"reason": reason})


def fail(claim_id: str, error: Exception) -> dict[str, Any] | None:
    """Release a claim after a failed run, if it is still in progress."""
    current = main.call("GET", f"/api/claims/{claim_id}")
    if current["status"] != "in_progress":
        return None
    return release(claim_id, f"The agent stopped with an error: {error}")


def reading(args: dict[str, Any], text: str) -> str | None:
    """Describe a section read as a step, such as 'Claims manual: 9. Repeat claims'."""
    if text.startswith("Error "):
        return None
    document = DOCUMENTS.get(str(args.get("document")))
    if document is None:
        return None
    title = text.lstrip("# ").splitlines()[0].strip()
    return f"{document}: {title}"


def record_message(message: Any, claim_id: str) -> None:
    """Record one message's steps on the claim."""
    for kind, text in main.steps(message):
        main.record_step(claim_id, kind, text)


def invoke_with_retry(model: Any, messages: list[Any], instructions: str) -> AIMessage:
    """Call the model, retrying twice before giving up."""
    error: Exception | None = None
    for _ in range(3):
        try:
            reply = model.invoke([SystemMessage(content=instructions), *messages])
            return cast(AIMessage, reply)
        except Exception as failure:
            error = failure
    if error is None:
        raise RuntimeError("The model call failed.")
    raise error


def usage_of(reply: AIMessage) -> dict[str, int | float]:
    """Read a reply's token counts and cost from OpenRouter's usage."""
    usage = reply.response_metadata.get("token_usage") or {}
    return {
        "prompt_tokens": int(usage.get("prompt_tokens", 0)),
        "completion_tokens": int(usage.get("completion_tokens", 0)),
        "total_tokens": int(usage.get("total_tokens", 0)),
        "cost": float(usage.get("cost", 0)),
    }


def make_agent(
    instructions: str,
    model: Any,
    model_name: str,
    control: RoundControl | None = None,
):
    """Build the model node, bound to the claim agent's tools."""

    def agent(state: ClaimState) -> dict[str, Any]:
        if control is not None:
            control.check()
        calls = state.get("model_calls", 0)
        if calls >= MODEL_CALL_LIMIT:
            raise ModelCallLimitExceededError(calls, calls, None, MODEL_CALL_LIMIT)
        reply = invoke_with_retry(model, state["messages"], instructions)
        main.call(
            "POST",
            f"/api/claims/{state['claim_id']}/model-calls",
            {
                "run_id": state.get("run_id"),
                "model": model_name,
                **usage_of(reply),
            },
        )
        record_message(reply, state["claim_id"])
        return {"messages": [reply], "model_calls": calls + 1}

    return agent


def tools_node(state: ClaimState) -> dict[str, list[ToolMessage]]:
    """Run the tools the model asked for and record their results."""
    last = state["messages"][-1]
    if not isinstance(last, AIMessage):
        return {"messages": []}
    results: list[ToolMessage] = []
    for call in last.tool_calls:
        name = call["name"]
        args = call["args"]
        try:
            content = str(TOOLS_BY_NAME[name].invoke(args))
        except Exception as error:
            content = f"Error: {error}"
        message = ToolMessage(content=content, name=name, tool_call_id=call["id"] or "")
        record_message(message, state["claim_id"])
        if name == "read_section":
            step = reading(args, content)
            if step:
                main.record_step(state["claim_id"], "reading", step)
        results.append(message)
    return {"messages": results}


def after_agent(state: ClaimState) -> Literal["tools", "check"]:
    """Run the tools the model asked for, or check the claim once it is done."""
    last = state["messages"][-1]
    if isinstance(last, AIMessage) and last.tool_calls:
        return "tools"
    return "check"


def check(state: ClaimState) -> Command:
    """Check the claim in the backend and route to payment, sign-off or the end."""
    claim = main.call("GET", f"/api/claims/{state['claim_id']}")
    decision = claim["decision"]
    if decision is None:
        if claim["status"] == "in_progress":
            raise RuntimeError("The agent finished without recording a decision.")
        return Command(goto=END)
    if decision["decision"] != "approve":
        return Command(goto=END)
    if claim["payment"] is not None:
        return Command(goto=END)
    if claim["status"] == "awaiting_signoff":
        return Command(goto="approval")
    if claim["status"] == "decided":
        return Command(goto="pay")
    raise RuntimeError(
        f"Claim {state['claim_id']} is {claim['status']} after an approval."
    )


def approval(state: ClaimState) -> dict[str, Any]:
    """Wait for a handler to approve a payout over the limit."""
    claim = main.call("GET", f"/api/claims/{state['claim_id']}")
    decision = claim["decision"]
    if decision is None:
        raise RuntimeError("The claim has no decision to wait for sign-off on.")
    interrupt(
        {
            "claim_id": state["claim_id"],
            "payout": decision["payout"],
            "reason": decision["reason"],
        }
    )
    return {}


def pay(state: ClaimState) -> dict[str, Any]:
    """Pay the approved payout through the backend."""
    claim = main.call("GET", f"/api/claims/{state['claim_id']}")
    decision = claim["decision"]
    if decision is None:
        raise RuntimeError("The claim has no decision to pay.")
    main.call(
        "POST",
        f"/api/claims/{state['claim_id']}/payment",
        {"amount": decision["payout"]},
    )
    return {}


def build_graph(
    llm: BaseChatModel,
    instructions: str,
    checkpointer: Any = None,
    control: RoundControl | None = None,
) -> Any:
    """Build the claim graph with the checkpointer attached."""
    model = llm.bind_tools(TOOLS)
    model_name = getattr(llm, "model_name", None) or main.model_settings()[0]
    builder = StateGraph(ClaimState)
    builder.add_node("agent", make_agent(instructions, model, model_name, control))
    builder.add_node("tools", tools_node)
    builder.add_node("check", check)
    builder.add_node("approval", approval)
    builder.add_node("pay", pay)
    builder.add_edge(START, "agent")
    builder.add_conditional_edges("agent", after_agent, ["tools", "check"])
    builder.add_edge("tools", "agent")
    builder.add_edge("approval", "pay")
    builder.add_edge("pay", END)
    return builder.compile(checkpointer=checkpointer)


def graph_for(
    llm: BaseChatModel | None = None,
    checkpointer: Any = None,
    version: int | None = None,
    control: RoundControl | None = None,
) -> Any:
    """Build the claim graph from the run's configuration version."""
    config = main.configuration(version)
    return build_graph(
        llm or main.model(config),
        config["instructions"],
        checkpointer or checkpoints.saver(),
        control,
    )


def reply_of(messages: list[AnyMessage]) -> str:
    """Return the last reply text from the conversation."""
    for message in reversed(messages):
        if isinstance(message, AIMessage) and message.text:
            return message.text
    return ""


def metadata_of(
    claim_id: str,
    thread_id: str,
    run_id: str | None,
    round_id: str | None = None,
) -> dict[str, Any]:
    """Build the claim work's tracing metadata."""
    metadata: dict[str, Any] = {"claim_id": claim_id, "thread_id": thread_id}
    tags: list[str] = []
    if run_id is not None:
        metadata["run_id"] = run_id
        tags.append(run_id)
    if round_id is not None:
        metadata["round_id"] = round_id
        tags.append(round_id)
    if tags:
        metadata["langfuse_tags"] = tags
    return metadata


@contextmanager
def timed(claim_id: str, run_id: str | None) -> Iterator[None]:
    """Record the working seconds of one claim graph invocation."""
    started = time.monotonic()
    try:
        yield
    finally:
        main.call(
            "POST",
            f"/api/claims/{claim_id}/work",
            {"run_id": run_id, "seconds": round(time.monotonic() - started, 6)},
        )


def timed_invoke(
    graph: Any,
    value: Any,
    config: Any,
    claim_id: str,
    run_id: str | None,
) -> Any:
    """Invoke the claim graph once, recording its working time."""
    with timed(claim_id, run_id):
        return graph.invoke(value, config, durability="sync")


def resume_steps(
    graph: Any,
    config: Any,
    claim_id: str,
    current: dict[str, Any],
    run_id: str | None,
) -> tuple[Any, bool]:
    """Run the saved steps after an interrupt or stop, and say if it still waits."""
    result: Any = None
    for _ in range(3):
        state = graph.get_state(config)
        if state.interrupts:
            if not current.get("signoff"):
                return None, True
            value: Any = Command(resume=current["signoff"])
        elif state.next:
            value = None
        else:
            break
        result = timed_invoke(graph, value, config, claim_id, run_id)
        if not graph.get_state(config).interrupts:
            break
        current = main.call("GET", f"/api/claims/{claim_id}")
        if not current.get("signoff"):
            break
    return result, False


def initial_state(claim_id: str, run_id: str | None) -> dict[str, Any]:
    """Build the first state for a claim's graph."""
    return {
        "messages": [HumanMessage(content=f"Decide claim {claim_id}.")],
        "claim_id": claim_id,
        "model_calls": 0,
        "run_id": run_id,
    }


def update_run_id(
    graph: Any,
    config: Any,
    state: Any,
    run_id: str | None,
) -> None:
    """Set the run id saved in a claim's checkpoint before carrying it on."""
    if state.values.get("run_id") == run_id:
        return
    if state.interrupts:
        graph.update_state(config, {"run_id": run_id}, as_node="approval")
    elif state.next:
        graph.update_state(config, {"run_id": run_id})


def work_on_saved(
    graph: Any,
    config: Any,
    current: dict[str, Any],
    run_id: str | None,
    checkpointer: Any,
) -> str | None:
    """Carry on a claim with saved progress, returning its reply or None if waiting."""
    claim_id = current["claim_id"]
    state = graph.get_state(config)
    if state.next or state.interrupts:
        update_run_id(graph, config, state, run_id)
        result, waiting = resume_steps(graph, config, claim_id, current, run_id)
        if waiting:
            return None
        reply = reply_of(result["messages"]) if result is not None else ""
    else:
        result = timed_invoke(
            graph, initial_state(claim_id, run_id), config, claim_id, run_id
        )
        reply = reply_of(result["messages"])
    final = main.call("GET", f"/api/claims/{claim_id}")
    if final.get("evaluation_id") is not None and final["status"] == "awaiting_signoff":
        checkpointer.delete_thread(current["thread_id"])
    return finish_work(claim_id, final, reply)


def finish_work(claim_id: str, final: dict[str, Any], reply: str) -> str:
    """Check that the graph left the claim decided or waiting for sign-off."""
    if final["status"] == "in_progress":
        raise RuntimeError("The agent finished without recording a decision.")
    return reply


def work_claim(
    claim_id: str,
    run_id: str | None = None,
    llm: BaseChatModel | None = None,
    version: int | None = None,
    control: RoundControl | None = None,
) -> str:
    """Work one claim, starting a waiting claim or carrying on a saved thread."""
    if control is not None:
        control.check()
    round_id = control.round_id if control is not None else None
    try:
        current = main.call("GET", f"/api/claims/{claim_id}")
        if current["status"] == "waiting":
            current = main.call("POST", f"/api/claims/{claim_id}/start")
        if current["status"] != "in_progress":
            return ""
        thread_id = current["thread_id"]
        if not thread_id:
            raise RuntimeError(f"Claim {claim_id} has no thread to work on.")
        metadata = metadata_of(claim_id, thread_id, run_id, round_id)
        with (
            tracing.agent(
                "claim-agent",
                {"claim_id": claim_id},
                session=thread_id,
                **metadata,
            ) as observation,
            checkpoints.opened() as checkpointer,
        ):
            graph = graph_for(llm, checkpointer, version, control)
            config = tracing.config(thread_id, "claim-graph")
            reply = work_on_saved(graph, config, current, run_id, checkpointer)
            if reply is None:
                return ""
            final = main.call("GET", f"/api/claims/{claim_id}")
            observation.finish(
                {
                    "status": final["status"],
                    "decision": final["decision"],
                    "reply": reply,
                }
            )
            return reply
    except (*RATE_LIMIT_ERRORS, RoundStopped):
        raise
    except Exception as error:
        if control is not None and control.stopped.is_set():
            raise RoundStopped() from error
        fail(claim_id, error)
        raise
