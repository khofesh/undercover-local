"""Handler sign-in: password hashing and database-backed sessions."""

import hashlib
import hmac
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, Response

from backend import db

COOKIE = "undercover_session"
SESSION_HOURS = 12
DUMMY_SALT = b"undercover-dummy"
DUMMY_HASH = hashlib.scrypt(b"not-a-real-password", salt=DUMMY_SALT, n=2**14, r=8, p=1)


def hash_password(password: str, salt: bytes) -> bytes:
    """Hash a password with a handler's salt."""
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


def now_text(offset_hours: int = 0) -> str:
    """Return the current UTC time as a sortable SQLite timestamp."""
    moment = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=offset_hours)
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def public_handler(row: sqlite3.Row) -> dict[str, Any]:
    """Return a handler's public account fields."""
    return {
        "handler_id": row["handler_id"],
        "name": row["name"],
        "role": row["role"],
        "email": row["email"],
        "can_approve_over_limit": bool(row["can_approve_over_limit"]),
    }


def no_password_set(conn: sqlite3.Connection) -> bool:
    """Say whether no handler has a password hash yet."""
    row = conn.execute(
        "SELECT COUNT(*) AS count FROM handlers WHERE password_hash IS NOT NULL"
    ).fetchone()
    return int(row["count"]) == 0


def authenticate(
    conn: sqlite3.Connection, email: str, password: str
) -> sqlite3.Row | None:
    """Return the handler when the password matches, else None."""
    row = conn.execute(
        "SELECT * FROM handlers WHERE lower(email) = lower(?)", (email.strip(),)
    ).fetchone()
    if row is None:
        candidate = hash_password(password, DUMMY_SALT)
        hmac.compare_digest(candidate, DUMMY_HASH)
        return None
    if row["password_hash"] is None:
        candidate = hash_password(password, DUMMY_SALT)
        hmac.compare_digest(candidate, DUMMY_HASH)
        return None
    candidate = hash_password(password, row["salt"])
    if hmac.compare_digest(candidate, row["password_hash"]):
        return row
    return None


def create_session(conn: sqlite3.Connection, handler_id: str) -> str:
    """Store a session token's hash and return the token for the cookie."""
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    conn.execute(
        "INSERT INTO sessions (token_hash, handler_id, expires_at, created_at)"
        " VALUES (?, ?, ?, ?)",
        (token_hash, handler_id, now_text(SESSION_HOURS), now_text()),
    )
    return token


def set_session_cookie(response: Response, request: Request, token: str) -> None:
    """Set the browser's HttpOnly session cookie, Secure over HTTPS."""
    secure = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto") == "https"
    )
    response.set_cookie(
        key=COOKIE,
        value=token,
        httponly=True,
        samesite="strict",
        secure=secure,
        max_age=SESSION_HOURS * 3600,
        path="/",
    )


def delete_session(conn: sqlite3.Connection, token: str) -> None:
    """Delete one session by its browser token."""
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))


def signed_in_handler(
    request: Request,
    conn: Annotated[sqlite3.Connection, Depends(db.connection)],
) -> dict[str, Any]:
    """Turn the session cookie into the signed-in handler, or refuse with 401."""
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, "Sign in required.")
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    row = conn.execute(
        "SELECT h.* FROM sessions s JOIN handlers h ON h.handler_id = s.handler_id"
        " WHERE s.token_hash = ? AND s.expires_at > ?",
        (token_hash, now_text()),
    ).fetchone()
    if row is None:
        raise HTTPException(401, "Sign in required.")
    return public_handler(row)


HandlerDep = Annotated[dict[str, Any], Depends(signed_in_handler)]
