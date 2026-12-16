import pytest
from fastapi.testclient import TestClient

from backend.main import app


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    """Give every test a fresh database of its own."""
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "test.db"))


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def no_tracing(monkeypatch):
    """Keep every test's traces out of Langfuse."""
    monkeypatch.setenv("LANGFUSE_TRACING_ENABLED", "false")
