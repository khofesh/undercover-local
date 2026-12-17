"""The Week 3 notebooks' connection to AWS Emulator or AWS.

After load_dotenv(override=True):

    import week3_infra as infra

    session = infra.connect()
    database_url = infra.database_url()

On the emulator, function_address() runs a Lambda package locally in AWS's
Lambda image, since the emulator's Lambda can't run it.

UNDERCOVER_TARGET is emulator (the default) or aws. Start it with:

    uv run infra/manage.py up
"""

import os
import shutil
import socket
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

import boto3
import certifi

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

from infra import manage  # noqa: E402

InfraError = manage.InfraError
ADAPTER = ROOT / "infra" / "local_lambda"
LAMBDA_IMAGE = "public.ecr.aws/lambda/python:3.12"
START = 'python3 /opt/adapter/adapter.py & exec /lambda-entrypoint.sh "$HANDLER"'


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


def verified_url(code: Path, where: str) -> str:
    """RDS's address, checked against its certificates, which go in `code`."""
    bundle = manage.database_ca("aws")
    shutil.copy(bundle, Path(code) / bundle.name)
    address = manage.database_url().split("?")[0]
    return f"{address}?sslmode=verify-full&sslrootcert={where}{bundle.name}"


def runtime_database_url(code: Path) -> str:
    """The address the agent uses on Runtime, and on your laptop with agentcore dev.

    Runtime starts the agent in its code's folder, so the path is relative.
    """
    if manage.target() == "aws":
        return verified_url(code, "")
    return manage.database_url()


def lambda_database_url(package: Path) -> str:
    """The address a function uses. On AWS, RDS's certificates go in its package."""
    if manage.target() == "aws":
        return verified_url(package, "/var/task/")
    password = quote(manage.db_password(), safe="")
    return (
        f"postgresql://undercover:{password}@{manage.POSTGRES_CONTAINER}:5432/undercover"
        "?sslmode=disable"
    )


def listening(address: str) -> bool:
    host, port = address.removeprefix("http://").split(":")
    try:
        socket.create_connection((host, int(port)), timeout=1).close()
    except OSError:
        return False
    return True


def function_address(
    name: str, url: str, package: Path, settings: dict[str, Any], auth: str = "NONE"
) -> str:
    """The Function URL on AWS. On the emulator, a local run of the package."""
    if manage.target() == "aws":
        return url.rstrip("/")
    container = f"{manage.FUNCTION_PREFIX}{name}"
    manage.ensure_network()
    manage.docker("network", "connect", manage.NETWORK, manage.POSTGRES_CONTAINER)
    manage.docker("rm", "-f", container)
    variables = {
        **settings.get("Environment", {}).get("Variables", {}),
        "AWS_LAMBDA_FUNCTION_NAME": name,
        "AWS_LAMBDA_FUNCTION_TIMEOUT": str(settings.get("Timeout", 3)),
        "AWS_LAMBDA_FUNCTION_MEMORY_SIZE": str(settings.get("MemorySize", 128)),
        "HANDLER": settings["Handler"],
        "FUNCTION_AUTH": auth,
    }
    if auth == "AWS_IAM":
        credentials = boto3.Session().get_credentials()
        variables |= {
            "ADAPTER_ACCESS_KEY": credentials.access_key,
            "ADAPTER_SECRET_KEY": credentials.secret_key,
        }
    mount = ":ro,Z" if sys.platform == "linux" else ":ro"
    manage.docker_ok(
        "run", "-d", "--name", container, "--platform", "linux/amd64",
        "--network", manage.NETWORK, "-p", "127.0.0.1::9000",
        "-v", f"{Path(package).resolve()}:/var/task{mount}",
        "-v", f"{ADAPTER}:/opt/adapter{mount}",
        *[arg for variable in variables for arg in ("-e", variable)],
        "--entrypoint", "/bin/sh", LAMBDA_IMAGE, "-c", START,
        env={**os.environ, **variables},
    )  # fmt: skip
    published = manage.docker("port", container, "9000/tcp").stdout.split()[0]
    address = f"http://127.0.0.1:{published.rsplit(':', 1)[1]}"
    manage.wait_for(lambda: listening(address), f"The local run of {name}")
    print(
        f"{name} runs locally in AWS's Lambda image at {address}, in place of its"
        " Function URL: the emulator's Lambda can't run it."
    )
    return address


def stop_functions() -> None:
    """Remove the local runs of Lambda functions on the emulator."""
    if manage.target() == "emulator":
        for name in manage.stop_functions():
            print(f"Removed the local run {name}")
