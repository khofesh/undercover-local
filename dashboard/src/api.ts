export type Status = "waiting" | "in_progress" | "awaiting_signoff" | "decided";
export type DecisionKind = "approve" | "decline" | "refer";
export type StepKind =
  "tool_call" | "tool_result" | "message" | "reading" | "error";
export type RunStatus = "running" | "finished" | "stopped";
export type SetName = "evaluation" | "held_out";

export interface ClaimSummary {
  claim_id: string;
  claim_type: string;
  summary: string;
  submitted_on: string;
  amount_claimed: number;
  status: Status;
  attempts: number;
  decision: DecisionKind | null;
  payout: number | null;
}

export interface Item {
  description: string;
  category: string;
  amount: number;
}

export interface ClaimDocument {
  name: string;
  type: string;
  content: string;
}

export interface Step {
  kind: StepKind;
  text: string;
  created_at: string;
}

export interface Decision {
  decision: DecisionKind;
  payout: number;
  reason: string;
  policy_section: string;
  decided_at: string;
}

export interface Payment {
  amount: number;
  paid_at: string;
  handler_id?: string | null;
  handler_name?: string | null;
  signed_off_at?: string | null;
}

export interface SignOff {
  handler_id: string;
  handler_name: string;
  signed_off_at: string;
}

export interface Claim {
  claim_id: string;
  policy_id: string;
  customer_id: string;
  claim_type: string;
  submitted_on: string;
  incident_date: string;
  incident_location: string;
  summary: string;
  story: string;
  items: Item[];
  amount_claimed: number;
  documents: ClaimDocument[];
  status: Status;
  attempts: number;
  thread_id: string | null;
  decision: Decision | null;
  steps: Step[];
  payment: Payment | null;
  signoff: SignOff | null;
  original_claim_id: string | null;
  evaluation_id: string | null;
}

export interface DispatchClaim {
  claim_id: string;
  claim_type: string;
  summary: string;
  status: Status;
  attempts: number;
  decision: DecisionKind | null;
  payout: number | null;
}

export interface AwaitingPayout {
  claim_id: string;
  payout: number;
}

export interface DispatchSummary {
  approved: number;
  declined: number;
  referred: number;
  awaiting_signoff: AwaitingPayout[];
  left_for_handler: string[];
  in_progress: string[];
}

export interface Dispatch {
  run_id: string;
  status: RunStatus;
  n: number;
  model: string;
  reasoning_effort: string;
  started_at: string;
  finished_at: string | null;
  elapsed: number;
  model_cost: number;
  work_time: number;
  claims: DispatchClaim[];
  summary: DispatchSummary | null;
}

export interface EvaluationMeasures {
  decision_accuracy: number;
  accuracy: number;
  grade: number | null;
  cost_of_mistakes: number;
  straight_through: number;
  model_cost_per_claim: number;
  time_per_claim: number;
  run_time: number;
}

export interface Evaluation {
  evaluation_id: string;
  status: RunStatus;
  set_name: SetName;
  n: number;
  tiny: boolean;
  model: string;
  reasoning_effort: string;
  started_at: string;
  finished_at: string | null;
  version: number | null;
  judge_cost: number;
  measures: EvaluationMeasures;
}

export interface EvaluationClaim {
  claim_id: string;
  original_claim_id: string;
  status: Status;
  handler_decision: DecisionKind;
  handler_payout: number;
  agent_decision: DecisionKind | null;
  agent_payout: number | null;
  agent_reason: string | null;
  cost: number;
  seconds: number;
  right: boolean;
  mistake_cost: number;
  grade: number | null;
  letter: string | null;
  same_grounds: number | null;
  same_section: number | null;
  graded: boolean;
  judge_cost: number;
}

export interface EvaluationDetail extends Evaluation {
  claims: EvaluationClaim[];
}

export interface Instructions {
  claim: string;
}

export interface Plan {
  plan: string;
  name: string;
  deductible: number;
}

export interface AddOn {
  add_on: string;
  name: string;
}

export interface Policy {
  policy_id: string;
  plan: string;
  purchased_on: string;
  trip: {
    destination: string;
    departs_on: string;
    returns_on: string;
    trip_cost: number;
  };
  travelers: string[];
  plan_details: Plan;
  add_on_details: AddOn[];
}

export interface PreviousClaim {
  claim_id: string;
  filed_on: string;
  claim_type: string;
  summary: string;
  outcome: string;
  amount_paid: number;
}

export interface Handler {
  handler_id: string;
  name: string;
  role: string;
  can_approve_over_limit: boolean;
}

export interface SignedInHandler extends Handler {
  email: string;
}

export interface ConfigDiff {
  instructions: string[];
  model_before: string | null;
  model_after: string;
  reasoning_effort_before: string | null;
  reasoning_effort_after: string;
}

export interface ConfigVersion {
  version: number;
  instructions: string;
  model: string;
  reasoning_effort: string;
  reason: string;
  proposed_by: string;
  approved_by: string;
  created_at: string;
  approved_at: string;
  current: boolean;
  diff: ConfigDiff;
  held_out_scores: Record<string, number | null> | null;
}

export interface ModelOption {
  model: string;
  reasoning_efforts: string[];
  input_price: number;
  output_price: number;
}

export interface ObjectiveSettings {
  accuracy: number;
  grade: number;
}

export interface RatioSettings {
  accuracy: number;
  grade: number;
  cost_per_claim: number;
  seconds_per_claim: number;
}

