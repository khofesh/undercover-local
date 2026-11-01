import pytest

from backend import db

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


def test_start_and_release(client):
    assert start(client).json()["status"] == "in_progress"
    assert start(client).status_code == 409
    assert client.post("/api/claims/CLM-1001/release").json()["status"] == "waiting"
    assert client.post("/api/claims/CLM-1001/release").status_code == 409


def test_cannot_decide_a_waiting_claim(client):
    assert decide(client, "approve", 100).status_code == 409


def test_approve_under_the_limit_and_pay(client):
    start(client)
    claim = decide(client, "approve", 420).json()
    assert claim["status"] == "decided"
    assert claim["decision"]["payout"] == 420
    assert claim["decision"]["policy_section"] == "Section 3, Trip Delay"
    paid = pay(client, 420).json()
    assert paid["payment"]["amount"] == 420
    assert pay(client, 420).status_code == 409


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
    assert claim["status"] == "decided"
    assert claim["payment"]["amount"] == 1500
    assert claim["signoff"]["handler_id"] == "HND-01"
    assert claim["signoff"]["handler_name"] == "Dana Whitfield"
    assert claim["signoff"]["signed_off_at"]
    assert pay(client, 1500).status_code == 409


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
