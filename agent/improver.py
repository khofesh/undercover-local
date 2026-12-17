"""The improver: a LangChain agent that follows a recipe to improve the claim agent."""

import os
import re
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, cast

from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    HumanInTheLoopMiddleware,
    ModelCallLimitMiddleware,
)
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from agent import claim, improver_client, main

DEFAULT_MODEL = "openai/gpt-6-luna"
DEFAULT_EFFORT = "medium"
MODEL_TIMEOUT = 300
MODEL_CALL_LIMIT = 30
CLAIM_ID = re.compile(r"\b(?:CLM|EVAL)-[A-Za-z0-9-]*\d")

SYSTEM_PROMPT = (
    "You improve the configuration of UnderCover's claim agent, an AI agent"
    " that decides travel insurance claims.\n"
    "The claim agent works from its instructions, the contents of the policy"
    " wording and the claims manual, the claim, the customer's policy and the"
    " customer's earlier claims. It has tools to search and read sections of"
    " those documents and to work out a payout. It does not see the handlers'"
    " decisions or the scores.\n"
    "Your goal is a claim agent that is more accurate, closer to the handlers'"
    " reasoning, and no more expensive or slower, without falling below the"
    " business objectives. A change never names a claim.\n"
    "Follow your recipe one step at a time. Use the recipe's tools to read"
    " results, propose a change, run its evaluations and propose an improved"
    " recipe. Finish by proposing an improved recipe.\n"
    "\n# Your recipe\n\n{recipe}\n"
)


@dataclass
class ImproverSetup:
    """What one improver stretch needs: its recipe, round and tools' world."""

    recipe: str
    round_id: str
    control: claim.RoundControl
    models_allowed: dict[str, dict[str, Any]]
    run_round_evaluation: Any


def model_settings() -> tuple[str, str]:
    """Return the improver's model and reasoning effort for this environment."""
    name = os.getenv("MODEL_NAME")
    if name:
        return name, "default"
    return DEFAULT_MODEL, DEFAULT_EFFORT


def improver_model(_control: claim.RoundControl | None = None) -> ChatOpenAI:
    """Return the improver's model, paced and with parallel tool calls off."""
    name, effort = model_settings()
    return ChatOpenAI(
        model=name,
        base_url=main.OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if effort == "default" else effort,
        timeout=MODEL_TIMEOUT,
        max_retries=5,
        rate_limiter=main.RATE_LIMITER,
        model_kwargs={"parallel_tool_calls": False},
    )


class StopMiddleware(AgentMiddleware):
    """Stop before starting another improver model call after a round stops."""

    def __init__(self, control: claim.RoundControl):
        super().__init__()
        self.control = control

    def before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        del state, runtime
        self.control.check()
        return None


class UsageRecorder(BaseCallbackHandler):
    """Record each improver model reply's tokens and cost on its round."""

    def __init__(self, round_id: str, model: str):
        self.round_id = round_id
        self.model = model

    def on_llm_end(self, response: Any, **kwargs: Any) -> None:
        del kwargs
        usage: dict[str, Any] | None = None
        for generation_list in response.generations:
            for generation in generation_list:
                message = getattr(generation, "message", None)
                metadata = getattr(message, "response_metadata", None) or {}
                if metadata.get("token_usage"):
                    usage = metadata["token_usage"]
                    break
            if usage:
                break
        if usage is None:
            usage = (getattr(response, "llm_output", None) or {}).get("token_usage")
        if usage:
            with suppress(Exception):
                improver_client.record_call(self.round_id, self.model, usage)


def validate_change(
    args: dict[str, Any], models_allowed: dict[str, dict[str, Any]]
) -> str | None:
    """Return why a change cannot be proposed, or None when it is allowed."""
    model = str(args.get("model", ""))
    details = models_allowed.get(model)
    if details is None:
        return f"{model} isn't allowed. Choose from the models allowed."
    effort = args.get("reasoning_effort")
    if effort not in details.get("reasoning_efforts", []):
        return f"{model} at {effort} isn't allowed. Choose from the models allowed."
    instructions = str(args.get("instructions", ""))
    reason = str(args.get("reason", ""))
    if not instructions.strip() or not reason.strip():
        return "A change needs complete instructions and a reason."
    if CLAIM_ID.search(instructions):
        return "The instructions must not name a claim. Write a general rule instead."
    return None


