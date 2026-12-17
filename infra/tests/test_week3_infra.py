from pathlib import Path
from types import SimpleNamespace

import pytest

from infra import manage
from labs import week3_infra as infra


@pytest.fixture
def emulator(monkeypatch, emulator_ca):
    """A stand-in emulator that answers as account 000000000000."""
    home = emulator_ca.parent
    (home / "config").write_text("[default]\nregion = us-east-1\n")
    (home / "emulator_credentials").write_text(
        "[default]\naws_access_key_id = EMULATORKEY\naws_secret_access_key = secret\n"
    )
    monkeypatch.setattr(manage, "emulator_healthy", lambda: True)
    monkeypatch.setattr(manage, "account", lambda: "000000000000")
    for name in [
        "REQUESTS_CA_BUNDLE",
        "SSL_CERT_FILE",
        "AWS_CA_BUNDLE",
        "AWS_CONFIG_FILE",
    ]:
        monkeypatch.setenv(name, "")
    return emulator_ca


def test_connect_on_the_emulator_ignores_real_aws_settings(
    monkeypatch, emulator, capsys
):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAREAL")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "real-secret")
    monkeypatch.setenv("AWS_PROFILE", "undercover")
    monkeypatch.setenv("AWS_REGION", "eu-west-2")
    session = infra.connect()
    credentials = session.get_credentials()
    assert credentials is not None
    assert credentials.access_key == "EMULATORKEY"
    assert session.region_name == "us-east-1"
    assert "account 000000000000" in capsys.readouterr().out


def test_connect_trusts_public_sites_and_the_emulator(emulator):
    infra.connect()
    bundle = Path(manage.os.environ["REQUESTS_CA_BUNDLE"])
    assert manage.os.environ["SSL_CERT_FILE"] == str(bundle)
    text = bundle.read_text()
    assert "EMULATOR" in text
    assert text.count("BEGIN CERTIFICATE") > 100


def test_connect_refuses_a_real_account_on_the_emulator(monkeypatch, emulator):
    monkeypatch.setattr(manage, "account", lambda: "123456789012")
    with pytest.raises(infra.InfraError, match="Nothing was changed"):
        infra.connect()


def test_connect_with_nothing_running_says_to_run_up():
    with pytest.raises(infra.InfraError, match=r"uv run infra/manage\.py up"):
        infra.connect()


def test_connect_on_aws_keeps_the_aws_settings(monkeypatch):
    monkeypatch.setenv("UNDERCOVER_TARGET", "aws")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAREAL")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "real-secret")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    monkeypatch.setattr(manage, "account", lambda: "123456789012")
    session = infra.connect()
    credentials = session.get_credentials()
    assert credentials is not None
    assert credentials.access_key == "AKIAREAL"
    assert "REQUESTS_CA_BUNDLE" not in manage.os.environ


def test_connect_on_aws_refuses_the_emulator(monkeypatch):
    monkeypatch.setenv("UNDERCOVER_TARGET", "aws")
    monkeypatch.setattr(manage, "account", lambda: "000000000000")
    with pytest.raises(infra.InfraError, match="reached the emulator"):
        infra.connect()


def test_database_url_is_the_local_container_on_the_emulator(terraform):
    assert "@127.0.0.1:55432/undercover?sslmode=disable" in infra.database_url()


def test_needs_aws_stops_a_cell_on_the_emulator_only(monkeypatch):
    with pytest.raises(infra.NeedsAWS, match="The Gateway needs real AWS"):
        infra.needs_aws("The Gateway")
    monkeypatch.setenv("UNDERCOVER_TARGET", "aws")
    infra.needs_aws("The Gateway")


class Docker:
    """Records docker commands, and publishes the adapter on port 40123."""

    def __init__(self, names=""):
        self.calls = []
        self.envs = []
        self.names = names

    def __call__(self, *args, env=None):
        self.calls.append(args)
        self.envs.append(env)
        stdout = {"port": "127.0.0.1:40123\n", "ps": self.names}.get(args[0], "")
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")


SETTINGS = {
    "Handler": "backend.main.handler",
    "Timeout": 30,
    "MemorySize": 1024,
    "Environment": {"Variables": {"UNDERCOVER_API_KEY": "secret-key"}},
}


def test_on_aws_the_function_url_is_used_and_nothing_starts(monkeypatch, tmp_path):
    monkeypatch.setenv("UNDERCOVER_TARGET", "aws")
    docker = Docker()
    monkeypatch.setattr(manage, "docker", docker)
    url = "https://abc.lambda-url.us-east-1.on.aws/"
    assert infra.function_address("undercover-app", url, tmp_path, SETTINGS) == url[:-1]
    infra.stop_functions()
    assert docker.calls == []


