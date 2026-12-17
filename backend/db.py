"""The UnderCover database's tables and data, seeded from data/ on first start."""

import hashlib
import json
import os
import re
import secrets
from functools import cache
from pathlib import Path
from typing import Any

import sqlalchemy
from sqlalchemy import (
    Column,
    Double,
    ForeignKey,
    Identity,
    Integer,
    LargeBinary,
    MetaData,
    Table,
    Text,
)
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.expression import FunctionElement

from backend.database import Connection, Row, connect, now_text

__all__ = ["Connection", "Row", "connect", "now_text"]

DATA = Path(__file__).parent.parent / "data"
INSTRUCTIONS = Path(__file__).parent / "instructions"
DOCUMENTS = {
    "policy_wording": "policy_wording.md",
    "claims_manual": "claims_manual.md",
}
SECTION = re.compile(r"^## (\d+)\. (.+)$", re.MULTILINE)


class utc_now(FunctionElement[str]):
    """The current UTC time as text, in SQLite's format on both databases."""

    type = Text()
    inherit_cache = True


@compiles(utc_now, "sqlite")
def utc_now_sqlite(_element: utc_now, _compiler: Any, **_kw: Any) -> str:
    return "CURRENT_TIMESTAMP"


@compiles(utc_now, "postgresql")
def utc_now_postgres(_element: utc_now, _compiler: Any, **_kw: Any) -> str:
    return "to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')"


def column(name: str, kind: Any = Text, **options: Any) -> Column[Any]:
    """A column that is required unless nullable=True is given."""
    return Column(name, kind, nullable=options.pop("nullable", False), **options)


def optional(name: str, kind: Any = Text) -> Column[Any]:
    return Column(name, kind)


def stamp(name: str) -> Column[Any]:
    """A required time that defaults to now."""
    return column(name, server_default=utc_now())


def number(name: str, default: str | None = None) -> Column[Any]:
    """Money, costs, seconds and grades: 8-byte floats on both databases."""
    return column(name, Double, server_default=default)


def flag(name: str, default: str | None = None) -> Column[Any]:
    return column(name, Integer, server_default=default)


def key(name: str, table: str | None = None) -> Column[Any]:
    """A text primary key, or a required reference to another table's key."""
    if table is None:
        return Column(name, Text, primary_key=True)
    return column(name, ForeignKey(f"{table}.{name}"))


def serial() -> Column[Any]:
    return Column("id", Integer, Identity(), primary_key=True)


SCHEMA = MetaData()

