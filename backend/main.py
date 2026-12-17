"""The UnderCover backend."""

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response

from agent import claim
from backend import (
    agent_service,
    auth,
    db,
    improvement,
    judge,
    rounds,
    scoring,
    versions,
)
from backend import settings as settings_store
from backend.dependencies import Database
from backend.models import (
    AwaitingPayout,
    Claim,
    ClaimConfiguration,
    ClaimSummary,
    ConfigVersion,
    ConfigVersionIn,
    DecisionIn,
    Dispatch,
    DispatchClaim,
    DispatchIn,
    DispatchSummary,
    Evaluation,
    EvaluationClaim,
    EvaluationDetail,
    EvaluationIn,
    EvaluationMeasures,
    FinishIn,
    Handler,
    ImproverCallIn,
    ModelCall,
    ModelCallIn,
    PaymentIn,
    PayoutIn,
    PayoutResult,
    Policy,
    PreviousClaim,
    RecipeVersion,
    ReleaseIn,
    Round,
    RoundApprovalIn,
    RoundDecisionIn,
    RoundEvaluationIn,
    RoundFinishIn,
    RoundProgressIn,
    RoundProposalIn,
    RoundServiceStartIn,
    RoundVerdictIn,
    Run,
    RunClaimsIn,
    RunIn,
    Section,
    SettingIn,
    Settings,
    SignedInHandler,
    SignInIn,
    SignOutOut,
    StartedRound,
    StartedRun,
    StepIn,
    Text,
    WorkTime,
    WorkTimeIn,
)
from backend.payout import work_out_payout


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    db.init()
    yield


app = FastAPI(title="UnderCover", lifespan=lifespan)

ATTEMPTS_BEFORE_REFERRAL = 2


def find(conn: db.Connection, table: str, key: str, value: str) -> db.Row:
    """Return one row by its id, or raise 404."""
    row = conn.execute(f"SELECT * FROM {table} WHERE {key} = ?", (value,)).fetchone()  # noqa: S608
    if row is None:
        raise HTTPException(404, f"No {key.removesuffix('_id')} {value}")
    return row


def handler(handler_id: str) -> dict[str, Any]:
    """Return one handler, or raise 404."""
    for h in db.handlers():
        if h["handler_id"] == handler_id:
            return h
    raise HTTPException(404, f"No handler {handler_id}")


def claim_record(conn: db.Connection, claim_id: str) -> Claim:
    """Assemble a claim with its decision, steps, payment and sign-off."""
    row = find(conn, "claims", "claim_id", claim_id)
    decision = conn.execute(
        "SELECT * FROM decisions WHERE claim_id = ?", (claim_id,)
    ).fetchone()
    payment = conn.execute(
        "SELECT * FROM payments WHERE claim_id = ?", (claim_id,)
    ).fetchone()
    signoff = conn.execute(
        "SELECT * FROM signoffs WHERE claim_id = ?", (claim_id,)
    ).fetchone()
    steps = conn.execute(
        "SELECT kind, text, created_at FROM steps WHERE claim_id = ? ORDER BY id",
        (claim_id,),
    ).fetchall()
    return Claim.model_validate(
        json.loads(row["data"])
        | {
            "status": row["status"],
            "attempts": row["attempts"],
            "thread_id": row["thread_id"],
            "decision": dict(decision)
            | {"needs_sign_off": bool(decision["needs_signoff"])}
            if decision
            else None,
            "steps": [dict(s) for s in steps],
            "payment": dict(payment) if payment else None,
            "signoff": dict(signoff)
            | {"handler_name": handler(signoff["handler_id"])["name"]}
            if signoff
            else None,
            "original_claim_id": row["original_claim_id"],
            "evaluation_id": row["evaluation_id"],
        }
    )


