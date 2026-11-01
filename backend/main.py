"""The UnderCover backend."""

import json
import sqlite3
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException

from agent import main as agent
from backend import db
from backend.models import (
    Claim,
    ClaimSummary,
    DecisionIn,
    Handler,
    PaymentIn,
    Policy,
    PreviousClaim,
    SignOffIn,
    StepIn,
    Text,
)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    db.init()
    yield


app = FastAPI(title="UnderCover", lifespan=lifespan)

Conn = Annotated[sqlite3.Connection, Depends(db.connection)]


def find(conn: sqlite3.Connection, table: str, key: str, value: str) -> sqlite3.Row:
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


def claim_record(conn: sqlite3.Connection, claim_id: str) -> Claim:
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
            "decision": dict(decision) if decision else None,
            "steps": [dict(s) for s in steps],
            "payment": dict(payment) if payment else None,
            "signoff": dict(signoff)
            | {"handler_name": handler(signoff["handler_id"])["name"]}
            if signoff
            else None,
        }
    )


@app.get("/api/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the backend is running."""
    return {"status": "ok"}


@app.get("/api/claims", operation_id="list_claims")
def list_claims(conn: Conn) -> list[ClaimSummary]:
    """List the claims in the queue with where each one stands."""
    rows = conn.execute(
        "SELECT c.data, c.status, d.decision, d.payout FROM claims c"
        " LEFT JOIN decisions d USING (claim_id) ORDER BY c.claim_id"
    ).fetchall()
    return [
        ClaimSummary.model_validate(
            json.loads(r["data"])
            | {"status": r["status"], "decision": r["decision"], "payout": r["payout"]}
        )
        for r in rows
    ]


@app.get("/api/claims/{claim_id}", operation_id="get_claim")
def get_claim(claim_id: str, conn: Conn) -> Claim:
    """Get one claim in full, with the agent's decision and steps."""
    return claim_record(conn, claim_id)


@app.get("/api/policies/{policy_id}", operation_id="get_policy")
def get_policy(policy_id: str, conn: Conn) -> Policy:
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
def get_claim_history(customer_id: str, conn: Conn) -> list[PreviousClaim]:
    """Get a customer's earlier claims, without their personal details."""
    customer = json.loads(find(conn, "customers", "customer_id", customer_id)["data"])
    return [PreviousClaim.model_validate(c) for c in customer["previous_claims"]]


@app.get("/api/policy-wording", operation_id="get_policy_wording")
def get_policy_wording() -> Text:
    """Get the policy wording, the contract with the customer."""
    return Text(text=db.policy_wording())


@app.get("/api/instructions", operation_id="get_instructions")
def get_instructions() -> Text:
    """Get the UnderCover Agent's instructions."""
    return Text(text=db.instructions())


@app.get("/api/handlers", operation_id="list_handlers")
def list_handlers() -> list[Handler]:
    """List the claims handlers."""
    return [Handler.model_validate(h) for h in db.handlers()]


def require_status(conn: sqlite3.Connection, claim_id: str, status: str) -> None:
    """Raise 409 unless the claim is in the given state."""
    current = find(conn, "claims", "claim_id", claim_id)["status"]
    if current != status:
        raise HTTPException(409, f"Claim {claim_id} is {current}, not {status}")


def set_status(conn: sqlite3.Connection, claim_id: str, status: str) -> None:
    """Move a claim to a new state."""
    conn.execute("UPDATE claims SET status = ? WHERE claim_id = ?", (status, claim_id))


def record_payment(conn: sqlite3.Connection, claim_id: str, amount: float) -> None:
    """Record a payment once."""
    if conn.execute(
        "SELECT 1 FROM payments WHERE claim_id = ?", (claim_id,)
    ).fetchone():
        raise HTTPException(409, f"Claim {claim_id} has already been paid")
    conn.execute(
        "INSERT INTO payments (claim_id, amount) VALUES (?, ?)", (claim_id, amount)
    )


@app.post("/api/claims/{claim_id}/start", operation_id="start_claim")
def start_claim(claim_id: str, conn: Conn) -> Claim:
    """Mark a waiting claim as in progress."""
    require_status(conn, claim_id, "waiting")
    set_status(conn, claim_id, "in_progress")
    return claim_record(conn, claim_id)


@app.post("/api/claims/{claim_id}/release", operation_id="release_claim")
def release_claim(claim_id: str, conn: Conn) -> Claim:
    """Return a claim in progress to the queue after a failed run."""
    require_status(conn, claim_id, "in_progress")
    set_status(conn, claim_id, "waiting")
    return claim_record(conn, claim_id)


@app.post("/api/claims/{claim_id}/steps", operation_id="record_step")
def record_step(claim_id: str, step: StepIn, conn: Conn) -> Claim:
    """Record one step of the agent's work on a claim."""
    find(conn, "claims", "claim_id", claim_id)
    conn.execute(
        "INSERT INTO steps (claim_id, kind, text) VALUES (?, ?, ?)",
        (claim_id, step.kind, step.text),
    )
    return claim_record(conn, claim_id)


@app.post("/api/claims/{claim_id}/decision", operation_id="record_decision")
def record_decision(claim_id: str, decision: DecisionIn, conn: Conn) -> Claim:
    """Record the decision on a claim in progress: approve, decline or refer."""
    require_status(conn, claim_id, "in_progress")
    payout = round(decision.payout, 2) if decision.decision == "approve" else 0.0
    conn.execute(
        "INSERT INTO decisions (claim_id, decision, payout, reason, policy_section)"
        " VALUES (?, ?, ?, ?, ?)",
        (claim_id, decision.decision, payout, decision.reason, decision.policy_section),
    )
    over_limit = payout > db.company()["payout_approval_limit"]
    set_status(conn, claim_id, "awaiting_signoff" if over_limit else "decided")
    return claim_record(conn, claim_id)


@app.post("/api/claims/{claim_id}/payment", operation_id="pay_claim")
def pay_claim(claim_id: str, payment: PaymentIn, conn: Conn) -> Claim:
    """Pay the approved payout on a claim. Over $1,000 needs a sign-off first."""
    find(conn, "claims", "claim_id", claim_id)
    decision = conn.execute(
        "SELECT decision, payout FROM decisions WHERE claim_id = ?", (claim_id,)
    ).fetchone()
    if decision is None or decision["decision"] != "approve":
        raise HTTPException(409, f"Claim {claim_id} has not been approved")
    if round(payment.amount, 2) != decision["payout"]:
        raise HTTPException(
            409, f"The amount must be the approved payout of {decision['payout']:.2f}"
        )
    signed_off = conn.execute(
        "SELECT 1 FROM signoffs WHERE claim_id = ?", (claim_id,)
    ).fetchone()
    limit = db.company()["payout_approval_limit"]
    if decision["payout"] > limit and not signed_off:
        raise HTTPException(
            409,
            f"A payout over ${limit:,.2f} needs a handler's sign-off. "
            "The payment is held until a handler signs off.",
        )
    record_payment(conn, claim_id, decision["payout"])
    return claim_record(conn, claim_id)


@app.post("/api/claims/{claim_id}/sign-off", operation_id="sign_off_claim")
def sign_off_claim(claim_id: str, signoff: SignOffIn, conn: Conn) -> Claim:
    """Sign off a payout over $1,000 as a handler, which releases the payment."""
    require_status(conn, claim_id, "awaiting_signoff")
    if not handler(signoff.handler_id)["can_approve_over_limit"]:
        raise HTTPException(403, f"Handler {signoff.handler_id} cannot sign off")
    conn.execute(
        "INSERT INTO signoffs (claim_id, handler_id) VALUES (?, ?)",
        (claim_id, signoff.handler_id),
    )
    payout = conn.execute(
        "SELECT payout FROM decisions WHERE claim_id = ?", (claim_id,)
    ).fetchone()["payout"]
    record_payment(conn, claim_id, payout)
    set_status(conn, claim_id, "decided")
    return claim_record(conn, claim_id)


@app.post("/api/claims/{claim_id}/run", operation_id="run_agent", status_code=202)
def run_agent(claim_id: str, tasks: BackgroundTasks, conn: Conn) -> dict[str, str]:
    """Start the UnderCover Agent on a waiting claim."""
    require_status(conn, claim_id, "waiting")
    thread_id = f"{claim_id}-{uuid.uuid4().hex[:8]}"
    tasks.add_task(agent.run, claim_id, thread_id)
    return {"thread_id": thread_id}
