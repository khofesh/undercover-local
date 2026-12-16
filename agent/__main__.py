"""Run the agent from the command line: the whole queue, a limit, or one claim."""

import argparse
import uuid

from agent import claim, tracing
from agent.main import call
from agent.queue import run_queue


def work_one(claim_id: str) -> None:
    """Work one claim with the claim agent."""
    thread_id = f"{claim_id}-{uuid.uuid4().hex[:8]}"
    try:
        print(f"{claim_id}: {claim.run(claim_id, thread_id)}")
    except Exception as error:
        claim.fail(claim_id, error)
        print(f"{claim_id}: failed: {error}")


def main(argv: list[str] | None = None) -> None:
    try:
        work(argv)
    finally:
        tracing.flush()


def work(argv: list[str] | None) -> None:
    """Work the claim or the queue the command line asks for."""
    parser = argparse.ArgumentParser(prog="agent", description=__doc__)
    parser.add_argument(
        "claim_id", nargs="?", help="work one claim with the claim agent"
    )
    parser.add_argument(
        "--limit", type=int, help="work at most this many claims in the run"
    )
    args = parser.parse_args(argv)
    if args.claim_id:
        work_one(args.claim_id)
        return
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1")
    waiting = [
        c["claim_id"] for c in call("GET", "/api/claims") if c["status"] == "waiting"
    ]
    limit = args.limit if args.limit is not None else len(waiting)
    if limit == 0:
        print("No waiting claims.")
        return
    print(run_queue(limit, f"run-{uuid.uuid4().hex[:8]}"))


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv(override=True)
    main()