@app.get("/api/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the backend is running."""
    return {"status": "ok"}


@app.post("/api/sign-in", operation_id="sign_in")
def sign_in(
    body: SignInIn,
    request: Request,
    response: Response,
    conn: Database,
) -> SignedInHandler:
    """Sign a handler in with email and password and set the session cookie."""
    if auth.no_password_set(conn):
        raise HTTPException(
            401,
            "No password is set. Add HANDLER_PASSWORD to .env and run npm run seed.",
        )
    account = auth.authenticate(conn, body.email, body.password)
    if account is None:
        raise HTTPException(401, "Email or password is not correct.")
    token = auth.create_session(conn, account["handler_id"])
    auth.set_session_cookie(response, request, token)
    return SignedInHandler.model_validate(auth.public_handler(account))


@app.post("/api/sign-out", operation_id="sign_out")
def sign_out(request: Request, response: Response, conn: Database) -> SignOutOut:
    """Sign the current handler out and clear the session cookie."""
    token = request.cookies.get(auth.COOKIE)
    if token:
        auth.delete_session(conn, token)
    response.delete_cookie(auth.COOKIE, path="/")
    return SignOutOut(status="signed out")


@app.get("/api/session", operation_id="get_signed_in_handler")
def get_signed_in_handler(_handler: auth.HandlerDep) -> SignedInHandler:
    """Tell the dashboard which handler is signed in."""
    return SignedInHandler.model_validate(_handler)


@app.get("/api/claims", operation_id="list_claims")
def list_claims(conn: Database) -> list[ClaimSummary]:
    """List the claims in the queue with where each one stands."""
    rows = conn.execute(
        "SELECT c.data, c.status, c.attempts, d.decision, d.payout FROM claims c"
        " LEFT JOIN decisions d USING (claim_id)"
        " WHERE c.evaluation_id IS NULL ORDER BY c.claim_id"
    ).fetchall()
    return [
        ClaimSummary.model_validate(
            json.loads(r["data"])
            | {
                "status": r["status"],
                "attempts": r["attempts"],
                "decision": r["decision"],
                "payout": r["payout"],
            }
        )
        for r in rows
    ]


@app.get("/api/claims/{claim_id}", operation_id="get_claim")
def get_claim(claim_id: str, conn: Database) -> Claim:
    """Get one claim in full, with the agent's decision and steps."""
    return claim_record(conn, claim_id)


@app.get("/api/policies/{policy_id}", operation_id="get_policy")
def get_policy(policy_id: str, conn: Database) -> Policy:
    """Get a policy with its plan's limits and its add-ons."""
    policy = json.loads(find(conn, "policies", "policy_id", policy_id)["data"])
    catalog = db.plans()
    return Policy.model_validate(
        policy
        | {
            "plan_details": next(
                p for p in catalog["plans"] if p["plan"] == policy["plan"]
            ),
            "add_on_details": [
                a for a in catalog["add_ons"] if a["add_on"] in policy["add_ons"]
            ],
        }
    )


@app.get("/api/customers/{customer_id}/claims", operation_id="get_claim_history")
def get_claim_history(customer_id: str, conn: Database) -> list[PreviousClaim]:
    """Get a customer's earlier claims, without their personal details."""
    customer = json.loads(find(conn, "customers", "customer_id", customer_id)["data"])
    return [PreviousClaim.model_validate(c) for c in customer["previous_claims"]]


@app.get("/api/policy-wording", operation_id="get_policy_wording")
def get_policy_wording() -> Text:
    """Get the policy wording, the contract with the customer."""
    return Text(text=db.policy_wording())


@app.get(
    "/api/documents/{document}/sections",
    operation_id="list_sections",
)
def list_sections(document: str) -> list[Section]:
    """List a document's sections, such as the claims manual's 14 sections."""
    try:
        return [Section.model_validate(s) for s in db.sections(document)]
    except KeyError:
        raise HTTPException(404, f"No document {document}") from None


@app.get(
    "/api/documents/{document}/sections/{section}",
    operation_id="read_section",
)
def read_section(document: str, section: str) -> Text:
    """Read one section of a document as markdown."""
    try:
        return Text(text=db.section(document, section))
    except KeyError as error:
        raise HTTPException(404, f"No section {error.args[0]} in {document}") from None


@app.post("/api/payout", operation_id="calculate_payout")
def calculate_payout(payout: PayoutIn, conn: Database) -> PayoutResult:
    """Work out the payout on an approved claim with UnderCover's payout rules."""
    policy = json.loads(find(conn, "policies", "policy_id", payout.policy_id)["data"])
    return work_out_payout(policy, payout.benefit, payout.lines, payout.paid_by_others)


@app.get("/api/config/claim", operation_id="get_claim_configuration")
def get_claim_configuration(conn: Database) -> ClaimConfiguration:
    """Get the current configuration the claim agent works from, without scores."""
    return ClaimConfiguration.model_validate(
        versions.claim_configuration(versions.current(conn))
    )


@app.get(
    "/api/config/versions/{version}/claim",
    operation_id="get_version_configuration",
)
def get_version_configuration(version: int, conn: Database) -> ClaimConfiguration:
    """Get one configuration version for the claim agent, without scores."""
    row = versions.row_for(conn, version)
    if row is None:
        raise HTTPException(404, f"No configuration version {version}")
    return ClaimConfiguration.model_validate(versions.claim_configuration(row))


def config_version_view(conn: db.Connection, row: db.Row) -> ConfigVersion:
    """Build a config version's API view with its diff and held-out scores."""
    return ConfigVersion.model_validate(versions.version_detail(conn, row))


@app.get("/api/config/versions", operation_id="list_config_versions")
def list_config_versions(conn: Database) -> list[ConfigVersion]:
    """List every configuration version newest first, with diffs and scores."""
    return [config_version_view(conn, row) for row in versions.rows(conn)]


@app.get(
    "/api/config/versions/{version}",
    operation_id="get_config_version",
)
def get_config_version(version: int, conn: Database) -> ConfigVersion:
    """Get one configuration version with its diff and held-out scores."""
    row = versions.row_for(conn, version)
    if row is None:
        raise HTTPException(404, f"No configuration version {version}")
    return config_version_view(conn, row)


@app.get("/api/config/current", operation_id="get_current_config_version")
def get_current_config_version(conn: Database) -> ConfigVersion:
    """Get the current configuration version."""
    return config_version_view(conn, versions.current(conn))


@app.post("/api/config/versions", operation_id="create_config_version")
def create_config_version(body: ConfigVersionIn, conn: Database) -> ConfigVersion:
    """Add a configuration version, used by the service when a change is approved."""
    allowed = settings_store.allowed_models()
    if body.model not in allowed or (
        body.reasoning_effort not in allowed[body.model]["reasoning_efforts"]
    ):
        raise HTTPException(
            422,
            f"{body.model} at {body.reasoning_effort} is not allowed",
        )
    with conn.write():
        created = versions.create(
            conn,
            body.model_dump(),
            body.make_current,
        )
        return config_version_view(conn, created)


def settings_record(conn: db.Connection) -> Settings:
    """Build the settings view from the database and data files."""
    return Settings.model_validate(
        settings_store.values(conn)
        | {
            "models": settings_store.models_list(),
            "updated": settings_store.metadata(conn),
            "history": settings_store.history(conn),
        }
    )


@app.get("/api/settings", operation_id="get_settings")
def get_settings(conn: Database) -> Settings:
    """Get all settings, read-only models and change history."""
    return settings_record(conn)


@app.post("/api/settings/{key}", operation_id="update_setting")
def update_setting(
    key: str,
    body: SettingIn,
    conn: Database,
    handler: auth.HandlerDep,
) -> Settings:
    """Change one setting as an authorized handler."""
    if key not in settings_store.EDITABLE_KEYS:
        raise HTTPException(404, f"No setting {key}")
    if not handler["can_approve_over_limit"]:
        raise HTTPException(
            403,
            f"{handler['name']} cannot change settings. Only a handler who can"
            " sign off payouts over the limit can.",
        )
    try:
        value = settings_store.validate(key, body.value)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    with conn.write():
        settings_store.update(conn, key, value, handler["name"])
    return settings_record(conn)


@app.get("/api/handlers", operation_id="list_handlers")
def list_handlers() -> list[Handler]:
    """List the claims handlers."""
    return [Handler.model_validate(h) for h in db.handlers()]


def run_record(conn: db.Connection, run_id: str) -> Run:
    """Assemble a run with its chosen claims in order."""
    row = find(conn, "runs", "run_id", run_id)
    claims = conn.execute(
        "SELECT claim_id FROM run_claims WHERE run_id = ? ORDER BY position",
        (run_id,),
    ).fetchall()
    return Run(
        run_id=row["run_id"],
        kind=row["kind"],
        n=row["n"],
        set_name=row["set_name"],
        tiny=bool(row["tiny"]),
        model=row["model"],
        reasoning_effort=row["reasoning_effort"],
        status=row["status"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        version=row["version"],
        round_id=row["round_id"],
        claim_ids=[claim["claim_id"] for claim in claims],
    )


def evaluation_sources(conn: db.Connection, run: RunIn) -> list[db.Row]:
    """Return the claims an evaluation copies from its set."""
    if run.set_name == "evaluation":
        return conn.execute(
            "SELECT c.claim_id, c.policy_id, c.customer_id, c.data FROM claims c"
            " JOIN eval_decisions ed ON ed.set_name = 'evaluation'"
            " AND ed.claim_id = c.claim_id"
            " WHERE c.evaluation_id IS NULL AND (? = 0 OR ed.tiny = 1)"
            " ORDER BY c.claim_id",
            (int(run.tiny),),
        ).fetchall()
    return conn.execute(
        "SELECT h.claim_id, h.policy_id, h.customer_id, h.data FROM held_out_claims h"
        " JOIN eval_decisions ed ON ed.set_name = 'held_out'"
        " AND ed.claim_id = h.claim_id"
        " WHERE (? = 0 OR ed.tiny = 1) ORDER BY h.claim_id",
        (int(run.tiny),),
    ).fetchall()


def make_evaluation_copies(conn: db.Connection, run_id: str, run: RunIn) -> None:
    """Create a waiting copy of each selected claim and add it to the run."""
    suffix = run_id.removeprefix("RUN-")
    for position, source in enumerate(evaluation_sources(conn, run)):
        copy_id = f"EVAL-{suffix}-{source['claim_id']}"
        data = json.loads(source["data"]) | {"claim_id": copy_id}
        conn.execute(
            "INSERT INTO claims"
            " (claim_id, policy_id, customer_id, status, attempts, data,"
            " original_claim_id, evaluation_id)"
            " VALUES (?, ?, ?, 'waiting', 0, ?, ?, ?)",
            (
                copy_id,
                source["policy_id"],
                source["customer_id"],
                json.dumps(data),
                source["claim_id"],
                run_id,
            ),
        )
        conn.execute(
            "INSERT INTO run_claims (run_id, claim_id, position) VALUES (?, ?, ?)",
            (run_id, copy_id, position),
        )


@app.post("/api/runs", operation_id="create_run")
def create_run(run: RunIn, conn: Database) -> Run:
    """Create a dispatch or evaluation run, with copies for an evaluation."""
    if run.kind == "dispatch" and run.set_name is not None:
        raise HTTPException(422, "A dispatch has no evaluation set.")
    if run.kind == "evaluation" and run.set_name is None:
        raise HTTPException(422, "An evaluation needs a set.")
    run_id = f"RUN-{uuid.uuid4().hex[:8]}"
    with conn.write():
        version = versions.current(conn)["version"]
        conn.execute(
            "INSERT INTO runs"
            " (run_id, kind, n, set_name, tiny, model, reasoning_effort, status,"
            " version) VALUES (?, ?, ?, ?, ?, ?, ?, 'running', ?)",
            (
                run_id,
                run.kind,
                run.n,
                run.set_name,
                int(run.tiny),
                run.model,
                run.reasoning_effort,
                version,
            ),
        )
        if run.kind == "evaluation":
            make_evaluation_copies(conn, run_id, run)
        return run_record(conn, run_id)


@app.put("/api/runs/{run_id}/claims", operation_id="set_run_claims")
def set_run_claims(run_id: str, claims: RunClaimsIn, conn: Database) -> Run:
    """Save the claims a dispatch chose, in the order it will work them."""
    with conn.write():
        run = find(conn, "runs", "run_id", run_id)
        if run["kind"] != "dispatch":
            raise HTTPException(409, "Evaluation claims are fixed when it starts.")
        for claim_id in claims.claim_ids:
            find(conn, "claims", "claim_id", claim_id)
        conn.execute("DELETE FROM run_claims WHERE run_id = ?", (run_id,))
        conn.executemany(
            "INSERT INTO run_claims (run_id, claim_id, position) VALUES (?, ?, ?)",
            [
                (run_id, claim_id, position)
                for position, claim_id in enumerate(claims.claim_ids)
            ],
        )
        return run_record(conn, run_id)


def grade_rows_for(conn: db.Connection, run: db.Row) -> list[db.Row]:
    """Return an evaluation's copies beside their handler answer key for grading."""
    return conn.execute(
        "SELECT c.claim_id,"
        " d.decision AS agent_decision, d.reason AS agent_reason,"
        " d.policy_section AS agent_section,"
        " ed.decision AS handler_decision, ed.reason AS handler_reason,"
        " ed.reference AS handler_reference"
        " FROM run_claims rc"
        " JOIN claims c ON c.claim_id = rc.claim_id"
        " LEFT JOIN decisions d ON d.claim_id = c.claim_id"
        " JOIN eval_decisions ed ON ed.set_name = ?"
        "   AND ed.claim_id = c.original_claim_id"
        " WHERE rc.run_id = ? ORDER BY rc.position",
        (run["set_name"], run["run_id"]),
    ).fetchall()


def save_judgments(
    conn: db.Connection, run_id: str, grades: dict[str, dict[str, Any]]
) -> None:
    """Store an evaluation's grades and its judge cost."""
    for claim_id, result in grades.items():
        conn.execute(
            "INSERT INTO judgments"
            " (run_id, claim_id, grade, letter, same_grounds, same_section,"
            " graded, judge_cost, probabilities)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (run_id, claim_id) DO UPDATE SET grade = excluded.grade,"
            " letter = excluded.letter, same_grounds = excluded.same_grounds,"
            " same_section = excluded.same_section, graded = excluded.graded,"
            " judge_cost = excluded.judge_cost,"
            " probabilities = excluded.probabilities",
            (
                run_id,
                claim_id,
                result["grade"],
                result["letter"],
                result["same_grounds"],
                result["same_section"],
                int(result["graded"]),
                result["judge_cost"],
                result["probabilities"],
            ),
        )
    total = conn.execute(
        "SELECT COALESCE(SUM(judge_cost), 0) FROM judgments WHERE run_id = ?",
        (run_id,),
    ).fetchone()[0]
    conn.execute(
        "UPDATE runs SET judge_cost = ? WHERE run_id = ?", (float(total), run_id)
    )


@app.get("/api/runs/{run_id}", operation_id="get_run")
def get_run(run_id: str, conn: Database) -> Run:
    """Get one dispatch or evaluation run."""
    return run_record(conn, run_id)


@app.post("/api/runs/{run_id}/finish", operation_id="finish_run")
def finish_run(run_id: str, finish: FinishIn, conn: Database) -> Run:
    """Finish or stop a run, grading an evaluation as it finishes."""
    run = find(conn, "runs", "run_id", run_id)
    grades: dict[str, dict[str, Any]] | None = None
    if finish.status == "finished" and run["kind"] == "evaluation":
        existing = conn.execute(
            "SELECT COUNT(*) FROM judgments WHERE run_id = ?", (run_id,)
        ).fetchone()[0]
        if existing == 0:
            rows = grade_rows_for(conn, run)
            grades = judge.grade_rows(rows, bool(settings_store.free_model()))
    with conn.write():
        find(conn, "runs", "run_id", run_id)
        conn.execute(
            "UPDATE runs SET status = ?, finished_at = ? WHERE run_id = ?",
            (finish.status, db.now_text(), run_id),
        )
        if grades is not None:
            save_judgments(conn, run_id, grades)
        if run["round_id"] is not None:
            improvement.refresh_round_cost(conn, run["round_id"])
        return run_record(conn, run_id)


@app.post("/api/runs/stop", operation_id="stop_running_runs")
def stop_running_runs(conn: Database) -> list[Run]:
    """Mark every running dispatch or evaluation as stopped."""
    with conn.write():
        ids = [
            row["run_id"]
            for row in conn.execute(
                "SELECT run_id FROM runs WHERE status = 'running' ORDER BY rowid"
            ).fetchall()
        ]
        conn.execute(
            "UPDATE runs SET status = 'stopped', finished_at = ?"
            " WHERE status = 'running'",
            (db.now_text(),),
        )
        return [run_record(conn, run_id) for run_id in ids]


def require_status(conn: db.Connection, claim_id: str, status: str) -> None:
    """Raise 409 unless the claim is in the given state."""
    current = find(conn, "claims", "claim_id", claim_id)["status"]
    if current != status:
        raise HTTPException(409, f"Claim {claim_id} is {current}, not {status}")


def set_status(conn: db.Connection, claim_id: str, status: str) -> None:
    """Move a claim to a new state."""
    conn.execute("UPDATE claims SET status = ? WHERE claim_id = ?", (status, claim_id))


def ensure_round_running(conn: db.Connection, claim_id: str) -> None:
    """Refuse records for a claim whose round has been stopped."""
    row = conn.execute(
        "SELECT rr.round_id, rr.status FROM claims c"
        " JOIN runs r ON r.run_id = c.evaluation_id"
        " JOIN rounds rr ON rr.round_id = r.round_id"
        " WHERE c.claim_id = ?",
        (claim_id,),
    ).fetchone()
    if row is not None and row["status"] == "stopped":
        raise HTTPException(409, f"Round {row['round_id']} is stopped.")


def round_start_refusal(conn: db.Connection, claim: db.Row) -> str | None:
    """Refuse a round copy's start when its round stopped or spent its limit."""
    if claim["evaluation_id"] is None:
        return None
    row = conn.execute(
        "SELECT r.run_id, r.round_id, rr.status, rr.settings"
        " FROM runs r JOIN rounds rr ON rr.round_id = r.round_id"
        " WHERE r.run_id = ?",
        (claim["evaluation_id"],),
    ).fetchone()
    if row is None:
        return None
    if row["status"] == "stopped":
        conn.execute(
            "UPDATE runs SET status = 'stopped', finished_at = ?"
            " WHERE run_id = ? AND status = 'running'",
            (db.now_text(), row["run_id"]),
        )
        return f"Round {row['round_id']} is stopped."
    limit = json.loads(row["settings"])["spending_limit"]
    if improvement.round_cost(conn, row["round_id"]) >= float(limit):
        conn.execute(
            "UPDATE runs SET status = 'stopped', finished_at = ?"
            " WHERE run_id = ? AND status = 'running'",
            (db.now_text(), row["run_id"]),
        )
        return "The round's spending limit is spent."
    return None


@app.post("/api/claims/{claim_id}/start", operation_id="start_claim")
def start_claim(claim_id: str, conn: Database) -> Claim:
    """Mark a waiting claim as in progress on a fresh thread."""
    thread_id = f"{claim_id}-{uuid.uuid4().hex[:8]}"
    refused: str | None = None
    with conn.write():
        claim = find(conn, "claims", "claim_id", claim_id)
        refused = round_start_refusal(conn, claim)
        if refused is None:
            started = conn.execute(
                "UPDATE claims SET status = 'in_progress', thread_id = ?"
                " WHERE claim_id = ? AND status = 'waiting'",
                (thread_id, claim_id),
            ).rowcount
            if not started:
                current = find(conn, "claims", "claim_id", claim_id)["status"]
                raise HTTPException(409, f"Claim {claim_id} is {current}, not waiting")
    if refused is not None:
        raise HTTPException(409, refused)
    return claim_record(conn, claim_id)


@app.post("/api/claims/{claim_id}/release", operation_id="release_claim")
def release_claim(claim_id: str, release: ReleaseIn, conn: Database) -> Claim:
    """Return a claim to the queue after a failed run, and refer a second failure."""
    with conn.write():
        require_status(conn, claim_id, "in_progress")
        ensure_round_running(conn, claim_id)
        attempts = find(conn, "claims", "claim_id", claim_id)["attempts"] + 1
        conn.execute(
            "INSERT INTO steps (claim_id, kind, text) VALUES (?, 'error', ?)",
            (claim_id, release.reason),
        )
        conn.execute(
            "UPDATE claims SET attempts = ? WHERE claim_id = ?", (attempts, claim_id)
        )
        if attempts >= ATTEMPTS_BEFORE_REFERRAL:
            reason = (
                f"The agent failed twice and left the claim for a handler. "
                f"{release.reason}"
            )
            conn.execute(
                "INSERT INTO decisions"
                " (claim_id, decision, payout, reason, policy_section,"
                " needs_signoff, approval_limit)"
                " VALUES (?, 'refer', 0, ?, 'Left for a handler', 0, ?)",
                (claim_id, reason, settings_store.approval_limit_for(conn)),
            )
            set_status(conn, claim_id, "decided")
        else:
            set_status(conn, claim_id, "waiting")
        return claim_record(conn, claim_id)


@app.post("/api/claims/{claim_id}/model-calls", operation_id="record_model_call")
def record_model_call(claim_id: str, call: ModelCallIn, conn: Database) -> ModelCall:
    """Record one model call's tokens and cost on a claim."""
    with conn.write():
        find(conn, "claims", "claim_id", claim_id)
        ensure_round_running(conn, claim_id)
        row = conn.execute(
            "INSERT INTO model_calls"
            " (claim_id, run_id, model, prompt_tokens, completion_tokens,"
            " total_tokens, cost) VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING *",
            (
                claim_id,
                call.run_id,
                call.model,
                call.prompt_tokens,
                call.completion_tokens,
                call.total_tokens,
                call.cost,
            ),
        ).fetchone()
        return ModelCall.model_validate(dict(row))


@app.post("/api/claims/{claim_id}/work", operation_id="record_work_time")
def record_work_time(claim_id: str, work: WorkTimeIn, conn: Database) -> WorkTime:
    """Record the working seconds the agent spent on a claim."""
    with conn.write():
        find(conn, "claims", "claim_id", claim_id)
        ensure_round_running(conn, claim_id)
        row = conn.execute(
            "INSERT INTO claim_work (claim_id, run_id, seconds) VALUES (?, ?, ?)"
            " RETURNING *",
            (claim_id, work.run_id, work.seconds),
        ).fetchone()
        return WorkTime.model_validate(dict(row))


@app.post("/api/claims/{claim_id}/steps", operation_id="record_step")
def record_step(claim_id: str, step: StepIn, conn: Database) -> Claim:
    """Record one step of the agent's work on a claim."""
    ensure_round_running(conn, claim_id)
    find(conn, "claims", "claim_id", claim_id)
    conn.execute(
        "INSERT INTO steps (claim_id, kind, text) VALUES (?, ?, ?)",
        (claim_id, step.kind, step.text),
    )
    return claim_record(conn, claim_id)


@app.post("/api/claims/{claim_id}/decision", operation_id="record_decision")
def record_decision(claim_id: str, decision: DecisionIn, conn: Database) -> Claim:
    """Record the decision on a claim in progress: approve, decline or refer."""
    payout = round(decision.payout, 2) if decision.decision == "approve" else 0.0
    with conn.write():
        find(conn, "claims", "claim_id", claim_id)
        ensure_round_running(conn, claim_id)
        existing = conn.execute(
            "SELECT * FROM decisions WHERE claim_id = ?", (claim_id,)
        ).fetchone()
        if existing is not None:
            same = (
                existing["decision"] == decision.decision
                and existing["payout"] == payout
                and existing["reason"] == decision.reason
                and existing["policy_section"] == decision.policy_section
            )
            if same:
                return claim_record(conn, claim_id)
            raise HTTPException(409, f"Claim {claim_id} already has a decision")
        require_status(conn, claim_id, "in_progress")
        limit = settings_store.approval_limit_for(conn)
        over_limit = payout > limit
        conn.execute(
            "INSERT INTO decisions"
            " (claim_id, decision, payout, reason, policy_section,"
            " needs_signoff, approval_limit)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                claim_id,
                decision.decision,
                payout,
                decision.reason,
                decision.policy_section,
                int(over_limit),
                limit,
            ),
        )
        set_status(conn, claim_id, "awaiting_signoff" if over_limit else "decided")
        return claim_record(conn, claim_id)


@app.post("/api/claims/{claim_id}/payment", operation_id="pay_claim")
def pay_claim(claim_id: str, payment: PaymentIn, conn: Database) -> Claim:
    """Pay the approved payout on a claim. Over $1,000 needs a sign-off first."""
    amount = round(payment.amount, 2)
    with conn.write():
        find(conn, "claims", "claim_id", claim_id)
        ensure_round_running(conn, claim_id)
        decision = conn.execute(
            "SELECT decision, payout, needs_signoff, approval_limit"
            " FROM decisions WHERE claim_id = ?",
            (claim_id,),
        ).fetchone()
        if decision is None or decision["decision"] != "approve":
            raise HTTPException(409, f"Claim {claim_id} has not been approved")
        if amount != decision["payout"]:
            raise HTTPException(
                409,
                f"The amount must be the approved payout of {decision['payout']:.2f}",
            )
        existing = conn.execute(
            "SELECT * FROM payments WHERE claim_id = ?", (claim_id,)
        ).fetchone()
        if existing is not None:
            if existing["amount"] == amount:
                return claim_record(conn, claim_id)
            raise HTTPException(409, f"Claim {claim_id} has already been paid")
        signoff = conn.execute(
            "SELECT * FROM signoffs WHERE claim_id = ?", (claim_id,)
        ).fetchone()
        limit = (
            decision["approval_limit"]
            if decision["approval_limit"] is not None
            else settings_store.approval_limit_for(conn)
        )
        if decision["needs_signoff"] and signoff is None:
            raise HTTPException(
                409,
                f"A payout over ${limit:,.2f} needs a handler's sign-off. "
                "The payment is held until a handler signs off.",
            )
        handler_name = handler(signoff["handler_id"])["name"] if signoff else None
        conn.execute(
            "INSERT INTO payments"
            " (claim_id, amount, handler_id, handler_name, signed_off_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                claim_id,
                decision["payout"],
                signoff["handler_id"] if signoff else None,
                handler_name,
                signoff["signed_off_at"] if signoff else None,
            ),
        )
        set_status(conn, claim_id, "decided")
        return claim_record(conn, claim_id)


