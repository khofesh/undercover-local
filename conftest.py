import pytest
from fastapi.testclient import TestClient

from backend.main import app


HANDLER_PASSWORD = "test-handler-password"
DANA = "dana.whitfield@undercover.example"
MARCUS = "marcus.oyelaran@undercover.example"


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    """Give every test fresh databases of its own and no real agent service."""
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "test.db"))
    monkeypatch.setenv("UNDERCOVER_CHECKPOINTS", str(tmp_path / "checkpoints.db"))
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://127.0.0.1:1")
    monkeypatch.setenv("HANDLER_PASSWORD", HANDLER_PASSWORD)


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def sign_in(client):
    """Sign the test client in as a handler."""

    def sign_in_as(email: str = DANA, password: str = HANDLER_PASSWORD):
        response = client.post(
            "/api/sign-in", json={"email": email, "password": password}
        )
        assert response.status_code == 200, response.text
        return response.json()

    return sign_in_as


@pytest.fixture(autouse=True)
def no_tracing(monkeypatch):
    """Keep every test's traces out of Langfuse and models off the real APIs."""
    monkeypatch.setenv("LANGFUSE_TRACING_ENABLED", "false")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("MODEL_NAME", raising=False)
