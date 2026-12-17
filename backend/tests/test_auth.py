import hashlib
import json
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from backend import auth, db, seed
from backend.main import app


def test_handlers_seed_with_email_salt_and_scrypt_hash(client, sign_in):
    conn = db.connect()
    try:
        rows = conn.execute("SELECT * FROM handlers ORDER BY handler_id").fetchall()
    finally:
        conn.close()
    assert len(rows) == 3
    by_id = {row["handler_id"]: row for row in rows}
    assert by_id["HND-01"]["email"] == "dana.whitfield@undercover.example"
    assert bool(by_id["HND-01"]["can_approve_over_limit"]) is True
    assert bool(by_id["HND-02"]["can_approve_over_limit"]) is False
    assert bool(by_id["HND-03"]["can_approve_over_limit"]) is False
    salts = {row["salt"] for row in rows}
    hashes = {row["password_hash"] for row in rows}
    assert len(salts) == 3
    assert len(hashes) == 3
    assert all(row["salt"] and len(row["salt"]) == 16 for row in rows)
    assert all(
        auth.hash_password("test-handler-password", row["salt"]) == row["password_hash"]
        for row in rows
    )
    assert sign_in()["name"] == "Dana Whitfield"


def test_sign_in_sets_httponly_samesite_cookie_and_stores_only_the_hash(client):
    response = client.post(
        "/api/sign-in",
        json={
            "email": "dana.whitfield@undercover.example",
            "password": "test-handler-password",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "handler_id": "HND-01",
        "name": "Dana Whitfield",
        "role": "Senior Claims Handler",
        "email": "dana.whitfield@undercover.example",
        "can_approve_over_limit": True,
    }
    assert "password" not in response.text
    assert "salt" not in response.text
    cookie_header = response.headers["set-cookie"]
    assert "HttpOnly" in cookie_header
    assert "samesite=strict" in cookie_header.lower()
    assert "Secure" not in cookie_header
    token = response.cookies[auth.COOKIE]
    session = client.get("/api/session")
    assert session.status_code == 200
    assert session.json()["handler_id"] == "HND-01"
    conn = db.connect()
    try:
        row = conn.execute("SELECT * FROM sessions").fetchone()
    finally:
        conn.close()
    assert row["token_hash"] == hashlib.sha256(token.encode()).hexdigest()
    assert token not in row["token_hash"]
    assert row["handler_id"] == "HND-01"
    expires = datetime.strptime(row["expires_at"], "%Y-%m-%d %H:%M:%S")
    delta = expires - datetime.now(UTC).replace(tzinfo=None)
    assert timedelta(hours=11, minutes=55) < delta < timedelta(hours=12, minutes=5)


def test_cookie_is_secure_over_https(client):
    with TestClient(app, base_url="https://testserver") as secure_client:
        response = secure_client.post(
            "/api/sign-in",
            json={
                "email": "dana.whitfield@undercover.example",
                "password": "test-handler-password",
            },
        )
    assert response.status_code == 200
    cookie_header = response.headers["set-cookie"]
    assert "Secure" in cookie_header
    assert "HttpOnly" in cookie_header


def test_wrong_password_and_unknown_email_are_refused_alike(client):
    wrong = client.post(
        "/api/sign-in",
        json={
            "email": "dana.whitfield@undercover.example",
            "password": "wrong-password",
        },
    )
    unknown = client.post(
        "/api/sign-in",
        json={
            "email": "nobody@undercover.example",
            "password": "test-handler-password",
        },
    )
    assert wrong.status_code == 401
    assert unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert wrong.json()["detail"] == "Email or password is not correct."
    assert client.get("/api/session").status_code == 401
    conn = db.connect()
    try:
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    finally:
        conn.close()


def test_sign_out_deletes_the_session_and_cookie(client, sign_in):
    sign_in()
    assert client.get("/api/session").status_code == 200
    response = client.post("/api/sign-out")
    assert response.status_code == 200
    assert response.json() == {"status": "signed out"}
    assert client.get("/api/session").status_code == 401
    conn = db.connect()
    try:
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    finally:
        conn.close()


def test_expired_session_is_refused(client, sign_in):
    sign_in()
    conn = db.connect()
    try:
        with db.immediate(conn):
            conn.execute(
                "UPDATE sessions SET expires_at = ?",
                ("2000-01-01 00:00:00",),
            )
    finally:
        conn.close()
    assert client.get("/api/session").status_code == 401


def test_without_handler_password_seeding_works_and_sign_in_says_it_is_not_set(
    client, monkeypatch
):
    monkeypatch.delenv("HANDLER_PASSWORD", raising=False)
    seed.run()
    conn = db.connect()
    try:
        rows = conn.execute("SELECT * FROM handlers").fetchall()
    finally:
        conn.close()
    assert len(rows) == 3
    assert all(row["password_hash"] is None for row in rows)
    refused = client.post(
        "/api/sign-in",
        json={
            "email": "dana.whitfield@undercover.example",
            "password": "test-handler-password",
        },
    )
    assert refused.status_code == 401
    assert "No password is set" in refused.json()["detail"]
    assert "HANDLER_PASSWORD" in refused.json()["detail"]


def test_every_handler_action_requires_sign_in(client):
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
    actions = [
        ("POST", "/api/dispatches", {"n": 3}),
        ("POST", "/api/evaluations", {"n": 3, "set_name": "evaluation", "tiny": True}),
        ("POST", "/api/claims/CLM-1001/sign-off", None),
    ]
    for method, path, body in actions:
        response = client.request(method, path, json=body)
        assert response.status_code == 401, (path, response.text)


def test_seed_uses_an_independent_password_from_the_environment(client, monkeypatch):
    monkeypatch.setenv("HANDLER_PASSWORD", "another-password-123")
    seed.run()
    wrong = client.post(
        "/api/sign-in",
        json={
            "email": "dana.whitfield@undercover.example",
            "password": "test-handler-password",
        },
    )
    assert wrong.status_code == 401
    right = client.post(
        "/api/sign-in",
        json={
            "email": "dana.whitfield@undercover.example",
            "password": "another-password-123",
        },
    )
    assert right.status_code == 200


def test_list_handlers_does_not_expose_emails_or_hashes(client):
    response = client.get("/api/handlers")
    assert response.status_code == 200
    assert "email" not in response.text
    assert "password" not in response.text
    assert "salt" not in response.text
    handlers = json.loads(response.text)
    assert [h["handler_id"] for h in handlers] == ["HND-01", "HND-02", "HND-03"]
