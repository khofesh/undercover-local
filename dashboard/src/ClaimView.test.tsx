import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Claim } from "./api";
import { ClaimView } from "./ClaimView";
import {
  claim,
  signedInHandler,
  stubFetch,
  withSession,
  type Routes,
} from "./testing";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const POLICY = {
  policy_id: "POL-2001",
  plan: "premium",
  purchased_on: "2026-04-22",
  trip: {
    destination: "Rome, Italy",
    departs_on: "2026-06-10",
    returns_on: "2026-06-18",
    trip_cost: 3100,
  },
  travelers: ["Maya Patel"],
  plan_details: { plan: "premium", name: "UnderCover Premium", deductible: 50 },
  add_on_details: [],
};

const HISTORY = [
  {
    claim_id: "CLM-0412",
    filed_on: "2024-08-19",
    claim_type: "baggage_delay",
    summary: "Checked bag arrived late",
    outcome: "approved",
    amount_paid: 140,
  },
];

const HANDLERS = [
  {
    handler_id: "HND-01",
    name: "Dana Whitfield",
    role: "Senior Claims Handler",
    can_approve_over_limit: true,
  },
];

const APPROVED = {
  decision: "approve" as const,
  payout: 1500,
  reason: "The bag was lost by the carrier.",
  policy_section: "Section 5, Baggage",
  decided_at: "2026-11-01 10:00:00",
};

function routes(record: Claim): Routes {
  return {
    "GET /api/claims/CLM-1001": record,
    "GET /api/policies/POL-2001": POLICY,
    "GET /api/customers/CUS-3001/claims": HISTORY,
    "GET /api/handlers": HANDLERS,
  };
}

it("shows a waiting claim in full and runs the agent", async () => {
  const table = routes(claim());
  table["POST /api/claims/CLM-1001/run"] = { thread_id: "t1" };
  const fetch = stubFetch(table);
  render(<ClaimView claimId="CLM-1001" />);
  expect(
    await screen.findByText("My flight home from Rome was canceled."),
  ).toBeDefined();
  expect(screen.getByText("Airport hotel")).toBeDefined();
  expect(screen.getByText("Hotel receipt")).toBeDefined();
  expect(screen.getByText("$340.00")).toBeDefined();
  expect(await screen.findByText("UnderCover Premium")).toBeDefined();
  expect(screen.getByText(/Checked bag arrived late/)).toBeDefined();
  expect(screen.getByText("No decision yet")).toBeDefined();

  fireEvent.click(screen.getByRole("button", { name: "Run the agent" }));
  await waitFor(() => {
    expect(fetch).toHaveBeenCalledWith(
      "/api/claims/CLM-1001/run",
      expect.objectContaining({ method: "POST" }),
    );
  });
});

it("shows an error when the agent cannot start", async () => {
  stubFetch(routes(claim()));
  render(<ClaimView claimId="CLM-1001" />);
  fireEvent.click(await screen.findByRole("button", { name: "Run the agent" }));
  expect(
    await screen.findByText("Error: No route POST /api/claims/CLM-1001/run"),
  ).toBeDefined();
});

it("shows the agent's steps and polls until it decides", async () => {
  const table = routes(
    claim({
      status: "in_progress",
      steps: [
        {
          kind: "tool_call",
          text: 'get_claim({"claim_id": "CLM-1001"})',
          created_at: "",
        },
      ],
    }),
  );
  stubFetch(table);
  render(<ClaimView claimId="CLM-1001" />);
  expect(
    await screen.findByText("The agent is working on this claim"),
  ).toBeDefined();
  expect(screen.getByText('get_claim({"claim_id": "CLM-1001"})')).toBeDefined();
  expect(screen.queryByRole("button", { name: "Run the agent" })).toBeNull();

  table["GET /api/claims/CLM-1001"] = claim({
    status: "decided",
    decision: { ...APPROVED, payout: 420 },
    payment: { amount: 420, paid_at: "2026-11-01 10:00:01" },
  });
  expect(
    await screen.findByText("The bag was lost by the carrier.", undefined, {
      timeout: 2500,
    }),
  ).toBeDefined();
  expect(screen.getByText("Section 5, Baggage")).toBeDefined();
  expect(screen.getAllByText("$420.00")).toHaveLength(2);
});