Table(
    "claims",
    SCHEMA,
    key("claim_id"),
    column("policy_id"),
    column("customer_id"),
    column("status"),
    flag("attempts", "0"),
    optional("thread_id"),
    column("data"),
    optional("original_claim_id"),
    optional("evaluation_id"),
)
Table("policies", SCHEMA, key("policy_id"), column("data"))
Table("customers", SCHEMA, key("customer_id"), column("data"))
Table(
    "steps",
    SCHEMA,
    serial(),
    key("claim_id", "claims"),
    column("kind"),
    column("text"),
    stamp("created_at"),
)
Table(
    "decisions",
    SCHEMA,
    Column("claim_id", Text, ForeignKey("claims.claim_id"), primary_key=True),
    column("decision"),
    number("payout"),
    column("reason"),
    column("policy_section"),
    stamp("decided_at"),
    flag("needs_signoff", "0"),
    optional("approval_limit", Double),
)
Table(
    "payments",
    SCHEMA,
    Column("claim_id", Text, ForeignKey("claims.claim_id"), primary_key=True),
    number("amount"),
    stamp("paid_at"),
    optional("handler_id"),
    optional("handler_name"),
    optional("signed_off_at"),
)
Table(
    "signoffs",
    SCHEMA,
    Column("claim_id", Text, ForeignKey("claims.claim_id"), primary_key=True),
    column("handler_id"),
    stamp("signed_off_at"),
)
Table(
    "runs",
    SCHEMA,
    key("run_id"),
    column("kind"),
    column("n", Integer),
    optional("set_name"),
    flag("tiny", "0"),
    column("model"),
    column("reasoning_effort"),
    column("status"),
    stamp("started_at"),
    optional("finished_at"),
    optional("version", Integer),
    optional("round_id"),
    number("judge_cost", "0"),
)
Table(
    "run_claims",
    SCHEMA,
    Column("run_id", Text, ForeignKey("runs.run_id"), primary_key=True),
    Column("claim_id", Text, ForeignKey("claims.claim_id"), primary_key=True),
    column("position", Integer),
)
Table(
    "model_calls",
    SCHEMA,
    key("claim_id", "claims"),
    optional("run_id"),
    column("model"),
    column("prompt_tokens", Integer),
    column("completion_tokens", Integer),
    column("total_tokens", Integer),
    number("cost"),
    stamp("created_at"),
)
Table(
    "claim_work",
    SCHEMA,
    key("claim_id", "claims"),
    optional("run_id"),
    number("seconds"),
    stamp("created_at"),
)
Table(
    "held_out_claims",
    SCHEMA,
    key("claim_id"),
    column("policy_id"),
    column("customer_id"),
    column("data"),
)
Table(
    "eval_decisions",
    SCHEMA,
    Column("set_name", Text, primary_key=True),
    Column("claim_id", Text, primary_key=True),
    column("decision"),
    number("payout"),
    flag("tiny"),
    column("reason", server_default=""),
    column("reference", server_default=""),
)
Table(
    "judgments",
    SCHEMA,
    Column("run_id", Text, ForeignKey("runs.run_id"), primary_key=True),
    Column("claim_id", Text, ForeignKey("claims.claim_id"), primary_key=True),
    optional("grade", Double),
    optional("letter"),
    optional("same_grounds", Double),
    optional("same_section", Double),
    flag("graded", "0"),
    number("judge_cost", "0"),
    optional("probabilities"),
)
Table(
    "handlers",
    SCHEMA,
    key("handler_id"),
    column("name"),
    column("role"),
    column("email"),
    flag("can_approve_over_limit"),
    optional("salt", LargeBinary),
    optional("password_hash", LargeBinary),
)
Table(
    "sessions",
    SCHEMA,
    key("token_hash"),
    key("handler_id", "handlers"),
    column("expires_at"),
    column("created_at"),
)
Table(
    "config_versions",
    SCHEMA,
    Column("version", Integer, primary_key=True, autoincrement=False),
    column("instructions"),
    column("model"),
    column("reasoning_effort"),
    column("reason"),
    column("proposed_by"),
    column("approved_by"),
    stamp("created_at"),
    stamp("approved_at"),
    flag("current", "0"),
)
Table(
    "settings",
    SCHEMA,
    key("key"),
    column("value"),
    column("updated_by"),
    stamp("updated_at"),
)
Table(
    "settings_history",
    SCHEMA,
    serial(),
    column("key"),
    optional("old_value"),
    column("new_value"),
    column("updated_by"),
    stamp("updated_at"),
)
Table(
    "recipe_versions",
    SCHEMA,
    Column("version", Integer, primary_key=True, autoincrement=False),
    column("recipe"),
    column("reason"),
    column("proposed_by"),
    column("approved_by"),
    stamp("created_at"),
    stamp("approved_at"),
)
Table(
    "rounds",
    SCHEMA,
    key("round_id"),
    column("recipe_version", Integer),
    column("settings"),
    optional("tried_version", Integer),
    optional("reason"),
    optional("held_out_before"),
    optional("held_out_after"),
    optional("verdict"),
    optional("why"),
    number("cost", "0"),
    optional("proposal"),
    column("stage"),
    column("status"),
    column("thread_id"),
    column("started_by"),
    stamp("started_at"),
    optional("finished_at"),
    flag("first_evaluations_needed", "0"),
    flag("first_evaluations_done", "0"),
    flag("evaluations_done", "0"),
)
Table(
    "round_approvals",
    SCHEMA,
    serial(),
    key("round_id", "rounds"),
    column("proposal_kind"),
    column("decision"),
    column("handler_id"),
    column("handler_name"),
    column("reason"),
    stamp("decided_at"),
)
Table(
    "improver_calls",
    SCHEMA,
    serial(),
    key("round_id", "rounds"),
    column("model"),
    column("prompt_tokens", Integer),
    column("completion_tokens", Integer),
    column("total_tokens", Integer),
    number("cost"),
    stamp("created_at"),
)

