"""The UnderCover Agent's web service: resumes claims after sign-off or a stop."""

import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import BackgroundTasks, FastAPI
from langgraph.checkpoint.sqlite import SqliteSaver

from agent import checkpoints, claim, main, tracing

RECOVERY_ATTEMPTS = 10
RECOVERY_DELAY = 0.2

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_savers: dict[str, SqliteSaver] = {}
_savers_guard = threading.Lock()


def lock_for(claim_id: str) -> threading.Lock:
    """Return the lock that serializes work on one claim."""
    with _locks_guard:
        return _locks.setdefault(claim_id, threading.Lock())


def shared_saver() -> SqliteSaver:
    """Return the checkpointer shared by the service's resumes."""
    path = checkpoints.path()
    with _savers_guard:
        saver = _savers.get(path)
        if saver is None:
            saver = checkpoints.saver()
            _savers[path] = saver
        return saver


def resume_now(claim_id: str) -> None:
    """Resume one claim on its saved thread, one at a time per claim."""
    with lock_for(claim_id):
        with suppress(Exception):
            claim.resume_and_release(claim_id, checkpointer=shared_saver())
        tracing.flush()


def recover_with_retry() -> None:
    """Pick up any claims left in progress, retrying briefly if the backend is down."""
    claims = None
    for attempt in range(RECOVERY_ATTEMPTS):
        try:
            claims = main.call("GET", "/api/claims")
            break
        except Exception:
            if attempt + 1 < RECOVERY_ATTEMPTS:
                time.sleep(RECOVERY_DELAY)
    if claims is None:
        return
    for record in claims:
        if record["status"] == "in_progress":
            resume_now(record["claim_id"])


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Start picking up claims left in progress once the backend is reachable."""
    threading.Thread(target=recover_with_retry, daemon=True).start()
    yield


app = FastAPI(title="UnderCover Agent", lifespan=lifespan)


@app.get("/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the agent service is running."""
    return {"status": "ok"}


@app.post("/claims/{claim_id}/resume", operation_id="resume_claim", status_code=202)
def resume_claim(claim_id: str, tasks: BackgroundTasks) -> dict[str, str]:
    """Resume a claim left in progress on its saved thread."""
    tasks.add_task(resume_now, claim_id)
    return {"claim_id": claim_id, "status": "resuming"}
