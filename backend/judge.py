"""The judge: the only module that calls OpenRouter's Decisions endpoint for Jev."""

import json
import os
import sqlite3
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from openrouter import OpenRouter, components
from openrouter.utils.retries import BackoffStrategy, RetryConfig

JEV = "typesafe/jev-1.13"
SERVER_URL = os.getenv("OPENROUTER_JUDGE_URL", "https://openrouter.ai")
TIMEOUT_MS = 10_000
NO_RETRIES = RetryConfig(
    strategy="none",
    backoff=BackoffStrategy(0, 0, 1, 0),
    retry_connection_errors=False,
)

RUBRIC = {
    "F": (
        "different grounds from the handler's reason, or it contradicts the"
        " handler's reason"
    ),
    "C": (
        "partly the same as the handler's reason: one of the handler's grounds"
        " or the section is missing, or it adds a ground the handler did not give"
    ),
    "B": (
        "the same grounds and the same section of the policy wording as the"
        " handler's reason"
    ),
    "A": (
        "the same grounds and section as the handler's reason, and clearly"
        " better expressed: clearer for the customer, with the section and the"
        " figures, shorter, and no jargon"
    ),
}
GRADES = list(RUBRIC)

JUDGE_QUESTIONS = {
    "grade": {
        "type": "score",
        "instructions": (
            "An expert claims handler decided a travel insurance claim and gave"
            " `handler.reason`, resting on `handler.reference`. Grade how well"
            " `agent.rationale` explains the same decision."
        ),
        "criteria": [f"{letter}: {text}" for letter, text in RUBRIC.items()],
    },
    "same_grounds": {
        "type": "noul",
        "instructions": (
            "`agent.rationale` gives the same main grounds for the decision as"
            " `handler.reason`"
        ),
    },
    "same_section": {
        "type": "noul",
        "instructions": (
            "`agent.rationale` refers to the same section of the policy wording"
            " as `handler.reference`"
        ),
    },
}


def available() -> bool:
    """Say whether a judge call has the key it needs."""
    return bool(os.getenv("OPENROUTER_API_KEY"))


def state_for(
    agent_decision: str,
    agent_reason: str,
    agent_section: str,
    handler: dict[str, Any],
) -> dict[str, Any]:
    """Build the judge's state: the handler's answer beside the agent's."""
    return {
        "handler": {
            "decision": handler["decision"],
            "reason": handler["reason"],
            "reference": handler["reference"],
        },
        "agent": {
            "decision": agent_decision,
            "reason": agent_reason,
            "section": agent_section,
            "rationale": f"{agent_reason} ({agent_section})",
        },
    }


def result_of(response: Any) -> dict[str, Any] | None:
    """Read Jev's answers into our grade record."""
    grade_answer = response.answers["grade"]
    grounds_answer = response.answers["same_grounds"]
    section_answer = response.answers["same_section"]
    if not isinstance(grade_answer, components.DecisionsScoreAnswer):
        return None
    if not isinstance(grounds_answer, components.DecisionsNoulAnswer):
        return None
    if not isinstance(section_answer, components.DecisionsNoulAnswer):
        return None
    probabilities = grade_answer.probabilities or {}
    if not probabilities:
        return None
    most_likely = max(probabilities, key=lambda key: probabilities[key])
    return {
        "grade": float(grade_answer.score),
        "letter": GRADES[int(most_likely)],
        "same_grounds": float(grounds_answer.noul),
        "same_section": float(section_answer.noul),
        "judge_cost": float(response.usage.cost or 0.0),
        "probabilities": probabilities,
    }


def grade(
    agent_decision: str,
    agent_reason: str,
    agent_section: str,
    handler: dict[str, Any],
) -> dict[str, Any] | None:
    """Ask Jev to grade one rationale, returning None when it could not grade."""
    if not available():
        return None
    try:
        with OpenRouter(
            api_key=os.environ["OPENROUTER_API_KEY"],
            timeout_ms=TIMEOUT_MS,
            retry_config=NO_RETRIES,
        ) as client:
            response = client.alpha.decisions.create(
                model=JEV,
                state=state_for(agent_decision, agent_reason, agent_section, handler),
                questions=JUDGE_QUESTIONS,
                server_url=SERVER_URL,
                timeout_ms=TIMEOUT_MS,
                retries=NO_RETRIES,
            )
        return result_of(response)
    except Exception:
        return None


def ungraded() -> dict[str, Any]:
    """Return the record for a claim the judge could not grade."""
    return {
        "grade": None,
        "letter": None,
        "same_grounds": None,
        "same_section": None,
        "graded": False,
        "judge_cost": 0.0,
        "probabilities": None,
    }


def grade_row(row: sqlite3.Row, skip_judge: bool) -> dict[str, Any]:
    """Grade one evaluation copy's answer or record that it was not graded."""
    if row["agent_decision"] is None:
        return {
            "grade": 0.0,
            "letter": "F",
            "same_grounds": 0.0,
            "same_section": 0.0,
            "graded": True,
            "judge_cost": 0.0,
            "probabilities": None,
        }
    if skip_judge:
        return ungraded()
    result = grade(
        row["agent_decision"],
        row["agent_reason"] or "",
        row["agent_section"] or "",
        {
            "decision": row["handler_decision"],
            "reason": row["handler_reason"],
            "reference": row["handler_reference"],
        },
    )
    if result is None:
        return ungraded()
    return {
        "grade": result["grade"],
        "letter": result["letter"],
        "same_grounds": result["same_grounds"],
        "same_section": result["same_section"],
        "graded": True,
        "judge_cost": result["judge_cost"],
        "probabilities": json.dumps(result["probabilities"]),
    }


def grade_rows(
    rows: Sequence[sqlite3.Row], skip_judge: bool
) -> dict[str, dict[str, Any]]:
    """Grade an evaluation's claims in parallel."""
    if not rows:
        return {}
    with ThreadPoolExecutor(max_workers=min(25, len(rows))) as pool:
        graded = list(pool.map(lambda row: grade_row(row, skip_judge), rows))
    return {row["claim_id"]: result for row, result in zip(rows, graded, strict=True)}
