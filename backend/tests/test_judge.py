import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from backend import db, judge


class JudgeStub(BaseHTTPRequestHandler):
    calls: list[dict[str, Any]] = []
    fail_reason: str | None = None
    status: int = 200

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length))
        JudgeStub.calls.append(body)
        if self.status != 200 or (
            JudgeStub.fail_reason is not None
            and body["state"]["agent"]["reason"] == JudgeStub.fail_reason
        ):
            encoded = json.dumps({"error": "judge unavailable"}).encode()
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)
            return
        payload = {
            "model": judge.JEV,
            "answers": {
                "grade": {
                    "type": "score",
                    "score": 2.1,
                    "probabilities": {"0": 0.05, "1": 0.1, "2": 0.2, "3": 0.65},
                },
                "same_grounds": {"type": "noul", "noul": 0.8},
                "same_section": {"type": "noul", "noul": 0.2},
            },
            "usage": {"input_tokens": 10, "output_tokens": 2, "cost": 0.0005},
        }
        encoded = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, format: str, *args: Any) -> None:
        return


@contextmanager
def judge_stub() -> Iterator[str]:
    JudgeStub.calls = []
    JudgeStub.fail_reason = None
    JudgeStub.status = 200
    server = ThreadingHTTPServer(("127.0.0.1", 0), JudgeStub)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)


