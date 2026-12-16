"""The UnderCover Agent's web service: resumes claims after sign-off."""

import threading
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress

from fastapi import BackgroundTasks, FastAPI

from agent import claim, main, tracing

RECOVERY_ATTEMPTS = 10
RECOVERY_DELAY = 0.2

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_resuming: set[str] = set()
_resuming_guard = threading.Lock()


def lock_for(claim_id: str) -> threading.Lock:
    """Return the lock that serializes work on one claim."""
    with _locks_guard:
        return _locks.setdefault(claim_id, threading.Lock())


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


def resume_now(claim_id: str) -> None:
    """Resume one claim on its saved thread, one at a time per claim."""
    with lock_for(claim_id), resuming(claim_id):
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


@app.post("/claims/{claim_id}/resume", operation_id="resume_claim", status_code=202)
def resume_claim(claim_id: str, tasks: BackgroundTasks) -> dict[str, str]:
    """Resume a claim left in progress after a sign-off."""
    tasks.add_task(resume_now, claim_id)
    return {"claim_id": claim_id, "status": "resuming"}
