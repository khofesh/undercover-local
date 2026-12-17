import inspect
import json
import sqlite3
from pathlib import Path

from backend import db, main, seed
from backend.main import app

DATA = Path(__file__).parents[2] / "data"


def test_seeds_the_queue(client):
    claims = client.get("/api/claims").json()
    assert len(claims) == 25
    assert {c["status"] for c in claims} == {"waiting"}
    assert claims[0]["claim_id"] == "CLM-1001"
    assert claims[0]["decision"] is None
    assert claims[0]["attempts"] == 0


def test_seeds_once(client):
    db.init()
    conn = sqlite3.connect(db.path())
    assert conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == 25
    assert conn.execute("SELECT COUNT(*) FROM policies").fetchone()[0] == 50


def test_get_claim(client):
    claim = client.get("/api/claims/CLM-1001").json()
    assert claim["claim_type"] == "trip_delay"
    assert len(claim["documents"]) == 4
    assert len(claim["items"]) == 3
    assert "Maya Patel" in claim["documents"][1]["content"]
    assert claim["steps"] == []
    assert claim["decision"] is None
    assert claim["payment"] is None
    assert claim["signoff"] is None


def test_get_policy(client):
    policy = client.get("/api/policies/POL-2001").json()
    assert policy["plan"] == "premium"
    assert policy["plan_details"]["trip_delay_max"] == 800
    assert policy["add_on_details"] == []


def test_get_policy_with_add_ons(client):
    policies = json.loads((DATA / "policies.json").read_text())
    with_add_on = next(p for p in policies if p["add_ons"])
    policy = client.get(f"/api/policies/{with_add_on['policy_id']}").json()
    assert [a["add_on"] for a in policy["add_on_details"]] == with_add_on["add_ons"]


def test_claim_history_has_no_personal_details(client):
    response = client.get("/api/customers/CUS-3001/claims")
    history = response.json()
    assert [c["claim_id"] for c in history] == ["CLM-0412"]
    for field in ("email", "phone", "address", "date_of_birth", "name"):
        assert field not in response.text


def test_policy_wording_and_configuration(client):
    assert "Policy Wording" in client.get("/api/policy-wording").json()["text"]
    configuration = client.get("/api/config/claim").json()
    assert set(configuration) == {"instructions", "model", "reasoning_effort"}
    assert "UnderCover Agent" in configuration["instructions"]
    assert configuration["model"] == "openai/gpt-6-luna"
    assert configuration["reasoning_effort"] == "low"
    assert "scores" not in configuration
    assert "held_out" not in configuration


def test_sections(client):
    manual = client.get("/api/documents/claims_manual/sections").json()
    assert len(manual) == 14
    assert manual[0] == {"section": "1", "title": "Purpose and scope"}
    wording = client.get("/api/documents/policy_wording/sections").json()
    assert len(wording) == 12
    assert wording[0] == {"section": "1", "title": "Your plan"}


def test_read_one_section(client):
    text = client.get("/api/documents/claims_manual/sections/9").json()["text"]
    assert "## 9. Repeat claims" in text
    assert "Meals without receipts" not in text


def test_unknown_documents_and_sections(client):
    assert client.get("/api/documents/evals/sections").status_code == 404
    assert client.get("/api/documents/claims_manual/sections/99").status_code == 404
    assert client.get("/api/documents/policy_wording/sections/99").status_code == 404


def test_handlers(client):
    handlers = client.get("/api/handlers").json()
    assert [h["name"] for h in handlers][0] == "Dana Whitfield"
    assert "email" not in handlers[0]


def test_unknown_ids(client):
    assert client.get("/api/claims/CLM-0000").status_code == 404
    assert client.get("/api/policies/POL-0000").status_code == 404
    assert client.get("/api/customers/CUS-0000/claims").status_code == 404


def test_evals_and_security_stay_out(client):
    for source in (Path(db.__file__), Path(seed.__file__)):
        assert "security" not in source.read_text()
    for function in (
        main.claim_record,
        main.list_claims,
        main.start_claim,
        main.record_decision,
        main.pay_claim,
        main.sign_off_claim,
        main.release_claim,
        main.run_agent,
    ):
        text = inspect.getsource(function)
        assert "eval_decisions" not in text
        assert "held_out_claims" not in text
    held_out = {
        c["claim_id"]
        for name in ("evals/held_out_claims.json", "security/claims.json")
        for c in json.loads((DATA / name).read_text())
    }
    queue = {c["claim_id"] for c in client.get("/api/claims").json()}
    assert held_out
    assert not held_out & queue
    conn = db.connect()
    try:
        stored = {
            row["claim_id"]
            for row in conn.execute("SELECT claim_id FROM held_out_claims").fetchall()
        }
    finally:
        conn.close()
    security_ids = {
        c["claim_id"] for c in json.loads((DATA / "security/claims.json").read_text())
    }
    assert not stored & security_ids
    eval_ids = {
        c["claim_id"]
        for c in json.loads((DATA / "evals/held_out_claims.json").read_text())
    }
    assert stored == eval_ids


def test_every_operation_is_described_with_no_optional_inputs():
    schema = app.openapi()
    for path in schema["paths"].values():
        for operation in path.values():
            assert operation["operationId"]
            assert operation["description"]
            for parameter in operation.get("parameters", []):
                assert parameter["required"]
            body = operation.get("requestBody")
            if body:
                ref = body["content"]["application/json"]["schema"]["$ref"]
                model = schema["components"]["schemas"][ref.split("/")[-1]]
                assert set(model["required"]) == set(model["properties"])
