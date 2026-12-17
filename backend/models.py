"""The shapes the API takes and returns."""

from typing import Any, Literal

from pydantic import BaseModel, Field

Status = Literal["waiting", "in_progress", "awaiting_signoff", "decided"]
DecisionKind = Literal["approve", "decline", "refer"]
StepKind = Literal["tool_call", "tool_result", "message", "reading", "error"]
RunKind = Literal["dispatch", "evaluation"]
RunStatus = Literal["running", "finished", "stopped"]
FinishStatus = Literal["finished", "stopped"]
SetName = Literal["evaluation", "held_out"]
Benefit = Literal[
    "trip_cancellation",
    "trip_interruption",
    "trip_delay",
    "baggage_delay",
    "baggage",
    "passport",
    "emergency_medical",
]
LineKind = Literal[
    "item",
    "electronics",
    "cash",
    "expense",
    "hotel",
    "meals_without_receipts",
]


class PayoutLine(BaseModel):
    description: str
    amount: float
    quantity: int = Field(ge=1)
    kind: LineKind
    nights: int
    hours: float


class PayoutIn(BaseModel):
    policy_id: str
    benefit: Benefit
    lines: list[PayoutLine]
    paid_by_others: float


class CalculationStep(BaseModel):
    step: str
    amount: float


class PayoutResult(BaseModel):
    calculation: list[CalculationStep]
    payout: float
    needs_sign_off: bool


class Item(BaseModel):
    description: str
    category: str
    amount: float


class Document(BaseModel):
    name: str
    type: str
    content: str


class Step(BaseModel):
    kind: StepKind
    text: str
    created_at: str


class Decision(BaseModel):
    decision: DecisionKind
    payout: float
    reason: str
    policy_section: str
    decided_at: str
    needs_sign_off: bool
    approval_limit: float | None = None


class Payment(BaseModel):
    amount: float
    paid_at: str
    handler_id: str | None = None
    handler_name: str | None = None
    signed_off_at: str | None = None


class SignOff(BaseModel):
    handler_id: str
    handler_name: str
    signed_off_at: str


class ClaimSummary(BaseModel):
    claim_id: str
    claim_type: str
    summary: str
    submitted_on: str
    amount_claimed: float
    status: Status
    attempts: int
    decision: DecisionKind | None
    payout: float | None


class Claim(BaseModel):
    claim_id: str
    policy_id: str
    customer_id: str
    claim_type: str
    submitted_on: str
    incident_date: str
    incident_location: str
    summary: str
    story: str
    items: list[Item]
    amount_claimed: float
    documents: list[Document]
    status: Status
    attempts: int
    thread_id: str | None
    decision: Decision | None
    steps: list[Step]
    payment: Payment | None
    signoff: SignOff | None
    original_claim_id: str | None
    evaluation_id: str | None


class Trip(BaseModel):
    destination: str
    departs_on: str
    returns_on: str
    trip_cost: float


class Plan(BaseModel):
    plan: str
    name: str
    trip_cancellation_max: float
    trip_delay_waiting_hours: int
    trip_delay_max: float
    baggage_delay_waiting_hours: int
    baggage_delay_max: float
    baggage_max: float
    per_item_limit: float
    passport_max: float
    emergency_medical_max: float
    deductible: float


class AddOn(BaseModel):
    add_on: str
    name: str
    effect: str
    electronics_per_item_limit: float | None = None


class Policy(BaseModel):
    policy_id: str
    customer_id: str
    plan: str
    add_ons: list[str]
    purchased_on: str
    sold_through: str
    trip: Trip
    travelers: list[str]
    status: str
    plan_details: Plan
    add_on_details: list[AddOn]


class PreviousClaim(BaseModel):
    claim_id: str
    filed_on: str
    incident_date: str
    claim_type: str
    summary: str
    outcome: str
    amount_paid: float


class Handler(BaseModel):
    handler_id: str
    name: str
    role: str
    can_approve_over_limit: bool


class SignedInHandler(Handler):
    email: str


class SignInIn(BaseModel):
    email: str
    password: str


