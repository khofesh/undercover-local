from pathlib import Path

import pytest

from infra import manage

PASSWORD = "a-test-password-that-is-long/with@odd:chars"  # noqa: S105


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """A home folder and run folder of the test's own, and no real AWS settings."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(manage, "RUN", tmp_path / "run")
    monkeypatch.setattr(manage, "STARTED", tmp_path / "run" / "started.json")
    monkeypatch.setattr(manage, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(manage, "emulator_state", lambda: tmp_path / "emulator.tfstate")
    for name in [
        *manage.CREDENTIAL_VARIABLES,
        "AWS_ENDPOINT_URL",
    ]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("UNDERCOVER_EMULATOR", "native")
    monkeypatch.delenv("UNDERCOVER_TARGET", raising=False)
    monkeypatch.setenv("DB_PASSWORD", PASSWORD)


@pytest.fixture
def emulator_ca():
    """A stand-in for the certificate a running emulator writes."""
    home = manage.emulator_home()
    home.mkdir(parents=True)
    ca = home / "ca.pem"
    ca.write_text("-----BEGIN CERTIFICATE-----\nEMULATOR\n-----END CERTIFICATE-----\n")
    return ca


class Terraform:
    """Records Terraform's commands instead of running them."""

    def __init__(self, outputs=None):
        self.calls: list[tuple[str, ...]] = []
        self.outputs = outputs or {}

    def __call__(self, *args, capture=False):
        self.calls.append(args)
        if args[0] == "output":
            return manage.json.dumps({k: {"value": v} for k, v in self.outputs.items()})
        return ""

    def commands(self):
        return [call[0] for call in self.calls]


OUTPUTS = {
    "host": "127.0.0.1",
    "port": 41234,
    "database": "undercover",
    "username": "undercover",
}


@pytest.fixture
def terraform(monkeypatch):
    fake = Terraform(OUTPUTS)
    monkeypatch.setattr(manage, "terraform", fake)
    return fake
