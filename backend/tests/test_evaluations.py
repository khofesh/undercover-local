import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from backend import db

DATA = Path(__file__).parents[2] / "data"


def load_evals(name):
    return json.loads((DATA / "evals" / name).read_text(encoding="utf-8"))


def create_evaluation(
    client,
    set_name="evaluation",
    tiny=False,
    n=25,
):
    response = client.post(
        "/api/runs",
        json={
            "kind": "evaluation",
            "n": n,
            "set_name": set_name,
            "tiny": tiny,
            "model": "openai/gpt-6-luna",
            "reasoning_effort": "low",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def query(sql, params=()):
    conn = db.connect()
    try:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


AGENT_PLAN = {
    "CLM-1007": ("approve", 50.0, 0.01, [(0.5, "run"), (1.0, "run")]),
    "CLM-1015": ("approve", 100.0, 0.02, [(2.0, "run")]),
    "CLM-1017": ("decline", 0.0, 0.03, [(0.5, "run")]),
    "CLM-1020": ("approve", 242.0, 0.04, [(3.0, "run")]),
    "CLM-1021": ("refer", 0.0, 0.05, [(1.0, "run")]),
}
EXPECTED_COSTS = {
    "CLM-1007": 0.01,
    "CLM-1015": 0.02,
    "CLM-1017": 0.03,
    "CLM-1020": 0.04,
    "CLM-1021": 0.05,
}
EXPECTED_SECONDS = {
    "CLM-1007": 1.5,
    "CLM-1015": 2.0,
    "CLM-1017": 0.5,
    "CLM-1020": 3.0,
    "CLM-1021": 1.0,
}
EXPECTED_MISTAKES = {
    "CLM-1007": 0.0,
    "CLM-1015": 100.0,
    "CLM-1017": 1500.0,
    "CLM-1020": 2.0,
    "CLM-1021": 50.0,
}
EXPECTED_RIGHT = {
    "CLM-1007": True,
    "CLM-1015": False,
    "CLM-1017": False,
    "CLM-1020": False,
    "CLM-1021": False,
}


def post_model_call(client, claim_id, run_id, cost):
    assert (
        client.post(
            f"/api/claims/{claim_id}/model-calls",
            json={
                "run_id": run_id,
                "model": "openai/gpt-6-luna",
                "prompt_tokens": 10,
                "completion_tokens": 2,
                "total_tokens": 12,
                "cost": cost,
            },
        ).status_code
        == 200
    )


def work_copies(client, run_id, copies):
    for index, copy_id in enumerate(copies):
        original_id = query(
            "SELECT original_claim_id FROM claims WHERE claim_id = ?", (copy_id,)
        )[0]["original_claim_id"]
        decision, payout, cost, work = AGENT_PLAN[original_id]
        client.post(f"/api/claims/{copy_id}/start")
        client.post(
            f"/api/claims/{copy_id}/decision",
            json={
                "decision": decision,
                "payout": payout,
                "reason": "Agent reason.",
                "policy_section": "Section 3, Trip Delay",
            },
        )
        if decision == "approve":
            client.post(f"/api/claims/{copy_id}/payment", json={"amount": payout})
        post_model_call(client, copy_id, run_id, cost)
        for seconds, work_run in work:
            client.post(
                f"/api/claims/{copy_id}/work",
                json={
                    "run_id": run_id if work_run == "run" else work_run,
                    "seconds": seconds,
                },
            )
        if index == 0:
            post_model_call(client, copy_id, "RUN-other", 9.0)
            client.post(
                f"/api/claims/{copy_id}/work",
                json={"run_id": "RUN-other", "seconds": 10.0},
            )


def set_run_times(run_id):
    conn = db.connect()
    try:
        with db.immediate(conn):
            conn.execute(
                "UPDATE runs SET started_at = ?, finished_at = ? WHERE run_id = ?",
                ("2026-01-01 00:00:00", "2026-01-01 00:00:20", run_id),
            )
    finally:
        conn.close()


def test_seeding_loads_the_evaluation_and_held_out_answer_key_tables(client):
    assert len(query("SELECT * FROM claims")) == 25
    assert len(query("SELECT * FROM held_out_claims")) == 25
    rows = query("SELECT * FROM eval_decisions")
    assert len(rows) == 50
    assert {row["set_name"] for row in rows} == {"evaluation", "held_out"}
    for set_name, name in (
        ("evaluation", "decisions.json"),
        ("held_out", "held_out_decisions.json"),
    ):
        selected = [row for row in rows if row["set_name"] == set_name]
        assert sum(row["tiny"] for row in selected) == 5
        assert len(selected) == 25
        source = {d["claim_id"]: d for d in load_evals(name)}
        for row in selected:
            assert row["reason"] == source[row["claim_id"]]["reason"]
            assert row["reference"] == source[row["claim_id"]]["reference"]
            assert row["reason"]
    held_out_ids = {row["claim_id"] for row in query("SELECT * FROM held_out_claims")}
    assert held_out_ids == {c["claim_id"] for c in load_evals("held_out_claims.json")}
    assert {row["claim_id"] for row in query("SELECT * FROM claims")} == {
        c["claim_id"] for c in json.loads((DATA / "claims.json").read_text())
    }


def test_create_evaluation_copies_the_whole_set_with_new_ids(client):
    queue_before = client.get("/api/claims").json()
    run = create_evaluation(client)
    assert run["kind"] == "evaluation"
    assert run["set_name"] == "evaluation"
    assert run["n"] == 25
    assert run["tiny"] is False
    assert len(run["claim_ids"]) == 25
    suffix = run["run_id"].removeprefix("RUN-")
    assert all(copy_id.startswith(f"EVAL-{suffix}-") for copy_id in run["claim_ids"])
    originals = [
        copy_id.removeprefix(f"EVAL-{suffix}-") for copy_id in run["claim_ids"]
    ]
    queue_ids = json.loads((DATA / "claims.json").read_text())
    assert originals == sorted(c["claim_id"] for c in queue_ids)

    first = client.get(f"/api/claims/{run['claim_ids'][0]}").json()
    assert first["claim_id"] == run["claim_ids"][0]
    assert first["original_claim_id"] == originals[0]
    assert first["evaluation_id"] == run["run_id"]
    assert first["status"] == "waiting"
    assert first["decision"] is None
    assert first["payment"] is None
    stored = query("SELECT data FROM claims WHERE claim_id = ?", (first["claim_id"],))
    assert json.loads(stored[0]["data"])["claim_id"] == first["claim_id"]

    held = create_evaluation(client, set_name="held_out")
    assert len(held["claim_ids"]) == 25
    held_originals = {
        row["original_claim_id"]
        for row in query(
            "SELECT original_claim_id FROM claims WHERE evaluation_id = ?",
            (held["run_id"],),
        )
    }
    assert held_originals == {c["claim_id"] for c in load_evals("held_out_claims.json")}
    assert [c["claim_id"] for c in client.get("/api/claims").json()] == [
        c["claim_id"] for c in queue_before
    ]
    assert len(client.get("/api/claims").json()) == 25
    assert len(query("SELECT * FROM claims")) == 75


@pytest.mark.parametrize(
    ("set_name", "originals"),
    [
        (
            "evaluation",
            ["CLM-1007", "CLM-1015", "CLM-1017", "CLM-1020", "CLM-1021"],
        ),
        ("held_out", ["CLM-1104", "CLM-1106", "CLM-1110", "CLM-1112", "CLM-1114"]),
    ],
)
def test_create_tiny_evaluation_copies_only_the_five_tiny_claims(
    client, set_name, originals
):
    run = create_evaluation(client, set_name=set_name, tiny=True)
    suffix = run["run_id"].removeprefix("RUN-")
    assert run["tiny"] is True
    assert run["claim_ids"] == [f"EVAL-{suffix}-{original}" for original in originals]
    assert len(query("SELECT * FROM claims WHERE evaluation_id IS NOT NULL")) == 5


def test_create_evaluation_validates_its_inputs(client):
    base = {
        "kind": "evaluation",
        "n": 5,
        "set_name": "evaluation",
        "tiny": True,
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
    }
    for overrides in (
        {"n": 0},
        {"n": 26},
        {"set_name": None},
        {"set_name": "harder"},
        {"tiny": "maybe"},
    ):
        assert client.post("/api/runs", json=base | overrides).status_code == 422
    missing = base.copy()
    del missing["tiny"]
    assert client.post("/api/runs", json=missing).status_code == 422


def test_copies_are_hidden_and_refuse_run_agent_and_sign_off(client, sign_in):
    run = create_evaluation(client, tiny=True)
    copy_id = run["claim_ids"][0]
    original_id = query(
        "SELECT original_claim_id FROM claims WHERE claim_id = ?", (copy_id,)
    )[0]["original_claim_id"]
    handler = next(
        decision
        for decision in load_evals("decisions.json")
        if decision["claim_id"] == original_id
    )
    assert client.get("/api/claims").status_code == 200
    assert copy_id not in {
        claim["claim_id"] for claim in client.get("/api/claims").json()
    }
    copy = client.get(f"/api/claims/{copy_id}").json()
    text = json.dumps(copy)
    assert handler["reason"] not in text
    assert handler["reference"] not in text
    assert "handler_decision" not in text
    assert copy["decision"] is None
    assert client.post(f"/api/claims/{copy_id}/run").status_code == 409

    client.post(f"/api/claims/{copy_id}/start")
    client.post(
        f"/api/claims/{copy_id}/decision",
        json={
            "decision": "approve",
            "payout": 1500,
            "reason": "Agent says covered.",
            "policy_section": "Section 3, Trip Delay",
        },
    )
    held = client.get(f"/api/claims/{copy_id}").json()
    assert held["status"] == "awaiting_signoff"
    sign_in()
    refused = client.post(f"/api/claims/{copy_id}/sign-off")
    assert refused.status_code == 409
    assert "evaluation copy" in refused.json()["detail"]
    assert client.get(f"/api/claims/{copy_id}").json()["payment"] is None


def test_evaluation_measures_and_claims_from_backend_records(client):
    run_id = create_evaluation(client, tiny=True, n=3)["run_id"]
    copies = [
        row["claim_id"]
        for row in query(
            "SELECT claim_id FROM run_claims WHERE run_id = ? ORDER BY position",
            (run_id,),
        )
    ]
    handler_rows = {
        decision["claim_id"]: decision
        for decision in load_evals("decisions.json")
        if decision["tiny"]
    }
    work_copies(client, run_id, copies)
    client.post(f"/api/runs/{run_id}/finish", json={"status": "finished"})
    set_run_times(run_id)

    evaluations = client.get("/api/evaluations").json()
    assert len(evaluations) == 1
    summary = evaluations[0]
    assert summary["evaluation_id"] == run_id
    assert summary["status"] == "finished"
    assert summary["set_name"] == "evaluation"
    assert summary["n"] == 3
    assert summary["tiny"] is True
    assert summary["model"] == "openai/gpt-6-luna"
    assert summary["reasoning_effort"] == "low"
    measures = summary["measures"]
    assert measures["decision_accuracy"] == pytest.approx(0.4)
    assert measures["accuracy"] == pytest.approx(0.2)
    assert measures["cost_of_mistakes"] == pytest.approx(1652.0)
    assert measures["straight_through"] == pytest.approx(0.8)
    assert measures["model_cost_per_claim"] == pytest.approx(0.03)
    assert measures["time_per_claim"] == pytest.approx(1.6)
    assert measures["run_time"] == 20.0

    detail = client.get(f"/api/evaluations/{run_id}").json()
    assert detail["measures"] == measures
    assert len(detail["claims"]) == 5
    for row in detail["claims"]:
        original_id = row["original_claim_id"]
        assert row["claim_id"] in copies
        assert row["handler_decision"] == handler_rows[original_id]["decision"]
        assert row["handler_payout"] == handler_rows[original_id]["payout"]
        assert row["agent_decision"] == AGENT_PLAN[original_id][0]
        assert row["agent_payout"] == AGENT_PLAN[original_id][1]
        assert row["agent_reason"] == "Agent reason."
        assert row["cost"] == pytest.approx(EXPECTED_COSTS[original_id])
        assert row["seconds"] == pytest.approx(EXPECTED_SECONDS[original_id])
        assert row["right"] is EXPECTED_RIGHT[original_id]
        assert row["mistake_cost"] == pytest.approx(EXPECTED_MISTAKES[original_id])
    assert client.get("/api/evaluations/RUN-0000").status_code == 404
    dispatch = client.post(
        "/api/runs",
        json={
            "kind": "dispatch",
            "n": 1,
            "set_name": None,
            "tiny": False,
            "model": "m",
            "reasoning_effort": "low",
        },
    ).json()["run_id"]
    assert client.get("/api/evaluations").json()[0]["evaluation_id"] == run_id
    assert client.get(f"/api/evaluations/{dispatch}").status_code == 404


def test_list_evaluations_is_newest_first_with_every_measure(client):
    assert client.get("/api/evaluations").json() == []
    first = create_evaluation(client, set_name="evaluation", tiny=True)
    second = create_evaluation(client, set_name="held_out", tiny=True)
    listed = client.get("/api/evaluations").json()
    assert [e["evaluation_id"] for e in listed] == [
        second["run_id"],
        first["run_id"],
    ]
    assert listed[0]["set_name"] == "held_out"
    assert listed[0]["status"] == "running"
    assert listed[0]["tiny"] is True
    assert set(listed[0]["measures"]) == {
        "decision_accuracy",
        "accuracy",
        "cost_of_mistakes",
        "straight_through",
        "model_cost_per_claim",
        "time_per_claim",
        "run_time",
        "grade",
    }
    assert listed[0]["measures"]["grade"] is None
    assert listed[0]["judge_cost"] == 0
    assert listed[0]["measures"]["decision_accuracy"] == pytest.approx(0.2)
    assert listed[0]["measures"]["accuracy"] == pytest.approx(0.2)
    assert listed[0]["measures"]["cost_of_mistakes"] == pytest.approx(200.0)
    assert listed[0]["measures"]["straight_through"] == 0.0
    assert listed[0]["measures"]["model_cost_per_claim"] == 0.0
    assert listed[0]["measures"]["time_per_claim"] == 0.0
    assert listed[0]["measures"]["run_time"] >= 0


def test_queue_counts_stay_the_same_while_copies_are_created_and_worked(client):
    before = client.get("/api/claims").json()
    run = create_evaluation(client, tiny=True)
    copy_id = run["claim_ids"][0]
    client.post(f"/api/claims/{copy_id}/start")
    client.post(
        f"/api/claims/{copy_id}/decision",
        json={
            "decision": "decline",
            "payout": 0,
            "reason": "Not covered.",
            "policy_section": "Section 4, General Exclusions",
        },
    )
    after = client.get("/api/claims").json()
    assert after == before


@contextmanager
def service_stub(
    status: int = 202, response: dict[str, Any] | None = None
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


def test_start_evaluation_proxies_n_set_and_tiny(client, sign_in, monkeypatch):
    sign_in()
    before = query("SELECT COUNT(*) AS count FROM runs")[0]["count"]
    with service_stub(202, {"run_id": "RUN-remote"}) as (url, calls):
        monkeypatch.setenv("UNDERCOVER_AGENT", url)
        response = client.post(
            "/api/evaluations",
            json={"n": 4, "set_name": "held_out", "tiny": True},
        )
        assert response.status_code == 202
        assert response.json() == {"run_id": "RUN-remote"}
        assert calls == [
            {
                "path": "/evaluations",
                "body": {"n": 4, "set_name": "held_out", "tiny": True},
            }
        ]
        assert query("SELECT COUNT(*) AS count FROM runs")[0]["count"] == before
    with service_stub(
        409, {"detail": "A dispatch or evaluation is already running."}
    ) as (url, calls):
        monkeypatch.setenv("UNDERCOVER_AGENT", url)
        refused = client.post(
            "/api/evaluations",
            json={"n": 2, "set_name": "evaluation", "tiny": False},
        )
        assert refused.status_code == 409
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://127.0.0.1:1")
    unavailable = client.post(
        "/api/evaluations",
        json={"n": 2, "set_name": "evaluation", "tiny": False},
    )
    assert unavailable.status_code == 503
    assert unavailable.json()["detail"] == "The agent service is not running."
