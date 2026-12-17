"""The improver's client for the backend, apart from the claim agent's client."""

import json
from typing import Any

from agent import main


def read_results(round_id: str) -> str:
    """Read the allowed results view for a round as JSON text."""
    view = main.call("GET", f"/api/rounds/{round_id}/view")
    return json.dumps(view, indent=2, default=str)


def create_round(thread_id: str, started_by: str) -> dict[str, Any]:
    """Create an open round with a settings snapshot."""
    return dict(
        main.call(
            "POST",
            "/api/rounds/service",
            {"thread_id": thread_id, "started_by": started_by},
        )
    )


def round_record(round_id: str) -> dict[str, Any]:
    """Get one round's record."""
    return dict(main.call("GET", f"/api/rounds/{round_id}"))


def set_progress(
    round_id: str,
    stage: str,
    first_evaluations_done: int,
    evaluations_done: int,
) -> dict[str, Any]:
    """Save a round's stage and progress counts."""
    return dict(
        main.call(
            "POST",
            f"/api/rounds/service/{round_id}/progress",
            {
                "stage": stage,
                "first_evaluations_done": first_evaluations_done,
                "evaluations_done": evaluations_done,
            },
        )
    )


def record_proposal(
    round_id: str, kind: str, proposal: dict[str, Any], stage: str
) -> dict[str, Any]:
    """Save a waiting proposal from the improver."""
    return dict(
        main.call(
            "POST",
            f"/api/rounds/service/{round_id}/proposal",
            {"proposal_kind": kind, "proposal": proposal, "stage": stage},
        )
    )


def record_approval(round_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Record a handler's proposal decision and apply an approval."""
    return dict(
        main.call(
            "POST",
            f"/api/rounds/service/{round_id}/approval",
            body,
        )
    )


def record_verdict(
    round_id: str,
    tried_version: int,
    evaluations_stopped: bool,
    unaffordable: bool,
) -> dict[str, Any]:
    """Apply the keep-or-roll-back rule and record the verdict."""
    return dict(
        main.call(
            "POST",
            f"/api/rounds/service/{round_id}/verdict",
            {
                "tried_version": tried_version,
                "evaluations_stopped": evaluations_stopped,
                "unaffordable": unaffordable,
            },
        )
    )


def finish_round(round_id: str, status: str) -> dict[str, Any]:
    """Mark a round finished or stopped."""
    return dict(
        main.call(
            "POST",
            f"/api/rounds/service/{round_id}/finish",
            {"status": status},
        )
    )


def record_call(round_id: str, model: str, usage: dict[str, Any]) -> dict[str, Any]:
    """Record one improver model reply's tokens and cost on its round."""
    return dict(
        main.call(
            "POST",
            f"/api/rounds/service/{round_id}/improver-calls",
            {
                "model": model,
                "prompt_tokens": int(usage.get("prompt_tokens", 0)),
                "completion_tokens": int(usage.get("completion_tokens", 0)),
                "total_tokens": int(usage.get("total_tokens", 0)),
                "cost": float(usage.get("cost", 0.0)),
            },
        )
    )


def start_evaluation(round_id: str, version: int, set_name: str) -> dict[str, Any]:
    """Ask the backend to create a round evaluation run."""
    return dict(
        main.call(
            "POST",
            f"/api/rounds/service/{round_id}/evaluations",
            {"version": version, "set_name": set_name},
        )
    )


def stop_active_rounds() -> list[dict[str, Any]]:
    """Ask the backend to stop rounds that were mid-work at startup."""
    result = main.call("POST", "/api/rounds/service/stop-active")
    return [dict(item) for item in result]


def get_run(run_id: str) -> dict[str, Any]:
    """Get one run's current record."""
    return dict(main.call("GET", f"/api/runs/{run_id}"))


def finish_run(run_id: str, status: str) -> dict[str, Any]:
    """Finish or stop a run."""
    return dict(main.call("POST", f"/api/runs/{run_id}/finish", {"status": status}))
