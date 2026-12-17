"""Versioned claim-agent configuration and readable diffs."""

import difflib
import sqlite3
from typing import Any

from backend import db, settings


def instructions_text() -> str:
    """Return the seeded version 1 instructions from the instructions file."""
    return (db.INSTRUCTIONS / "claim.md").read_text(encoding="utf-8")


def unified_lines(old: str, new: str) -> list[str]:
    """Return a unified diff's changed lines, without the file headers."""
    difference = difflib.unified_diff(
        old.splitlines(), new.splitlines(), lineterm="", n=2
    )
    return [line for line in difference if not line.startswith(("---", "+++"))]


def public_version(row: sqlite3.Row) -> dict[str, Any]:
    """Return a stored config version row as a dictionary."""
    return {
        "version": row["version"],
        "instructions": row["instructions"],
        "model": row["model"],
        "reasoning_effort": row["reasoning_effort"],
        "reason": row["reason"],
        "proposed_by": row["proposed_by"],
        "approved_by": row["approved_by"],
        "created_at": row["created_at"],
        "approved_at": row["approved_at"],
        "current": bool(row["current"]),
    }


def rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Return every config version, newest first."""
    return conn.execute(
        "SELECT * FROM config_versions ORDER BY version DESC"
    ).fetchall()


def row_for(conn: sqlite3.Connection, version: int) -> sqlite3.Row | None:
    """Return one config version, or None."""
    return conn.execute(
        "SELECT * FROM config_versions WHERE version = ?", (version,)
    ).fetchone()


def current(conn: sqlite3.Connection) -> sqlite3.Row:
    """Return the current config version."""
    row = conn.execute(
        "SELECT * FROM config_versions WHERE current = 1 ORDER BY version DESC LIMIT 1"
    ).fetchone()
    if row is not None:
        return row
    latest = conn.execute(
        "SELECT * FROM config_versions ORDER BY version DESC LIMIT 1"
    ).fetchone()
    if latest is None:
        raise LookupError("No configuration version")
    return latest


def claim_configuration(row: sqlite3.Row) -> dict[str, Any]:
    """Return the fields the claim agent needs, with no scores or hidden data."""
    model, effort = settings.effective_model(row["model"], row["reasoning_effort"])
    return {
        "instructions": row["instructions"],
        "model": model,
        "reasoning_effort": effort,
    }


def diff_from_previous(old: sqlite3.Row | None, new: sqlite3.Row) -> dict[str, Any]:
    """Return what a version changed from the one before."""
    if old is None:
        return {
            "instructions": [],
            "model_before": None,
            "model_after": new["model"],
            "reasoning_effort_before": None,
            "reasoning_effort_after": new["reasoning_effort"],
        }
    return {
        "instructions": unified_lines(old["instructions"], new["instructions"]),
        "model_before": old["model"],
        "model_after": new["model"],
        "reasoning_effort_before": old["reasoning_effort"],
        "reasoning_effort_after": new["reasoning_effort"],
    }


def version_detail(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    held_out_scores: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Build a version's API view, with its diff from the previous version."""
    previous = row_for(conn, row["version"] - 1)
    return public_version(row) | {
        "diff": diff_from_previous(previous, row),
        "held_out_scores": held_out_scores,
    }


def create(
    conn: sqlite3.Connection,
    fields: dict[str, Any],
    make_current: bool = False,
) -> sqlite3.Row:
    """Append a new configuration version and return it."""
    version = conn.execute(
        "SELECT COALESCE(MAX(version), 0) + 1 FROM config_versions"
    ).fetchone()[0]
    if make_current:
        conn.execute("UPDATE config_versions SET current = 0")
    conn.execute(
        "INSERT INTO config_versions"
        " (version, instructions, model, reasoning_effort, reason, proposed_by,"
        " approved_by, created_at, approved_at, current)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, ?)",
        (
            version,
            fields["instructions"],
            fields["model"],
            fields["reasoning_effort"],
            fields["reason"],
            fields["proposed_by"],
            fields["approved_by"],
            int(make_current),
        ),
    )
    created = row_for(conn, version)
    if created is None:
        raise LookupError("Config version was not saved")
    return created


def make_current(conn: sqlite3.Connection, version: int) -> None:
    """Make one config version the current version."""
    conn.execute("UPDATE config_versions SET current = 0")
    conn.execute("UPDATE config_versions SET current = 1 WHERE version = ?", (version,))
