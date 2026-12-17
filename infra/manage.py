"""UnderCover's database on AWS Emulator or AWS.

Usage: uv run infra/manage.py up | status | down

UNDERCOVER_TARGET is emulator (the default) or aws. DB_PASSWORD comes from .env.
"""

import json
import os
import shutil
import signal
import ssl
import subprocess
import sys
import time
import urllib.request
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import quote

import boto3
import psycopg
from dotenv import get_key, load_dotenv, set_key, unset_key

INFRA = Path(__file__).resolve().parent
RUN = INFRA / ".run"
STARTED = RUN / "started.json"
ENV_FILE = INFRA.parent / ".env"
TARGETS = ("emulator", "aws")
REGION = "us-east-1"
EMULATOR_ACCOUNT = "000000000000"
EMULATOR_PORT = 9297
EMULATOR_URL = f"https://127.0.0.1:{EMULATOR_PORT}"
EMULATOR_IMAGE = "undercover-aws-emulator"
EMULATOR_CONTAINER = "undercover-emulator"
POSTGRES_CONTAINER = "undercover-postgres"
POSTGRES_PORT = 55432
NETWORK = "undercover"
FUNCTION_PREFIX = "undercover-lambda-"
RDS_CA_URL = "https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem"
UP_HINT = "Run: uv run infra/manage.py up"
CREDENTIAL_VARIABLES = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_PROFILE",
    "AWS_DEFAULT_PROFILE",
    "AWS_WEB_IDENTITY_TOKEN_FILE",
    "AWS_ROLE_ARN",
    "AWS_ROLE_SESSION_NAME",
    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
    "AWS_CONTAINER_CREDENTIALS_FULL_URI",
    "AWS_CONTAINER_AUTHORIZATION_TOKEN",
)


class InfraError(Exception):
    """A problem the person running the command can fix."""


def target() -> str:
    value = os.environ.get("UNDERCOVER_TARGET") or "emulator"
    if value not in TARGETS:
        raise InfraError(f"UNDERCOVER_TARGET must be emulator or aws, not {value!r}.")
    return value


def db_password() -> str:
    password = os.environ.get("DB_PASSWORD")
    if not password:
        raise InfraError(
            "Set DB_PASSWORD in .env to a long random password, such as the output of\n"
            '  uv run python -c "import secrets; print(secrets.token_urlsafe(32))"'
        )
    return password


def emulator_home() -> Path:
    return Path.home() / ".aws" / "emulator" / str(EMULATOR_PORT)


def emulator_mode() -> str:
    """native where the Linux package is installed, otherwise Docker."""
    mode = os.environ.get("UNDERCOVER_EMULATOR")
    if mode in {"native", "docker"}:
        return mode
    return "native" if shutil.which("aws-emulator") else "docker"


def emulator_healthy() -> bool:
    # The emulator writes its certificate as it starts and deletes it as it stops.
    try:
        context = ssl.create_default_context(cafile=emulator_home() / "ca.pem")
        with urllib.request.urlopen(  # noqa: S310
            f"{EMULATOR_URL}/__admin/health", context=context, timeout=2
        ) as response:
            return response.status == HTTPStatus.OK
    except OSError:
        return False


def use_emulator() -> None:
    """Points AWS clients and Terraform at the emulator, without real credentials."""
    for name in list(os.environ):
        if name in CREDENTIAL_VARIABLES or name.startswith("AWS_ENDPOINT_URL_"):
            del os.environ[name]
    home = emulator_home()
    os.environ.update(
        {
            "AWS_ENDPOINT_URL": EMULATOR_URL,
            "AWS_SHARED_CREDENTIALS_FILE": str(home / "emulator_credentials"),
            "AWS_CONFIG_FILE": str(home / "config"),
            "AWS_CA_BUNDLE": str(home / "ca.pem"),
            "AWS_EC2_METADATA_DISABLED": "true",
            "AWS_REGION": REGION,
            "AWS_DEFAULT_REGION": REGION,
        }
    )


def account() -> str:
    return boto3.client("sts").get_caller_identity()["Account"]


def check_account(chosen: str, reached: str) -> None:
    if chosen == "emulator" and reached != EMULATOR_ACCOUNT:
        raise InfraError(
            f"The emulator target reached AWS account {reached}, not the emulator. "
            "Nothing was changed."
        )
    if chosen == "aws" and reached == EMULATOR_ACCOUNT:
        raise InfraError(
            "The aws target reached the emulator. Remove AWS_ENDPOINT_URL from the "
            "environment and .env. Nothing was changed."
        )


def connect_target(chosen: str) -> str:
    """Points AWS clients at the target and checks the account. Returns the account."""
    if chosen == "emulator":
        if not emulator_healthy():
            raise InfraError(f"The emulator isn't running. {UP_HINT}")
        use_emulator()
    reached = account()
    check_account(chosen, reached)
    return reached


