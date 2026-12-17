import subprocess
from types import SimpleNamespace
from urllib.parse import unquote

import pytest

from infra import manage
from infra.tests.conftest import PASSWORD

REAL_ACCOUNT = "123456789012"


def test_target_defaults_to_the_emulator(monkeypatch):
    assert manage.target() == "emulator"
    monkeypatch.setenv("UNDERCOVER_TARGET", "aws")
    assert manage.target() == "aws"
    monkeypatch.setenv("UNDERCOVER_TARGET", "prod")
    with pytest.raises(manage.InfraError, match="emulator or aws"):
        manage.target()


def test_a_missing_password_says_how_to_make_one(monkeypatch):
    monkeypatch.delenv("DB_PASSWORD")
    with pytest.raises(manage.InfraError, match="token_urlsafe"):
        manage.db_password()


@pytest.mark.parametrize(
    ("chosen", "reached", "refused"),
    [
        ("emulator", "000000000000", False),
        ("emulator", REAL_ACCOUNT, True),
        ("aws", REAL_ACCOUNT, False),
        ("aws", "000000000000", True),
    ],
)
def test_each_target_refuses_the_others_account(chosen, reached, refused):
    if refused:
        with pytest.raises(manage.InfraError, match="Nothing was changed"):
            manage.check_account(chosen, reached)
    else:
        manage.check_account(chosen, reached)


def test_use_emulator_drops_real_aws_settings(monkeypatch, emulator_ca):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAREAL")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "real-secret")
    monkeypatch.setenv("AWS_PROFILE", "undercover")
    monkeypatch.setenv("AWS_ENDPOINT_URL_S3", "https://s3.amazonaws.com")
    monkeypatch.setenv("AWS_REGION", "eu-west-2")
    manage.use_emulator()
    env = manage.os.environ
    for name in [
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_PROFILE",
        "AWS_ENDPOINT_URL_S3",
    ]:
        assert name not in env
    assert env["AWS_ENDPOINT_URL"] == "https://127.0.0.1:9297"
    assert env["AWS_CA_BUNDLE"] == str(emulator_ca)
    assert env["AWS_REGION"] == "us-east-1"
    assert env["AWS_EC2_METADATA_DISABLED"] == "true"


def test_emulator_mode(monkeypatch):
    monkeypatch.delenv("UNDERCOVER_EMULATOR")
    monkeypatch.setattr(manage.shutil, "which", lambda name: "/usr/bin/aws-emulator")
    assert manage.emulator_mode() == "native"
    monkeypatch.setattr(manage.shutil, "which", lambda name: None)
    assert manage.emulator_mode() == "docker"
    monkeypatch.setenv("UNDERCOVER_EMULATOR", "native")
    assert manage.emulator_mode() == "native"


def test_emulator_not_healthy_without_its_certificate():
    assert not manage.emulator_healthy()


def test_emulator_not_healthy_when_nothing_answers(emulator_ca, monkeypatch):
    monkeypatch.setattr(manage.ssl, "create_default_context", lambda cafile: None)

    def refuse(*args, **kwargs):
        raise ConnectionRefusedError

    monkeypatch.setattr(manage.urllib.request, "urlopen", refuse)
    assert not manage.emulator_healthy()


@pytest.mark.parametrize("chosen", ["emulator", "aws"])
def test_up_refuses_the_wrong_account_before_terraform_runs(
    chosen, monkeypatch, terraform
):
    monkeypatch.setenv("UNDERCOVER_TARGET", chosen)
    monkeypatch.setattr(manage, "emulator_healthy", lambda: True)
    monkeypatch.setattr(manage, "use_emulator", lambda: None)
    wrong = REAL_ACCOUNT if chosen == "emulator" else "000000000000"
    monkeypatch.setattr(manage, "account", lambda: wrong)
    monkeypatch.setattr(manage, "emulator_mode", lambda: "native")
    monkeypatch.setattr(manage, "start_postgres", lambda: False)
    with pytest.raises(manage.InfraError, match="Nothing was changed"):
        manage.up()
    assert terraform.calls == []