it("shows the sections read and the number of attempts", async () => {
  stubFetch(
    routes(
      claim({
        attempts: 2,
        steps: [
          {
            kind: "reading",
            text: "Claims manual: 9. Repeat claims",
            created_at: "",
          },
        ],
      }),
    ),
  );
  render(<ClaimView claimId="CLM-1001" />);
  expect(await screen.findByText("Sections read")).toBeDefined();
  expect(
    within(screen.getByLabelText("Sections read")).getByText(
      "Claims manual: 9. Repeat claims",
    ),
  ).toBeDefined();
  expect(screen.getByLabelText("Attempts").textContent).toBe("2");
});

it("signs off a payout over the limit and keeps polling while the agent pays", async () => {
  const table = routes(
    claim({ status: "awaiting_signoff", decision: APPROVED }),
  );
  const signedOff = claim({
    status: "in_progress",
    decision: APPROVED,
    signoff: {
      handler_id: "HND-01",
      handler_name: "Dana Whitfield",
      signed_off_at: "2026-11-01 10:05:00",
    },
  });
  const paid = claim({
    status: "decided",
    decision: APPROVED,
    payment: { amount: 1500, paid_at: "2026-11-01 10:05:02" },
    signoff: {
      handler_id: "HND-01",
      handler_name: "Dana Whitfield",
      signed_off_at: "2026-11-01 10:05:00",
    },
  });
  table["POST /api/claims/CLM-1001/sign-off"] = signedOff;
  const fetch = stubFetch(table);
  render(withSession(<ClaimView claimId="CLM-1001" />));
  expect(await screen.findByText(/payment is held/)).toBeDefined();
  const button = screen.getByRole("button", { name: "Sign off" });
  expect(button).toBeDefined();
  expect(screen.getByText(/as Dana Whitfield/)).toBeDefined();

  table["GET /api/claims/CLM-1001"] = signedOff;
  fireEvent.click(button);
  expect(
    await screen.findByText(/Signed off by Dana Whitfield on/),
  ).toBeDefined();
  expect(screen.getByText("In progress")).toBeDefined();
  expect(screen.getByText(/The agent is paying the claim/)).toBeDefined();
  expect(fetch).toHaveBeenCalledWith(
    "/api/claims/CLM-1001/sign-off",
    expect.objectContaining({ method: "POST" }),
  );

  table["GET /api/claims/CLM-1001"] = paid;
  const paymentLine = await screen.findByText(
    /signed off by Dana Whitfield on/,
    undefined,
    { timeout: 2500 },
  );
  expect(paymentLine.textContent).toContain(
    "Paid $1,500.00 on 2026-11-01 10:05:02, signed off by Dana Whitfield on 2026-11-01 10:05:00",
  );
});

it("shows a paid claim with the signer and sign-off time", async () => {
  stubFetch(
    routes(
      claim({
        status: "decided",
        decision: APPROVED,
        payment: {
          amount: 1500,
          paid_at: "2026-11-01 10:05:02",
          handler_id: "HND-01",
          handler_name: "Dana Whitfield",
          signed_off_at: "2026-11-01 10:05:00",
        },
        signoff: {
          handler_id: "HND-01",
          handler_name: "Dana Whitfield",
          signed_off_at: "2026-11-01 10:05:00",
        },
      }),
    ),
  );
  render(<ClaimView claimId="CLM-1001" />);
  const paymentLine = await screen.findByText(/signed off by Dana Whitfield/);
  expect(paymentLine.textContent).toBe(
    "Paid $1,500.00 on 2026-11-01 10:05:02, signed off by Dana Whitfield on 2026-11-01 10:05:00",
  );
});

it("shows a sign-off that fails", async () => {
  stubFetch(routes(claim({ status: "awaiting_signoff", decision: APPROVED })));
  render(withSession(<ClaimView claimId="CLM-1001" />));
  fireEvent.click(await screen.findByRole("button", { name: "Sign off" }));
  expect(await screen.findByText(/No route POST/)).toBeDefined();
});