export interface SettingMeta {
  updated_by: string;
  updated_at: string;
}

export interface SettingChange {
  key: string;
  old_value: unknown;
  new_value: unknown;
  updated_by: string;
  updated_at: string;
}

export interface Settings {
  approval_limit: number;
  objectives: ObjectiveSettings;
  noise: RatioSettings;
  tolerance: RatioSettings;
  spending_limit: number;
  evaluation_concurrency: number;
  models: ModelOption[];
  updated: Record<string, SettingMeta>;
  history: SettingChange[];
}

export type RoundStatus = "open" | "finished" | "stopped";
export type ProposalKind = "change" | "recipe";
export type ProposalDecision = "approve" | "reject";

export interface RoundProposal {
  kind: ProposalKind;
  reason: string;
  instructions: string | null;
  model: string | null;
  reasoning_effort: string | null;
  recipe: string | null;
  instructions_diff: string[];
  model_before: string | null;
  model_after: string | null;
  reasoning_effort_before: string | null;
  reasoning_effort_after: string | null;
}

export interface RoundApproval {
  proposal_kind: ProposalKind;
  decision: ProposalDecision;
  handler_id: string;
  handler_name: string;
  reason: string;
  decided_at: string;
}

export interface RoundSettings {
  approval_limit: number;
  objectives: ObjectiveSettings;
  noise: RatioSettings;
  tolerance: RatioSettings;
  spending_limit: number;
  evaluation_concurrency: number;
}

export interface Round {
  round_id: string;
  status: RoundStatus;
  stage: string;
  recipe_version: number;
  recipe: string;
  settings: RoundSettings;
  tried_version: number | null;
  reason: string | null;
  held_out_before: Record<string, number | null> | null;
  held_out_after: Record<string, number | null> | null;
  verdict: string | null;
  why: string | null;
  cost: number;
  proposal: RoundProposal | null;
  approvals: RoundApproval[];
  thread_id: string;
  started_by: string;
  started_at: string;
  finished_at: string | null;
  first_evaluations_done: number;
  first_evaluations_needed: number;
  first_evaluations_total: number;
  first_evaluations_remaining: string[];
  evaluations_done: number;
  evaluations_total: number;
  current_version: number;
  models_allowed: ModelOption[];
}

export interface RecipeVersion {
  version: number;
  recipe: string;
  reason: string;
  proposed_by: string;
  approved_by: string;
  created_at: string;
  approved_at: string;
  diff: string[];
}

async function parse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = (await response.json()) as { detail?: string };
    throw new Error(
      body.detail ?? `Request failed: ${String(response.status)}`,
    );
  }
  return (await response.json()) as T;
}

async function session(): Promise<SignedInHandler | null> {
  const response = await fetch("/api/session");
  if (response.status === 401) return null;
  return parse<SignedInHandler>(response);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  return parse<T>(await fetch(path, init));
}

async function requestIfFound<T>(path: string): Promise<T | null> {
  const response = await fetch(path);
  return response.status === 404 ? null : parse<T>(response);
}

function post<T>(path: string, body?: object): Promise<T> {
  return request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
}

export const api = {
  getSession: session,
  signIn: (email: string, password: string) =>
    post<SignedInHandler>("/api/sign-in", { email, password }),
  signOut: () => post<{ status: string }>("/api/sign-out"),
  listClaims: () => request<ClaimSummary[]>("/api/claims"),
  getClaim: (id: string) => request<Claim>(`/api/claims/${id}`),
  getPolicy: (id: string) => request<Policy>(`/api/policies/${id}`),
  getClaimHistory: (id: string) =>
    request<PreviousClaim[]>(`/api/customers/${id}/claims`),
  getCurrentDispatch: () => requestIfFound<Dispatch>("/api/dispatches/current"),
  startDispatch: (n: number) =>
    post<{ run_id: string }>("/api/dispatches", { n }),
  listEvaluations: () => request<Evaluation[]>("/api/evaluations"),
  getEvaluation: (id: string) =>
    request<EvaluationDetail>(`/api/evaluations/${id}`),
  startEvaluation: (n: number, setName: SetName, tiny: boolean) =>
    post<{ run_id: string }>("/api/evaluations", {
      n,
      set_name: setName,
      tiny,
    }),
  listConfigVersions: () => request<ConfigVersion[]>("/api/config/versions"),
  getCurrentConfig: () => request<ConfigVersion>("/api/config/current"),
  getSettings: () => request<Settings>("/api/settings"),
  updateSetting: (key: string, value: unknown) =>
    post<Settings>(`/api/settings/${key}`, { value }),
  listRounds: () => request<Round[]>("/api/rounds"),
  startRound: () => post<{ round_id: string }>("/api/rounds"),
  stopRound: (id: string) => post<Round>(`/api/rounds/${id}/stop`),
  decideProposal: (
    id: string,
    kind: ProposalKind,
    decision: ProposalDecision,
    reason: string,
  ) =>
    post<{ round_id: string }>(`/api/rounds/${id}/decisions`, {
      kind,
      decision,
      reason,
    }),
  listRecipes: () => request<RecipeVersion[]>("/api/recipes"),
  listHandlers: () => request<Handler[]>("/api/handlers"),
  runAgent: (id: string) =>
    post<{ thread_id: string }>(`/api/claims/${id}/run`),
  signOff: (id: string) => post<Claim>(`/api/claims/${id}/sign-off`),
};