def stub_emulator(monkeypatch, healthy):
    state = {"healthy": healthy, "started": 0}

    def start():
        state["started"] += 1
        state["healthy"] = True
        return {"pid": 4242}

    monkeypatch.setattr(manage, "emulator_healthy", lambda: state["healthy"])
    monkeypatch.setattr(manage, "start_emulator", start)
    monkeypatch.setattr(manage, "use_emulator", lambda: None)
    monkeypatch.setattr(manage, "account", lambda: "000000000000")
    monkeypatch.setattr(manage, "emulator_mode", lambda: "native")
    monkeypatch.setattr(manage, "database_answers", lambda url: True)
    monkeypatch.setattr(manage, "start_postgres", lambda: False)
    return state


def test_up_starts_the_emulator_and_applies(
    monkeypatch, terraform, emulator_ca, tmp_path
):
    state = stub_emulator(monkeypatch, healthy=False)
    stale = manage.emulator_state()
    stale.write_text("{}")
    monkeypatch.setattr(manage, "start_postgres", lambda: True)
    manage.up()
    assert state["started"] == 1
    assert not stale.exists()
    assert ("apply", "-auto-approve", "-var-file=emulator.tfvars") in terraform.calls
    assert manage.read_started() == {
        "emulator": {"pid": 4242},
        "postgres": "undercover-postgres",
    }


def test_up_again_leaves_a_running_emulator_alone(monkeypatch, terraform, emulator_ca):
    state = stub_emulator(monkeypatch, healthy=True)
    manage.up()
    manage.up()
    assert state["started"] == 0
    assert manage.read_started() == {}
    assert terraform.commands().count("apply") == 2


def test_up_in_docker_starts_the_local_postgres_once(
    monkeypatch, terraform, emulator_ca
):
    stub_emulator(monkeypatch, healthy=False)
    monkeypatch.setattr(manage, "emulator_mode", lambda: "docker")
    running = []

    def start_postgres():
        if running:
            return False
        running.append(True)
        return True

    monkeypatch.setattr(manage, "start_postgres", start_postgres)
    manage.up()
    manage.up()
    assert manage.read_started() == {
        "emulator": {"pid": 4242},
        "postgres": "undercover-postgres",
    }


@pytest.mark.parametrize(
    ("answer", "applied"), [("yes", True), ("no", False), ("y", False)]
)
def test_aws_up_applies_only_after_a_typed_yes(answer, applied, monkeypatch, terraform):
    monkeypatch.setenv("UNDERCOVER_TARGET", "aws")
    monkeypatch.setattr(manage, "account", lambda: REAL_ACCOUNT)
    monkeypatch.setattr(manage, "database_answers", lambda url: True)
    monkeypatch.setattr(manage, "database_ca", lambda chosen: manage.RUN / "rds.pem")
    monkeypatch.setattr("builtins.input", lambda prompt: answer)
    if applied:
        manage.up()
    else:
        with pytest.raises(manage.InfraError, match="Nothing was changed"):
            manage.up()
    plan = manage.RUN / "aws.tfplan"
    assert terraform.calls[1] == ("plan", "-var-file=aws.tfvars", f"-out={plan}")
    assert (("apply", str(plan)) in terraform.calls) is applied
    assert not plan.exists()


def test_aws_down_destroys_only_after_a_typed_yes(monkeypatch, terraform):
    monkeypatch.setenv("UNDERCOVER_TARGET", "aws")
    monkeypatch.setattr(manage, "account", lambda: REAL_ACCOUNT)
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    manage.down()
    plan = manage.RUN / "aws.tfplan"
    assert (
        "plan",
        "-var-file=aws.tfvars",
        f"-out={plan}",
        "-destroy",
    ) in terraform.calls
    assert ("apply", str(plan)) in terraform.calls


