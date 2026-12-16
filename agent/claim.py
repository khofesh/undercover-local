"""The claim agent: works one claim from a clean start."""

import json
from typing import Any, Literal, cast

from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    ModelCallLimitMiddleware,
    ModelRetryMiddleware,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool
from pydantic import BaseModel, Field

from agent import main, tracing

DOCUMENTS = {
    "policy_wording": "Policy wording",
    "claims_manual": "Claims manual",
}
MODEL_CALL_LIMIT = 20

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


@tool
def pay_claim(claim_id: str, amount: float) -> str:
    """Pay the approved payout on a claim."""
    return main.api("POST", f"/api/claims/{claim_id}/payment", {"amount": amount})


TOOLS = [
    get_claim,
    get_policy,
    get_claim_history,
    list_sections,
    read_section,
    calculate_payout,
    record_decision,
    pay_claim,
]


def release(claim_id: str, reason: str) -> dict[str, Any]:
    """Return a claim to the queue after a failed run, and return the claim."""
    return main.call("POST", f"/api/claims/{claim_id}/release", {"reason": reason})


def fail(claim_id: str, error: Exception) -> dict[str, Any] | None:
    """Release a claim after a failed run, if it is still in progress."""
    current = main.call("GET", f"/api/claims/{claim_id}")
    if current["status"] != "in_progress":
        return None
    return release(claim_id, f"The agent stopped with an error: {error}")


def reading(message: ToolMessage, calls: dict[str, dict[str, Any]]) -> str | None:
    """Describe a section read as a step, such as 'Claims manual: 9. Repeat claims'."""
    args = calls.get(message.tool_call_id)
    if args is None or message.text.startswith("Error "):
        return None
    document = DOCUMENTS.get(str(args.get("document")))
    title = message.text.lstrip("# ").splitlines()[0].strip()
    return f"{document}: {title}"


def record_message(
    message: Any, claim_id: str, calls: dict[str, dict[str, Any]]
) -> str | None:
    """Record one message's steps, returning its text when it is a reply."""
    reply = None
    for kind, text in main.steps(message):
        main.record_step(claim_id, kind, text)
        if kind == "message":
            reply = text
    if isinstance(message, ToolMessage) and message.name == "read_section":
        step = reading(message, calls)
        if step:
            main.record_step(claim_id, "reading", step)
    if isinstance(message, AIMessage):
        for call in message.tool_calls:
            if call["id"] is not None:
                calls[call["id"]] = call["args"]
    return reply


def record(agent: Any, claim_id: str, thread_id: str) -> str:
    """Stream the agent and record each step and section read, returning its reply."""
    reply = ""
    calls: dict[str, dict[str, Any]] = {}
    for update in agent.stream(
        {"messages": [{"role": "user", "content": f"Decide claim {claim_id}."}]},
        config=tracing.config(thread_id, "claim-graph"),
        stream_mode="updates",
    ):
        for node in update.values():
            if not node:
                continue
            for message in node.get("messages", []):
                reply = record_message(message, claim_id, calls) or reply
    return reply


def run(
    claim_id: str,
    thread_id: str,
    llm: BaseChatModel | None = None,
    run_id: str | None = None,
) -> str:
    """Run the claim agent on one claim and return its final reply."""
    metadata = {"claim_id": claim_id, "thread_id": thread_id}
    if run_id is not None:
        metadata["run_id"] = run_id
    with tracing.agent(
        "claim-agent", {"claim_id": claim_id}, session=thread_id, **metadata
    ) as observation:
        reply = work(claim_id, thread_id, llm)
        current = main.call("GET", f"/api/claims/{claim_id}")
        observation.finish(
            {
                "status": current["status"],
                "decision": current["decision"],
                "reply": reply,
            }
        )
        if current["status"] == "in_progress":
            raise RuntimeError("The agent finished without recording a decision.")
        return reply


def work(claim_id: str, thread_id: str, llm: BaseChatModel | None) -> str:
    """Start the claim and let the claim agent work it, returning its reply."""
    main.call("POST", f"/api/claims/{claim_id}/start")
    instructions = main.call("GET", "/api/instructions")["claim"]
    middleware = cast(
        "list[AgentMiddleware[Any, Any, Any]]",
        [
            ModelRetryMiddleware(max_retries=2, on_failure="error"),
            ModelCallLimitMiddleware(run_limit=MODEL_CALL_LIMIT, exit_behavior="error"),
        ],
    )
    agent = create_agent(
        llm or main.model(),
        tools=TOOLS,
        system_prompt=instructions,
        middleware=middleware,
    )
    return record(agent, claim_id, thread_id)


def run_and_release(
    claim_id: str, thread_id: str, llm: BaseChatModel | None = None
) -> str:
    """Run the claim agent, releasing the claim if the run fails."""
    try:
        return run(claim_id, thread_id, llm)
    except Exception as error:
        fail(claim_id, error)
        raise
