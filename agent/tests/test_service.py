import threading
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from agent import claim, main, service
from backend import db
from backend.main import app


class StubModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


class FailingModel(StubModel):
    def _generate(self, *args, **kwargs):
        raise RuntimeError("model unavailable")


class CrashModel(StubModel):
    calls: int = 0

    def _generate(self, *args, **kwargs):
        self.calls += 1
        if self.calls == 2:
            raise KeyboardInterrupt
        return super()._generate(*args, **kwargs)


def tool_call(name, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": name}])


def stub(*replies):
    return StubModel(messages=iter(replies))


@pytest.fixture(autouse=True)
def backend(monkeypatch):
    monkeypatch.setattr(main, "backend", lambda: TestClient(app))
    monkeypatch.setattr(main, "model", lambda: StubModel(messages=iter([])))


def paused_overlimit(client, claim_id="CLM-1001"):
    claim.run(
        claim_id,
        stub(
            tool_call(
                "record_decision",
                claim_id=claim_id,
                decision="approve",
                payout=1500,
                reason="Covered.",
                policy_section="Section 3, Trip Delay",
            ),
            AIMessage(content="Decided: approve."),
        ),
    )
    assert main.call("GET", f"/api/claims/{claim_id}")["status"] == "awaiting_signoff"
    response = client.post(
        f"/api/claims/{claim_id}/sign-off", json={"handler_id": "HND-01"}
    )
    assert response.status_code == 200
    current = main.call("GET", f"/api/claims/{claim_id}")
    assert current["status"] == "in_progress"
    assert current["payment"] is None
    return current


def crash_mid_claim():
    crash = CrashModel(messages=iter([tool_call("get_claim", claim_id="CLM-1001")]))
    with pytest.raises(KeyboardInterrupt):
        claim.run_and_release("CLM-1001", crash)
    current = main.call("GET", "/api/claims/CLM-1001")
    assert current["status"] == "in_progress"
    return current


def counts():
    conn = db.connect()
    try:
        return (
            conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0],
            conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],
        )
    finally:
        conn.close()


def test_resume_endpoint_pays_a_signed_off_claim_once(client, monkeypatch):
    paused = paused_overlimit(client)
    thread_id = paused["thread_id"]
    monkeypatch.setattr(service, "recover_with_retry", lambda: None)
    with TestClient(service.app) as service_client:
        response = service_client.post("/claims/CLM-1001/resume")
        assert response.status_code == 202
        record = main.call("GET", "/api/claims/CLM-1001")
        assert record["status"] == "decided"
        assert record["thread_id"] == thread_id
        assert record["payment"]["amount"] == 1500
        assert record["payment"]["handler_name"] == "Dana Whitfield"
        assert record["payment"]["signed_off_at"] == record["signoff"]["signed_off_at"]
        assert counts() == (1, 1)
        assert service_client.post("/claims/CLM-1001/resume").status_code == 202
        assert counts() == (1, 1)
        assert main.call("GET", "/api/claims/CLM-1001")["status"] == "decided"


def test_service_startup_picks_up_a_signed_off_claim(client):
    paused = paused_overlimit(client)
    thread_id = paused["thread_id"]
    with TestClient(service.app):
        for _ in range(100):
            record = main.call("GET", "/api/claims/CLM-1001")
            if record["status"] == "decided":
                break
            time.sleep(0.02)
        record = main.call("GET", "/api/claims/CLM-1001")
        assert record["status"] == "decided"
        assert record["thread_id"] == thread_id
        assert record["payment"]["amount"] == 1500
    assert counts() == (1, 1)


def test_service_recovery_retries_when_the_backend_is_not_ready(client, monkeypatch):
    paused = paused_overlimit(client)
    original = main.call
    attempts = {"claims": 0}

    def flaky(method: str, path: str, body: Any = None) -> Any:
        if method == "GET" and path == "/api/claims" and attempts["claims"] == 0:
            attempts["claims"] += 1
            raise RuntimeError("backend not ready")
        return original(method, path, body)

    monkeypatch.setattr(main, "call", flaky)
    monkeypatch.setattr(service.time, "sleep", lambda _: None)
    service.recover_with_retry()
    assert attempts["claims"] == 1
    record = main.call("GET", "/api/claims/CLM-1001")
    assert record["status"] == "decided"
    assert record["thread_id"] == paused["thread_id"]
    assert record["payment"]["amount"] == 1500
    assert counts() == (1, 1)


def test_service_resumes_a_stopped_claim_on_the_same_thread(client, monkeypatch):
    crashed = crash_mid_claim()
    continuation = stub(
        tool_call(
            "record_decision",
            claim_id="CLM-1001",
            decision="approve",
            payout=420,
            reason="Covered.",
            policy_section="Section 3, Trip Delay",
        ),
        AIMessage(content="Decided: approve."),
    )
    monkeypatch.setattr(main, "model", lambda: continuation)
    monkeypatch.setattr(service, "recover_with_retry", lambda: None)
    with TestClient(service.app) as service_client:
        assert service_client.post("/claims/CLM-1001/resume").status_code == 202
    record = main.call("GET", "/api/claims/CLM-1001")
    assert record["status"] == "decided"
    assert record["thread_id"] == crashed["thread_id"]
    assert record["attempts"] == 0
    assert record["payment"]["amount"] == 420
    steps = [
        s
        for s in record["steps"]
        if s["kind"] == "tool_call" and "get_claim" in s["text"]
    ]
    assert len(steps) == 1
    assert counts() == (1, 1)


def test_service_failed_resume_releases_the_claim_to_the_queue(client, monkeypatch):
    crashed = crash_mid_claim()
    monkeypatch.setattr(main, "model", lambda: FailingModel(messages=iter([])))
    service.resume_now("CLM-1001")
    failed = main.call("GET", "/api/claims/CLM-1001")
    assert failed["status"] == "waiting"
    assert failed["attempts"] == 1
    assert failed["payment"] is None
    assert failed["steps"][-1]["kind"] == "error"

    fresh = stub(
        tool_call(
            "record_decision",
            claim_id="CLM-1001",
            decision="decline",
            payout=0,
            reason="Not covered.",
            policy_section="Section 4, General Exclusions",
        ),
        AIMessage(content="Decided: decline."),
    )
    claim.run("CLM-1001", fresh)
    record = main.call("GET", "/api/claims/CLM-1001")
    assert record["status"] == "decided"
    assert record["attempts"] == 1
    assert record["thread_id"] != crashed["thread_id"]


def test_concurrent_resumes_for_one_claim_are_serialized(client, monkeypatch):
    paused = paused_overlimit(client)
    monkeypatch.setattr(service, "recover_with_retry", lambda: None)
    barrier = threading.Barrier(2)

    def resume() -> None:
        barrier.wait()
        service.resume_now("CLM-1001")

    threads = [threading.Thread(target=resume) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    record = main.call("GET", "/api/claims/CLM-1001")
    assert record["status"] == "decided"
    assert record["thread_id"] == paused["thread_id"]
    assert record["payment"]["amount"] == 1500
    assert counts() == (1, 1)


def test_health(monkeypatch):
    monkeypatch.setattr(service, "recover_with_retry", lambda: None)
    with TestClient(service.app) as service_client:
        response = service_client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