def test_aws_database_url_verifies_tls_and_hides_nothing_it_needs(
    monkeypatch, terraform, tmp_path
):
    monkeypatch.setenv("UNDERCOVER_TARGET", "aws")
    bundle = tmp_path / "rds.pem"
    monkeypatch.setattr(manage, "database_ca", lambda chosen: bundle)
    url = manage.database_url()
    address, query = url.split("?")
    assert address.startswith("postgresql://undercover:")
    assert address.endswith("@127.0.0.1:41234/undercover")
    password = address.removeprefix("postgresql://undercover:").rsplit("@", 1)[0]
    assert unquote(password) == PASSWORD
    assert "sslmode=verify-full" in query
    assert unquote(query.split("sslrootcert=")[1]) == str(bundle)


@pytest.mark.parametrize("mode", ["native", "docker"])
def test_emulator_database_url_uses_the_local_container(mode, monkeypatch, terraform):
    monkeypatch.setattr(manage, "emulator_mode", lambda: mode)
    url = manage.database_url()
    assert "@127.0.0.1:55432/undercover" in url
    assert terraform.calls == []


def test_database_url_without_a_database_says_to_run_up(monkeypatch):
    monkeypatch.setenv("UNDERCOVER_TARGET", "aws")
    monkeypatch.setattr(manage, "terraform", lambda *args, **kwargs: "{}")
    with pytest.raises(manage.InfraError, match=r"manage\.py up"):
        manage.database_url()


def test_aws_database_ca_is_downloaded_once(monkeypatch):
    fetched = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b"RDS CERTIFICATES"

    def urlopen(url, timeout):
        fetched.append(url)
        return Response()

    monkeypatch.setattr(manage.urllib.request, "urlopen", urlopen)
    first = manage.database_ca("aws")
    second = manage.database_ca("aws")
    assert first == second
    assert first.read_bytes() == b"RDS CERTIFICATES"
    assert fetched == [manage.RDS_CA_URL]


def test_status_shows_the_account_and_never_the_password(
    monkeypatch, terraform, emulator_ca, capsys
):
    stub_emulator(monkeypatch, healthy=True)
    manage.status()
    out = capsys.readouterr().out
    assert "Account:  000000000000" in out
    assert "127.0.0.1:41234" in out
    assert "Answers:  yes" in out
    assert PASSWORD not in out
    assert manage.quote(PASSWORD, safe="") not in out


def test_status_when_nothing_runs_says_to_run_up(capsys):
    manage.status()
    assert "manage.py up" in capsys.readouterr().out


def test_status_without_a_database(monkeypatch, emulator_ca, capsys):
    stub_emulator(monkeypatch, healthy=True)
    monkeypatch.setattr(manage, "terraform", lambda *args, **kwargs: "{}")
    manage.status()
    assert "There is no database" in capsys.readouterr().out


def test_down_stops_only_what_up_started(monkeypatch, terraform, emulator_ca):
    stub_emulator(monkeypatch, healthy=True)
    stopped = []

    def docker(*args, env=None):
        stopped.append(args)
        names = "undercover-lambda-app\n" if args[0] == "ps" else ""
        return SimpleNamespace(returncode=0, stdout=names, stderr="")

    monkeypatch.setattr(manage, "docker", docker)
    monkeypatch.setattr(manage, "stop_emulator", stopped.append)
    manage.down()
    assert ("destroy", "-auto-approve", "-var-file=emulator.tfvars") in terraform.calls
    assert stopped == []

    manage.write_started({"emulator": {"pid": 4242}, "postgres": "undercover-postgres"})
    manage.down()
    assert stopped[1:] == [
        ("rm", "-f", "undercover-lambda-app"),
        ("stop", "undercover-postgres"),
        {"pid": 4242},
    ]
    assert stopped[0][0] == "ps"
    assert manage.read_started() == {}


def test_down_with_the_emulator_stopped_forgets_its_state(terraform):
    stale = manage.emulator_state()
    stale.write_text("{}")
    manage.down()
    assert terraform.calls == []
    assert not stale.exists()


