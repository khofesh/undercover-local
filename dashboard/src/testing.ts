import { vi } from "vitest";
import type { Claim, ClaimSummary, Dispatch, DispatchClaim } from "./api";

export type Routes = Record<string, unknown>;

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
    ...overrides,
  };
}