def query(sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    conn = db.connect()
    try:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def create_evaluation(client) -> dict[str, Any]:
    response = client.post(
        "/api/runs",
        json={
            "kind": "evaluation",
            "n": 5,
            "set_name": "evaluation",
            "tiny": True,
            "model": "openai/gpt-6-luna",
            "reasoning_effort": "low",
        },
    )
    assert response.status_code == 200
    return response.json()


def decide_copy(client, copy_id: str, reason: str = "Agent reason.") -> None:
    assert client.post(f"/api/claims/{copy_id}/start").status_code == 200
    response = client.post(
        f"/api/claims/{copy_id}/decision",
        json={
            "decision": "decline",
            "payout": 0,
            "reason": reason,
            "policy_section": "Section 4, General Exclusions",
        },
    )
    assert response.status_code == 200


def test_letter_is_most_likely_level_and_undecided_is_f(client, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    run = create_evaluation(client)
    copies = run["claim_ids"]
    for copy_id in copies[:4]:
        decide_copy(client, copy_id)
    assert (
        client.post(
            f"/api/claims/{copies[0]}/model-calls",
            json={
                "run_id": run["run_id"],
                "model": "openai/gpt-6-luna",
                "prompt_tokens": 10,
                "completion_tokens": 2,
                "total_tokens": 12,
                "cost": 0.03,
            },
        ).status_code
        == 200
    )
    with judge_stub() as url:
        monkeypatch.setattr(judge, "SERVER_URL", url)
        finished = client.post(
            f"/api/runs/{run['run_id']}/finish", json={"status": "finished"}
        )
        assert finished.status_code == 200
        assert len(JudgeStub.calls) == 4
        call = JudgeStub.calls[0]
        assert call["model"] == judge.JEV
        assert set(call["questions"]) == {"grade", "same_grounds", "same_section"}
        assert call["state"]["handler"]["decision"] in {"approve", "decline", "refer"}
        assert call["state"]["handler"]["reason"]
        assert call["state"]["handler"]["reference"]
        assert call["state"]["agent"]["decision"] == "decline"
        assert call["state"]["agent"]["reason"] == "Agent reason."
        assert call["state"]["agent"]["section"] == "Section 4, General Exclusions"

    detail = client.get(f"/api/evaluations/{run['run_id']}").json()
    assert detail["judge_cost"] == pytest.approx(0.002)
    assert detail["measures"]["model_cost_per_claim"] == pytest.approx(0.006)
    assert detail["measures"]["grade"] == pytest.approx((4 * 2.1 + 0) / 5)
    by_id = {claim["claim_id"]: claim for claim in detail["claims"]}
    for copy_id in copies[:4]:
        claim = by_id[copy_id]
        assert claim["graded"] is True
        assert claim["grade"] == pytest.approx(2.1)
        assert claim["letter"] == "A"
        assert claim["same_grounds"] == pytest.approx(0.8)
        assert claim["same_section"] == pytest.approx(0.2)
        assert claim["judge_cost"] == pytest.approx(0.0005)
    undecided = by_id[copies[4]]
    assert undecided["graded"] is True
    assert undecided["grade"] == 0.0
    assert undecided["letter"] == "F"
    assert undecided["judge_cost"] == 0.0
    run_row = query("SELECT judge_cost FROM runs WHERE run_id = ?", (run["run_id"],))
    assert run_row[0]["judge_cost"] == pytest.approx(0.002)


def test_ungraded_claim_is_left_out_of_average_and_judge_errors_are_not_retried(
    client, monkeypatch
):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    run = create_evaluation(client)
    copies = run["claim_ids"]
    decide_copy(client, copies[0], "Bad rationale")
    for copy_id in copies[1:4]:
        decide_copy(client, copy_id)
    with judge_stub() as url:
        JudgeStub.fail_reason = "Bad rationale"
        monkeypatch.setattr(judge, "SERVER_URL", url)
        assert (
            client.post(
                f"/api/runs/{run['run_id']}/finish", json={"status": "finished"}
            ).status_code
            == 200
        )
        bad_calls = [
            call
            for call in JudgeStub.calls
            if call["state"]["agent"]["reason"] == "Bad rationale"
        ]
        assert len(bad_calls) == 1
        assert len(JudgeStub.calls) == 4
    detail = client.get(f"/api/evaluations/{run['run_id']}").json()
    by_id = {claim["claim_id"]: claim for claim in detail["claims"]}
    ungraded = by_id[copies[0]]
    assert ungraded["graded"] is False
    assert ungraded["grade"] is None
    assert ungraded["letter"] is None
    assert ungraded["same_grounds"] is None
    assert ungraded["same_section"] is None
    assert ungraded["judge_cost"] == 0.0
    assert by_id[copies[4]]["letter"] == "F"
    assert detail["measures"]["grade"] == pytest.approx((3 * 2.1 + 0) / 4)
    assert detail["judge_cost"] == pytest.approx(3 * 0.0005)


def test_free_model_mode_skips_the_judge_and_marks_claims_not_graded(
    client, monkeypatch
):
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    run = create_evaluation(client)
    for copy_id in run["claim_ids"]:
        decide_copy(client, copy_id)
    with judge_stub() as url:
        monkeypatch.setattr(judge, "SERVER_URL", url)
        assert (
            client.post(
                f"/api/runs/{run['run_id']}/finish", json={"status": "finished"}
            ).status_code
            == 200
        )
        assert JudgeStub.calls == []
    detail = client.get(f"/api/evaluations/{run['run_id']}").json()
    assert all(claim["graded"] is False for claim in detail["claims"])
    assert all(claim["grade"] is None for claim in detail["claims"])
    assert detail["measures"]["grade"] is None
    assert detail["judge_cost"] == 0.0


def test_judge_waits_ten_seconds_with_retries_off_and_no_key_means_ungraded(
    monkeypatch,
):
    assert judge.TIMEOUT_MS == 10_000
    assert judge.NO_RETRIES.strategy == "none"
    handler = {
        "decision": "approve",
        "reason": "Covered.",
        "reference": "Policy wording, section 3.",
    }
    assert judge.grade("approve", "Covered too.", "Section 3", handler) is None
    assert judge.available() is False


def test_judge_calls_the_endpoint_from_the_environment_once(client, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    with judge_stub() as url:
        monkeypatch.setattr(judge, "SERVER_URL", url)
        result = judge.grade(
            "approve",
            "The delay is covered.",
            "Section 3, Trip Delay",
            {
                "decision": "approve",
                "reason": "Covered under section 3.",
                "reference": "Policy wording, section 3.",
            },
        )
    assert result is not None
    assert result["letter"] == "A"
    assert result["grade"] == pytest.approx(2.1)
    assert result["same_grounds"] == pytest.approx(0.8)
    assert result["same_section"] == pytest.approx(0.2)
    assert result["judge_cost"] == pytest.approx(0.0005)


def test_finishing_a_stopped_evaluation_does_not_grade(client, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    run = create_evaluation(client)
    decide_copy(client, run["claim_ids"][0])
    with judge_stub() as url:
        monkeypatch.setattr(judge, "SERVER_URL", url)
        assert (
            client.post(
                f"/api/runs/{run['run_id']}/finish", json={"status": "stopped"}
            ).status_code
            == 200
        )
        assert JudgeStub.calls == []
    detail = client.get(f"/api/evaluations/{run['run_id']}").json()
    assert detail["status"] == "stopped"
    assert detail["measures"]["grade"] is None
