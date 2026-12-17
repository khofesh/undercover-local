"""The UnderCover Agent's web service: runs claims, evaluations and rounds."""

import contextvars
import json
import threading
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Any, Literal

from fastapi import BackgroundTasks, FastAPI, HTTPException
from langchain.agents.middleware.model_call_limit import ModelCallLimitExceededError
from langgraph.types import Command
from pydantic import BaseModel, Field

from agent import (
    checkpoints,
    claim,
    dispatcher,
    improver,
    improver_client,
    main,
    tracing,
)

RECOVERY_ATTEMPTS = 10
RECOVERY_DELAY = 0.2
EVALUATION_SETS = ("evaluation", "held_out", "held_out")
ROUND_EVALUATIONS = 3
HTTP_CONFLICT = 409

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_active_run: dict[str, Any] = {"run_id": None, "label": None}
_run_guard = threading.Lock()
_round_controls: dict[str, claim.RoundControl] = {}
_controls_guard = threading.Lock()


class DispatchIn(BaseModel):
    n: int = Field(ge=1, le=25)


class EvaluationIn(BaseModel):
    n: int = Field(ge=1, le=25)
    set_name: Literal["evaluation", "held_out"]
    tiny: bool


class RoundStartIn(BaseModel):
    handler_id: str
    handler_name: str


class RoundDecisionServiceIn(BaseModel):
    kind: Literal["change", "recipe"]
    decision: Literal["approve", "reject"]
    reason: str
    handler_id: str
    handler_name: str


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
    """Stop running work and resume signed-off claims when the backend is up."""
    claims = None
    for attempt in range(RECOVERY_ATTEMPTS):
        try:
            main.call("POST", "/api/runs/stop")
            main.call("POST", "/api/rounds/service/stop-active")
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


def active_detail() -> str:
    """Describe the work that is running, for a refusal."""
    label = _active_run.get("label")
    if not label:
        return "A dispatch or evaluation is already running."
    text = str(label)
    return f"{text[0].upper()}{text[1:]} is already running."


def release_active(identifier: str) -> None:
    """Release the one-run rule when the named work has ended."""
    with _run_guard:
        if _active_run["run_id"] == identifier:
            _active_run["run_id"] = None
            _active_run["label"] = None


def create_active_run(body: dict[str, Any]) -> dict[str, Any]:
    """Create a run through the backend while holding the run lock."""
    with _run_guard:
        if _active_run["run_id"] is not None:
            raise HTTPException(409, active_detail())
        created = main.call("POST", "/api/runs", body)
        _active_run["run_id"] = created["run_id"]
        _active_run["label"] = f"{body['kind']} {created['run_id']}"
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
        release_active(run_id)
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


def backend_error(error: main.BackendError) -> HTTPException:
    """Turn the backend's refusal response into an HTTP exception."""
    return HTTPException(error.status_code, error.detail)


def round_control(round_id: str) -> claim.RoundControl:
    """Return or create the stop flag for one round's work."""
    with _controls_guard:
        return _round_controls.setdefault(round_id, claim.RoundControl(round_id))


def drop_control(round_id: str) -> None:
    """Forget a round's stop flag after its stretch of work ends."""
    with _controls_guard:
        _round_controls.pop(round_id, None)


def stop_round_work(round_id: str) -> None:
    """Set a round's stop flag if it has work in hand."""
    with _controls_guard:
        control = _round_controls.get(round_id)
    if control is not None:
        control.stopped.set()


def run_round_dispatcher(
    run_id: str,
    n: int,
    claim_ids: list[str],
    version: int,
    control: claim.RoundControl,
) -> str:
    """Run one round evaluation through the dispatcher in a fresh context."""
    failed = False
    try:
        context = contextvars.Context()
        context.run(dispatcher.run, run_id, n, claim_ids, version, control)
    except claim.RoundStopped:
        failed = True
    except Exception:
        failed = True
    status = "stopped" if failed or control.stopped.is_set() else "finished"
    with suppress(Exception):
        current = improver_client.get_run(run_id)
        if current["status"] == "stopped":
            status = "stopped"
    with suppress(Exception):
        improver_client.finish_run(run_id, status)
    return status


def first_evaluations(record: dict[str, Any], control: claim.RoundControl) -> bool:
    """Run the first whole-set evaluations the current version still needs."""
    round_id = str(record["round_id"])
    version = int(record["current_version"])
    while True:
        if control.stopped.is_set():
            return False
        record = improver_client.round_record(round_id)
        if record["status"] != "open":
            return False
        remaining = record["first_evaluations_remaining"]
        if not remaining:
            return True
        try:
            run = improver_client.start_evaluation(round_id, version, remaining[0])
        except main.BackendError as error:
            if not control.stopped.is_set():
                with suppress(Exception):
                    improver_client.finish_round(round_id, "stopped")
            del error
            return False
        status = run_round_dispatcher(
            run["run_id"], run["n"], run["claim_ids"], version, control
        )
        if status == "stopped":
            if not control.stopped.is_set():
                with suppress(Exception):
                    improver_client.finish_round(round_id, "stopped")
            return False
        record = improver_client.round_record(round_id)
        with suppress(main.BackendError):
            improver_client.set_progress(
                round_id,
                "first_evaluations",
                min(3, int(record["first_evaluations_done"]) + 1),
                int(record["evaluations_done"]),
            )


