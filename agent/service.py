"""The UnderCover Agent's web service: runs dispatches and resumes claims."""

import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Any, Literal

from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel, Field

from agent import claim, dispatcher, main, tracing

RECOVERY_ATTEMPTS = 10
RECOVERY_DELAY = 0.2

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_active_run: dict[str, str | None] = {"run_id": None}
_run_guard = threading.Lock()


class DispatchIn(BaseModel):
    n: int = Field(ge=1, le=25)


class EvaluationIn(BaseModel):
    n: int = Field(ge=1, le=25)
    set_name: Literal["evaluation", "held_out"]
    tiny: bool


def lock_for(claim_id: str) -> threading.Lock:
    """Return the lock that serializes work on one claim."""
    with _locks_guard:
        return _locks.setdefault(claim_id, threading.Lock())


def resuming(claim_id: str) -> Any:
    """Mark a claim the service is resuming after sign-off."""
    return dispatcher.resuming(claim_id)


def is_resuming(claim_id: str) -> bool:
    """Say whether the service is resuming a claim after sign-off."""
    return dispatcher.is_resuming(claim_id)


def resume_now(claim_id: str) -> None:
    """Resume one claim on its saved thread, one at a time per claim."""
    with lock_for(claim_id), dispatcher.resuming(claim_id):
        with suppress(Exception):
            claim.work_claim(claim_id)
        tracing.flush()


def recover_with_retry() -> None:
    """Stop running runs and resume signed-off claims when the backend is up."""
    claims = None
    for attempt in range(RECOVERY_ATTEMPTS):
        try:
            main.call("POST", "/api/runs/stop")
            claims = main.call("GET", "/api/claims")
            break
        except Exception:
            if attempt + 1 < RECOVERY_ATTEMPTS:
                time.sleep(RECOVERY_DELAY)
    if claims is None:
        return
    for record in claims:
        if record["status"] != "in_progress":
            continue
        current = main.call("GET", f"/api/claims/{record['claim_id']}")
        if current.get("signoff"):
            resume_now(record["claim_id"])


def create_active_run(body: dict[str, Any]) -> dict[str, Any]:
    """Create a run through the backend while holding the run lock."""
    with _run_guard:
        if _active_run["run_id"] is not None:
            raise HTTPException(409, "A dispatch or evaluation is already running.")
        created = main.call("POST", "/api/runs", body)
        _active_run["run_id"] = created["run_id"]
        return dict(created)


def create_dispatch_run(n: int) -> dict[str, Any]:
    """Create a dispatch through the backend while holding the run lock."""
    config = main.configuration()
    return create_active_run(
        {
            "kind": "dispatch",
            "n": n,
            "set_name": None,
            "tiny": False,
            "model": config["model"],
            "reasoning_effort": config["reasoning_effort"],
        }
    )


def create_evaluation_run(request: EvaluationIn) -> dict[str, Any]:
    """Create an evaluation through the backend while holding the run lock."""
    config = main.configuration()
    return create_active_run(
        {
            "kind": "evaluation",
            "n": request.n,
            "set_name": request.set_name,
            "tiny": request.tiny,
            "model": config["model"],
            "reasoning_effort": config["reasoning_effort"],
        }
    )


def finish_active(run_id: str, status: str) -> None:
    """Finish a run and clear the active run under the lock."""
    try:
        main.call("POST", f"/api/runs/{run_id}/finish", {"status": status})
    finally:
        with _run_guard:
            if _active_run["run_id"] == run_id:
                _active_run["run_id"] = None
        tracing.flush()


def run_active(
    run_id: str,
    n: int,
    claim_ids: list[str] | None = None,
    version: int | None = None,
) -> None:
    """Run the dispatcher for a run and finish it."""
    status = "finished"
    try:
        dispatcher.run(run_id, n, claim_ids, version)
    except Exception:
        status = "stopped"
    finish_active(run_id, status)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Start picking up signed-off claims once the backend is reachable."""
    threading.Thread(target=recover_with_retry, daemon=True).start()
    yield


app = FastAPI(title="UnderCover Agent", lifespan=lifespan)


@app.get("/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the agent service is running."""
    return {"status": "ok"}


@app.post("/dispatches", operation_id="start_dispatch", status_code=202)
def start_dispatch(request: DispatchIn, tasks: BackgroundTasks) -> dict[str, str]:
    """Create a dispatch and start its dispatcher in the background."""
    created = create_dispatch_run(request.n)
    run_id = str(created["run_id"])
    tasks.add_task(run_active, run_id, request.n, None, created.get("version"))
    return {"run_id": run_id}


@app.post("/evaluations", operation_id="start_evaluation", status_code=202)
def start_evaluation(request: EvaluationIn, tasks: BackgroundTasks) -> dict[str, str]:
    """Create an evaluation and start its dispatcher in the background."""
    created = create_evaluation_run(request)
    run_id = str(created["run_id"])
    claim_ids = [str(claim_id) for claim_id in created["claim_ids"]]
    tasks.add_task(run_active, run_id, request.n, claim_ids, created.get("version"))
    return {"run_id": run_id}


@app.post("/claims/{claim_id}/resume", operation_id="resume_claim", status_code=202)
def resume_claim(claim_id: str, tasks: BackgroundTasks) -> dict[str, str]:
    """Resume a claim left in progress after a sign-off."""
    tasks.add_task(resume_now, claim_id)
    return {"claim_id": claim_id, "status": "resuming"}