def elapsed_seconds(started_at: str, finished_at: str | None) -> float:
    """Return the wall time between a run's start and its finish or now."""
    start = datetime.fromisoformat(started_at)
    end = (
        datetime.fromisoformat(finished_at)
        if finished_at
        else datetime.now(UTC).replace(tzinfo=None)
    )
    return max((end - start).total_seconds(), 0.0)


def dispatch_summary(rows: list[db.Row]) -> DispatchSummary:
    """Build a dispatch's summary from its claims and decisions."""
    return DispatchSummary(
        approved=sum(1 for row in rows if row["decision"] == "approve"),
        declined=sum(1 for row in rows if row["decision"] == "decline"),
        referred=sum(1 for row in rows if row["decision"] == "refer"),
        awaiting_signoff=[
            AwaitingPayout(claim_id=row["claim_id"], payout=row["payout"])
            for row in rows
            if row["status"] == "awaiting_signoff"
        ],
        left_for_handler=[
            row["claim_id"]
            for row in rows
            if row["decision"] == "refer"
            and row["policy_section"] == "Left for a handler"
        ],
        in_progress=[row["claim_id"] for row in rows if row["status"] == "in_progress"],
    )


@app.post("/api/dispatches", operation_id="start_dispatch", status_code=202)
def start_dispatch(dispatch: DispatchIn, _handler: auth.HandlerDep) -> StartedRun:
    """Ask the agent service to start a dispatch with N claim agents."""
    return StartedRun.model_validate(agent_service.start_dispatch(dispatch.n))