def test_terraform_runs_in_the_targets_workspace(monkeypatch):
    seen = {}

    def run(args, env, **kwargs):
        seen.update(args=args, env=env)
        return SimpleNamespace(returncode=0, stdout="done", stderr="")

    monkeypatch.setattr(manage.shutil, "which", lambda name: "/usr/bin/terraform")
    monkeypatch.setattr(manage.subprocess, "run", run)
    monkeypatch.setenv("UNDERCOVER_TARGET", "aws")
    assert manage.terraform("plan", capture=True) == "done"
    assert seen["args"] == ["/usr/bin/terraform", f"-chdir={manage.INFRA}", "plan"]
    assert seen["env"]["TF_WORKSPACE"] == "aws"
    assert seen["env"]["TF_VAR_db_password"] == PASSWORD


def test_terraform_failures_and_absence_are_reported(monkeypatch):
    monkeypatch.setattr(manage.shutil, "which", lambda name: None)
    with pytest.raises(manage.InfraError, match="isn't installed"):
        manage.terraform("plan")
    monkeypatch.setattr(manage.shutil, "which", lambda name: "/usr/bin/terraform")
    monkeypatch.setattr(
        manage.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr="bad"),
    )
    with pytest.raises(manage.InfraError, match="terraform plan failed.\nbad"):
        manage.terraform("plan", capture=True)


def docker_recorder(monkeypatch, version="Docker version 29.1.0", image=True):
    calls = []

    def docker(*args, env=None):
        calls.append(args)
        if args[0] == "--version":
            return SimpleNamespace(returncode=0, stdout=version, stderr="")
        missing = args[:2] == ("image", "inspect") and not image
        return SimpleNamespace(returncode=int(missing), stdout="", stderr="")

    monkeypatch.setattr(manage, "docker", docker)
    monkeypatch.setattr(manage, "wait_for", lambda check, what: None)
    monkeypatch.setattr(manage, "emulator_mode", lambda: "docker")
    return calls


def test_docker_emulator_is_built_once_and_published_on_loopback(monkeypatch):
    calls = docker_recorder(monkeypatch, image=False)
    monkeypatch.setattr(manage.sys, "platform", "darwin")
    assert manage.start_emulator() == {"container": "undercover-emulator"}
    assert calls[1][0] == "build"
    run = calls[-1]
    assert "127.0.0.1:9297:9297" in run
    assert "EMULATOR_TELEMETRY=off" in run
    assert "--user" not in run


@pytest.mark.parametrize(
    ("version", "flag"),
    [
        ("Docker version 29.1.0", "--user"),
        ("podman version 5.8.11", "--userns=keep-id"),
    ],
)
def test_docker_emulator_on_linux_owns_its_files(monkeypatch, version, flag):
    calls = docker_recorder(monkeypatch, version=version)
    monkeypatch.setattr(manage.sys, "platform", "linux")
    manage.start_emulator()
    run = calls[-1]
    assert flag in run
    assert any(arg.endswith(":Z") for arg in run)


def test_native_emulator_runs_with_telemetry_off(monkeypatch):
    started = {}

    def popen(args, **kwargs):
        started["args"] = args
        return SimpleNamespace(pid=99)

    monkeypatch.setattr(manage, "emulator_mode", lambda: "native")
    monkeypatch.setattr(manage.shutil, "which", lambda name: "/usr/bin/aws-emulator")
    monkeypatch.setattr(manage.subprocess, "Popen", popen)
    monkeypatch.setattr(manage, "wait_for", lambda check, what: None)
    assert manage.start_emulator() == {"pid": 99}
    assert started["args"] == ["/usr/bin/aws-emulator", "-p", "9297", "-t", "off"]


def test_stop_emulator(monkeypatch):
    killed = []
    monkeypatch.setattr(manage.os, "kill", lambda pid, sig: killed.append(pid))
    monkeypatch.setattr(manage, "wait_for", lambda check, what: None)
    manage.stop_emulator({"pid": 99})
    assert killed == [99]

    def gone(pid, sig):
        raise ProcessLookupError

    monkeypatch.setattr(manage.os, "kill", gone)
    manage.stop_emulator({"pid": 99})

    calls = docker_recorder(monkeypatch)
    manage.stop_emulator({"container": "undercover-emulator"})
    assert calls == [("stop", "undercover-emulator")]