it("explains when a handler cannot sign off a held payout", async () => {
  stubFetch(routes(claim({ status: "awaiting_signoff", decision: APPROVED })));
  render(
    withSession(
      <ClaimView claimId="CLM-1001" />,
      signedInHandler({
        handler_id: "HND-02",
        name: "Marcus Oyelaran",
        role: "Claims Handler",
        email: "marcus.oyelaran@undercover.example",
        can_approve_over_limit: false,
      }),
    ),
  );
  expect(
    await screen.findByText(
      /Marcus Oyelaran cannot sign off payouts over the limit/,
    ),
  ).toBeDefined();
  expect(screen.queryByRole("button", { name: "Sign off" })).toBeNull();
});

it("shows a declined claim and an error step", async () => {
  stubFetch(
    routes(
      claim({
        status: "decided",
        decision: { ...APPROVED, decision: "decline", payout: 0 },
        steps: [{ kind: "error", text: "Something failed", created_at: "" }],
      }),
    ),
  );
  render(<ClaimView claimId="CLM-1001" />);
  expect(await screen.findByText("Declined")).toBeDefined();
  expect(screen.getByText("Something failed")).toBeDefined();
  expect(screen.queryByText(/Paid/)).toBeNull();
});

it("keeps watching an approved claim until it is paid", async () => {
  const approved = { ...APPROVED, payout: 300 };
  const table = routes(claim({ status: "decided", decision: approved }));
  stubFetch(table);
  render(<ClaimView claimId="CLM-1001" />);
  expect(await screen.findByText("Not paid yet")).toBeDefined();
  table["GET /api/claims/CLM-1001"] = claim({
    status: "decided",
    decision: approved,
    payment: { amount: 300, paid_at: "2026-11-01 10:00:01" },
  });
  expect(
    await screen.findByText("2026-11-01 10:00:01", undefined, {
      timeout: 2500,
    }),
  ).toBeDefined();
});

it("shows an error for an unknown claim", async () => {
  stubFetch({});
  render(<ClaimView claimId="CLM-1001" />);
  expect(await screen.findByText(/No route GET/)).toBeDefined();
});

it("shows a held evaluation copy without sign-off or run controls", async () => {
  const copy = claim({
    claim_id: "EVAL-abc-CLM-1001",
    status: "awaiting_signoff",
    decision: APPROVED,
    original_claim_id: "CLM-1001",
    evaluation_id: "RUN-2",
  });
  stubFetch({
    "GET /api/claims/EVAL-abc-CLM-1001": copy,
    "GET /api/policies/POL-2001": POLICY,
    "GET /api/customers/CUS-3001/claims": HISTORY,
    "GET /api/handlers": HANDLERS,
  });
  render(<ClaimView claimId="EVAL-abc-CLM-1001" />);
  expect(await screen.findByText(/Evaluation copy of/)).toBeDefined();
  expect(screen.getByText("CLM-1001")).toBeDefined();
  const link = screen.getByRole("link", { name: "View evaluation" });
  expect(link.getAttribute("href")).toBe("#/scoreboard/RUN-2");
  expect(screen.queryByRole("button", { name: "Sign off" })).toBeNull();
  expect(screen.queryByLabelText("Handler")).toBeNull();
  expect(screen.queryByRole("button", { name: "Run the agent" })).toBeNull();
  expect(
    screen.getByText(/counts as finished for the evaluation/),
  ).toBeDefined();
});

it("shows no run control for a waiting evaluation copy", async () => {
  const copy = claim({
    claim_id: "EVAL-abc-CLM-1001",
    original_claim_id: "CLM-1001",
    evaluation_id: "RUN-2",
  });
  stubFetch({
    "GET /api/claims/EVAL-abc-CLM-1001": copy,
    "GET /api/policies/POL-2001": POLICY,
    "GET /api/customers/CUS-3001/claims": HISTORY,
  });
  render(<ClaimView claimId="EVAL-abc-CLM-1001" />);
  expect(await screen.findByText(/Evaluation copy of/)).toBeDefined();
  expect(screen.queryByRole("button", { name: "Run the agent" })).toBeNull();
});