@app.get("/api/dispatches/current", operation_id="get_current_dispatch")
def get_current_dispatch(conn: Database) -> Dispatch:
    """Get the latest dispatch with its claims, cost, work time and summary."""
    latest = conn.execute(
        "SELECT run_id FROM runs WHERE kind = 'dispatch' ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    if latest is None:
        raise HTTPException(404, "No dispatch yet")
    run = find(conn, "runs", "run_id", latest["run_id"])
    rows = conn.execute(
        "SELECT c.claim_id, c.data, c.status, c.attempts,"
        " d.decision, d.payout, d.policy_section"
        " FROM run_claims rc"
        " JOIN claims c ON c.claim_id = rc.claim_id"
        " LEFT JOIN decisions d ON d.claim_id = c.claim_id"
        " WHERE rc.run_id = ? ORDER BY rc.position",
        (run["run_id"],),
    ).fetchall()
    model_cost = conn.execute(
        "SELECT COALESCE(SUM(cost), 0) FROM model_calls WHERE run_id = ?",
        (run["run_id"],),
    ).fetchone()[0]
    work_time = conn.execute(
        "SELECT COALESCE(SUM(seconds), 0) FROM claim_work WHERE run_id = ?",
        (run["run_id"],),
    ).fetchone()[0]
    claims = [
        DispatchClaim.model_validate(
            {
                "claim_id": row["claim_id"],
                "claim_type": json.loads(row["data"])["claim_type"],
                "summary": json.loads(row["data"])["summary"],
                "status": row["status"],
                "attempts": row["attempts"],
                "decision": row["decision"],
                "payout": row["payout"],
            }
        )
        for row in rows
    ]
    finished = run["status"] in ("finished", "stopped")
    return Dispatch(
        run_id=run["run_id"],
        status=run["status"],
        n=run["n"],
        model=run["model"],
        reasoning_effort=run["reasoning_effort"],
        started_at=run["started_at"],
        finished_at=run["finished_at"],
        version=run["version"],
        elapsed=elapsed_seconds(run["started_at"], run["finished_at"]),
        model_cost=float(model_cost),
        work_time=float(work_time),
        claims=claims,
        summary=dispatch_summary(rows) if finished else None,
    )


def evaluation_run(conn: db.Connection, evaluation_id: str) -> db.Row:
    """Return one evaluation run, or raise 404."""
    row = find(conn, "runs", "run_id", evaluation_id)
    if row["kind"] != "evaluation":
        raise HTTPException(404, f"No evaluation {evaluation_id}")
    return row


def evaluation_rows(conn: db.Connection, run: db.Row) -> list[db.Row]:
    """Return each evaluation copy beside its handler decision and usage."""
    return conn.execute(
        "SELECT c.claim_id, c.original_claim_id, c.status,"
        " d.decision AS agent_decision, d.payout AS agent_payout,"
        " d.reason AS agent_reason,"
        " ed.decision AS handler_decision, ed.payout AS handler_payout,"
        " j.grade, j.letter, j.same_grounds, j.same_section,"
        " COALESCE(j.graded, 0) AS graded,"
        " COALESCE(j.judge_cost, 0) AS claim_judge_cost,"
        " COALESCE((SELECT SUM(cost) FROM model_calls mc"
        "   WHERE mc.claim_id = c.claim_id AND mc.run_id = ?), 0) AS cost,"
        " COALESCE((SELECT SUM(seconds) FROM claim_work cw"
        "   WHERE cw.claim_id = c.claim_id AND cw.run_id = ?), 0) AS seconds"
        " FROM run_claims rc"
        " JOIN claims c ON c.claim_id = rc.claim_id"
        " LEFT JOIN decisions d ON d.claim_id = c.claim_id"
        " JOIN eval_decisions ed ON ed.set_name = ?"
        "   AND ed.claim_id = c.original_claim_id"
        " LEFT JOIN judgments j ON j.run_id = rc.run_id"
        "   AND j.claim_id = c.claim_id"
        " WHERE rc.run_id = ? ORDER BY rc.position",
        (run["run_id"], run["run_id"], run["set_name"], run["run_id"]),
    ).fetchall()


def evaluation_claim(row: db.Row) -> EvaluationClaim:
    """Build one claim's scoreboard row from its records."""
    expected = scoring.answer_of(row["handler_decision"], row["handler_payout"])
    answer = scoring.answer_of(row["agent_decision"], row["agent_payout"])
    return EvaluationClaim(
        claim_id=row["claim_id"],
        original_claim_id=row["original_claim_id"],
        status=row["status"],
        handler_decision=row["handler_decision"],
        handler_payout=row["handler_payout"],
        agent_decision=row["agent_decision"],
        agent_payout=row["agent_payout"],
        agent_reason=row["agent_reason"],
        cost=float(row["cost"]),
        seconds=float(row["seconds"]),
        right=scoring.is_right(answer, expected),
        mistake_cost=scoring.mistake_cost(answer, expected),
        grade=row["grade"],
        letter=row["letter"],
        same_grounds=row["same_grounds"],
        same_section=row["same_section"],
        graded=bool(row["graded"]),
        judge_cost=float(row["claim_judge_cost"]),
    )


def evaluation_base(run: db.Row, rows: list[db.Row]) -> dict[str, Any]:
    """Build an evaluation's fields and measures from its rows."""
    measures = scoring.score_rows(
        [
            {
                "agent_decision": row["agent_decision"],
                "agent_payout": row["agent_payout"],
                "handler_decision": row["handler_decision"],
                "handler_payout": row["handler_payout"],
                "cost": row["cost"],
                "seconds": row["seconds"],
                "grade": row["grade"],
                "graded": bool(row["graded"]),
            }
            for row in rows
        ],
        elapsed_seconds(run["started_at"], run["finished_at"]),
    )
    return {
        "evaluation_id": run["run_id"],
        "status": run["status"],
        "set_name": run["set_name"],
        "n": run["n"],
        "tiny": bool(run["tiny"]),
        "model": run["model"],
        "reasoning_effort": run["reasoning_effort"],
        "started_at": run["started_at"],
        "finished_at": run["finished_at"],
        "version": run["version"],
        "judge_cost": float(run["judge_cost"]),
        "measures": EvaluationMeasures.model_validate(measures),
    }


@app.post("/api/evaluations", operation_id="start_evaluation", status_code=202)
def start_evaluation(evaluation: EvaluationIn, _handler: auth.HandlerDep) -> StartedRun:
    """Ask the agent service to start an evaluation with N claim agents."""
    return StartedRun.model_validate(
        agent_service.start_evaluation(
            evaluation.n, evaluation.set_name, evaluation.tiny
        )
    )


@app.get("/api/evaluations", operation_id="list_evaluations")
def list_evaluations(conn: Database) -> list[Evaluation]:
    """List evaluations newest first with their measures."""
    runs = conn.execute(
        "SELECT run_id FROM runs WHERE kind = 'evaluation' ORDER BY rowid DESC"
    ).fetchall()
    return [
        Evaluation.model_validate(
            evaluation_base(
                run := evaluation_run(conn, item["run_id"]),
                evaluation_rows(conn, run),
            )
        )
        for item in runs
    ]


@app.get("/api/evaluations/{evaluation_id}", operation_id="get_evaluation")
def get_evaluation(evaluation_id: str, conn: Database) -> EvaluationDetail:
    """Get one evaluation with its measures and each claim's score."""
    run = evaluation_run(conn, evaluation_id)
    rows = evaluation_rows(conn, run)
    return EvaluationDetail.model_validate(
        evaluation_base(run, rows) | {"claims": [evaluation_claim(row) for row in rows]}
    )


def require_over_limit(handler: dict[str, Any], action: str) -> None:
    """Refuse an action unless the handler can sign off over the limit."""
    if not handler["can_approve_over_limit"]:
        raise HTTPException(
            403,
            f"{handler['name']} cannot {action}. Only a handler who can sign off"
            " payouts over the limit can.",
        )


def round_view(conn: db.Connection, round_id: str) -> Round:
    """Build one round's API view."""
    return Round.model_validate(
        rounds.round_public(conn, rounds.round_row(conn, round_id))
    )


@app.get("/api/rounds", operation_id="list_rounds")
def list_rounds(conn: Database) -> list[Round]:
    """List rounds newest first with their proposals, verdicts and costs."""
    rows = conn.execute("SELECT round_id FROM rounds ORDER BY rowid DESC").fetchall()
    return [round_view(conn, row["round_id"]) for row in rows]


@app.get("/api/rounds/{round_id}", operation_id="get_round")
def get_round(round_id: str, conn: Database) -> Round:
    """Get one round with its current stage, proposal and verdict."""
    return round_view(conn, round_id)


@app.post("/api/rounds", operation_id="start_round", status_code=202)
def start_round(conn: Database, handler: auth.HandlerDep) -> StartedRound:
    """Ask the agent service to start a round as an authorized handler."""
    require_over_limit(handler, "start a round")
    open_round = conn.execute(
        "SELECT round_id FROM rounds WHERE status = 'open' LIMIT 1"
    ).fetchone()
    if open_round is not None:
        raise HTTPException(409, f"Round {open_round['round_id']} is already open.")
    return StartedRound.model_validate(agent_service.start_round(handler))


@app.post("/api/rounds/{round_id}/stop", operation_id="stop_round")
def stop_round(round_id: str, conn: Database, handler: auth.HandlerDep) -> Round:
    """Stop an open round as an authorized handler."""
    require_over_limit(handler, "stop a round")
    row = rounds.round_row(conn, round_id)
    if row["status"] != "open":
        raise HTTPException(409, f"Round {round_id} is {row['status']}.")
    agent_service.stop_round(round_id)
    with conn.write():
        rounds.stop_round(conn, round_id)
    return round_view(conn, round_id)


@app.post(
    "/api/rounds/{round_id}/decisions",
    operation_id="decide_proposal",
    status_code=202,
)
def decide_proposal(
    round_id: str,
    decision: RoundDecisionIn,
    conn: Database,
    handler: auth.HandlerDep,
) -> StartedRound:
    """Send a handler's approve or reject decision to the agent service."""
    require_over_limit(handler, "decide a proposal")
    row = rounds.round_row(conn, round_id)
    if row["status"] != "open":
        raise HTTPException(409, f"Round {round_id} is {row['status']}.")
    if row["proposal"] is None:
        raise HTTPException(409, f"Round {round_id} has no waiting proposal.")
    stored = json.loads(row["proposal"])
    if stored["kind"] != decision.kind:
        raise HTTPException(409, f"No {decision.kind} proposal is waiting.")
    return StartedRound.model_validate(
        agent_service.decide_proposal(
            round_id,
            decision.kind,
            decision.decision,
            decision.reason,
            handler,
        )
    )


@app.get("/api/recipes", operation_id="list_recipe_versions")
def list_recipe_versions(conn: Database) -> list[RecipeVersion]:
    """List every recipe version newest first with its diff."""
    return [RecipeVersion.model_validate(item) for item in rounds.recipe_versions(conn)]


@app.get("/api/rounds/{round_id}/view", operation_id="get_improver_view")
def get_improver_view(round_id: str, conn: Database) -> dict[str, Any]:
    """Get the results view the improver may read for one round."""
    return rounds.improver_view(conn, round_id)


@app.post("/api/rounds/service", operation_id="create_round")
def create_round(body: RoundServiceStartIn, conn: Database) -> Round:
    """Create an open round with a settings snapshot for the agent service."""
    with conn.write():
        round_id = rounds.create_round(conn, body.thread_id, body.started_by)
    return round_view(conn, round_id)


@app.post(
    "/api/rounds/service/stop-active",
    operation_id="stop_active_rounds",
)
def stop_active_rounds(conn: Database) -> list[Round]:
    """Stop open rounds that were mid-work when the agent service restarted."""
    with conn.write():
        ids = rounds.stop_active_rounds(conn)
    return [round_view(conn, round_id) for round_id in ids]


@app.post(
    "/api/rounds/service/{round_id}/progress",
    operation_id="record_round_progress",
)
def record_round_progress(
    round_id: str, body: RoundProgressIn, conn: Database
) -> Round:
    """Save a round's stage and progress counts."""
    with conn.write():
        rounds.record_progress(
            conn,
            round_id,
            body.stage,
            body.first_evaluations_done,
            body.evaluations_done,
        )
    return round_view(conn, round_id)


@app.post(
    "/api/rounds/service/{round_id}/proposal",
    operation_id="record_round_proposal",
)
def record_round_proposal(
    round_id: str, body: RoundProposalIn, conn: Database
) -> Round:
    """Save a proposal from the improver while it waits for a handler."""
    with conn.write():
        rounds.record_proposal(
            conn, round_id, body.proposal_kind, body.proposal, body.stage
        )
    return round_view(conn, round_id)


@app.post(
    "/api/rounds/service/{round_id}/approval",
    operation_id="record_round_approval",
)
def record_round_approval(
    round_id: str, body: RoundApprovalIn, conn: Database
) -> Round:
    """Record a handler's proposal decision and apply an approved proposal."""
    with conn.write():
        rounds.record_approval(conn, round_id, body.model_dump())
    return round_view(conn, round_id)


@app.post(
    "/api/rounds/service/{round_id}/verdict",
    operation_id="record_round_verdict",
)
def record_round_verdict(round_id: str, body: RoundVerdictIn, conn: Database) -> Round:
    """Apply the keep-or-roll-back rule and record the round's verdict."""
    with conn.write():
        rounds.record_verdict(
            conn,
            round_id,
            body.tried_version,
            body.evaluations_stopped,
            body.unaffordable,
        )
    return round_view(conn, round_id)


@app.post(
    "/api/rounds/service/{round_id}/finish",
    operation_id="record_round_finish",
)
def record_round_finish(round_id: str, body: RoundFinishIn, conn: Database) -> Round:
    """Finish or stop a round and record its end time."""
    with conn.write():
        rounds.finish_round(conn, round_id, body.status)
    return round_view(conn, round_id)


@app.post(
    "/api/rounds/service/{round_id}/improver-calls",
    operation_id="record_improver_call",
)
def record_improver_call(round_id: str, body: ImproverCallIn, conn: Database) -> Round:
    """Record one improver model reply's tokens and cost against its round."""
    with conn.write():
        rounds.record_improver_call(conn, round_id, body.model_dump())
    return round_view(conn, round_id)


@app.post(
    "/api/rounds/service/{round_id}/evaluations",
    operation_id="create_round_evaluation",
)
def create_round_evaluation(
    round_id: str, body: RoundEvaluationIn, conn: Database
) -> Run:
    """Create a round's evaluation run after checking its spending limit."""
    with conn.write():
        run_id = rounds.create_round_evaluation(
            conn, round_id, body.version, body.set_name
        )
    return run_record(conn, run_id)


@app.post("/api/claims/{claim_id}/sign-off", operation_id="sign_off_claim")
def sign_off_claim(
    claim_id: str,
    tasks: BackgroundTasks,
    conn: Database,
    signed_in: auth.HandlerDep,
) -> Claim:
    """Sign off a payout over the limit as the signed-in handler."""
    if not signed_in["can_approve_over_limit"]:
        raise HTTPException(
            403,
            f"{signed_in['name']} cannot sign off payouts over the limit.",
        )
    with conn.write():
        row = find(conn, "claims", "claim_id", claim_id)
        if row["evaluation_id"] is not None:
            raise HTTPException(409, f"Claim {claim_id} is an evaluation copy.")
        require_status(conn, claim_id, "awaiting_signoff")
        conn.execute(
            "INSERT INTO signoffs (claim_id, handler_id) VALUES (?, ?)",
            (claim_id, signed_in["handler_id"]),
        )
        set_status(conn, claim_id, "in_progress")
        signed = claim_record(conn, claim_id)
    tasks.add_task(agent_service.resume, claim_id)
    return signed


@app.post("/api/claims/{claim_id}/run", operation_id="run_agent", status_code=202)
def run_agent(claim_id: str, tasks: BackgroundTasks, conn: Database) -> dict[str, str]:
    """Start the UnderCover Agent on a waiting claim."""
    row = find(conn, "claims", "claim_id", claim_id)
    if row["evaluation_id"] is not None:
        raise HTTPException(409, f"Claim {claim_id} is an evaluation copy.")
    started = start_claim(claim_id, conn)
    thread_id = started.thread_id
    if thread_id is None:
        raise HTTPException(409, f"Claim {claim_id} could not be started")
    tasks.add_task(claim.work_claim, claim_id, None)
    return {"thread_id": thread_id}
