"""Empty the backend database and load the queue, policies and customers again."""

from backend import db

TABLES = (
    "sessions",
    "improver_calls",
    "round_approvals",
    "rounds",
    "recipe_versions",
    "settings_history",
    "settings",
    "config_versions",
    "judgments",
    "model_calls",
    "claim_work",
    "run_claims",
    "signoffs",
    "payments",
    "decisions",
    "steps",
    "runs",
    "held_out_claims",
    "eval_decisions",
    "claims",
    "policies",
    "customers",
    "handlers",
)


def run() -> None:
    """Reset every table and seed from data/ in one transaction."""
    conn = db.connect()
    try:
        conn.executescript(db.SCHEMA)
        db.migrate(conn)
        with db.immediate(conn):
            for table in TABLES:
                conn.execute(f"DELETE FROM {table}")  # noqa: S608
            db.seed(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    run()
