import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { EvaluationView } from "./EvaluationView";
import { Scoreboard } from "./Scoreboard";
import {
  evaluation,
  evaluationClaim,
  evaluationDetail,
  stubFetch,
} from "./testing";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("starts an evaluation with N, set and tiny", async () => {
  const fetch = stubFetch({
    "GET /api/evaluations": [],
    "POST /api/evaluations": { run_id: "RUN-1" },
  });
  render(<Scoreboard />);
  const n = await screen.findByLabelText("Claim agents at once");
  expect((n as HTMLSelectElement).value).toBe("3");
  fireEvent.change(n, { target: { value: "7" } });
  fireEvent.change(screen.getByLabelText("Evaluation set"), {
    target: { value: "held_out" },
  });
  fireEvent.change(screen.getByLabelText("Claims to work"), {
    target: { value: "tiny" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Start evaluation" }));
  await waitFor(() => {
    expect(fetch).toHaveBeenCalledWith(
      "/api/evaluations",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          n: 7,
          set_name: "held_out",
          tiny: true,
        }),
      }),
    );
  });
});

it("shows the service-unavailable and refusal messages", async () => {
  const messages = [
    { status: 503, detail: "The agent service is not running." },
    { status: 409, detail: "A dispatch or evaluation is already running." },
  ];
  for (const reply of messages) {
    const fetch = stubFetch({ "GET /api/evaluations": [] });
    fetch.mockImplementation((path: string, init?: RequestInit) => {
      if (path === "/api/evaluations" && init?.method === "POST") {
        return Promise.resolve(
          new Response(JSON.stringify({ detail: reply.detail }), {
            status: reply.status,
          }),
        );
      }
      if (path === "/api/evaluations") {
        return Promise.resolve(new Response(JSON.stringify([])));
      }
      return Promise.resolve(
        new Response(JSON.stringify({ detail: `No route ${path}` }), {
          status: 404,
        }),
      );
    });
    render(<Scoreboard />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Start evaluation" }),
    );
    expect(await screen.findByText(new RegExp(reply.detail))).toBeDefined();
    cleanup();
    vi.unstubAllGlobals();
  }
});

it("lists evaluations newest first with every measure formatted", async () => {
  stubFetch({
    "GET /api/evaluations": [
      evaluation({
        evaluation_id: "RUN-2",
        status: "finished",
        set_name: "held_out",
        tiny: true,
        n: 5,
        model: "openrouter/free",
        reasoning_effort: "none",
        measures: {
          decision_accuracy: 0.8,
          accuracy: 0.75,
          grade: 1.6,
          cost_of_mistakes: 1652,
          straight_through: 1,
          model_cost_per_claim: 0.03,
          time_per_claim: 7,
          run_time: 125,
        },
      }),
      evaluation({
        evaluation_id: "RUN-1",
        status: "running",
        measures: {
          decision_accuracy: 0.2,
          accuracy: 0.2,
          grade: null,
          cost_of_mistakes: 200,
          straight_through: 0,
          model_cost_per_claim: 0,
          time_per_claim: 0,
          run_time: 3700,
        },
      }),
    ],
  });
  render(<Scoreboard />);
  const first = await screen.findByRole("link", { name: "RUN-2" });
  expect(first.getAttribute("href")).toBe("#/scoreboard/RUN-2");
  const row = first.closest("tr");
  if (!row) throw new Error("no row");
  expect(within(row).getByText("Finished")).toBeDefined();
  expect(within(row).getByText("Held-out (tiny)")).toBeDefined();
  expect(within(row).getByText("5")).toBeDefined();
  expect(within(row).getByText("openrouter/free")).toBeDefined();
  expect(within(row).getByText("none")).toBeDefined();
  expect(within(row).getByText("80.0%")).toBeDefined();
  expect(within(row).getByText("75.0%")).toBeDefined();
  expect(within(row).getByText("1.60")).toBeDefined();
  expect(within(row).getByText("$1,652.00")).toBeDefined();
  expect(within(row).getByText("100.0%")).toBeDefined();
  expect(within(row).getByText("$0.03")).toBeDefined();
  expect(within(row).getByText("7.0s")).toBeDefined();
  expect(within(row).getByText("2m 5s")).toBeDefined();

  const second = screen.getByRole("link", { name: "RUN-1" }).closest("tr");
  if (!second) throw new Error("no second row");
  expect(within(second).getByText("Running")).toBeDefined();
  expect(within(second).getByText("Not graded")).toBeDefined();
  expect(within(second).getByText("1h 1m")).toBeDefined();
  const table = screen.getByRole("table");
  const rows = within(table).getAllByRole("row");
  expect(within(rows[1]).getByRole("link", { name: "RUN-2" })).toBeDefined();
  expect(within(rows[2]).getByRole("link", { name: "RUN-1" })).toBeDefined();
});

