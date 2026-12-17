"""The Week 3 notebooks' connection to AWS Emulator or AWS.

After load_dotenv(override=True):

    import week3_infra as infra

    session = infra.connect()
    database_url = infra.database_url()

UNDERCOVER_TARGET is emulator (the default) or aws. Start it with:

    uv run infra/manage.py up
"""

import os
import sys
from pathlib import Path

import boto3
import certifi

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

from infra import manage  # noqa: E402

InfraError = manage.InfraError


class NeedsAWS(Exception):
    """A cell the emulator can't stand in for."""


def trust_bundle() -> Path:
    """Public certificates and the emulator's, so requests and httpx reach both."""
    manage.RUN.mkdir(exist_ok=True)
    bundle = manage.RUN / "ca-bundle.pem"
    public = Path(certifi.where()).read_text()
    emulator = (manage.emulator_home() / "ca.pem").read_text()
    bundle.write_text(f"{public}\n{emulator}")
    return bundle


def connect() -> boto3.Session:
    """Points boto3 at the target, checks the account and returns a session."""
    target = manage.target()
    account = manage.connect_target(target)
    if target == "emulator":
        bundle = str(trust_bundle())
        os.environ["REQUESTS_CA_BUNDLE"] = bundle
        os.environ["SSL_CERT_FILE"] = bundle
    session = boto3.Session()
    print(f"Using the {target}: account {account} in {session.region_name}")
    return session


def database_url() -> str:
    """The database's address, with its password. Don't print it."""
    return manage.database_url()


def needs_aws(reason: str) -> None:
    """Stops a cell on the emulator, so it never shows a success that isn't real."""
    if manage.target() == "emulator":
        raise NeedsAWS(
            f"{reason} needs real AWS: the emulator can't stand in for it. "
            "Set UNDERCOVER_TARGET=aws in .env to run this cell."
        )