def terraform(*args: str, capture: bool = False) -> str:
    exe = shutil.which("terraform")
    if exe is None:
        raise InfraError("Terraform isn't installed. See infra/README.md.")
    env = {
        **os.environ,
        "TF_WORKSPACE": target(),
        "TF_IN_AUTOMATION": "1",
        "TF_INPUT": "0",
    }
    if password := os.environ.get("DB_PASSWORD"):
        env["TF_VAR_db_password"] = password
    result = subprocess.run(  # noqa: S603
        [exe, f"-chdir={INFRA}", *args],
        env=env,
        text=True,
        capture_output=capture,
        check=False,
    )
    if result.returncode:
        detail = f"\n{result.stderr.strip()}" if capture else ""
        raise InfraError(f"terraform {args[0]} failed.{detail}")
    return result.stdout or ""


def outputs() -> dict[str, Any]:
    values = json.loads(terraform("output", "-json", capture=True))
    if not values:
        raise InfraError(f"There is no database for the {target()} target. {UP_HINT}")
    return {name: value["value"] for name, value in values.items()}


def database_ca(chosen: str) -> Path:
    if chosen == "emulator":
        return emulator_home() / "ca.pem"
    bundle = RUN / "rds-global-bundle.pem"
    if not bundle.exists():
        RUN.mkdir(exist_ok=True)
        with urllib.request.urlopen(RDS_CA_URL, timeout=30) as response:  # noqa: S310
            bundle.write_bytes(response.read())
    return bundle


def database_url() -> str:
    chosen = target()
    password = quote(db_password(), safe="")
    if chosen == "emulator":
        return (
            f"postgresql://undercover:{password}@127.0.0.1:{POSTGRES_PORT}/undercover"
            "?sslmode=disable"
        )
    out = outputs()
    ca = quote(str(database_ca(chosen)), safe="")
    return (
        f"postgresql://{out['username']}:{password}@{out['host']}:{out['port']}/{out['database']}"
        f"?sslmode=verify-full&sslrootcert={ca}"
    )


def database_answers(url: str) -> bool:
    try:
        with psycopg.connect(url, connect_timeout=5) as conn:
            conn.execute("SELECT 1")
    except psycopg.OperationalError:
        return False
    return True


def wait_for(check: Any, what: str, tries: int = 60) -> None:
    for _ in range(tries):
        if check():
            return
        time.sleep(2)
    raise InfraError(f"{what} didn't answer in time.")


def read_started() -> dict[str, Any]:
    return json.loads(STARTED.read_text()) if STARTED.exists() else {}


def write_started(started: dict[str, Any]) -> None:
    RUN.mkdir(exist_ok=True)
    STARTED.write_text(json.dumps(started))


