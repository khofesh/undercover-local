"""The UnderCover Agent's web service."""

from fastapi import FastAPI

app = FastAPI(title="UnderCover Agent")


@app.get("/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the agent service is running."""
    return {"status": "ok"}
