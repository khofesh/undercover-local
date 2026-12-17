"""Platform settings: values in the database and read-only model rules from data."""

import json
import os
import sqlite3
from typing import Any

from backend import db

EDITABLE_KEYS = (
    "approval_limit",
    "objectives",
    "noise",
    "tolerance",
    "spending_limit",
    "evaluation_concurrency",
)
OBJECTIVE_KEYS = ("accuracy", "grade")
RATIO_KEYS = ("accuracy", "grade", "cost_per_claim", "seconds_per_claim")
MAX_CONCURRENCY = 25


def data() -> dict[str, Any]:
    """Return the settings file from data/."""
    return db.load("settings.json")


def seed_values() -> dict[str, Any]:
    """Return the initial values for every editable setting."""
    source = data()
    return {
        "approval_limit": db.load("company.json")["payout_approval_limit"],
        "objectives": source["objectives"],
        "noise": source["noise"],
        "tolerance": source["tolerance"],
        "spending_limit": source["spending_limit"],
        "evaluation_concurrency": source["evaluation_concurrency"],
    }


def read_value(conn: sqlite3.Connection, key: str) -> Any:
    """Read one setting's decoded JSON value from the database."""
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        return None
    return json.loads(row["value"])


def values(conn: sqlite3.Connection) -> dict[str, Any]:
    """Return every editable setting's current value."""
    return {key: read_value(conn, key) for key in EDITABLE_KEYS}


def approval_limit_for(conn: sqlite3.Connection) -> float:
    """Return the approval limit from an open connection, with a data fallback."""
    value = read_value(conn, "approval_limit")
    if value is None:
        return float(db.load("company.json")["payout_approval_limit"])
    return float(value)


def approval_limit() -> float:
    """Return the current approval limit, falling back to the data file."""
    conn = db.connect()
    try:
        try:
            return approval_limit_for(conn)
        except sqlite3.OperationalError:
            return float(db.load("company.json")["payout_approval_limit"])
    finally:
        conn.close()


def free_model() -> str | None:
    """Return MODEL_NAME when the free-model route is in use."""
    return os.getenv("MODEL_NAME") or None


def effective_model(model: str, reasoning_effort: str) -> tuple[str, str]:
    """Apply the free-model override when MODEL_NAME is set."""
    name = free_model()
    if name:
        return name, "default"
    return model, reasoning_effort or "default"


def allowed_models() -> dict[str, dict[str, Any]]:
    """Return the allowed models, defaulting to the free model when set."""
    name = free_model()
    if name:
        return {
            name: {
                "reasoning_efforts": ["default"],
                "input_price": 0.0,
                "output_price": 0.0,
            }
        }
    return dict(data()["allowed_models"])


def models_list() -> list[dict[str, Any]]:
    """Return the allowed models as a list for the API."""
    return [
        {
            "model": name,
            "reasoning_efforts": details["reasoning_efforts"],
            "input_price": details["input_price"],
            "output_price": details["output_price"],
        }
        for name, details in allowed_models().items()
    ]


def validate(key: str, value: Any) -> Any:
    """Validate and normalize a setting value, raising ValueError if invalid."""
    if key not in EDITABLE_KEYS:
        raise KeyError(key)
    if key in ("approval_limit", "spending_limit"):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise ValueError(f"{key} must be a number of dollars, zero or more")
        return float(value)
    if key == "evaluation_concurrency":
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not 1 <= value <= MAX_CONCURRENCY
        ):
            raise ValueError(
                "evaluation_concurrency must be a whole number from 1 to 25"
            )
        return value
    fields = OBJECTIVE_KEYS if key == "objectives" else RATIO_KEYS
    if not isinstance(value, dict) or set(value) != set(fields):
        raise ValueError(f"{key} must have exactly {', '.join(fields)}")
    cleaned: dict[str, float] = {}
    for field in fields:
        number = value[field]
        if (
            isinstance(number, bool)
            or not isinstance(number, (int, float))
            or number < 0
        ):
            raise ValueError(f"{key}.{field} must be a number, zero or more")
        cleaned[field] = float(number)
    return cleaned


def update(conn: sqlite3.Connection, key: str, value: Any, handler_name: str) -> None:
    """Save a setting change and record it in the history."""
    old = read_value(conn, key)
    encoded = json.dumps(value)
    conn.execute(
        "UPDATE settings SET value = ?, updated_by = ?, updated_at = CURRENT_TIMESTAMP"
        " WHERE key = ?",
        (encoded, handler_name, key),
    )
    conn.execute(
        "INSERT INTO settings_history (key, old_value, new_value, updated_by)"
        " VALUES (?, ?, ?, ?)",
        (key, json.dumps(old), encoded, handler_name),
    )


def metadata(conn: sqlite3.Connection) -> dict[str, dict[str, str]]:
    """Return who last changed each setting and when."""
    rows = conn.execute("SELECT key, updated_by, updated_at FROM settings").fetchall()
    return {
        row["key"]: {"updated_by": row["updated_by"], "updated_at": row["updated_at"]}
        for row in rows
    }


def history(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return the setting changes, newest first."""
    rows = conn.execute(
        "SELECT key, old_value, new_value, updated_by, updated_at"
        " FROM settings_history ORDER BY id DESC"
    ).fetchall()
    return [
        {
            "key": row["key"],
            "old_value": json.loads(row["old_value"])
            if row["old_value"] is not None
            else None,
            "new_value": json.loads(row["new_value"]),
            "updated_by": row["updated_by"],
            "updated_at": row["updated_at"],
        }
        for row in rows
    ]