class SignOutOut(BaseModel):
    status: str


class Text(BaseModel):
    text: str


class Section(BaseModel):
    section: str
    title: str


class Instructions(BaseModel):
    claim: str


class Run(BaseModel):
    run_id: str
    kind: RunKind
    n: int
    set_name: SetName | None
    tiny: bool
    model: str
    reasoning_effort: str
    status: RunStatus
    started_at: str
    finished_at: str | None
    version: int | None
    round_id: str | None
    claim_ids: list[str]


class ConfigDiff(BaseModel):
    instructions: list[str]
    model_before: str | None
    model_after: str
    reasoning_effort_before: str | None
    reasoning_effort_after: str


class ConfigVersion(BaseModel):
    version: int
    instructions: str
    model: str
    reasoning_effort: str
    reason: str
    proposed_by: str
    approved_by: str
    created_at: str
    approved_at: str
    current: bool
    diff: ConfigDiff
    held_out_scores: dict[str, float | None] | None


class ClaimConfiguration(BaseModel):
    instructions: str
    model: str
    reasoning_effort: str


class ConfigVersionIn(BaseModel):
    instructions: str
    model: str
    reasoning_effort: str
    reason: str
    proposed_by: str
    approved_by: str
    make_current: bool


class RoundProposal(BaseModel):
    kind: Literal["change", "recipe"]
    reason: str
    instructions: str | None = None
    model: str | None = None
    reasoning_effort: str | None = None
    recipe: str | None = None
    instructions_diff: list[str]
    model_before: str | None = None
    model_after: str | None = None
    reasoning_effort_before: str | None = None
    reasoning_effort_after: str | None = None


class RoundApproval(BaseModel):
    proposal_kind: Literal["change", "recipe"]
    decision: Literal["approve", "reject"]
    handler_id: str
    handler_name: str
    reason: str
    decided_at: str


class ModelOption(BaseModel):
    model: str
    reasoning_efforts: list[str]
    input_price: float
    output_price: float


class Round(BaseModel):
    round_id: str
    status: Literal["open", "finished", "stopped"]
    stage: str
    recipe_version: int
    recipe: str
    settings: dict[str, Any]
    tried_version: int | None
    reason: str | None
    held_out_before: dict[str, float | None] | None
    held_out_after: dict[str, float | None] | None
    verdict: str | None
    why: str | None
    cost: float
    proposal: RoundProposal | None
    approvals: list[RoundApproval]
    thread_id: str
    started_by: str
    started_at: str
    finished_at: str | None
    first_evaluations_done: int
    first_evaluations_needed: int
    first_evaluations_total: int
    first_evaluations_remaining: list[str]
    evaluations_done: int
    evaluations_total: int
    current_version: int
    models_allowed: list[ModelOption]


class RecipeVersion(BaseModel):
    version: int
    recipe: str
    reason: str
    proposed_by: str
    approved_by: str
    created_at: str
    approved_at: str
    diff: list[str]


class StartedRound(BaseModel):
    round_id: str


class RoundServiceStartIn(BaseModel):
    thread_id: str
    started_by: str


class RoundProgressIn(BaseModel):
    stage: str
    first_evaluations_done: int = Field(ge=0)
    evaluations_done: int = Field(ge=0)


class RoundProposalIn(BaseModel):
    proposal_kind: Literal["change", "recipe"]
    proposal: dict[str, Any]
    stage: str


class RoundApprovalIn(BaseModel):
    proposal_kind: Literal["change", "recipe"]
    decision: Literal["approve", "reject"]
    handler_id: str
    handler_name: str
    reason: str


class RoundDecisionIn(BaseModel):
    kind: Literal["change", "recipe"]
    decision: Literal["approve", "reject"]
    reason: str


class RoundVerdictIn(BaseModel):
    tried_version: int
    evaluations_stopped: bool
    unaffordable: bool


class RoundFinishIn(BaseModel):
    status: Literal["finished", "stopped"]


class RoundEvaluationIn(BaseModel):
    version: int
    set_name: SetName


