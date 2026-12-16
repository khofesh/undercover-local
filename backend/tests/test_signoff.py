import sqlite3
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from backend import db


class AgentStub(BaseHTTPRequestHandler):
    calls: list[dict[str, Any]] = []

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        conn = sqlite3.connect(db.path())
        try:
            claim = conn.execute(
                "SELECT status FROM claims WHERE claim_id = ?", ("CLM-1001",)
            ).fetchone()
            signoff = conn.execute(
                "SELECT handler_id FROM signoffs WHERE claim_id = ?", ("CLM-1001",)
            ).fetchone()
        finally:
            conn.close()
        self.calls.append(
            {
                "path": self.path,
                "status": claim[0] if claim else None,
                "signoff": signoff[0] if signoff else None,
                "body": body.decode(),
            }
        )
        self.send_response(202)
        self.end_headers()
        self.wfile.write(b'{"status": "resuming"}')

    def log_message(self, format: str, *args: Any) -> None:
        return


@contextmanager
def agent_stub():
    AgentStub.calls = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), AgentStub)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", AgentStub.calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)


def held_claim(client):
    client.post("/api/claims/CLM-1001/start")
    client.post(
        "/api/claims/CLM-1001/decision",
        json={
            "decision": "approve",
            "payout": 1500,
            "reason": "Covered.",
            "policy_section": "Section 3, Trip Delay",
        },
    )


def test_sign_off_records_the_signoff_without_paying(client):
    held_claim(client)
    response = client.post(
        "/api/claims/CLM-1001/sign-off", json={"handler_id": "HND-01"}
    )
    assert response.status_code == 200
    claim = response.json()
    assert claim["status"] == "in_progress"
    assert claim["payment"] is None
    assert claim["signoff"]["handler_id"] == "HND-01"
    assert claim["signoff"]["handler_name"] == "Dana Whitfield"
    assert claim["signoff"]["signed_off_at"]
    conn = db.connect()
    try:
        assert conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM signoffs").fetchone()[0] == 1
    finally:
        conn.close()


def test_sign_off_notifies_the_agent_only_after_commit(client, monkeypatch):
    held_claim(client)
    with agent_stub() as (url, calls):
        monkeypatch.setenv("UNDERCOVER_AGENT", url)
        response = client.post(
            "/api/claims/CLM-1001/sign-off", json={"handler_id": "HND-01"}
        )
    assert response.status_code == 200
    assert calls
    assert calls[0]["path"] == "/claims/CLM-1001/resume"
    assert calls[0]["status"] == "in_progress"
    assert calls[0]["signoff"] == "HND-01"


def test_sign_off_stands_when_the_agent_is_unreachable(client, monkeypatch):
    held_claim(client)
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://127.0.0.1:1")
    response = client.post(
        "/api/claims/CLM-1001/sign-off", json={"handler_id": "HND-01"}
    )
    assert response.status_code == 200
    claim = response.json()
    assert claim["status"] == "in_progress"
    assert claim["payment"] is None
    assert claim["signoff"]["handler_id"] == "HND-01"
    saved = client.get("/api/claims/CLM-1001").json()
    assert saved["status"] == "in_progress"
    assert saved["signoff"]["handler_name"] == "Dana Whitfield"
    assert saved["payment"] is None


def test_sign_off_still_refuses_unauthorized_and_unknown_handlers(client):
    held_claim(client)
    assert (
        client.post(
            "/api/claims/CLM-1001/sign-off", json={"handler_id": "HND-99"}
        ).status_code
        == 404
    )
    limited = [
        handler | {"can_approve_over_limit": False}
        for handler in db.handlers()
        if handler["handler_id"] == "HND-01"
    ]
    original = db.handlers
    try:
        db.handlers = lambda: limited  # type: ignore[method-assign]
        assert (
            client.post(
                "/api/claims/CLM-1001/sign-off", json={"handler_id": "HND-01"}
            ).status_code
            == 403
        )
    finally:
        db.handlers = original  # type: ignore[method-assign]
    claim = client.get("/api/claims/CLM-1001").json()
    assert claim["status"] == "awaiting_signoff"
    assert claim["signoff"] is None
    assert claim["payment"] is None