# Postgres has no rowid, so the tables read in insertion order get an identity
# column of that name, as SQLite's rowid behaves.
ROWID_TABLES = ("runs", "rounds", "model_calls", "claim_work")


def create_tables(conn: Connection) -> None:
    """Create any missing table, on SQLite or Postgres."""
    SCHEMA.create_all(conn.connection)
    if conn.postgres:
        for table in ROWID_TABLES:
            conn.execute(
                f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS"
                " rowid BIGINT GENERATED BY DEFAULT AS IDENTITY"
            )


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
    """Return the SQLite database path, from UNDERCOVER_DB or undercover.db."""
    return os.getenv("UNDERCOVER_DB", "undercover.db")


def columns(conn: Connection, table: str) -> set[str]:
    """Return a table's existing column names."""
    inspector = sqlalchemy.inspect(conn.connection)
    if not inspector.has_table(table):
        return set()
    return {column["name"] for column in inspector.get_columns(table)}


def add_columns(
    conn: Connection, table: str, specs: tuple[tuple[str, str], ...]
) -> None:
    """Add any missing columns to an existing table."""
    existing = columns(conn, table)
    for name, ddl in specs:
        if existing and name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def retire_old_runs(conn: Connection) -> None:
    """Replace a pre-swarm runs table, or add its newer columns."""
    if "kind" not in columns(conn, "runs"):
        conn.execute("DROP TABLE IF EXISTS run_claims")
        conn.execute("DROP TABLE runs")
        return
    add_columns(
        conn,
        "runs",
        (
            ("version", "INTEGER"),
            ("round_id", "TEXT"),
            ("judge_cost", "DOUBLE PRECISION NOT NULL DEFAULT 0"),
        ),
    )


def migrate(conn: Connection) -> None:
    """Bring a database from an earlier build up to the current schema."""
    conn.execute("DROP TABLE IF EXISTS todos")
    if columns(conn, "runs"):
        retire_old_runs(conn)
    add_columns(
        conn,
        "claims",
        tuple(
            (name, "TEXT")
            for name in ("thread_id", "original_claim_id", "evaluation_id")
        ),
    )
    add_columns(
        conn,
        "payments",
        tuple(
            (name, "TEXT") for name in ("handler_id", "handler_name", "signed_off_at")
        ),
    )
    add_columns(
        conn,
        "decisions",
        (
            ("needs_signoff", "INTEGER NOT NULL DEFAULT 0"),
            ("approval_limit", "DOUBLE PRECISION"),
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
    create_tables(conn)


def count(conn: Connection, table: str) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608


def init() -> None:
    """Create the tables and seed them from data/ if they are empty."""
    conn = connect()
    try:
        create_tables(conn)
        migrate(conn)
        with conn.write():
            if count(conn, "claims") == 0:
                seed(conn)
            else:
                if count(conn, "handlers") == 0:
                    seed_handlers(conn)
                if count(conn, "settings") == 0:
                    seed_settings(conn)
                if count(conn, "config_versions") == 0:
                    seed_config_versions(conn)
                if count(conn, "recipe_versions") == 0:
                    seed_recipe_versions(conn)
    finally:
        conn.close()


def seed_handlers(conn: Connection) -> None:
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


def seed_settings(conn: Connection) -> None:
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


def seed_config_versions(conn: Connection) -> None:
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


def seed_recipe_versions(conn: Connection) -> None:
    """Seed version 1 of the improver's recipe."""
    conn.execute(
        "INSERT INTO recipe_versions"
        " (version, recipe, reason, proposed_by, approved_by)"
        " VALUES (1, ?, 'Initial recipe', 'System', 'System')",
        (recipe_text(),),
    )


def seed(conn: Connection) -> None:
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
