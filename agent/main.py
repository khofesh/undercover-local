"""The UnderCover Agent's shared parts: the backend client, the model and steps."""

import json
import os
from typing import Any

import httpx
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.rate_limiters import InMemoryRateLimiter
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

BACKEND_URL = "http://localhost:8000"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "openai/gpt-6-luna"
MODEL_TIMEOUT = 120
RATE_LIMITER = InMemoryRateLimiter(requests_per_second=0.3, max_bucket_size=1)
STEP_LENGTH = 400


class BackendError(Exception):
    """The backend refused a call or returned an error status."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def backend() -> httpx.Client:
    """Return a client for the UnderCover backend."""
    return httpx.Client(base_url=BACKEND_URL, timeout=30)


def api(method: str, path: str, body: dict[str, Any] | None = None) -> str:
    """Call the backend for a tool, returning an error to the model as text."""
    with backend() as client:
        response = client.request(method, path, json=body)
    if response.is_error:
        return f"Error {response.status_code}: {response.json()['detail']}"
    return response.text


def call(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    """Call the backend for the runner, raising BackendError on an error."""
    with backend() as client:
        response = client.request(method, path, json=body)
    if response.is_error:
        try:
            detail = str(response.json().get("detail", response.text))
        except ValueError:
            detail = response.text
        raise BackendError(response.status_code, detail)
    return response.json()


def model_settings() -> tuple[str, str]:
    """Return the default model name and reasoning effort for this environment."""
    name = os.getenv("MODEL_NAME")
    return name or DEFAULT_MODEL, "default" if name else "low"


def effective_model(name: str, effort: str | None) -> tuple[str, str]:
    """Apply MODEL_NAME and the default effort rule to a configuration."""
    override = os.getenv("MODEL_NAME")
    if override:
        return override, "default"
    return name, effort or "default"


def configuration(version: int | None = None) -> dict[str, Any]:
    """Fetch the claim agent's configuration for a version, or the current one."""
    path = (
        "/api/config/claim"
        if version is None
        else f"/api/config/versions/{version}/claim"
    )
    return dict(call("GET", path))


def model(config: dict[str, Any] | None = None) -> ChatOpenAI:
    """Return the model for a configuration, paced under OpenRouter's limit."""
    if config is None:
        name, effort = model_settings()
    else:
        name, effort = effective_model(config["model"], config["reasoning_effort"])
    return ChatOpenAI(
        model=name,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if effort == "default" else effort,
        timeout=MODEL_TIMEOUT,
        rate_limiter=RATE_LIMITER,
    )


def steps(message: BaseMessage) -> list[tuple[str, str]]:
    """Describe a message as steps for the dashboard."""
    if isinstance(message, ToolMessage):
        return [("tool_result", f"{message.name}: {message.text[:STEP_LENGTH]}")]
    if isinstance(message, AIMessage) and message.tool_calls:
        return [
            ("tool_call", f"{c['name']}({json.dumps(c['args'])})")
            for c in message.tool_calls
        ]
    return [("message", message.text)] if message.text else []


def record_step(claim_id: str, kind: str, text: str) -> None:
    """Record one step of the agent's work."""
    call("POST", f"/api/claims/{claim_id}/steps", {"kind": kind, "text": text})
