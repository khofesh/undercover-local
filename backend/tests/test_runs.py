from backend import db


def create(client, **overrides):
    body = {
        "kind": "dispatch",
        "n": 3,
        "set_name": None,
        "tiny": False,
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        **overrides,
    }
    return client.post("/api/runs", json=body)


def test_create_dispatch_run_records_its_settings(client):
    response = create(client)
    assert response.status_code == 200
    run = response.json()
    assert run["run_id"].startswith("RUN-")
    assert run["kind"] == "dispatch"
    assert run["n"] == 3
    assert run["set_name"] is None
    assert run["tiny"] is False
    assert run["model"] == "openai/gpt-6-luna"
    assert run["reasoning_effort"] == "low"
    assert run["status"] == "running"
    assert run["started_at"]
    assert run["finished_at"] is None
    assert run["claim_ids"] == []


def test_create_run_records_an_overridden_model_with_no_reasoning_effort(client):
    run = create(
        client,
        n=25,
        model="openrouter/free",
        reasoning_effort="none",
    ).json()
    assert run["n"] == 25
    assert run["model"] == "openrouter/free"
    assert run["reasoning_effort"] == "none"


def test_create_run_validates_n_and_dispatch_set(client):
    assert create(client, n=0).status_code == 422
    assert create(client, n=26).status_code == 422
    assert create(client, set_name="evaluation").status_code == 422
    assert create(client, tiny=True).status_code == 200


def test_set_run_claims_saves_them_in_order_and_replaces(client):
    run = create(client).json()
    saved = client.put(
        f"/api/runs/{run['run_id']}/claims",
        json={"claim_ids": ["CLM-1002", "CLM-1001", "CLM-1003"]},
    ).json()
    assert saved["claim_ids"] == ["CLM-1002", "CLM-1001", "CLM-1003"]

    replaced = client.put(
        f"/api/runs/{run['run_id']}/claims",
        json={"claim_ids": ["CLM-1004"]},
    ).json()
    assert replaced["claim_ids"] == ["CLM-1004"]
    assert (
        client.put("/api/runs/RUN-0000/claims", json={"claim_ids": []}).status_code
        == 404
    )
    assert (
        client.put(
            f"/api/runs/{run['run_id']}/claims",
            json={"claim_ids": ["CLM-0000"]},
        ).status_code
        == 404
    )


def test_finish_run_sets_its_status_and_end_time(client):
    run = create(client).json()
    finished = client.post(
        f"/api/runs/{run['run_id']}/finish",
        json={"status": "finished"},
    ).json()
    assert finished["status"] == "finished"
    assert finished["finished_at"]
    stopped = client.post(
        f"/api/runs/{run['run_id']}/finish",
        json={"status": "stopped"},
    ).json()
    assert stopped["status"] == "stopped"
    assert (
        client.post(
            f"/api/runs/{run['run_id']}/finish",
            json={"status": "running"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/runs/RUN-0000/finish", json={"status": "finished"}
        ).status_code
        == 404
    )


def test_stop_running_runs_stops_only_running_runs(client):
    first = create(client).json()
    second = create(client).json()
    finished = create(client).json()
    client.post(f"/api/runs/{finished['run_id']}/finish", json={"status": "finished"})
    stopped = client.post("/api/runs/stop")
    assert stopped.status_code == 200
    assert {run["run_id"] for run in stopped.json()} == {
        first["run_id"],
        second["run_id"],
    }
    assert all(run["status"] == "stopped" for run in stopped.json())
    assert all(run["finished_at"] for run in stopped.json())
    assert client.post("/api/runs/stop").json() == []


def test_old_queue_run_operations_and_todos_are_gone(client):
    assert client.get("/api/runs/current").status_code == 404
    assert client.post("/api/runs/RUN-1/todos").status_code == 404
    conn = db.connect()
    try:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE name = 'todos'"
            ).fetchone()[0]
            == 0
        )
    finally:
        conn.close()
