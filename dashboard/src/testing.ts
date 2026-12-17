import { createElement, type ReactNode } from "react";
import { vi } from "vitest";
import type {
  Claim,
  ClaimSummary,
  ConfigVersion,
  Dispatch,
  DispatchClaim,
  Evaluation,
  EvaluationClaim,
  EvaluationDetail,
  RecipeVersion,
  Round,
  RoundProposal,
  Settings,
  SignedInHandler,
} from "./api";
import { SessionProvider } from "./SessionProvider";

export type Routes = Record<string, unknown>;

export function signedInHandler(
  overrides: Partial<SignedInHandler> = {},
): SignedInHandler {
  return {
    handler_id: "HND-01",
    name: "Dana Whitfield",
    role: "Senior Claims Handler",
    email: "dana.whitfield@undercover.example",
    can_approve_over_limit: true,
    ...overrides,
  };
}

export function withSession(
  ui: ReactNode,
  handler: SignedInHandler = signedInHandler(),
) {
  return createElement(SessionProvider, { handler, children: ui });
}

export function stubFetch(routes: Routes) {
  const fetch = vi.fn((path: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${path}`;
    if (!(key in routes)) {
      return Promise.resolve(
        new Response(JSON.stringify({ detail: `No route ${key}` }), {
          status: 404,
        }),
      );
    }
    return Promise.resolve(new Response(JSON.stringify(routes[key])));
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

export function summary(overrides: Partial<ClaimSummary> = {}): ClaimSummary {
  return {
    claim_id: "CLM-1001",
    claim_type: "trip_delay",
    summary: "Flight home canceled",
    submitted_on: "2026-06-24",
    amount_claimed: 420,
    status: "waiting",
    attempts: 0,
    decision: null,
    payout: null,
    ...overrides,
  };
}

export function dispatchClaim(
  overrides: Partial<DispatchClaim> = {},
): DispatchClaim {
  return {
    claim_id: "CLM-1001",
    claim_type: "trip_delay",
    summary: "Flight home canceled",
    status: "waiting",
    attempts: 0,
    decision: null,
    payout: null,
    ...overrides,
  };
}

export function dispatch(overrides: Partial<Dispatch> = {}): Dispatch {
  return {
    run_id: "RUN-1",
    status: "running",
    n: 3,
    model: "openai/gpt-6-luna",
    reasoning_effort: "low",
    started_at: "2026-11-27 10:00:00",
    finished_at: null,
    elapsed: 2.5,
    model_cost: 0.0123,
    work_time: 1.5,
    claims: [],
    summary: null,
    ...overrides,
  };
}

export function claim(overrides: Partial<Claim> = {}): Claim {
  return {
    claim_id: "CLM-1001",
    policy_id: "POL-2001",
    customer_id: "CUS-3001",
    claim_type: "trip_delay",
    submitted_on: "2026-06-24",
    incident_date: "2026-06-18",
    incident_location: "Rome, Italy",
    summary: "Flight home canceled",
    story: "My flight home from Rome was canceled.",
    items: [
      { description: "Airport hotel", category: "accommodation", amount: 245 },
      { description: "Dinner and breakfast", category: "meals", amount: 95 },
    ],
    amount_claimed: 340,
    attempts: 0,
    documents: [
      {
        name: "Hotel receipt",
        type: "receipt",
        content: "One night: $245.00",
      },
    ],
    status: "waiting",
    thread_id: null,
    decision: null,
    steps: [],
    payment: null,
    signoff: null,
    original_claim_id: null,
    evaluation_id: null,
    ...overrides,
  };
}

export function configVersion(
  overrides: Partial<ConfigVersion> = {},
): ConfigVersion {
  return {
    version: 1,
    instructions: "You are the UnderCover Agent.",
    model: "openai/gpt-6-luna",
    reasoning_effort: "low",
    reason: "Initial version",
    proposed_by: "System",
    approved_by: "System",
    created_at: "2026-12-01 10:00:00",
    approved_at: "2026-12-01 10:00:00",
    current: true,
    diff: {
      instructions: [],
      model_before: null,
      model_after: "openai/gpt-6-luna",
      reasoning_effort_before: null,
      reasoning_effort_after: "low",
    },
    held_out_scores: null,
    ...overrides,
  };
}

export function roundProposal(
  overrides: Partial<RoundProposal> = {},
): RoundProposal {
  return {
    kind: "change",
    reason: "Add a clearer rule for delays.",
    instructions: "Old line.\nNew line.",
    model: "openai/gpt-6-luna",
    reasoning_effort: "low",
    recipe: null,
    instructions_diff: ["-Old line.", "+New line."],
    model_before: "openai/gpt-6-luna",
    model_after: "openai/gpt-6-luna",
    reasoning_effort_before: "low",
    reasoning_effort_after: "low",
    ...overrides,
  };
}

export function roundData(overrides: Partial<Round> = {}): Round {
  return {
    round_id: "RND-1",
    status: "open",
    stage: "change_waiting",
    recipe_version: 1,
    recipe: "1. Read results.",
    settings: {
      approval_limit: 1000,
      objectives: { accuracy: 0.6, grade: 1 },
      noise: {
        accuracy: 0.1,
        grade: 0.15,
        cost_per_claim: 0.15,
        seconds_per_claim: 0.15,
      },
      tolerance: {
        accuracy: 0.1,
        grade: 0.15,
        cost_per_claim: 1,
        seconds_per_claim: 0.25,
      },
      spending_limit: 0.5,
      evaluation_concurrency: 25,
    },
    tried_version: null,
    reason: "Improve delays.",
    held_out_before: { accuracy: 0.8, grade: 1.5 },
    held_out_after: null,
    verdict: null,
    why: null,
    cost: 0.02,
    proposal: roundProposal(),
    approvals: [],
    thread_id: "round-1",
    started_by: "Dana Whitfield",
    started_at: "2026-12-05 10:00:00",
    finished_at: null,
    first_evaluations_done: 3,
    first_evaluations_needed: 0,
    first_evaluations_total: 3,
    first_evaluations_remaining: [],
    evaluations_done: 0,
    evaluations_total: 3,
    current_version: 1,
    models_allowed: [
      {
        model: "openai/gpt-6-luna",
        reasoning_efforts: ["none", "low", "medium"],
        input_price: 0.1,
        output_price: 0.5,
      },
    ],
    ...overrides,
  };
}

export function recipeVersion(
  overrides: Partial<RecipeVersion> = {},
): RecipeVersion {
  return {
    version: 1,
    recipe: "1. Call read_results.",
    reason: "Initial recipe",
    proposed_by: "System",
    approved_by: "System",
    created_at: "2026-12-01 10:00:00",
    approved_at: "2026-12-01 10:00:00",
    diff: [],
    ...overrides,
  };
}

export function settingsData(overrides: Partial<Settings> = {}): Settings {
  return {
    approval_limit: 1000,
    objectives: { accuracy: 0.6, grade: 1 },
    noise: {
      accuracy: 0.1,
      grade: 0.15,
      cost_per_claim: 0.15,
      seconds_per_claim: 0.15,
    },
    tolerance: {
      accuracy: 0.1,
      grade: 0.15,
      cost_per_claim: 1,
      seconds_per_claim: 0.25,
    },
    spending_limit: 0.5,
    evaluation_concurrency: 25,
    models: [
      {
        model: "openai/gpt-6-luna",
        reasoning_efforts: ["none", "low", "medium"],
        input_price: 0.1,
        output_price: 0.5,
      },
    ],
    updated: {
      approval_limit: {
        updated_by: "System",
        updated_at: "2026-12-01 10:00:00",
      },
      objectives: {
        updated_by: "System",
        updated_at: "2026-12-01 10:00:00",
      },
      noise: {
        updated_by: "System",
        updated_at: "2026-12-01 10:00:00",
      },
      tolerance: {
        updated_by: "System",
        updated_at: "2026-12-01 10:00:00",
      },
      spending_limit: {
        updated_by: "System",
        updated_at: "2026-12-01 10:00:00",
      },
      evaluation_concurrency: {
        updated_by: "System",
        updated_at: "2026-12-01 10:00:00",
      },
    },
    history: [],
    ...overrides,
  };
}

export function evaluation(overrides: Partial<Evaluation> = {}): Evaluation {
  return {
    evaluation_id: "RUN-1",
    status: "finished",
    set_name: "evaluation",
    n: 3,
    tiny: false,
    model: "openai/gpt-6-luna",
    reasoning_effort: "low",
    started_at: "2026-11-27 10:00:00",
    finished_at: "2026-11-27 10:02:05",
    version: 1,
    judge_cost: 0,
    measures: {
      decision_accuracy: 0.8,
      accuracy: 0.75,
      grade: null,
      cost_of_mistakes: 1652,
      straight_through: 1,
      model_cost_per_claim: 0.03,
      time_per_claim: 7,
      run_time: 125,
    },
    ...overrides,
  };
}

export function evaluationClaim(
  overrides: Partial<EvaluationClaim> = {},
): EvaluationClaim {
  return {
    claim_id: "EVAL-abc-CLM-1007",
    original_claim_id: "CLM-1007",
    status: "decided",
    handler_decision: "approve",
    handler_payout: 50,
    agent_decision: "approve",
    agent_payout: 50,
    agent_reason: "Covered by the wording.",
    cost: 0.01,
    seconds: 1.5,
    right: true,
    mistake_cost: 0,
    grade: null,
    letter: null,
    same_grounds: null,
    same_section: null,
    graded: false,
    judge_cost: 0,
    ...overrides,
  };
}

export function evaluationDetail(
  overrides: Partial<EvaluationDetail> = {},
): EvaluationDetail {
  return {
    ...evaluation(),
    claims: [evaluationClaim()],
    ...overrides,
  };
}
