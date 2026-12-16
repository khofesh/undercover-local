def start_run(client, limit=5):
    return client.post("/api/runs", json={"limit": limit})


def todos(*items):
    return {"todos": [{"task": task, "status": status} for task, status in items]}


def test_no_run_yet(client):
    assert client.get("/api/runs/current").status_code == 404


def test_start_run(client):
    response = start_run(client)
    assert response.status_code == 200
    run = response.json()
    assert run["run_id"].startswith("RUN-")
    assert run["limit"] == 5
    assert run["started_at"]
    assert run["finished_at"] is None
    assert run["summary"] is None
    assert run["todos"] == []
    assert client.get("/api/runs/current").json() == run


def test_todos_are_saved_in_order_and_replaced(client):
    run = start_run(client).json()
    saved = client.put(
        f"/api/runs/{run['run_id']}/todos",
        json=todos(
            ("CLM-1001", "in_progress"),
            ("CLM-1002", "pending"),
            ("CLM-1003", "handler"),
        ),
    ).json()
    assert [t["task"] for t in saved["todos"]] == [
        "CLM-1001",
        "CLM-1002",
        "CLM-1003",
    ]
    assert [t["status"] for t in saved["todos"]] == [
        "in_progress",
        "pending",
        "handler",
    ]

    current = client.get("/api/runs/current").json()
    assert current["todos"] == saved["todos"]

    client.put(
        f"/api/runs/{run['run_id']}/todos",
        json=todos(("CLM-1004", "done")),
    )
    assert client.get("/api/runs/current").json()["todos"] == [
        {"task": "CLM-1004", "status": "done"}
    ]


def test_todo_status_is_validated(client):
    run = start_run(client).json()
    response = client.put(
        f"/api/runs/{run['run_id']}/todos",
        json=todos(("CLM-1001", "finished")),
    )
    assert response.status_code == 422


def test_finish_run(client):
    run = start_run(client).json()
    finished = client.post(
        f"/api/runs/{run['run_id']}/finish",
        json={"summary": "Worked five claims."},
    ).json()
    assert finished["summary"] == "Worked five claims."
    assert finished["finished_at"]
    assert client.get("/api/runs/current").json()["summary"] == "Worked five claims."


def test_the_latest_run_is_current(client):
    first = start_run(client).json()
    second = start_run(client).json()
    assert client.get("/api/runs/current").json()["run_id"] == second["run_id"]
    assert second["run_id"] != first["run_id"]


def test_unknown_run(client):
    assert client.put("/api/runs/RUN-0000/todos", json=todos()).status_code == 404
    assert (
        client.post("/api/runs/RUN-0000/finish", json={"summary": "Done."}).status_code
        == 404
    )


def test_limit_must_be_positive(client):
    assert start_run(client, 0).status_code == 422
