from backend import db


def call(claim_id="CLM-1001", **overrides):
    body = {
        "run_id": None,
        "model": "openai/gpt-6-luna",
        "prompt_tokens": 10,
        "completion_tokens": 2,
        "total_tokens": 12,
        "cost": 0.001,
        **overrides,
    }
    return {"claim_id": claim_id, **body}


def test_record_model_call_stores_tokens_cost_and_nullable_run_id(client):
    response = client.post("/api/claims/CLM-1001/model-calls", json=call())
    assert response.status_code == 200
    saved = response.json()
    assert saved["claim_id"] == "CLM-1001"
    assert saved["run_id"] is None
    assert saved["model"] == "openai/gpt-6-luna"
    assert saved["prompt_tokens"] == 10
    assert saved["completion_tokens"] == 2
    assert saved["total_tokens"] == 12
    assert saved["cost"] == 0.001
    assert saved["created_at"]

    with_run = client.post(
        "/api/claims/CLM-1001/model-calls",
        json=call(run_id="RUN-12345678", cost=0.25),
    )
    assert with_run.status_code == 200
    assert with_run.json()["run_id"] == "RUN-12345678"
    assert with_run.json()["cost"] == 0.25

    conn = db.connect()
    try:
        assert conn.execute("SELECT COUNT(*) FROM model_calls").fetchone()[0] == 2
    finally:
        conn.close()


def test_record_model_call_requires_a_nullable_run_id_and_valid_numbers(client):
    body = call()
    del body["run_id"]
    assert client.post("/api/claims/CLM-1001/model-calls", json=body).status_code == 422
    assert (
        client.post(
            "/api/claims/CLM-1001/model-calls", json=call(prompt_tokens=-1)
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/claims/CLM-1001/model-calls", json=call(cost=-0.01)
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/claims/CLM-0000/model-calls", json=call("CLM-0000")
        ).status_code
        == 404
    )


def test_record_work_time_stores_seconds_and_nullable_run_id(client):
    response = client.post(
        "/api/claims/CLM-1001/work",
        json={"run_id": None, "seconds": 1.25},
    )
    assert response.status_code == 200
    saved = response.json()
    assert saved["claim_id"] == "CLM-1001"
    assert saved["run_id"] is None
    assert saved["seconds"] == 1.25
    assert saved["created_at"]

    with_run = client.post(
        "/api/claims/CLM-1001/work",
        json={"run_id": "RUN-12345678", "seconds": 0.5},
    )
    assert with_run.status_code == 200
    assert with_run.json()["run_id"] == "RUN-12345678"

    conn = db.connect()
    try:
        assert conn.execute("SELECT COUNT(*) FROM claim_work").fetchone()[0] == 2
    finally:
        conn.close()


def test_record_work_time_requires_a_nullable_run_id_and_valid_seconds(client):
    assert (
        client.post("/api/claims/CLM-1001/work", json={"seconds": 1.0}).status_code
        == 422
    )
    assert (
        client.post(
            "/api/claims/CLM-1001/work", json={"run_id": None, "seconds": -1}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/claims/CLM-0000/work", json={"run_id": None, "seconds": 1}
        ).status_code
        == 404
    )