def test_local_postgres_starts_once_without_the_password_on_its_command_line(
    monkeypatch,
):
    calls = []
    envs = []
    running = {"now": False}

    def docker(*args, env=None):
        calls.append(args)
        envs.append(env)
        if args[:2] == ("network", "inspect"):
            return SimpleNamespace(returncode=1, stdout="", stderr="")
        if args[0] == "container":
            return SimpleNamespace(
                returncode=0, stdout=str(running["now"]).lower(), stderr=""
            )
        running["now"] = True
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(manage, "docker", docker)
    assert manage.start_postgres()
    assert not manage.start_postgres()
    assert ("network", "create", "undercover") in calls
    index = next(i for i, call in enumerate(calls) if call[0] == "run")
    run = calls[index]
    assert "127.0.0.1:55432:5432" in run
    assert run[run.index("--network") :][:2] == ("--network", "undercover")
    assert not any(PASSWORD in arg for arg in run)
    assert envs[index]["POSTGRES_PASSWORD"] == PASSWORD


def test_docker_failures_are_reported(monkeypatch):
    monkeypatch.setattr(manage.shutil, "which", lambda name: None)
    with pytest.raises(manage.InfraError, match="Docker isn't installed"):
        manage.docker("ps")
    monkeypatch.setattr(manage.shutil, "which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr(
        manage.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "no daemon"),
    )
    with pytest.raises(manage.InfraError, match="docker ps failed.\nno daemon"):
        manage.docker_ok("ps")


def test_wait_for_gives_up(monkeypatch):
    monkeypatch.setattr(manage.time, "sleep", lambda seconds: None)
    with pytest.raises(manage.InfraError, match="The database didn't answer"):
        manage.wait_for(lambda: False, "The database", tries=3)
    manage.wait_for(lambda: True, "The database")


def test_database_answers_false_when_unreachable():
    assert not manage.database_answers(
        "postgresql://u:p@127.0.0.1:1/x?connect_timeout=1"
    )


def test_main(monkeypatch, capsys):
    loaded = []
    monkeypatch.setattr(manage, "load_dotenv", lambda *a, **k: loaded.append(a))
    assert manage.main([]) == 2
    assert manage.main(["sideways"]) == 2
    assert loaded == []
    assert manage.main(["status"]) == 0
    monkeypatch.setenv("UNDERCOVER_TARGET", "prod")
    assert manage.main(["status"]) == 1
    assert "emulator or aws" in capsys.readouterr().err


def test_up_writes_database_url_to_env_and_down_takes_it_out(
    monkeypatch, terraform, emulator_ca, capsys
):
    stub_emulator(monkeypatch, healthy=True)
    manage.ENV_FILE.write_text("OPENROUTER_API_KEY=kept\n")
    manage.up()
    env = manage.ENV_FILE.read_text()
    assert "OPENROUTER_API_KEY=kept" in env
    assert f"DATABASE_URL={manage.database_url()}" in env
    manage.up()
    assert manage.ENV_FILE.read_text().count("DATABASE_URL=") == 1
    manage.down()
    assert manage.ENV_FILE.read_text() == "OPENROUTER_API_KEY=kept\n"
    out = capsys.readouterr().out
    assert "Wrote DATABASE_URL to .env" in out
    assert "Took DATABASE_URL out of .env" in out
    assert manage.quote(PASSWORD, safe="") not in out


def test_aws_down_takes_database_url_out_only_after_a_typed_yes(monkeypatch, terraform):
    monkeypatch.setenv("UNDERCOVER_TARGET", "aws")
    monkeypatch.setattr(manage, "account", lambda: REAL_ACCOUNT)
    manage.ENV_FILE.write_text("DATABASE_URL=postgresql://x\n")
    monkeypatch.setattr("builtins.input", lambda prompt: "no")
    with pytest.raises(manage.InfraError):
        manage.down()
    assert "DATABASE_URL" in manage.ENV_FILE.read_text()
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    manage.down()
    assert "DATABASE_URL" not in manage.ENV_FILE.read_text()
