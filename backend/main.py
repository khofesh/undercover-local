"""The UnderCover backend."""

import json
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException

from backend import db
from backend.models import (
    Claim,
    ClaimSummary,
    Handler,
    Policy,
    PreviousClaim,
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