def docker(
    *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    exe = shutil.which("docker")
    if exe is None:
        raise InfraError("Docker isn't installed or running. See infra/README.md.")
    return subprocess.run(  # noqa: S603
        [exe, *args], env=env, text=True, capture_output=True, check=False
    )


def docker_ok(*args: str, env: dict[str, str] | None = None) -> None:
    result = docker(*args, env=env)
    if result.returncode:
        raise InfraError(f"docker {args[0]} failed.\n{result.stderr.strip()}")


def container_running(name: str) -> bool:
    result = docker("container", "inspect", "-f", "{{.State.Running}}", name)
    return result.returncode == 0 and result.stdout.strip() == "true"


def start_emulator() -> dict[str, Any]:
    home = emulator_home()
    home.mkdir(parents=True, exist_ok=True)
    RUN.mkdir(exist_ok=True)
    if emulator_mode() == "native":
        exe = shutil.which("aws-emulator") or "aws-emulator"
        with (RUN / "emulator.log").open("w") as log:
            process = subprocess.Popen(  # noqa: S603
                [exe, "-p", str(EMULATOR_PORT), "-t", "off"],
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        started: dict[str, Any] = {"pid": process.pid}
    else:
        if docker("image", "inspect", EMULATOR_IMAGE).returncode:
            print("Building the emulator's image, once...", flush=True)
            docker_ok("build", "-t", EMULATOR_IMAGE, str(INFRA / "emulator"))
        mount = f"{home}:/home/emulator/.aws/emulator/{EMULATOR_PORT}"
        linux: list[str] = []
        if sys.platform == "linux":
            # The files must belong to the user, and SELinux must allow the mount.
            mount += ":Z"
            podman = "podman" in docker("--version").stdout.lower()
            linux = (
                ["--userns=keep-id"]
                if podman
                else ["--user", f"{os.getuid()}:{os.getgid()}"]
            )
        docker_ok(
            "run", "-d", "--rm", "--name", EMULATOR_CONTAINER,
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only",
            "-p", f"127.0.0.1:{EMULATOR_PORT}:{EMULATOR_PORT}",
            "-e", "EMULATOR_TELEMETRY=off", "-v", mount,
            *linux, EMULATOR_IMAGE,
        )  # fmt: skip
        started = {"container": EMULATOR_CONTAINER}
    print("Starting the emulator, with telemetry off...", flush=True)
    wait_for(emulator_healthy, "The emulator")
    return started


def stop_emulator(started: dict[str, Any]) -> None:
    if "pid" in started:
        try:
            os.kill(started["pid"], signal.SIGTERM)
        except ProcessLookupError:
            return
    else:
        docker("stop", started["container"])
    wait_for(lambda: not emulator_healthy(), "The emulator's shutdown")
    print("Stopped the emulator.")


def ensure_network() -> None:
    """The network on which the local functions reach the local Postgres."""
    if docker("network", "inspect", NETWORK).returncode:
        docker_ok("network", "create", NETWORK)


def stop_functions() -> list[str]:
    """Remove the local runs of Lambda functions, and return their names."""
    listed = docker(
        "ps", "-a", "--filter", f"name={FUNCTION_PREFIX}", "--format", "{{.Names}}"
    )
    names = listed.stdout.split()
    for name in names:
        docker_ok("rm", "-f", name)
    return names


def start_postgres() -> bool:
    if container_running(POSTGRES_CONTAINER):
        return False
    ensure_network()
    env = {**os.environ, "POSTGRES_PASSWORD": db_password()}
    docker_ok(
        "run", "-d", "--rm", "--name", POSTGRES_CONTAINER, "--network", NETWORK,
        "-p", f"127.0.0.1:{POSTGRES_PORT}:5432",
        "-e", "POSTGRES_USER=undercover", "-e", "POSTGRES_DB=undercover",
        "-e", "POSTGRES_PASSWORD",
        "postgres:17",
        env=env,
    )  # fmt: skip
    return True


def emulator_state() -> Path:
    return INFRA / "terraform.tfstate.d" / "emulator" / "terraform.tfstate"


def plan_and_confirm(*plan_args: str) -> None:
    """On AWS, shows Terraform's plan and applies it only after a typed yes."""
    RUN.mkdir(exist_ok=True)
    plan = RUN / "aws.tfplan"
    try:
        terraform("plan", "-var-file=aws.tfvars", f"-out={plan}", *plan_args)
        if input("Type yes to apply this plan to AWS: ").strip() != "yes":
            raise InfraError("Nothing was changed.")
        terraform("apply", str(plan))
    finally:
        plan.unlink(missing_ok=True)


def up() -> None:
    chosen = target()
    db_password()
    if chosen == "emulator":
        started = read_started()
        if not emulator_healthy():
            started["emulator"] = start_emulator()
            write_started(started)
            emulator_state().unlink(missing_ok=True)
        if start_postgres():
            started["postgres"] = POSTGRES_CONTAINER
            write_started(started)
    connect_target(chosen)
    terraform("init", "-input=false", capture=True)
    if chosen == "aws":
        plan_and_confirm()
    else:
        terraform("apply", "-auto-approve", "-var-file=emulator.tfvars")
    url = database_url()
    wait_for(lambda: database_answers(url), "The database")
    remember_database_url(url)
    status()


def remember_database_url(url: str) -> None:
    """Put the database's address in .env for the product, without printing it."""
    ENV_FILE.touch()
    set_key(ENV_FILE, "DATABASE_URL", url, quote_mode="never")
    print("Wrote DATABASE_URL to .env")


def forget_database_url() -> None:
    if ENV_FILE.exists() and get_key(ENV_FILE, "DATABASE_URL") is not None:
        unset_key(ENV_FILE, "DATABASE_URL")
        print("Took DATABASE_URL out of .env")


def status() -> None:
    chosen = target()
    print(f"Target:   {chosen}")
    if chosen == "emulator":
        if not emulator_healthy():
            print(f"Emulator: not running. {UP_HINT}")
            return
        print(f"Emulator: running ({emulator_mode()}) at {EMULATOR_URL}")
    print(f"Account:  {connect_target(chosen)}")
    try:
        out = outputs()
    except InfraError as error:
        print(f"Database: {error}")
        return
    where = f"{out['host']}:{out['port']}"
    print(f"Database: {out['database']} as {out['username']} at {where}")
    if chosen == "emulator":
        print(f"Data:     the local Postgres container at 127.0.0.1:{POSTGRES_PORT}")
    print(f"Answers:  {'yes' if database_answers(database_url()) else 'no'}")


def down() -> None:
    chosen = target()
    db_password()
    if chosen == "aws":
        connect_target(chosen)
        terraform("init", "-input=false", capture=True)
        plan_and_confirm("-destroy")
        forget_database_url()
        return
    started = read_started()
    if emulator_healthy():
        connect_target(chosen)
        terraform("init", "-input=false", capture=True)
        terraform("destroy", "-auto-approve", "-var-file=emulator.tfvars")
    else:
        print("The emulator isn't running, so nothing on it is left.")
        emulator_state().unlink(missing_ok=True)
    forget_database_url()
    if started.get("postgres") and (stopped := stop_functions()):
        print(f"Removed the local runs of {', '.join(stopped)}.")
    if started.pop("postgres", None):
        docker("stop", POSTGRES_CONTAINER)
        print("Stopped the local Postgres container.")
    if emulator := started.pop("emulator", None):
        stop_emulator(emulator)
    write_started(started)


COMMANDS = {"up": up, "status": status, "down": down}


def main(args: list[str]) -> int:
    if len(args) != 1 or args[0] not in COMMANDS:
        print(__doc__)
        return 2
    load_dotenv(ENV_FILE, override=True)
    try:
        COMMANDS[args[0]]()
    except InfraError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