def change_when(models_allowed: dict[str, dict[str, Any]]):
    """Build the approval gate's predicate for a valid change proposal."""

    def should_interrupt(request: Any) -> bool:
        return validate_change(request.tool_call["args"], models_allowed) is None

    return should_interrupt


def recipe_when():
    """Build the approval gate's predicate for a complete recipe proposal."""

    def should_interrupt(request: Any) -> bool:
        args = request.tool_call["args"]
        return bool(str(args.get("recipe", "")).strip()) and bool(
            str(args.get("reason", "")).strip()
        )

    return should_interrupt


def make_tools(
    round_id: str,
    control: claim.RoundControl,
    models_allowed: dict[str, dict[str, Any]],
    run_round_evaluation: Any,
) -> list[Any]:
    """Build the lab's four tools, bound to this round and its allowed models."""

    @tool
    def read_results() -> str:
        """Read the current version, scores, mistakes, earlier rounds,
        objectives, budget left and models allowed."""
        control.check()
        return improver_client.read_results(round_id)

    @tool(parse_docstring=True)
    def propose_change(
        instructions: str, model: str, reasoning_effort: str, reason: str
    ) -> str:
        """Propose a new version of the claim agent's configuration.
        A human reviews it before it is saved.

        Args:
            instructions: The claim agent's complete instructions
            model: One of the models allowed
            reasoning_effort: A reasoning level allowed for that model
            reason: Why this change should improve the scores
        """
        control.check()
        error = validate_change(
            {
                "instructions": instructions,
                "model": model,
                "reasoning_effort": reasoning_effort,
                "reason": reason,
            },
            models_allowed,
        )
        if error:
            return error
        try:
            record = improver_client.round_record(round_id)
        except Exception:
            return "The change was saved. Run the evaluation next."
        version = record.get("tried_version")
        if version is not None:
            return f"Saved as version {version}. Run the evaluation next."
        return "The change was saved. Run the evaluation next."

    @tool
    def run_evaluation() -> str:
        """Run the newest version once on the evaluation set and twice on the
        held-out set, then keep it or roll it back."""
        control.check()
        return str(run_round_evaluation(round_id, control))

    @tool(parse_docstring=True)
    def propose_recipe(recipe: str, reason: str) -> str:
        """Propose a new version of your recipe for improving the claim agent.
        A human reviews it before it is saved.

        Args:
            recipe: The complete new recipe
            reason: What this round showed, and why the new recipe should
                lead to better changes
        """
        control.check()
        if not recipe.strip() or not reason.strip():
            return "A recipe proposal needs the complete recipe and a reason."
        return "Saved the new recipe version."

    return [read_results, propose_change, run_evaluation, propose_recipe]


def make_improver(setup: ImproverSetup, checkpointer: Any, model: Any = None) -> Any:
    """Build the improver agent with the human-in-the-loop gates and cap."""
    approval = HumanInTheLoopMiddleware(
        interrupt_on={
            "propose_change": {
                "allowed_decisions": ["approve", "reject"],
                "when": change_when(setup.models_allowed),
            },
            "propose_recipe": {
                "allowed_decisions": ["approve", "reject"],
                "when": recipe_when(),
            },
        }
    )
    limit = ModelCallLimitMiddleware(
        thread_limit=MODEL_CALL_LIMIT, exit_behavior="error"
    )
    return create_agent(
        model=model or improver_model(setup.control),
        tools=make_tools(
            setup.round_id,
            setup.control,
            setup.models_allowed,
            setup.run_round_evaluation,
        ),
        system_prompt=SYSTEM_PROMPT.format(recipe=setup.recipe),
        middleware=cast(
            "Any",
            [StopMiddleware(setup.control), limit, approval],
        ),
        checkpointer=checkpointer,
    )


def usage_recorder(round_id: str, model: Any = None) -> UsageRecorder:
    """Build a callback that records the improver's model usage."""
    name = getattr(model, "model_name", None) or model_settings()[0]
    return UsageRecorder(round_id, str(name))