def test_on_the_emulator_the_package_runs_in_awss_lambda_image(
    monkeypatch, tmp_path, capsys
):
    docker = Docker()
    monkeypatch.setattr(manage, "docker", docker)
    monkeypatch.setattr(infra, "listening", lambda address: True)
    address = infra.function_address("undercover-app", "https://x/", tmp_path, SETTINGS)
    assert address == "http://127.0.0.1:40123"
    run = next(call for call in docker.calls if call[0] == "run")
    env = docker.envs[docker.calls.index(run)]
    assert "public.ecr.aws/lambda/python:3.12" in run
    assert "127.0.0.1::9000" in run
    assert run[run.index("--network") + 1] == "undercover"
    assert (
        f"{tmp_path.resolve()}:/var/task:ro,Z" in run
        or f"{tmp_path.resolve()}:/var/task:ro" in run
    )
    assert not any("secret-key" in arg for arg in run)
    assert env["UNDERCOVER_API_KEY"] == "secret-key"
    assert env["HANDLER"] == "backend.main.handler"
    assert env["AWS_LAMBDA_FUNCTION_NAME"] == "undercover-app"
    assert env["AWS_LAMBDA_FUNCTION_TIMEOUT"] == "30"
    assert env["FUNCTION_AUTH"] == "NONE"
    assert ("rm", "-f", "undercover-lambda-undercover-app") in docker.calls
    assert ("network", "connect", "undercover", "undercover-postgres") in docker.calls
    assert "in place of its Function URL" in capsys.readouterr().out


def test_iam_auth_passes_the_emulators_keys_to_the_adapter(
    monkeypatch, tmp_path, emulator
):
    infra.connect()
    docker = Docker()
    monkeypatch.setattr(manage, "docker", docker)
    monkeypatch.setattr(infra, "listening", lambda address: True)
    infra.function_address(
        "undercover-context", "https://x/", tmp_path, SETTINGS, "AWS_IAM"
    )
    run = next(call for call in docker.calls if call[0] == "run")
    env = docker.envs[docker.calls.index(run)]
    assert env["FUNCTION_AUTH"] == "AWS_IAM"
    assert env["ADAPTER_ACCESS_KEY"] == "EMULATORKEY"
    assert not any(arg == "secret" for arg in run)


def test_stop_functions_removes_each_local_run(monkeypatch, capsys):
    docker = Docker("undercover-lambda-a\nundercover-lambda-b\n")
    monkeypatch.setattr(manage, "docker", docker)
    infra.stop_functions()
    assert ("rm", "-f", "undercover-lambda-a") in docker.calls
    assert ("rm", "-f", "undercover-lambda-b") in docker.calls
    assert "Removed the local run undercover-lambda-b" in capsys.readouterr().out


def test_lambda_database_url_on_each_target(monkeypatch, terraform, tmp_path):
    url = infra.lambda_database_url(tmp_path)
    assert "@undercover-postgres:5432/undercover?sslmode=disable" in url
    assert list(tmp_path.iterdir()) == []
    monkeypatch.setenv("UNDERCOVER_TARGET", "aws")
    bundle = tmp_path / "rds-global-bundle.pem"
    source = tmp_path / "source"
    source.mkdir()
    (source / bundle.name).write_text("RDS")
    monkeypatch.setattr(manage, "database_ca", lambda chosen: source / bundle.name)
    package = tmp_path / "package"
    package.mkdir()
    url = infra.lambda_database_url(package)
    assert url.endswith(
        "@127.0.0.1:41234/undercover?sslmode=verify-full"
        "&sslrootcert=/var/task/rds-global-bundle.pem"
    )
    assert (package / bundle.name).read_text() == "RDS"


def test_runtime_database_url_on_each_target(monkeypatch, terraform, tmp_path):
    code = tmp_path / "code"
    code.mkdir()
    assert infra.runtime_database_url(code) == manage.database_url()
    assert list(code.iterdir()) == []
    monkeypatch.setenv("UNDERCOVER_TARGET", "aws")
    (tmp_path / "rds-global-bundle.pem").write_text("RDS")
    monkeypatch.setattr(
        manage, "database_ca", lambda chosen: tmp_path / "rds-global-bundle.pem"
    )
    url = infra.runtime_database_url(code)
    assert url.endswith("?sslmode=verify-full&sslrootcert=rds-global-bundle.pem")
    assert (code / "rds-global-bundle.pem").read_text() == "RDS"


def test_listening():
    assert not infra.listening("http://127.0.0.1:1")