def models_allowed_map(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Turn a round's allowed models list into the map tools validate with."""
    return {
        item["model"]: {
            "reasoning_efforts": item["reasoning_efforts"],
            "input_price": item["input_price"],
            "output_price": item["output_price"],
        }
        for item in record["models_allowed"]
    }


def evaluation_blocker(
    record: dict[str, Any], control: claim.RoundControl
) -> str | None:
    """Return why this round cannot evaluate its new version, or None."""
    if control.stopped.is_set() or record["status"] != "open":
        return "The round was stopped."
    if record["verdict"] is not None:
        return "This version has already been evaluated."
    version = record["tried_version"]
    if version is None or version == record["current_version"]:
        return "There's no new version to evaluate. Propose a change first."
    if int(record["evaluations_done"]) >= ROUND_EVALUATIONS:
        return "This version has already been evaluated."
    return None


def evaluation_loop(
    round_id: str,
    version: int,
    record: dict[str, Any],
    control: claim.RoundControl,
) -> tuple[bool, bool, str | None]:
    """Run the three evaluations, returning stopped, unaffordable and any message."""
    stopped = False
    unaffordable = False
    for index, set_name in enumerate(EVALUATION_SETS):
        if control.stopped.is_set():
            return stopped, unaffordable, "The round was stopped."
        with suppress(main.BackendError):
            improver_client.set_progress(
                round_id,
                "evaluations",
                int(record["first_evaluations_done"]),
                index + 1,
            )
        try:
            run = improver_client.start_evaluation(round_id, version, set_name)
        except main.BackendError as error:
            detail = str(backend_error(error).detail)
            if "stopped" in detail.lower():
                return stopped, unaffordable, "The round was stopped."
            if error.status_code == HTTP_CONFLICT:
                return stopped, True, None
            return stopped, unaffordable, f"Refused: {detail}"
        status = run_round_dispatcher(
            run["run_id"], run["n"], run["claim_ids"], version, control
        )
        if status == "stopped":
            if control.stopped.is_set():
                return True, unaffordable, "The round was stopped."
            stopped = True
            break
    return stopped, unaffordable, None


def round_evaluation_tool_run(round_id: str, control: claim.RoundControl) -> str:
    """Run a new version's three evaluations and record its verdict."""
    if control.stopped.is_set():
        return "The round was stopped."
    record = improver_client.round_record(round_id)
    blocker = evaluation_blocker(record, control)
    if blocker is not None:
        return blocker
    version = int(record["tried_version"])
    stopped, unaffordable, message = evaluation_loop(round_id, version, record, control)
    if message is not None:
        return message
    if control.stopped.is_set():
        return "The round was stopped."
    try:
        updated = improver_client.record_verdict(
            round_id, version, stopped, unaffordable
        )
    except main.BackendError as error:
        if error.status_code == HTTP_CONFLICT:
            return "The round was stopped."
        raise backend_error(error) from error
    verdict = "Kept" if updated["verdict"] == "kept" else "Rolled back"
    scores = {
        "held_out_before": updated["held_out_before"],
        "held_out_after": updated["held_out_after"],
    }
    return (
        f"{verdict} version {version}: {updated['why']}. Version"
        f" {updated['current_version']} is now the current version.\n"
        f"{json.dumps(scores, indent=2)}"
    )


def improver_stage(
    round_id: str,
    control: claim.RoundControl,
    resume: tuple[str, str, str] | None,
) -> None:
    """Invoke or resume the improver until it waits or finishes."""
    record = improver_client.round_record(round_id)
    if record["status"] != "open" or control.stopped.is_set():
        return
    with checkpoints.opened() as checkpointer:
        model = improver.improver_model(control)
        setup = improver.ImproverSetup(
            recipe=record["recipe"],
            round_id=round_id,
            control=control,
            models_allowed=models_allowed_map(record),
            run_round_evaluation=round_evaluation_tool_run,
        )
        graph = improver.make_improver(setup, checkpointer, model)
        config: Any = tracing.config(record["thread_id"], "improver")
        callbacks = config.get("callbacks")
        if callbacks is None:
            callbacks = []
        elif not isinstance(callbacks, list):
            callbacks = [callbacks]
        callbacks.append(improver.usage_recorder(round_id, model))
        config["callbacks"] = callbacks
        if resume is None:
            value: Any = {
                "messages": [
                    {
                        "role": "user",
                        "content": "Please carry out one round of your recipe.",
                    }
                ]
            }
        else:
            _, decision, reason = resume
            payload = (
                {"type": "approve"}
                if decision == "approve"
                else {"type": "reject", "message": reason}
            )
            value = Command(resume={"decisions": [payload]})
        try:
            with tracing.agent(
                "improver",
                {"round_id": round_id},
                session=round_id,
                round_id=round_id,
            ) as observation:
                result = graph.invoke(value, config, durability="sync")
                observation.finish(
                    {"stage": "waiting" if "__interrupt__" in result else "finished"}
                )
        except (claim.RoundStopped, ModelCallLimitExceededError):
            if not control.stopped.is_set():
                with suppress(Exception):
                    improver_client.finish_round(round_id, "finished")
            return
    if "__interrupt__" in result:
        request = result["__interrupt__"][0].value["action_requests"][0]
        kind = "change" if request["name"] == "propose_change" else "recipe"
        stage = "change_waiting" if kind == "change" else "recipe_waiting"
        with suppress(main.BackendError):
            improver_client.record_proposal(round_id, kind, request["args"], stage)
        return
    with suppress(main.BackendError):
        improver_client.finish_round(round_id, "finished")


def round_start(round_id: str) -> None:
    """Run a new round's first evaluations and its first improver stretch."""
    control = round_control(round_id)
    try:
        record = improver_client.round_record(round_id)
        if not first_evaluations(record, control):
            return
        if control.stopped.is_set():
            return
        record = improver_client.round_record(round_id)
        if record["status"] != "open":
            return
        improver_client.set_progress(
            round_id,
            "improver_working",
            int(record["first_evaluations_done"]),
            int(record["evaluations_done"]),
        )
        improver_stage(round_id, control, None)
    except claim.RoundStopped:
        pass
    except Exception:
        with suppress(Exception):
            improver_client.finish_round(round_id, "stopped")
    finally:
        release_active(round_id)
        drop_control(round_id)


def round_resume(round_id: str, kind: str, decision: str, reason: str) -> None:
    """Resume the improver after a handler's proposal decision."""
    control = round_control(round_id)
    try:
        record = improver_client.round_record(round_id)
        if record["status"] != "open" or control.stopped.is_set():
            return
        improver_stage(round_id, control, (kind, decision, reason))
    except claim.RoundStopped:
        pass
    except Exception:
        with suppress(Exception):
            improver_client.finish_round(round_id, "stopped")
    finally:
        release_active(round_id)
        drop_control(round_id)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Start picking up work once the backend is reachable."""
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


@app.post("/rounds", operation_id="start_round", status_code=202)
def start_round(request: RoundStartIn, tasks: BackgroundTasks) -> dict[str, str]:
    """Create a round for an authorized handler and start its work."""
    thread_id = f"round-{uuid.uuid4().hex[:12]}"
    with _run_guard:
        if _active_run["run_id"] is not None:
            raise HTTPException(409, active_detail())
        try:
            record = improver_client.create_round(thread_id, request.handler_name)
        except main.BackendError as error:
            raise backend_error(error) from error
        round_id = str(record["round_id"])
        _active_run["run_id"] = round_id
        _active_run["label"] = f"round {round_id}"
    round_control(round_id)
    tasks.add_task(round_start, round_id)
    return {"round_id": round_id}


@app.post(
    "/rounds/{round_id}/decisions",
    operation_id="decide_proposal",
    status_code=202,
)
def decide_round(
    round_id: str,
    request: RoundDecisionServiceIn,
    tasks: BackgroundTasks,
) -> dict[str, str]:
    """Record a handler's decision before resuming the improver."""
    try:
        record = improver_client.round_record(round_id)
    except main.BackendError as error:
        raise backend_error(error) from error
    if record["status"] != "open":
        raise HTTPException(409, f"Round {round_id} is {record['status']}.")
    proposal = record["proposal"]
    if proposal is None:
        raise HTTPException(409, f"Round {round_id} has no waiting proposal.")
    if proposal["kind"] != request.kind:
        raise HTTPException(409, f"No {request.kind} proposal is waiting.")
    with _run_guard:
        if _active_run["run_id"] is not None:
            raise HTTPException(409, active_detail())
        _active_run["run_id"] = round_id
        _active_run["label"] = f"round {round_id}"
    try:
        improver_client.record_approval(
            round_id,
            {
                "proposal_kind": request.kind,
                "decision": request.decision,
                "reason": request.reason,
                "handler_id": request.handler_id,
                "handler_name": request.handler_name,
            },
        )
    except main.BackendError as error:
        release_active(round_id)
        raise backend_error(error) from error
    except Exception:
        release_active(round_id)
        raise
    round_control(round_id)
    tasks.add_task(
        round_resume, round_id, request.kind, request.decision, request.reason
    )
    return {"round_id": round_id}


@app.post("/rounds/{round_id}/stop", operation_id="stop_round")
def stop_round_endpoint(round_id: str) -> dict[str, str]:
    """Stop any work in hand for a round, or refuse while other work runs."""
    with _run_guard:
        if _active_run["run_id"] not in (None, round_id):
            raise HTTPException(409, active_detail())
    stop_round_work(round_id)
    return {"round_id": round_id, "status": "stopping"}


@app.post("/claims/{claim_id}/resume", operation_id="resume_claim", status_code=202)
def resume_claim(claim_id: str, tasks: BackgroundTasks) -> dict[str, str]:
    """Resume a claim left in progress after a sign-off."""
    tasks.add_task(resume_now, claim_id)
    return {"claim_id": claim_id, "status": "resuming"}