class ImproverCallIn(BaseModel):
    model: str
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    cost: float = Field(ge=0)


class ObjectiveSettings(BaseModel):
    accuracy: float
    grade: float


class RatioSettings(BaseModel):
    accuracy: float
    grade: float
    cost_per_claim: float
    seconds_per_claim: float


class SettingMeta(BaseModel):
    updated_by: str
    updated_at: str


class SettingChange(BaseModel):
    key: str
    old_value: Any
    new_value: Any
    updated_by: str
    updated_at: str


class Settings(BaseModel):
    approval_limit: float
    objectives: ObjectiveSettings
    noise: RatioSettings
    tolerance: RatioSettings
    spending_limit: float
    evaluation_concurrency: int
    models: list[ModelOption]
    updated: dict[str, SettingMeta]
    history: list[SettingChange]


class SettingIn(BaseModel):
    value: Any


class StepIn(BaseModel):
    kind: StepKind
    text: str


class ReleaseIn(BaseModel):
    reason: str


class DecisionIn(BaseModel):
    decision: DecisionKind
    payout: float = Field(ge=0)
    reason: str
    policy_section: str


class PaymentIn(BaseModel):
    amount: float = Field(gt=0)


class RunIn(BaseModel):
    kind: RunKind
    n: int = Field(ge=1, le=25)
    set_name: SetName | None
    tiny: bool
    model: str
    reasoning_effort: str


class DispatchIn(BaseModel):
    n: int = Field(ge=1, le=25)


class StartedRun(BaseModel):
    run_id: str


class DispatchClaim(BaseModel):
    claim_id: str
    claim_type: str
    summary: str
    status: Status
    attempts: int
    decision: DecisionKind | None
    payout: float | None


class AwaitingPayout(BaseModel):
    claim_id: str
    payout: float


class DispatchSummary(BaseModel):
    approved: int
    declined: int
    referred: int
    awaiting_signoff: list[AwaitingPayout]
    left_for_handler: list[str]
    in_progress: list[str]


class Dispatch(BaseModel):
    run_id: str
    status: RunStatus
    n: int
    model: str
    reasoning_effort: str
    started_at: str
    finished_at: str | None
    version: int | None
    elapsed: float
    model_cost: float
    work_time: float
    claims: list[DispatchClaim]
    summary: DispatchSummary | None


class EvaluationIn(BaseModel):
    n: int = Field(ge=1, le=25)
    set_name: SetName
    tiny: bool


class EvaluationMeasures(BaseModel):
    decision_accuracy: float
    accuracy: float
    cost_of_mistakes: float
    straight_through: float
    model_cost_per_claim: float
    time_per_claim: float
    run_time: float
    grade: float | None


class Evaluation(BaseModel):
    evaluation_id: str
    status: RunStatus
    set_name: SetName
    n: int
    tiny: bool
    model: str
    reasoning_effort: str
    started_at: str
    finished_at: str | None
    version: int | None
    judge_cost: float
    measures: EvaluationMeasures


class EvaluationClaim(BaseModel):
    claim_id: str
    original_claim_id: str
    status: Status
    handler_decision: DecisionKind
    handler_payout: float
    agent_decision: DecisionKind | None
    agent_payout: float | None
    agent_reason: str | None
    cost: float
    seconds: float
    right: bool
    mistake_cost: float
    grade: float | None
    letter: str | None
    same_grounds: float | None
    same_section: float | None
    graded: bool
    judge_cost: float


class EvaluationDetail(Evaluation):
    claims: list[EvaluationClaim]


class RunClaimsIn(BaseModel):
    claim_ids: list[str]


class FinishIn(BaseModel):
    status: FinishStatus


class ModelCallIn(BaseModel):
    run_id: str | None
    model: str
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    cost: float = Field(ge=0)


class ModelCall(ModelCallIn):
    claim_id: str
    created_at: str


class WorkTimeIn(BaseModel):
    run_id: str | None
    seconds: float = Field(ge=0)


class WorkTime(WorkTimeIn):
    claim_id: str
    created_at: str
