import json
from pathlib import Path

from backend import db, seed

DATA = Path(__file__).parents[2] / "data"


def start_and_decide(client, claim_id, payout):
    client.post(f"/api/claims/{claim_id}/start")
    return client.post(
        f"/api/claims/{claim_id}/decision",
        json={
            "decision": "approve",
            "payout": payout,
            "reason": "Covered.",
            "policy_section": "Section 3, Trip Delay",
        },
    )


def test_settings_seed_from_company_and_data_files(client):
    settings = client.get("/api/settings").json()
    source = json.loads((DATA / "settings.json").read_text())
    assert settings["approval_limit"] == 1000.0
    assert settings["objectives"] == source["objectives"]
    assert settings["noise"] == source["noise"]
    assert settings["tolerance"] == source["tolerance"]
    assert settings["spending_limit"] == source["spending_limit"]
    assert settings["evaluation_concurrency"] == 25
    assert settings["updated"]["approval_limit"]["updated_by"] == "System"
    assert settings["history"] == []
    assert [m["model"] for m in settings["models"]] == [
        "openai/gpt-6-luna",
        "google/gemini-3.5-flash-lite",
        "deepseek/deepseek-v4.1-flash",
    ]
    luna = settings["models"][0]
    assert luna["reasoning_efforts"] == ["none", "low", "medium"]
    assert luna["input_price"] == 0.1
    assert luna["output_price"] == 0.5


def test_only_an_authorized_signed_in_handler_can_change_a_setting(client, sign_in):
    refused = client.post("/api/settings/approval_limit", json={"value": 900})
    assert refused.status_code == 401

    sign_in("marcus.oyelaran@undercover.example")
    forbidden = client.post("/api/settings/approval_limit", json={"value": 900})
    assert forbidden.status_code == 403
    assert "Marcus Oyelaran" in forbidden.json()["detail"]
    assert client.get("/api/settings").json()["approval_limit"] == 1000.0

    client.post("/api/sign-out")
    sign_in()
    updated = client.post("/api/settings/approval_limit", json={"value": 900})
    assert updated.status_code == 200
    settings = updated.json()
    assert settings["approval_limit"] == 900.0
    assert settings["updated"]["approval_limit"]["updated_by"] == "Dana Whitfield"
    assert settings["updated"]["approval_limit"]["updated_at"]
    assert settings["history"][0] == {
        "key": "approval_limit",
        "old_value": 1000.0,
        "new_value": 900.0,
        "updated_by": "Dana Whitfield",
        "updated_at": settings["updated"]["approval_limit"]["updated_at"],
    }


def test_every_setting_can_be_changed_and_history_records_each_change(client, sign_in):
    sign_in()
    objectives = {"accuracy": 0.7, "grade": 1.2}
    noise = {
        "accuracy": 0.05,
        "grade": 0.1,
        "cost_per_claim": 0.2,
        "seconds_per_claim": 0.1,
    }
    tolerance = {
        "accuracy": 0.2,
        "grade": 0.25,
        "cost_per_claim": 1.5,
        "seconds_per_claim": 0.5,
    }
    changes = [
        ("objectives", objectives),
        ("noise", noise),
        ("tolerance", tolerance),
        ("spending_limit", 0.75),
        ("evaluation_concurrency", 5),
    ]
    for key, value in changes:
        response = client.post(f"/api/settings/{key}", json={"value": value})
        assert response.status_code == 200, response.text
    settings = client.get("/api/settings").json()
    assert settings["objectives"] == objectives
    assert settings["noise"] == noise
    assert settings["tolerance"] == tolerance
    assert settings["spending_limit"] == 0.75
    assert settings["evaluation_concurrency"] == 5
    assert len(settings["history"]) == len(changes)
    assert {entry["key"] for entry in settings["history"]} == {
        key for key, _ in changes
    }
    assert all(entry["updated_by"] == "Dana Whitfield" for entry in settings["history"])


def test_settings_validation_and_unknown_keys(client, sign_in):
    sign_in()
    assert client.post("/api/settings/unknown", json={"value": 1}).status_code == 404
    for key, value in [
        ("approval_limit", -1),
        ("approval_limit", "lots"),
        ("spending_limit", True),
        ("evaluation_concurrency", 0),
        ("evaluation_concurrency", 26),
        ("evaluation_concurrency", 2.5),
        ("objectives", {"accuracy": 0.5}),
        ("noise", {"accuracy": 0.1}),
        ("tolerance", {"accuracy": "high"}),
    ]:
        response = client.post(f"/api/settings/{key}", json={"value": value})
        assert response.status_code == 422, (key, value, response.text)
    assert client.get("/api/settings").json()["history"] == []


def test_a_new_approval_limit_applies_only_to_decisions_recorded_after_it(
    client, sign_in
):
    client.post("/api/claims/CLM-1001/start")
    earlier = client.post(
        "/api/claims/CLM-1001/decision",
        json={
            "decision": "approve",
            "payout": 800,
            "reason": "Covered.",
            "policy_section": "Section 3, Trip Delay",
        },
    ).json()
    assert earlier["status"] == "decided"
    assert earlier["decision"]["needs_sign_off"] is False
    assert earlier["decision"]["approval_limit"] == 1000.0

    sign_in()
    assert (
        client.post("/api/settings/approval_limit", json={"value": 500}).status_code
        == 200
    )
    later = start_and_decide(client, "CLM-1002", 600).json()
    assert later["status"] == "awaiting_signoff"
    assert later["decision"]["needs_sign_off"] is True
    assert later["decision"]["approval_limit"] == 500.0

    paid = client.post("/api/claims/CLM-1001/payment", json={"amount": 800})
    assert paid.status_code == 200
    assert paid.json()["payment"]["amount"] == 800
    held = client.post("/api/claims/CLM-1002/payment", json={"amount": 600})
    assert held.status_code == 409
    assert "500.00" in held.json()["detail"]


def test_an_earlier_held_decision_keeps_its_outcome_when_the_limit_rises(
    client, sign_in
):
    sign_in()
    client.post("/api/settings/approval_limit", json={"value": 500})
    held = start_and_decide(client, "CLM-1001", 800).json()
    assert held["status"] == "awaiting_signoff"
    client.post("/api/settings/approval_limit", json={"value": 1000})
    refused = client.post("/api/claims/CLM-1001/payment", json={"amount": 800})
    assert refused.status_code == 409
    assert client.get("/api/claims/CLM-1001").json()["status"] == "awaiting_signoff"


def test_payout_operation_reads_the_approval_limit_setting(client, sign_in):
    sign_in()
    client.post("/api/settings/approval_limit", json={"value": 300})
    response = client.post(
        "/api/payout",
        json={
            "policy_id": "POL-2001",
            "benefit": "trip_delay",
            "lines": [
                {
                    "description": "Hotel",
                    "amount": 420,
                    "quantity": 1,
                    "kind": "expense",
                    "nights": 0,
                    "hours": 0,
                }
            ],
            "paid_by_others": 0,
        },
    )
    assert response.status_code == 200
    assert response.json()["needs_sign_off"] is True


def test_seed_restores_settings_to_their_initial_values(client, sign_in):
    sign_in()
    client.post("/api/settings/approval_limit", json={"value": 123})
    seed.run()
    settings = client.get("/api/settings").json()
    assert settings["approval_limit"] == 1000.0
    assert settings["history"] == []
    conn = db.connect()
    try:
        assert conn.execute("SELECT COUNT(*) FROM settings").fetchone()[0] == 6
    finally:
        conn.close()
