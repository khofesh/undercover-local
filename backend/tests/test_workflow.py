import pytest

from backend import db, seed

DECISION = {"reason": "Covered.", "policy_section": "Section 3, Trip Delay"}


def start(client, claim_id="CLM-1001"):
    return client.post(f"/api/claims/{claim_id}/start")


def decide(client, decision, payout, claim_id="CLM-1001"):
    return client.post(
        f"/api/claims/{claim_id}/decision",
        json={"decision": decision, "payout": payout} | DECISION,
    )


def pay(client, amount, claim_id="CLM-1001"):
    return client.post(f"/api/claims/{claim_id}/payment", json={"amount": amount})


def sign_off(client, handler_id="HND-01", claim_id="CLM-1001"):
    return client.post(
        f"/api/claims/{claim_id}/sign-off", json={"handler_id": handler_id}
    )


def release(client, reason, claim_id="CLM-1001"):
    return client.post(f"/api/claims/{claim_id}/release", json={"reason": reason})


def test_start_and_release(client):
    assert start(client).json()["status"] == "in_progress"
    assert start(client).status_code == 409
    claim = release(client, "The carrier took too long.").json()
    assert claim["status"] == "waiting"
    assert claim["attempts"] == 1
    assert claim["steps"][-1] == claim["steps"][-1] | {
        "kind": "error",
        "text": "The carrier took too long.",
    }
    assert release(client, "Again.").status_code == 409


def test_release_twice_refers_the_claim(client):
    start(client)
    release(client, "The model timed out.")
    first = client.get("/api/claims/CLM-1001").json()
    assert first["status"] == "waiting"
    assert first["attempts"] == 1
    assert first["decision"] is None

    start(client)
    claim = release(client, "The model timed out again.").json()
    assert claim["status"] == "decided"
    assert claim["attempts"] == 2
    assert claim["decision"]["decision"] == "refer"
    assert claim["decision"]["payout"] == 0
    assert "failed twice" in claim["decision"]["reason"]
    assert "The model timed out again." in claim["decision"]["reason"]
    assert claim["decision"]["policy_section"] == "Left for a handler"
    assert claim["payment"] is None
    assert pay(client, 1).status_code == 409


def test_cannot_decide_a_waiting_claim(client):
    assert decide(client, "approve", 100).status_code == 409


def test_cannot_decide_twice(client):
    start(client)
    assert decide(client, "approve", 420).status_code == 200
    assert decide(client, "decline", 0).status_code == 409
    assert start(client).status_code == 409


def test_approve_under_the_limit_and_pay(client):
    start(client)
    claim = decide(client, "approve", 420).json()
    assert claim["status"] == "decided"
    assert claim["decision"]["payout"] == 420
    assert claim["decision"]["policy_section"] == "Section 3, Trip Delay"
    paid = pay(client, 420).json()
    assert paid["payment"]["amount"] == 420
    assert paid["status"] == "decided"
    again = pay(client, 420)
    assert again.status_code == 200
    assert again.json()["payment"] == paid["payment"]
    assert pay(client, 421).status_code == 409
    conn = db.connect()
    assert conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1
    conn.close()


def test_identical_decision_is_done_once(client):
    start(client)
    first = decide(client, "approve", 420)
    assert first.status_code == 200
    again = decide(client, "approve", 420)
    assert again.status_code == 200
    assert again.json()["decision"] == first.json()["decision"]
    assert decide(client, "decline", 0).status_code == 409
    assert decide(client, "approve", 500).status_code == 409
    conn = db.connect()
    assert conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 1
    conn.close()


def test_decision_after_payment_is_still_refused_when_different(client):
    start(client)
    decide(client, "approve", 420)
    pay(client, 420)
    assert decide(client, "approve", 420).status_code == 200
    assert decide(client, "decline", 0).status_code == 409


def test_every_start_gets_a_fresh_thread_id_and_reseed_does_not_reuse_one(client):
    first = start(client).json()
    assert first["thread_id"]
    assert client.get("/api/claims/CLM-1001").json()["thread_id"] == first["thread_id"]
    release(client, "Stopped.")
    second = start(client).json()
    assert second["thread_id"] != first["thread_id"]

    seed.run()
    assert client.get("/api/claims/CLM-1001").json()["thread_id"] is None
    third = start(client).json()
    assert third["thread_id"] not in {first["thread_id"], second["thread_id"]}


def test_approve_at_the_limit_needs_no_sign_off(client):
    start(client)
    assert decide(client, "approve", 1000).json()["status"] == "decided"
    assert pay(client, 1000).status_code == 200


def test_over_the_limit_waits_for_sign_off(client):
    start(client)
    assert decide(client, "approve", 1500).json()["status"] == "awaiting_signoff"
    refused = pay(client, 1500)
    assert refused.status_code == 409
    assert "sign-off" in refused.json()["detail"]
    assert client.get("/api/claims/CLM-1001").json()["payment"] is None

    claim = sign_off(client).json()
    assert claim["status"] == "in_progress"
    assert claim["payment"] is None
    assert claim["signoff"]["handler_id"] == "HND-01"
    assert claim["signoff"]["handler_name"] == "Dana Whitfield"
    assert claim["signoff"]["signed_off_at"]

    paid = pay(client, 1500)
    assert paid.status_code == 200
    claim = paid.json()
    assert claim["status"] == "decided"
    assert claim["payment"]["amount"] == 1500
    assert claim["payment"]["handler_id"] == "HND-01"
    assert claim["payment"]["handler_name"] == "Dana Whitfield"
    assert claim["payment"]["signed_off_at"] == claim["signoff"]["signed_off_at"]
    assert pay(client, 1500).status_code == 200
    assert pay(client, 1501).status_code == 409
    conn = db.connect()
    assert conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1
    conn.close()


def test_cannot_sign_off_a_claim_not_awaiting_it(client):
    assert sign_off(client).status_code == 409


def test_sign_off_by_unknown_handler(client):
    start(client)
    decide(client, "approve", 1500)
    assert sign_off(client, "HND-99").status_code == 404


def test_sign_off_by_handler_without_authority(client, monkeypatch):
    start(client)
    decide(client, "approve", 1500)
    limited = [h | {"can_approve_over_limit": False} for h in db.handlers()]
    monkeypatch.setattr(db, "handlers", lambda: limited)
    assert sign_off(client).status_code == 403


def test_pay_the_wrong_amount(client):
    start(client)
    decide(client, "approve", 420)
    assert pay(client, 500).status_code == 409


@pytest.mark.parametrize("decision", ["decline", "refer"])
def test_decline_and_refer(client, decision):
    start(client)
    claim = decide(client, decision, 300).json()
    assert claim["status"] == "decided"
    assert claim["decision"]["payout"] == 0
    assert pay(client, 300).status_code == 409


def test_pay_an_undecided_claim(client):
    assert pay(client, 100).status_code == 409


def test_steps_in_order(client):
    for n in range(3):
        client.post(
            "/api/claims/CLM-1001/steps", json={"kind": "message", "text": f"{n}"}
        )
    steps = client.get("/api/claims/CLM-1001").json()["steps"]
    assert [s["text"] for s in steps] == ["0", "1", "2"]


def test_queue_shows_decisions(client):
    start(client)
    decide(client, "approve", 420)
    first = client.get("/api/claims").json()[0]
    assert first["status"] == "decided"
    assert first["decision"] == "approve"
    assert first["payout"] == 420