it("shows an evaluation's claims with misses marked and linked", async () => {
  stubFetch({
    "GET /api/evaluations/RUN-2": evaluationDetail({
      evaluation_id: "RUN-2",
      claims: [
        evaluationClaim({
          claim_id: "EVAL-abc-CLM-1007",
          original_claim_id: "CLM-1007",
          graded: true,
          grade: 2.0,
          letter: "B",
          same_grounds: 0.9,
          same_section: 0.2,
          judge_cost: 0.0005,
        }),
        evaluationClaim({
          claim_id: "EVAL-abc-CLM-1015",
          original_claim_id: "CLM-1015",
          handler_decision: "decline",
          handler_payout: 0,
          agent_decision: "approve",
          agent_payout: 100,
          agent_reason: "Wrongly approved.",
          cost: 0.02,
          seconds: 2,
          right: false,
          mistake_cost: 100,
          graded: false,
        }),
      ],
    }),
  });
  render(<EvaluationView evaluationId="RUN-2" />);
  expect(
    await screen.findByRole("heading", { name: "Evaluation" }),
  ).toBeDefined();
  expect(
    screen
      .getByRole("link", { name: "Back to the scoreboard" })
      .getAttribute("href"),
  ).toBe("#/scoreboard");
  const good = screen.getByRole("link", { name: "EVAL-abc-CLM-1007" });
  expect(good.getAttribute("href")).toBe("#/claims/EVAL-abc-CLM-1007");
  const goodRow = good.closest("tr");
  if (!goodRow) throw new Error("no row");
  expect(within(goodRow).getByText("Right")).toBeDefined();
  expect(within(goodRow).getAllByText("$50.00")).toHaveLength(2);
  expect(within(goodRow).getByText("$0.01")).toBeDefined();
  expect(within(goodRow).getByText("1.5s")).toBeDefined();
  expect(within(goodRow).getByText("B")).toBeDefined();
  expect(within(goodRow).getByText("2.00")).toBeDefined();
  expect(within(goodRow).getByText("Yes")).toBeDefined();
  expect(within(goodRow).getByText("No")).toBeDefined();

  const miss = screen.getByRole("link", { name: "EVAL-abc-CLM-1015" });
  expect(miss.getAttribute("href")).toBe("#/claims/EVAL-abc-CLM-1015");
  const missRow = miss.closest("tr");
  if (!missRow) throw new Error("no miss row");
  expect(missRow.className).toContain("miss-row");
  expect(within(missRow).getByText("Miss")).toBeDefined();
  expect(within(missRow).getByText("Declined")).toBeDefined();
  expect(within(missRow).getByText("Approved")).toBeDefined();
  expect(within(missRow).getByText("Wrongly approved.")).toBeDefined();
  expect(within(missRow).getByText("$100.00")).toBeDefined();
  expect(within(missRow).getByText("$0.02")).toBeDefined();
  expect(within(missRow).getByText("2.0s")).toBeDefined();
  expect(within(missRow).getByText("Not graded")).toBeDefined();
  expect(screen.getByText("80.0%")).toBeDefined();
  expect(screen.getByText("$1,652.00")).toBeDefined();
});

it("shows no evaluations yet", async () => {
  stubFetch({ "GET /api/evaluations": [] });
  render(<Scoreboard />);
  expect(await screen.findByText("No evaluations yet")).toBeDefined();
});
