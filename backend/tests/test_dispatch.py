import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from backend import db


@contextmanager
def service_stub(
    status: int = 202,
    response: dict[str, Any] | None = None,
) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    calls: list[dict[str, Any]] = []
    payload = response or {"run_id": "RUN-remote"}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            calls.append({"path": self.path, "body": json.loads(raw) if raw else None})
            encoded = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)


def run_count() -> int:
    conn = db.connect()
    try:
        return int(conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0])
    finally:
        conn.close()


def test_start_dispatch_asks_the_service_for_n_and_writes_nothing_first(
    client, sign_in, monkeypatch
):
    sign_in()
    before = run_count()
    with service_stub(202, {"run_id": "RUN-remote"}) as (url, calls):
        monkeypatch.setenv("UNDERCOVER_AGENT", url)
        response = client.post("/api/dispatches", json={"n": 5})
        assert response.status_code == 202
        assert response.json() == {"run_id": "RUN-remote"}
        assert calls == [{"path": "/dispatches", "body": {"n": 5}}]
        assert run_count() == before
        calls.clear()
        assert client.post("/api/dispatches", json={"n": 0}).status_code == 422
        assert client.post("/api/dispatches", json={"n": 26}).status_code == 422
        assert calls == []


def test_start_dispatch_propagates_the_service_refusal(client, sign_in, monkeypatch):
    sign_in()
    with service_stub(
        409, {"detail": "A dispatch or evaluation is already running."}
    ) as (url, calls):
        monkeypatch.setenv("UNDERCOVER_AGENT", url)
        response = client.post("/api/dispatches", json={"n": 3})
    assert response.status_code == 409
    assert response.json()["detail"] == "A dispatch or evaluation is already running."
    assert calls == [{"path": "/dispatches", "body": {"n": 3}}]


def test_start_dispatch_reports_when_the_agent_service_is_not_running(
    client, sign_in, monkeypatch
):
    sign_in()
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://127.0.0.1:1")
    response = client.post("/api/dispatches", json={"n": 3})
    assert response.status_code == 503
    assert response.json()["detail"] == "The agent service is not running."


def create_dispatch(client, n=3):
    return client.post(
        "/api/runs",
        json={
            "kind": "dispatch",
            "n": n,
            "set_name": None,
            "tiny": False,
            "model": "openai/gpt-6-luna",
            "reasoning_effort": "low",
        },
    ).json()["run_id"]


def start_decide(client, claim_id, decision, payout, policy_section=None):
    client.post(f"/api/claims/{claim_id}/start")
    body = {
        "decision": decision,
        "payout": payout,
        "reason": "Covered.",
        "policy_section": policy_section or "Section 3, Trip Delay",
    }
    assert client.post(f"/api/claims/{claim_id}/decision", json=body).status_code == 200


def test_get_current_dispatch_builds_its_summary_cost_and_times(client):
    assert client.get("/api/dispatches/current").status_code == 404
    run_id = create_dispatch(client)
    claims = [
        "CLM-1001",
        "CLM-1002",
        "CLM-1003",
        "CLM-1004",
        "CLM-1005",
        "CLM-1006",
        "CLM-1007",
    ]
    client.put(f"/api/runs/{run_id}/claims", json={"claim_ids": claims})

    start_decide(client, "CLM-1001", "approve", 420)
    assert (
        client.post("/api/claims/CLM-1001/payment", json={"amount": 420}).status_code
        == 200
    )
    start_decide(client, "CLM-1002", "approve", 1500)
    start_decide(client, "CLM-1003", "decline", 0)
    start_decide(
        client,
        "CLM-1004",
        "refer",
        0,
        "Claims manual, section 9, Repeat claims",
    )
    client.post("/api/claims/CLM-1005/start")
    client.post("/api/claims/CLM-1005/release", json={"reason": "First failure."})
    client.post("/api/claims/CLM-1005/start")
    client.post("/api/claims/CLM-1005/release", json={"reason": "Second failure."})
    client.post("/api/claims/CLM-1006/start")

    for claim_id, cost in [
        ("CLM-1001", 0.01),
        ("CLM-1002", 0.02),
        ("CLM-1003", 5.0),
    ]:
        response = client.post(
            f"/api/claims/{claim_id}/model-calls",
            json={
                "run_id": run_id if claim_id != "CLM-1003" else "RUN-other",
                "model": "openai/gpt-6-luna",
                "prompt_tokens": 10,
                "completion_tokens": 2,
                "total_tokens": 12,
                "cost": cost,
            },
        )
        assert response.status_code == 200
    for claim_id, seconds in [
        ("CLM-1001", 1.5),
        ("CLM-1002", 0.5),
        ("CLM-1003", 10.0),
    ]:
        response = client.post(
            f"/api/claims/{claim_id}/work",
            json={
                "run_id": run_id if claim_id != "CLM-1003" else "RUN-other",
                "seconds": seconds,
            },
        )
        assert response.status_code == 200

    running = client.get("/api/dispatches/current").json()
    assert running["run_id"] == run_id
    assert running["status"] == "running"
    assert running["n"] == 3
    assert running["summary"] is None
    assert running["elapsed"] >= 0
    assert running["model_cost"] == pytest.approx(0.03)
    assert running["work_time"] == pytest.approx(2.0)
    assert [claim["claim_id"] for claim in running["claims"]] == claims
    by_id = {claim["claim_id"]: claim for claim in running["claims"]}
    assert by_id["CLM-1002"]["status"] == "awaiting_signoff"
    assert by_id["CLM-1002"]["decision"] == "approve"
    assert by_id["CLM-1002"]["payout"] == 1500
    assert by_id["CLM-1006"]["status"] == "in_progress"
    assert by_id["CLM-1007"]["status"] == "waiting"
    assert by_id["CLM-1005"]["attempts"] == 2
    assert by_id["CLM-1001"]["claim_type"] == "trip_delay"
    assert by_id["CLM-1001"]["summary"]

    client.post(f"/api/runs/{run_id}/finish", json={"status": "finished"})
    conn = db.connect()
    try:
        with db.immediate(conn):
            conn.execute(
                "UPDATE runs SET started_at = ?, finished_at = ? WHERE run_id = ?",
                ("2026-01-01 00:00:00", "2026-01-01 00:00:10", run_id),
            )
    finally:
        conn.close()
    finished = client.get("/api/dispatches/current").json()
    assert finished["status"] == "finished"
    assert finished["finished_at"] == "2026-01-01 00:00:10"
    assert finished["elapsed"] == 10.0
    assert finished["summary"] == {
        "approved": 2,
        "declined": 1,
        "referred": 2,
        "awaiting_signoff": [{"claim_id": "CLM-1002", "payout": 1500.0}],
        "left_for_handler": ["CLM-1005"],
        "in_progress": ["CLM-1006"],
    }


def test_get_current_dispatch_shows_the_latest_stopped_dispatch(client):
    first = create_dispatch(client)
    second = create_dispatch(client)
    assert second != first
    client.put(f"/api/runs/{second}/claims", json={"claim_ids": ["CLM-1008"]})
    start_decide(client, "CLM-1008", "approve", 420)
    assert (
        client.post("/api/claims/CLM-1008/payment", json={"amount": 420}).status_code
        == 200
    )
    assert client.post("/api/runs/stop").status_code == 200
    current = client.get("/api/dispatches/current").json()
    assert current["run_id"] == second
    assert current["status"] == "stopped"
    assert current["finished_at"]
    assert current["summary"]["approved"] == 1
    assert current["summary"]["awaiting_signoff"] == []
    assert current["summary"]["in_progress"] == []
