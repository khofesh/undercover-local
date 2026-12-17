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


def mutate_queue(client, sign_in):
    sign_in()
    assert client.post("/api/claims/CLM-1001/start").json()["status"] == "in_progress"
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
    client.post("/api/claims/CLM-1001/sign-off")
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


def create_run(client, **overrides):
    body = {
        "kind": "dispatch",
        "n": 2,
        "set_name": None,
        "tiny": False,
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
        **overrides,
    }
    return client.post("/api/runs", json=body).json()


def test_seed_empties_queue_tables_and_loads_the_queue_again(client, sign_in):
    mutate_queue(client, sign_in)
    run = create_run(client)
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
    conn = db.connect()
    try:
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1
    finally:
        conn.close()

    seed.run()
    assert client.get("/api/session").status_code == 401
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
        "sessions",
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
    seed.run()
    assert raw_counts() == after


def test_seed_clears_evaluation_copies_and_reseeds_the_answer_key(client):
    evaluation = create_run(
        client, kind="evaluation", n=1, set_name="evaluation", tiny=True
    )
    assert len(evaluation["claim_ids"]) == 5
    assert raw_counts()["claims"] == 30
    seed.run()
    after = raw_counts()
    assert after["claims"] == 25
    assert after["held_out_claims"] == 25
    assert after["eval_decisions"] == 50
    assert after["runs"] == 0
    assert after["run_claims"] == 0
    assert client.get("/api/claims/CLM-1001").json()["steps"] == []


def test_migration_retires_old_runs_and_todos_with_foreign_keys():
    conn = sqlite3.connect(db.path())
    conn.executescript(
        """
        CREATE TABLE runs (
            run_id TEXT PRIMARY KEY,
            claim_limit INTEGER NOT NULL,
            started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            finished_at TEXT,
            summary TEXT
        );
        CREATE TABLE todos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL REFERENCES runs,
            position INTEGER NOT NULL,
            task TEXT NOT NULL,
            status TEXT NOT NULL
        );
        INSERT INTO runs (run_id, claim_limit) VALUES ('RUN-old', 5);
        INSERT INTO todos (run_id, position, task, status)
            VALUES ('RUN-old', 0, 'Work CLM-1001', 'pending');
        """
    )
    conn.commit()
    conn.close()
    db.init()
    conn = db.connect()
    try:
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert "todos" not in tables
        run_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(runs)").fetchall()
        }
        assert "kind" in run_columns
        assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == 25
    finally:
        conn.close()


def test_seed_while_another_connection_is_open(client):
    conn = db.connect()
    conn.execute("BEGIN")
    assert len(conn.execute("SELECT * FROM claims").fetchall()) == 25
    seed.run()
    conn.execute("COMMIT")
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
                with conn.write():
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


def test_seed_reads_only_queue_data_and_answer_key_tables_not_security():
    source = Path(seed.__file__).read_text()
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
