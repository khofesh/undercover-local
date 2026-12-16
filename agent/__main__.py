"""Run the claim agent from the command line for one claim."""

import argparse

from agent import claim, tracing


def work_one(claim_id: str) -> None:
    """Work one claim with the claim agent."""
    try:
        print(f"{claim_id}: {claim.work_claim(claim_id)}")
    except Exception as error:
        print(f"{claim_id}: failed: {error}")


def main(argv: list[str] | None = None) -> None:
    try:
        work(argv)
    finally:
        tracing.flush()


def work(argv: list[str] | None) -> None:
    """Work the claim named on the command line."""
    parser = argparse.ArgumentParser(prog="agent", description=__doc__)
    parser.add_argument("claim_id", help="work one claim with the claim agent")
    args = parser.parse_args(argv)
    work_one(args.claim_id)


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv(override=True)
    main()
