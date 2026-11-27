"""Run the agent from the command line: a claim id, or --all for every waiting claim."""

import argparse
import uuid

from agent import claim
from agent.main import call


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="agent", description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("claim_id", nargs="?")
    group.add_argument("--all", action="store_true")
    args = parser.parse_args(argv)
    claim_ids = (
        [c["claim_id"] for c in call("GET", "/api/claims") if c["status"] == "waiting"]
        if args.all
        else [args.claim_id]
    )
    for claim_id in claim_ids:
        thread_id = f"{claim_id}-{uuid.uuid4().hex[:8]}"
        try:
            print(f"{claim_id}: {claim.run(claim_id, thread_id)}")
        except Exception as error:
            claim.fail(claim_id, error)
            print(f"{claim_id}: failed: {error}")


if __name__ == "__main__":
    main()
