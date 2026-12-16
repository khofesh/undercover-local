import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from backend import db, seed

DATA = Path(__file__).parents[2] / "data"


def raw_counts() -> dict[str, int]:
    conn = db.connect()
    try:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
            for table in seed.TABLES + ("claims", "policies", "customers")
        }
    finally:
        conn.close()


def test_seed_empties_every_table_and_loads_the_queue_again(client):
    start = client.post("/api/claims/CLM-1001/start").json()
    assert start["status"] == "in_progress"
    client.post(
        "/api/claims/CLM-1001/steps", json={"kind": "message", "text": "Thinking."}
    )
    client.post(
        "/api/claims/CLM-1001/decision",
        json={
            "decision": "approve",
            "payout": 1500,
            "reason": "Covered.",
            "policy_section": "Section 3, Trip Delay",
        },
    )
    client.post("/api/claims/CLM-1001/sign-off", json={"handler_id": "HND-01"})
    client.post("/api/claims/CLM-1001/payment", json={"amount": 1500})
    client.post(
        "/api/claims/CLM-1001/model-calls",
        json={
            "run_id": "RUN-1",
            "model": "openai/gpt-6-luna",
            "prompt_tokens": 10,
            "completion_tokens": 2,
            "total_tokens": 12,
            "cost": 0.01,
        },
    )
    client.post("/api/claims/CLM-1001/work", json={"run_id": "RUN-1", "seconds": 1.5})
    run = client.post(
        "/api/runs",
        json={
            "kind": "dispatch",
            "n": 2,
            "set_name": None,
            "tiny": False,
            "model": "openai/gpt-6-luna",
            "reasoning_effort": "low",
        },
    ).json()
    client.put(f"/api/runs/{run['run_id']}/claims", json={"claim_ids": ["CLM-1001"]})
    client.post("/api/claims/CLM-1002/start")

    before = raw_counts()
    assert before["decisions"] == 1
    assert before["payments"] == 1
    assert before["signoffs"] == 1
    assert before["steps"] == 1
    assert before["runs"] == 1
    assert before["run_claims"] == 1
    assert before["model_calls"] == 1
    assert before["claim_work"] == 1

    seed.run()
    after = raw_counts()
    assert after["claims"] == 25
    assert after["policies"] == 50
    assert after["customers"] > 0
    for table in (
        "signoffs",
        "payments",
        "decisions",
        "steps",
        "runs",
        "run_claims",
        "model_calls",
        "claim_work",
    ):
        assert after[table] == 0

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

    claims = client.get("/api/claims").json()
    assert len(claims) == 25
    assert {c["status"] for c in claims} == {"waiting"}
    assert all(c["attempts"] == 0 for c in claims)
    assert all(c["decision"] is None for c in claims)
    for claim_id in ("CLM-1001", "CLM-1002"):
        record = client.get(f"/api/claims/{claim_id}").json()
        assert record["steps"] == []
        assert record["decision"] is None
        assert record["payment"] is None
        assert record["signoff"] is None

    seed.run()
    again = raw_counts()
    assert again == after


def test_seed_while_another_connection_is_open(client):
    conn = db.connect()
    conn.execute("BEGIN")
    assert len(conn.execute("SELECT * FROM claims").fetchall()) == 25
    seed.run()
    conn.commit()
    conn.close()
    assert raw_counts()["claims"] == 25
    assert raw_counts()["policies"] == 50


def test_backend_connections_use_wal_and_wait_for_locks():
    conn = db.connect()
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 30000
    finally:
        conn.close()


def test_two_connections_can_write_short_transactions(client):
    (client.get("/api/claims"))
    barrier = threading.Barrier(2)

    def write(worker: int) -> list[str]:
        conn = db.connect()
        ids = []
        try:
            barrier.wait()
            for index in range(8):
                run_id = f"RUN-T{worker}-{index}"
                with db.immediate(conn):
                    conn.execute(
                        "INSERT INTO runs"
                        " (run_id, kind, n, tiny, model, reasoning_effort, status)"
                        " VALUES (?, 'dispatch', 1, 0, 'm', 'low', 'running')",
                        (run_id,),
                    )
                ids.append(run_id)
        finally:
            conn.close()
        return ids

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(write, (0, 1)))
    saved = {
        row["run_id"]
        for row in db.connect().execute("SELECT run_id FROM runs").fetchall()
    }
    assert set(results[0] + results[1]) <= saved
    assert len(saved) == 16


def test_seed_reads_only_the_queue_data_not_evals_or_security():
    source = Path(seed.__file__).read_text()
    assert "evals" not in source
    assert "security" not in source
    expected = {c["claim_id"] for c in json.loads((DATA / "claims.json").read_text())}
    seed.run()
    conn = sqlite3.connect(db.path())
    try:
        queue = {
            row[0] for row in conn.execute("SELECT claim_id FROM claims").fetchall()
        }
    finally:
        conn.close()
    assert queue == expected
    assert len(queue) == 25
