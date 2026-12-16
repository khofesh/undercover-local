"""The queue agent: plans the run and hands each claim to a fresh claim agent."""

import json
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, cast

from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    AgentState,
    ModelRetryMiddleware,
    hook_config,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool
from langgraph.runtime import Runtime

from agent import claim, main, tracing

REMINDERS = 2


@dataclass
class RunState:
    """What the queue agent has started this run, and how often it was reminded."""

    limit: int
    started: set[str] = field(default_factory=set)
    reminders: int = 0

    @property
    def remaining(self) -> int:
        """How many more claims this run may start."""
        return max(self.limit - len(self.started), 0)


def waiting_claim_ids() -> list[str] | None:
    """Return the waiting claims' ids, or None when the backend cannot answer."""
    result = main.api("GET", "/api/claims")
    if result.startswith("Error "):
        return None
    return [c["claim_id"] for c in json.loads(result) if c["status"] == "waiting"]


def make_tools(
    run_id: str,
    state: RunState,
    claim_llm: Callable[[], BaseChatModel],
):
    """Build the queue agent's tools for this run."""

    @tool
    def list_waiting_claims() -> str:
        """List waiting claims with type, amount, attempts and room left."""
        result = main.api("GET", "/api/claims")
        if result.startswith("Error "):
            return result
        claims = [
            {
                key: c[key]
                for key in ("claim_id", "claim_type", "amount_claimed", "attempts")
            }
            for c in json.loads(result)
            if c["status"] == "waiting"
        ]
        return json.dumps({"claims": claims, "can_start": state.remaining})

    @tool
    def write_todos(todos: list[dict[str, str]]) -> str:
        """Save the run's to-do list: each task with its status."""
        return main.api("PUT", f"/api/runs/{run_id}/todos", {"todos": todos})

    @tool
    def work_claim(claim_id: str) -> str:
        """Work one claim with a fresh claim agent and return one line about it."""
        if claim_id not in state.started and state.remaining == 0:
            return (
                f"The run's cap of {state.limit} claims is reached, "
                f"so {claim_id} was not started."
            )
        state.started.add(claim_id)
        try:
            reply = claim.run(claim_id, claim_llm(), run_id=run_id)
        except Exception as error:
            try:
                record = claim.fail(claim_id, error)
            except Exception as release_error:
                return (
                    f"{claim_id}: failed ({error}); it could not be returned "
                    f"to the queue ({release_error})"
                )
            if record is None:
                return f"{claim_id}: failed ({error}); the claim was not in progress"
            if record["status"] == "decided":
                return f"{claim_id}: failed twice; left for a handler"
            return f"{claim_id}: failed ({error}); back in the queue for one more try"
        return f"{claim_id}: {reply}"

    return [list_waiting_claims, write_todos, work_claim]


class MissedClaims(AgentMiddleware):
    """Send the queue agent back when it finishes with waiting claims left."""

    def __init__(self, state: RunState):
        super().__init__()
        self.state = state

    @hook_config(can_jump_to=["model"])
    def after_model(self, state: AgentState, runtime: Runtime) -> dict[str, Any] | None:
        """Add a reminder and jump back to the model, at most twice."""
        messages = state["messages"]
        last = next((m for m in reversed(messages) if isinstance(m, AIMessage)), None)
        if last is None or last.tool_calls:
            return None
        if self.state.reminders >= REMINDERS or self.state.remaining == 0:
            return None
        waiting = waiting_claim_ids()
        if not waiting:
            return None
        self.state.reminders += 1
        return {
            "jump_to": "model",
            "messages": [
                HumanMessage(
                    content=(
                        f"You tried to finish, but these claims are still waiting "
                        f"and the run may start {self.state.remaining} more: "
                        f"{', '.join(waiting)}. Work them before you finish."
                    )
                )
            ],
        }


STOPPED_SUMMARY = "The run was stopped and picked up by the next run."


def recover_in_progress(
    claim_llm: Callable[[], BaseChatModel] | None = None,
) -> None:
    """Resume claims left in progress by an earlier stopped run."""
    claims = main.call("GET", "/api/claims")
    for record in claims:
        if record["status"] != "in_progress":
            continue
        claim_id = record["claim_id"]
        try:
            model = claim_llm() if claim_llm is not None else None
            claim.resume_and_release(claim_id, model)
        except Exception as error:
            with suppress(Exception):
                claim.fail(claim_id, error)


def finish_stopped_run() -> None:
    """Finish an earlier run that was stopped before it could finish."""
    result = main.api("GET", "/api/runs/current")
    if result.startswith("Error "):
        return
    current = json.loads(result)
    if current["finished_at"] is None:
        main.call(
            "POST",
            f"/api/runs/{current['run_id']}/finish",
            {"summary": STOPPED_SUMMARY},
        )


def release_running_claims() -> None:
    """Return any claim still in progress to the queue."""
    for c in main.call("GET", "/api/claims"):
        if c["status"] == "in_progress":
            claim.release(
                c["claim_id"],
                "The queue agent stopped before the claim agent finished.",
            )


def summary_of(agent: Any, thread_id: str) -> str:
    """Run the queue agent and return its last reply."""
    reply = ""
    for update in agent.stream(
        {"messages": [{"role": "user", "content": "Run the claims queue."}]},
        config=tracing.config(thread_id, "queue-graph"),
        stream_mode="updates",
    ):
        for node in update.values():
            if not node:
                continue
            for message in node.get("messages", []):
                if isinstance(message, AIMessage) and message.text:
                    reply = message.text
    return reply


def run_queue(
    limit: int,
    thread_id: str,
    llm: BaseChatModel | None = None,
    claim_llm: Callable[[], BaseChatModel] | None = None,
) -> str:
    """Run the queue agent with a cap on claims, and return its summary."""
    recover_in_progress(claim_llm)
    finish_stopped_run()
    run_id = main.call("POST", "/api/runs", {"limit": limit})["run_id"]
    state = RunState(limit=limit)
    instructions = main.call("GET", "/api/instructions")["queue"]
    middleware = cast(
        "list[AgentMiddleware[Any, Any, Any]]",
        [
            ModelRetryMiddleware(max_retries=2, on_failure="error"),
            MissedClaims(state),
        ],
    )
    agent = create_agent(
        llm or main.model(),
        tools=make_tools(run_id, state, claim_llm or main.model),
        system_prompt=instructions,
        middleware=middleware,
    )
    with tracing.agent(
        "queue-agent", {"limit": limit}, run_id=run_id, thread_id=thread_id
    ) as observation:
        try:
            summary = summary_of(agent, thread_id)
        except Exception as error:
            summary = f"The run stopped with an error: {error}"
            release_running_claims()
        observation.finish(summary)
    main.call("POST", f"/api/runs/{run_id}/finish", {"summary": summary})
    return summary
