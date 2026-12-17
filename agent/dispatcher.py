"""The dispatcher: a no-model graph that fans claims out to claim agents."""

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, TypedDict, cast

from langchain_core.exceptions import ModelRateLimitError, ModelTimeoutError
from langgraph.errors import NodeError
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import RetryPolicy, Send

from agent import claim, main

RATE_LIMIT_ERRORS = (ModelRateLimitError, ModelTimeoutError)
RETRY_POLICY = RetryPolicy(max_attempts=3, retry_on=RATE_LIMIT_ERRORS)
HTTP_CONFLICT = 409
_resuming: set[str] = set()
_resuming_guard = threading.Lock()


@contextmanager
def resuming(claim_id: str) -> Iterator[None]:
    """Mark a claim the service is resuming after sign-off."""
    with _resuming_guard:
        _resuming.add(claim_id)
    try:
        yield
    finally:
        with _resuming_guard:
            _resuming.discard(claim_id)


def is_resuming(claim_id: str) -> bool:
    """Say whether the service is resuming a claim after sign-off."""
    with _resuming_guard:
        return claim_id in _resuming


class Dispatch(TypedDict):
    """What the dispatcher keeps for one run."""

    claims: list[str]


def dispatch_claims() -> list[str]:
    """Choose queue claims waiting or in progress, oldest submitted first."""
    claims = main.call("GET", "/api/claims")
    return [
        record["claim_id"]
        for record in sorted(
            (
                record
                for record in claims
                if record["status"] in ("waiting", "in_progress")
                and not is_resuming(record["claim_id"])
            ),
            key=lambda record: (record["submitted_on"], record["claim_id"]),
        )
    ]


def evaluation_claims(claim_ids: list[str]) -> list[str]:
    """Choose an evaluation's copies that are waiting or in progress."""
    chosen: list[str] = []
    for claim_id in claim_ids:
        record = main.call("GET", f"/api/claims/{claim_id}")
        if record["status"] in ("waiting", "in_progress"):
            chosen.append(claim_id)
    return chosen


def list_node(run_id: str, claim_ids: list[str] | None):
    """Build the list node that chooses a dispatch's or evaluation's claims."""

    def list_claims(state: Dispatch) -> dict[str, Any]:
        del state
        if claim_ids is None:
            chosen = dispatch_claims()
            main.call(
                "PUT",
                f"/api/runs/{run_id}/claims",
                {"claim_ids": chosen},
            )
        else:
            chosen = evaluation_claims(claim_ids)
        return {"claims": chosen}

    return list_claims


def fan_out(state: Dispatch) -> list[Send]:
    """Send each chosen claim to a claim agent."""
    return [Send("work_claim", claim_id) for claim_id in state["claims"]]


def refused_by_round(error: Exception, control: claim.RoundControl | None) -> bool:
    """Say whether a round's stop or spending limit refused a claim."""
    if control is None:
        return False
    if control.stopped.is_set():
        return True
    return isinstance(error, main.BackendError) and error.status_code == HTTP_CONFLICT


def retry_failure(
    claim_id: str, error: Exception, attempt: int
) -> dict[str, Any] | None:
    """Handle a rate-limit error, retrying or leaving the claim in progress."""
    if isinstance(error, RATE_LIMIT_ERRORS):
        if attempt >= RETRY_POLICY.max_attempts:
            return leave_in_progress(claim_id, NodeError("work_claim", error))
        raise error
    return None


def second_attempt(
    claim_id: str,
    error: Exception,
    work_one: Any,
    attempt: int,
    round_control: claim.RoundControl | None,
) -> dict[str, Any]:
    """Try a claim once more in the same dispatch after a failure."""
    if refused_by_round(error, round_control):
        return {}
    current = main.call("GET", f"/api/claims/{claim_id}")
    if current["status"] != "waiting":
        return {}
    try:
        work_one(claim_id)
    except claim.RoundStopped:
        return {}
    except Exception as second:
        handled = retry_failure(claim_id, second, attempt)
        return {} if handled is None else handled
    return {}


def work_node(
    run_id: str,
    version: int | None = None,
    round_control: claim.RoundControl | None = None,
):
    """Build the worker node for one run."""

    def work_one(claim_id: str) -> Any:
        if round_control is None:
            return claim.work_claim(claim_id, run_id, version=version)
        return claim.work_claim(
            claim_id, run_id, version=version, control=round_control
        )

    def work_claim(claim_id: str, runtime: Runtime) -> dict[str, Any]:
        if round_control is not None and round_control.stopped.is_set():
            return {}
        attempt = runtime.execution_info.node_attempt if runtime.execution_info else 1
        try:
            work_one(claim_id)
        except claim.RoundStopped:
            return {}
        except Exception as error:
            handled = retry_failure(claim_id, error, attempt)
            if handled is not None:
                return handled
            return second_attempt(claim_id, error, work_one, attempt, round_control)
        return {}

    return work_claim


def leave_in_progress(_: Any, error: NodeError) -> dict[str, Any]:
    """Leave a claim in progress for the next dispatch when retries run out."""
    return {}


def build(
    run_id: str,
    claim_ids: list[str] | None = None,
    version: int | None = None,
    round_control: claim.RoundControl | None = None,
) -> Any:
    """Compile the dispatcher graph for one dispatch or evaluation."""
    builder = StateGraph(Dispatch)
    builder.add_node("list_claims", list_node(run_id, claim_ids))
    builder.add_node(
        "work_claim",
        cast("Any", work_node(run_id, version, round_control)),
        retry_policy=RETRY_POLICY,
        error_handler=cast("Any", leave_in_progress),
    )
    builder.add_edge(START, "list_claims")
    builder.add_conditional_edges("list_claims", fan_out, ["work_claim"])
    builder.add_edge("work_claim", END)
    return builder.compile()


def run(
    run_id: str,
    n: int,
    claim_ids: list[str] | None = None,
    version: int | None = None,
    round_control: claim.RoundControl | None = None,
) -> None:
    """Run the dispatcher with up to n claim agents working at once."""
    build(run_id, claim_ids, version, round_control).invoke({}, {"max_concurrency": n})
