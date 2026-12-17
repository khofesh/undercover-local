import threading

import pytest

from backend import database, db


def test_sqlite_by_default_and_postgres_from_database_url(monkeypatch, tmp_path):
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "x.db"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert database.url() == f"sqlite:///{tmp_path / 'x.db'}"
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@h:5432/d?sslmode=require")
    assert database.url() == "postgresql+psycopg://u:p@h:5432/d?sslmode=require"
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@h/d")
    assert database.url() == "postgresql+psycopg://u:p@h/d"


def test_rows_read_by_name_position_and_as_dicts(client):
    conn = db.connect()
    try:
        row = conn.execute(
            "SELECT claim_id, status FROM claims WHERE claim_id = ?", ("CLM-1001",)
        ).fetchone()
        assert row["claim_id"] == row[0] == "CLM-1001"
        assert dict(row) == {"claim_id": "CLM-1001", "status": "waiting"}
        assert (
            conn.execute("SELECT * FROM claims WHERE claim_id = 'X'").fetchone() is None
        )
    finally:
        conn.close()


def decide_everything_then_fail(conn: db.Connection) -> None:
    with conn.write():
        conn.execute("UPDATE claims SET status = 'decided'")
        raise RuntimeError


def test_write_rolls_back_on_error(client):
    conn = db.connect()
    try:
        with pytest.raises(RuntimeError):
            decide_everything_then_fail(conn)
        statuses = conn.execute("SELECT DISTINCT status FROM claims").fetchall()
        assert [row["status"] for row in statuses] == ["waiting"]
    finally:
        conn.close()


def test_money_keeps_its_cents(client):
    conn = db.connect()
    try:
        with conn.write():
            conn.execute(
                "INSERT INTO payments (claim_id, amount) VALUES (?, ?)",
                ("CLM-1001", 1234.56),
            )
        row = conn.execute("SELECT amount, paid_at FROM payments").fetchone()
        assert row["amount"] == 1234.56
        assert len(row["paid_at"]) == len("2026-12-17 07:00:00")
    finally:
        conn.close()


def test_two_workers_start_the_same_claim(client, sign_in):
    sign_in()
    barrier = threading.Barrier(2)
    codes: list[int] = []

    def start() -> None:
        barrier.wait()
        codes.append(client.post("/api/claims/CLM-1001/start").status_code)

    workers = [threading.Thread(target=start) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert sorted(codes) == [200, 409]
