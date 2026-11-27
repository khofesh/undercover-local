"""The UnderCover Agent."""

import json
import os
from typing import Any, Literal

import httpx
from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

load_dotenv(override=True)

BACKEND_URL = "http://localhost:8000"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "openai/gpt-6-luna"
STEP_LENGTH = 400


def backend() -> httpx.Client:
    """Return a client for the UnderCover backend."""
    return httpx.Client(base_url=BACKEND_URL, timeout=30)


def api(method: str, path: str, body: dict[str, Any] | None = None) -> str:
    """Call the backend for a tool, returning an error to the model as text."""
    with backend() as client:
        response = client.request(method, path, json=body)
    if response.is_error:
        return f"Error {response.status_code}: {response.json()['detail']}"
    return response.text


def call(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    """Call the backend for the runner, raising on an error."""
    with backend() as client:
        response = client.request(method, path, json=body)
    response.raise_for_status()
    return response.json()


@tool
def get_claim(claim_id: str) -> str:
    """Get a claim: the customer's story, the items claimed and the documents."""
    return api("GET", f"/api/claims/{claim_id}")


@tool
def get_policy(policy_id: str) -> str:
    """Get a policy with its plan's limits, add-ons, trip dates and travelers."""
    return api("GET", f"/api/policies/{policy_id}")


@tool
def get_claim_history(customer_id: str) -> str:
    """Get a customer's earlier claims."""
    return api("GET", f"/api/customers/{customer_id}/claims")


@tool
def get_policy_wording() -> str:
    """Get the policy wording, which every decision follows."""
    return api("GET", "/api/policy-wording")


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
    return api("POST", f"/api/claims/{claim_id}/decision", body)


@tool
def pay_claim(claim_id: str, amount: float) -> str:
    """Pay the approved payout on a claim."""
    return api("POST", f"/api/claims/{claim_id}/payment", {"amount": amount})


TOOLS = [
    get_claim,
    get_policy,
    get_claim_history,
    get_policy_wording,
    record_decision,
    pay_claim,
]


def model() -> ChatOpenAI:
    """Return the model named in MODEL_NAME, or GPT-6 Luna by default."""
    name = os.getenv("MODEL_NAME")
    return ChatOpenAI(
        model=name or DEFAULT_MODEL,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if name else "low",
    )


def steps(message: BaseMessage) -> list[tuple[str, str]]:
    """Describe a message as steps for the dashboard."""
    if isinstance(message, ToolMessage):
        return [("tool_result", f"{message.name}: {message.text[:STEP_LENGTH]}")]
    if isinstance(message, AIMessage) and message.tool_calls:
        return [
            ("tool_call", f"{c['name']}({json.dumps(c['args'])})")
            for c in message.tool_calls
        ]
    return [("message", message.text)] if message.text else []


def record_step(claim_id: str, kind: str, text: str) -> None:
    """Record one step of the agent's work."""
    call("POST", f"/api/claims/{claim_id}/steps", {"kind": kind, "text": text})


def release(claim_id: str, reason: str) -> dict[str, Any]:
    """Return a claim to the queue after a failed run, and return the claim."""
    return call("POST", f"/api/claims/{claim_id}/release", {"reason": reason})


def run(claim_id: str, thread_id: str, llm: BaseChatModel | None = None) -> str:
    """Run the agent on one claim and return its final reply."""
    call("POST", f"/api/claims/{claim_id}/start")
    instructions = call("GET", "/api/instructions")["claim"]
    agent = create_agent(llm or model(), tools=TOOLS, system_prompt=instructions)
    reply = ""
    try:
        for update in agent.stream(
            {"messages": [{"role": "user", "content": f"Decide claim {claim_id}."}]},
            config={"configurable": {"thread_id": thread_id}},
            stream_mode="updates",
        ):
            for node in update.values():
                for message in node["messages"]:
                    for kind, text in steps(message):
                        record_step(claim_id, kind, text)
                        reply = text if kind == "message" else reply
    except Exception as error:
        release(claim_id, f"The agent stopped with an error: {error}")
        raise
    if call("GET", f"/api/claims/{claim_id}")["status"] == "in_progress":
        release(claim_id, "The agent finished without recording a decision.")
    return reply
