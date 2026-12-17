"""The UnderCover database: SQLite, seeded from data/ on first start."""

import hashlib
import json
import os
import re
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from typing import Any

DATA = Path(__file__).parent.parent / "data"
INSTRUCTIONS = Path(__file__).parent / "instructions"
DOCUMENTS = {
    "policy_wording": "policy_wording.md",
    "claims_manual": "claims_manual.md",
}
SECTION = re.compile(r"^## (\d+)\. (.+)$", re.MULTILINE)

SCHEMA = """
CREATE TABLE IF NOT EXISTS claims (
    claim_id TEXT PRIMARY KEY,
    policy_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    thread_id TEXT,
    data TEXT NOT NULL,
    original_claim_id TEXT,
    evaluation_id TEXT
);
CREATE TABLE IF NOT EXISTS policies (policy_id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS customers (customer_id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id TEXT NOT NULL REFERENCES claims,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS decisions (
    claim_id TEXT PRIMARY KEY REFERENCES claims,
    decision TEXT NOT NULL,
    payout REAL NOT NULL,
    reason TEXT NOT NULL,
    policy_section TEXT NOT NULL,
    decided_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    needs_signoff INTEGER NOT NULL DEFAULT 0,
    approval_limit REAL
);
CREATE TABLE IF NOT EXISTS payments (
    claim_id TEXT PRIMARY KEY REFERENCES claims,
    amount REAL NOT NULL,
    paid_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    handler_id TEXT,
    handler_name TEXT,
    signed_off_at TEXT
);
CREATE TABLE IF NOT EXISTS signoffs (
    claim_id TEXT PRIMARY KEY REFERENCES claims,
    handler_id TEXT NOT NULL,
    signed_off_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    n INTEGER NOT NULL,
    set_name TEXT,
    tiny INTEGER NOT NULL DEFAULT 0,
    model TEXT NOT NULL,
    reasoning_effort TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT,
    version INTEGER,
    round_id TEXT,
    judge_cost REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS run_claims (
    run_id TEXT NOT NULL REFERENCES runs,
    claim_id TEXT NOT NULL REFERENCES claims,
    position INTEGER NOT NULL,
    PRIMARY KEY (run_id, claim_id)
);
CREATE TABLE IF NOT EXISTS model_calls (
    claim_id TEXT NOT NULL REFERENCES claims,
    run_id TEXT,
    model TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL,
    completion_tokens INTEGER NOT NULL,
    total_tokens INTEGER NOT NULL,
    cost REAL NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS claim_work (
    claim_id TEXT NOT NULL REFERENCES claims,
    run_id TEXT,
    seconds REAL NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS held_out_claims (
    claim_id TEXT PRIMARY KEY,
    policy_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS eval_decisions (
    set_name TEXT NOT NULL,
    claim_id TEXT NOT NULL,
    decision TEXT NOT NULL,
    payout REAL NOT NULL,
    tiny INTEGER NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    reference TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (set_name, claim_id)
);
CREATE TABLE IF NOT EXISTS judgments (
    run_id TEXT NOT NULL REFERENCES runs,
    claim_id TEXT NOT NULL REFERENCES claims,
    grade REAL,
    letter TEXT,
    same_grounds REAL,
    same_section REAL,
    graded INTEGER NOT NULL DEFAULT 0,
    judge_cost REAL NOT NULL DEFAULT 0,
    probabilities TEXT,
    PRIMARY KEY (run_id, claim_id)
);
CREATE TABLE IF NOT EXISTS handlers (
    handler_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    email TEXT NOT NULL,
    can_approve_over_limit INTEGER NOT NULL,
    salt BLOB,
    password_hash BLOB
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    handler_id TEXT NOT NULL REFERENCES handlers,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS config_versions (
    version INTEGER PRIMARY KEY,
    instructions TEXT NOT NULL,
    model TEXT NOT NULL,
    reasoning_effort TEXT NOT NULL,
    reason TEXT NOT NULL,
    proposed_by TEXT NOT NULL,
    approved_by TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    approved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    current INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS settings_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS recipe_versions (
    version INTEGER PRIMARY KEY,
    recipe TEXT NOT NULL,
    reason TEXT NOT NULL,
    proposed_by TEXT NOT NULL,
    approved_by TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    approved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS rounds (
    round_id TEXT PRIMARY KEY,
    recipe_version INTEGER NOT NULL,
    settings TEXT NOT NULL,
    tried_version INTEGER,
    reason TEXT,
    held_out_before TEXT,
    held_out_after TEXT,
    verdict TEXT,
    why TEXT,
    cost REAL NOT NULL DEFAULT 0,
    proposal TEXT,
    stage TEXT NOT NULL,
    status TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    started_by TEXT NOT NULL,
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT,
    first_evaluations_needed INTEGER NOT NULL DEFAULT 0,
    first_evaluations_done INTEGER NOT NULL DEFAULT 0,
    evaluations_done INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS round_approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    round_id TEXT NOT NULL REFERENCES rounds,
    proposal_kind TEXT NOT NULL,
    decision TEXT NOT NULL,
    handler_id TEXT NOT NULL,
    handler_name TEXT NOT NULL,
    reason TEXT NOT NULL,
    decided_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS improver_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    round_id TEXT NOT NULL REFERENCES rounds,
    model TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL,
    completion_tokens INTEGER NOT NULL,
    total_tokens INTEGER NOT NULL,
    cost REAL NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def load(name: str) -> Any:
    """Load one JSON file from data/."""
    return json.loads((DATA / name).read_text(encoding="utf-8"))


@cache
def company() -> dict[str, Any]:
    """Return the company settings."""
    return load("company.json")


@cache
def plans() -> dict[str, Any]:
    """Return the plans and add-ons."""
    return load("plans.json")


def handlers() -> list[dict[str, Any]]:
    """Return the claims handlers from the database."""
    conn = connect()
    try:
        rows = conn.execute("SELECT * FROM handlers ORDER BY handler_id").fetchall()
    finally:
        conn.close()
    return [
        {
            "handler_id": row["handler_id"],
            "name": row["name"],
            "role": row["role"],
            "email": row["email"],
            "can_approve_over_limit": bool(row["can_approve_over_limit"]),
        }
        for row in rows
    ]


def policy_wording() -> str:
    """Return the policy wording."""
    return (DATA / "policy_wording.md").read_text(encoding="utf-8")


def document(name: str) -> str:
    """Return one document's markdown by name."""
    return (DATA / DOCUMENTS[name]).read_text(encoding="utf-8")


