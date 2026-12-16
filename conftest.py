import pytest
from fastapi.testclient import TestClient

from backend.main import app


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    """Give every test fresh databases of its own and no real agent service."""
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "test.db"))
    monkeypatch.setenv("UNDERCOVER_CHECKPOINTS", str(tmp_path / "checkpoints.db"))
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://127.0.0.1:1")


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def no_tracing(monkeypatch):
    """Keep every test's traces out of Langfuse."""
    monkeypatch.setenv("LANGFUSE_TRACING_ENABLED", "false")
