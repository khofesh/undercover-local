"""The backend's client for the agent service."""

import os
from contextlib import suppress
from typing import Any

import httpx
from fastapi import HTTPException

CONFLICT = 409


def url() -> str:
    """Return the agent service's address, from UNDERCOVER_AGENT."""
    return os.getenv("UNDERCOVER_AGENT", "http://127.0.0.1:8002")


def detail_of(response: httpx.Response, default: str) -> str:
    """Return the service's error detail, or a default message."""
    body = response.json()
    return str(body.get("detail", default)) if isinstance(body, dict) else default


def start_run(path: str, body: dict[str, Any]) -> dict[str, Any]:
    """Ask the agent service to start a dispatch or evaluation."""
    try:
        response = httpx.post(f"{url()}{path}", json=body, timeout=10.0)
    except httpx.HTTPError as error:
        raise HTTPException(503, "The agent service is not running.") from error
    if response.status_code == CONFLICT:
        raise HTTPException(
            CONFLICT,
            detail_of(response, "A dispatch or evaluation is already running."),
        )
    if response.is_error:
        raise HTTPException(
            response.status_code,
            detail_of(response, "The agent service refused the start."),
        )
    return dict(response.json())


def start_dispatch(n: int) -> dict[str, Any]:
    """Start a dispatch on the agent service with N claim agents at once."""
    return start_run("/dispatches", {"n": n})


def start_evaluation(n: int, set_name: str, tiny: bool) -> dict[str, Any]:
    """Start an evaluation on the agent service."""
    return start_run("/evaluations", {"n": n, "set_name": set_name, "tiny": tiny})


def start_round(handler: dict[str, Any]) -> dict[str, Any]:
    """Ask the agent service to start a round for a signed-in handler."""
    return start_run(
        "/rounds",
        {"handler_id": handler["handler_id"], "handler_name": handler["name"]},
    )


def decide_proposal(
    round_id: str,
    kind: str,
    decision: str,
    reason: str,
    handler: dict[str, Any],
) -> dict[str, Any]:
    """Send a handler's proposal decision to the agent service."""
    return start_run(
        f"/rounds/{round_id}/decisions",
        {
            "kind": kind,
            "decision": decision,
            "reason": reason,
            "handler_id": handler["handler_id"],
            "handler_name": handler["name"],
        },
    )


def stop_round(round_id: str) -> None:
    """Tell the agent service to stop an open round, passing on a refusal."""
    try:
        response = httpx.post(f"{url()}/rounds/{round_id}/stop", timeout=5.0)
    except httpx.HTTPError:
        return
    if response.is_error:
        raise HTTPException(
            response.status_code,
            detail_of(response, "The agent service refused the stop."),
        )


def resume(claim_id: str) -> None:
    """Tell the agent service to resume a signed-off claim."""
    with suppress(httpx.HTTPError):
        httpx.post(f"{url()}/claims/{claim_id}/resume", timeout=2.0)