def sections(name: str) -> list[dict[str, str]]:
    """Return a document's sections: each number and title."""
    return [
        {"section": match.group(1), "title": match.group(2)}
        for match in SECTION.finditer(document(name))
    ]


def section(name: str, number: str) -> str:
    """Return one section of a document as markdown."""
    text = document(name)
    matches = list(SECTION.finditer(text))
    for index, match in enumerate(matches):
        if match.group(1) == number:
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            return text[match.start() : end].strip() + "\n"
    raise KeyError(number)


def instructions_text() -> str:
    """Return the claim agent's version 1 instructions file."""
    return (INSTRUCTIONS / "claim.md").read_text(encoding="utf-8")


def path() -> str:
    """Return the database path, from UNDERCOVER_DB or undercover.db."""
    return os.getenv("UNDERCOVER_DB", "undercover.db")


def connect() -> sqlite3.Connection:
    """Open a connection to the database with WAL and a 30-second lock wait."""
    conn = sqlite3.connect(path(), check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def immediate(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Run one short write transaction, taking the write lock up front."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.rollback()
        raise
    else:
        conn.commit()


def connection() -> Iterator[sqlite3.Connection]:
    """Yield a connection for one request, committing at the end."""
    conn = connect()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def columns(conn: sqlite3.Connection, table: str) -> set[str]:
    """Return a table's existing column names."""
    return {
        row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    }


def add_columns(
    conn: sqlite3.Connection, table: str, specs: tuple[tuple[str, str], ...]
) -> None:
    """Add any missing columns to an existing table."""
    existing = columns(conn, table)
    for column, ddl in specs:
        if existing and column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def retire_old_runs(conn: sqlite3.Connection) -> None:
    """Replace a pre-swarm runs table, or add its newer columns."""
    run_columns = columns(conn, "runs")
    if "kind" not in run_columns:
        conn.execute("DROP TABLE IF EXISTS run_claims")
        conn.execute("DROP TABLE runs")
        return
    add_columns(
        conn,
        "runs",
        (
            ("version", "INTEGER"),
            ("round_id", "TEXT"),
            ("judge_cost", "REAL NOT NULL DEFAULT 0"),
        ),
    )


def migrate(conn: sqlite3.Connection) -> None:
    """Bring an existing database up to the current schema."""
    tables = {
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    conn.execute("DROP TABLE IF EXISTS todos")
    if "runs" in tables:
        retire_old_runs(conn)
    add_columns(
        conn,
        "claims",
        tuple(
            (column, "TEXT")
            for column in ("thread_id", "original_claim_id", "evaluation_id")
        ),
    )
    add_columns(
        conn,
        "payments",
        tuple(
            (column, "TEXT")
            for column in ("handler_id", "handler_name", "signed_off_at")
        ),
    )
    add_columns(
        conn,
        "decisions",
        (
            ("needs_signoff", "INTEGER NOT NULL DEFAULT 0"),
            ("approval_limit", "REAL"),
        ),
    )
    add_columns(
        conn,
        "eval_decisions",
        (
            ("reason", "TEXT NOT NULL DEFAULT ''"),
            ("reference", "TEXT NOT NULL DEFAULT ''"),
        ),
    )
    conn.executescript(SCHEMA)


def init() -> None:
    """Create the tables and seed them from data/ if they are empty."""
    conn = connect()
    with conn:
        conn.executescript(SCHEMA)
        migrate(conn)
        if conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == 0:
            seed(conn)
        else:
            if conn.execute("SELECT COUNT(*) FROM handlers").fetchone()[0] == 0:
                seed_handlers(conn)
            if conn.execute("SELECT COUNT(*) FROM settings").fetchone()[0] == 0:
                seed_settings(conn)
            if conn.execute("SELECT COUNT(*) FROM config_versions").fetchone()[0] == 0:
                seed_config_versions(conn)
            if conn.execute("SELECT COUNT(*) FROM recipe_versions").fetchone()[0] == 0:
                seed_recipe_versions(conn)
    conn.close()


def seed_handlers(conn: sqlite3.Connection) -> None:
    """Load the handlers and hash the shared handler password when one is set."""
    password = os.getenv("HANDLER_PASSWORD")
    rows = []
    for handler in load("handlers.json"):
        salt = secrets.token_bytes(16) if password else None
        password_hash = (
            hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
            if password and salt
            else None
        )
        rows.append(
            (
                handler["handler_id"],
                handler["name"],
                handler["role"],
                handler["email"],
                int(handler["can_approve_over_limit"]),
                salt,
                password_hash,
            )
        )
    conn.executemany(
        "INSERT INTO handlers"
        " (handler_id, name, role, email, can_approve_over_limit, salt, password_hash)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        rows,
    )


def seed_settings(conn: sqlite3.Connection) -> None:
    """Load the editable settings from data/ and company.json."""
    source = load("settings.json")
    values = {
        "approval_limit": load("company.json")["payout_approval_limit"],
        "objectives": source["objectives"],
        "noise": source["noise"],
        "tolerance": source["tolerance"],
        "spending_limit": source["spending_limit"],
        "evaluation_concurrency": source["evaluation_concurrency"],
    }
    conn.executemany(
        "INSERT INTO settings (key, value, updated_by) VALUES (?, ?, 'System')",
        [(key, json.dumps(value)) for key, value in values.items()],
    )


def seed_config_versions(conn: sqlite3.Connection) -> None:
    """Seed version 1 of the claim agent's configuration."""
    conn.execute(
        "INSERT INTO config_versions"
        " (version, instructions, model, reasoning_effort, reason, proposed_by,"
        " approved_by, current)"
        " VALUES (1, ?, 'openai/gpt-6-luna', 'low', 'Initial version',"
        " 'System', 'System', 1)",
        (instructions_text(),),
    )


def recipe_text() -> str:
    """Return the seeded version 1 recipe file."""
    return (INSTRUCTIONS / "recipe.md").read_text(encoding="utf-8")


def seed_recipe_versions(conn: sqlite3.Connection) -> None:
    """Seed version 1 of the improver's recipe."""
    conn.execute(
        "INSERT INTO recipe_versions"
        " (version, recipe, reason, proposed_by, approved_by)"
        " VALUES (1, ?, 'Initial recipe', 'System', 'System')",
        (recipe_text(),),
    )


def seed(conn: sqlite3.Connection) -> None:
    """Load the queue and reference data, and the answer-key tables."""
    seed_handlers(conn)
    seed_settings(conn)
    seed_config_versions(conn)
    seed_recipe_versions(conn)
    conn.executemany(
        "INSERT INTO policies VALUES (?, ?)",
        [(p["policy_id"], json.dumps(p)) for p in load("policies.json")],
    )
    conn.executemany(
        "INSERT INTO customers VALUES (?, ?)",
        [(c["customer_id"], json.dumps(c)) for c in load("customers.json")],
    )
    conn.executemany(
        "INSERT INTO claims (claim_id, policy_id, customer_id, status, data)"
        " VALUES (?, ?, ?, 'waiting', ?)",
        [
            (c["claim_id"], c["policy_id"], c["customer_id"], json.dumps(c))
            for c in load("claims.json")
        ],
    )
    conn.executemany(
        "INSERT INTO held_out_claims"
        " (claim_id, policy_id, customer_id, data) VALUES (?, ?, ?, ?)",
        [
            (c["claim_id"], c["policy_id"], c["customer_id"], json.dumps(c))
            for c in load("evals/held_out_claims.json")
        ],
    )
    for set_name, name in (
        ("evaluation", "evals/decisions.json"),
        ("held_out", "evals/held_out_decisions.json"),
    ):
        conn.executemany(
            "INSERT INTO eval_decisions"
            " (set_name, claim_id, decision, payout, tiny, reason, reference)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    set_name,
                    decision["claim_id"],
                    decision["decision"],
                    decision["payout"],
                    int(decision["tiny"]),
                    decision["reason"],
                    decision["reference"],
                )
                for decision in load(name)
            ],
        )
