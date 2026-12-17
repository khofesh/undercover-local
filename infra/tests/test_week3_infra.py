from pathlib import Path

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


def test_database_url_comes_from_terraform(terraform, emulator_ca):
    assert "@127.0.0.1:41234/undercover?sslmode=verify-full" in infra.database_url()


def test_needs_aws_stops_a_cell_on_the_emulator_only(monkeypatch):
    with pytest.raises(infra.NeedsAWS, match="The Gateway needs real AWS"):
        infra.needs_aws("The Gateway")
    monkeypatch.setenv("UNDERCOVER_TARGET", "aws")
    infra.needs_aws("The Gateway")
