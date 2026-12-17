import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Round } from "./api";
import { Improvement } from "./Improvement";
import {
  configVersion,
  recipeVersion,
  roundData,
  roundProposal,
  signedInHandler,
  stubFetch,
  withSession,
  type Routes,
} from "./testing";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function routes(overrides: Routes = {}): Routes {
  return {
    "GET /api/rounds": [roundData()],
    "GET /api/recipes": [recipeVersion()],
    "GET /api/config/versions": [],
    ...overrides,
  };
}

function renderImprovement(
  overrides: Routes = {},
  handler = signedInHandler(),
) {
  const fetch = stubFetch(routes(overrides));
  render(withSession(<Improvement />, handler));
  return fetch;
}

it("shows every stage with progress counts", async () => {
  const rounds: Round[] = [
    roundData({
      round_id: "RND-1",
      status: "finished",
      stage: "first_evaluations",
      first_evaluations_done: 1,
      first_evaluations_total: 3,
      proposal: null,
    }),
    roundData({
      round_id: "RND-2",
      status: "finished",
      stage: "improver_working",
      proposal: null,
    }),
    roundData({
      round_id: "RND-3",
      status: "finished",
      stage: "change_waiting",
      proposal: null,
    }),
    roundData({
      round_id: "RND-4",
      status: "finished",
      stage: "evaluations",
      evaluations_done: 2,
      evaluations_total: 3,
      proposal: null,
    }),
    roundData({
      round_id: "RND-5",
      status: "finished",
      stage: "verdict",
      proposal: null,
    }),
    roundData({
      round_id: "RND-6",
      status: "finished",
      stage: "recipe_waiting",
      proposal: null,
    }),
    roundData({
      round_id: "RND-7",
      status: "finished",
      stage: "finished",
      proposal: null,
    }),
    roundData({
      round_id: "RND-8",
      status: "stopped",
      stage: "stopped",
      proposal: null,
    }),
  ];
  renderImprovement({ "GET /api/rounds": rounds });
  await screen.findByRole("heading", { name: "Improvement" });
  const expected: Record<string, string> = {
    "RND-1": "First evaluations 1 of 3",
    "RND-2": "Improver working",
    "RND-3": "Change waiting for approval",
    "RND-4": "Evaluations 2 of 3",
    "RND-5": "Verdict recorded",
    "RND-6": "Recipe waiting for approval",
    "RND-7": "Finished",
    "RND-8": "Stopped",
  };
  for (const [roundId, text] of Object.entries(expected)) {
    const card = screen.getByLabelText(`Round ${roundId}`);
    expect(within(card).getAllByText(text).length).toBeGreaterThan(0);
  }
});

it("shows an open round's change diff and approves it after confirmation", async () => {
  const fetch = renderImprovement({
    "POST /api/rounds/RND-1/decisions": { round_id: "RND-1" },
  });
  expect(
    await screen.findByRole("heading", {
      name: "Change waiting for approval",
    }),
  ).toBeDefined();
  expect(screen.getByText("Add a clearer rule for delays.")).toBeDefined();
  const diff = screen.getByLabelText("Change diff");
  expect(diff.textContent).toContain("-Old line.");
  expect(diff.textContent).toContain("+New line.");
  expect(diff.querySelector(".diff-remove")).not.toBeNull();
  expect(diff.querySelector(".diff-add")).not.toBeNull();
  expect(screen.getAllByText(/openai\/gpt-6-luna/).length).toBeGreaterThan(0);
  expect(screen.getByText(/Reasoning effort/)).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Approve" }));
  expect(
    screen.getByRole("dialog", { name: "Approve this change?" }),
  ).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Approve proposal" }));
  await waitFor(() => {
    expect(fetch).toHaveBeenCalledWith(
      "/api/rounds/RND-1/decisions",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          kind: "change",
          decision: "approve",
          reason: "",
        }),
      }),
    );
  });
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

it("rejects a waiting change with a reason", async () => {
  const fetch = renderImprovement({
    "POST /api/rounds/RND-1/decisions": { round_id: "RND-1" },
  });
  await screen.findByRole("heading", {
    name: "Change waiting for approval",
  });
  const reject = screen.getByRole("button", { name: "Reject" });
  expect(reject).toHaveProperty("disabled", true);
  fireEvent.change(screen.getByLabelText("Rejection reason"), {
    target: { value: "Too specific." },
  });
  expect(reject).toHaveProperty("disabled", false);
  fireEvent.click(reject);
  expect(
    screen.getByRole("dialog", { name: "Reject this change?" }),
  ).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Reject proposal" }));
  await waitFor(() => {
    expect(fetch).toHaveBeenCalledWith(
      "/api/rounds/RND-1/decisions",
      expect.objectContaining({
        body: JSON.stringify({
          kind: "change",
          decision: "reject",
          reason: "Too specific.",
        }),
      }),
    );
  });
});

it("shows a waiting recipe's diff in the same diff view", async () => {
  renderImprovement({
    "GET /api/rounds": [
      roundData({
        stage: "recipe_waiting",
        proposal: roundProposal({
          kind: "recipe",
          recipe: "1. Better recipe.",
          instructions: null,
          instructions_diff: ["-1. Old recipe.", "+1. Better recipe."],
          model: null,
          reasoning_effort: null,
          model_before: null,
          model_after: null,
          reasoning_effort_before: null,
          reasoning_effort_after: null,
        }),
      }),
    ],
  });
  expect(
    await screen.findByRole("heading", {
      name: "Recipe waiting for approval",
    }),
  ).toBeDefined();
  const diff = screen.getByLabelText("Recipe diff");
  expect(diff.textContent).toContain("-1. Old recipe.");
  expect(diff.textContent).toContain("+1. Better recipe.");
  expect(diff.querySelector(".diff-add")).not.toBeNull();
});

it("shows why an unauthorized handler cannot start, stop or decide", async () => {
  renderImprovement(
    {},
    signedInHandler({
      handler_id: "HND-02",
      name: "Marcus Oyelaran",
      role: "Claims Handler",
      email: "marcus.oyelaran@undercover.example",
      can_approve_over_limit: false,
    }),
  );
  expect(
    await screen.findByText(/Marcus Oyelaran cannot start or stop a round/),
  ).toBeDefined();
  expect(
    screen.getByText(/Marcus Oyelaran cannot approve or reject proposals/),
  ).toBeDefined();
  expect(screen.queryByRole("button", { name: "Start round" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Stop round" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  expect(screen.queryByLabelText("Rejection reason")).toBeNull();
});

it("starts a round, shows refusals and stops an open round", async () => {
  const fetch = renderImprovement({
    "GET /api/rounds": [],
    "POST /api/rounds": { round_id: "RND-1" },
  });
  fireEvent.click(await screen.findByRole("button", { name: "Start round" }));
  await waitFor(() => {
    expect(fetch).toHaveBeenCalledWith(
      "/api/rounds",
      expect.objectContaining({ method: "POST" }),
    );
  });
  expect(
    screen.getByText(
      "No rounds yet. Start a round to improve the claim agent.",
    ),
  ).toBeDefined();
  cleanup();
  vi.unstubAllGlobals();

  const refused = stubFetch({
    "GET /api/rounds": [],
    "GET /api/recipes": [],
    "GET /api/config/versions": [],
  });
  refused.mockImplementation((path: string, init?: RequestInit) => {
    if (path === "/api/rounds" && init?.method === "POST") {
      return Promise.resolve(
        new Response(
          JSON.stringify({ detail: "Dispatch RUN-1 is already running." }),
          { status: 409 },
        ),
      );
    }
    if (path === "/api/rounds") {
      return Promise.resolve(new Response(JSON.stringify([])));
    }
    if (path === "/api/recipes" || path === "/api/config/versions") {
      return Promise.resolve(new Response(JSON.stringify([])));
    }
    return Promise.resolve(
      new Response(JSON.stringify({ detail: `No route ${path}` }), {
        status: 404,
      }),
    );
  });
  render(withSession(<Improvement />));
  fireEvent.click(await screen.findByRole("button", { name: "Start round" }));
  expect(
    await screen.findByText("Error: Dispatch RUN-1 is already running."),
  ).toBeDefined();
  cleanup();
  vi.unstubAllGlobals();

  const stopFetch = renderImprovement({
    "POST /api/rounds/RND-1/stop": roundData({ status: "stopped" }),
  });
  fireEvent.click(await screen.findByRole("button", { name: "Stop round" }));
  await waitFor(() => {
    expect(stopFetch).toHaveBeenCalledWith(
      "/api/rounds/RND-1/stop",
      expect.objectContaining({ method: "POST" }),
    );
  });
});

it("lists rounds newest first with scores, verdicts, approvals, settings and cost", async () => {
  const rounds = [
    roundData({
      round_id: "RND-2",
      status: "finished",
      stage: "finished",
      tried_version: 2,
      reason: "Improve accuracy.",
      held_out_before: { accuracy: 0.8, grade: 1.5 },
      held_out_after: { accuracy: 0.9, grade: 1.7 },
      verdict: "kept",
      why: "accuracy improved",
      cost: 0.045,
      proposal: null,
      approvals: [
        {
          proposal_kind: "change",
          decision: "approve",
          handler_id: "HND-01",
          handler_name: "Dana Whitfield",
          reason: "",
          decided_at: "2026-12-05 10:05:00",
        },
      ],
      finished_at: "2026-12-05 10:10:00",
    }),
    roundData({
      round_id: "RND-1",
      status: "finished",
      stage: "finished",
      tried_version: null,
      reason: null,
      verdict: null,
      why: null,
      proposal: null,
      approvals: [],
    }),
  ];
  renderImprovement({ "GET /api/rounds": rounds });
  await screen.findByRole("heading", { name: "Improvement" });
  expect(
    screen
      .getAllByLabelText(/^Round /)
      .map((element) => element.getAttribute("aria-label")),
  ).toEqual(["Round RND-2", "Round RND-1"]);
  const card = screen.getByLabelText("Round RND-2");
  expect(within(card).getByText("Version 2")).toBeDefined();
  expect(within(card).getByText("Improve accuracy.")).toBeDefined();
  expect(within(card).getByText(/Kept/)).toBeDefined();
  expect(within(card).getByText(/accuracy improved/)).toBeDefined();
  expect(within(card).getByText(/Approve/)).toBeDefined();
  expect(within(card).getAllByText(/Dana Whitfield/).length).toBeGreaterThan(0);
  expect(
    within(card).getAllByText(/2026-12-05 10:05:00/).length,
  ).toBeGreaterThan(0);
  expect(within(card).getByText("$0.045")).toBeDefined();
  expect(within(card).getByText(/Accuracy at least 60.0%/)).toBeDefined();
  expect(within(card).getByText("25")).toBeDefined();
  expect(within(card).getByText(/80.0%/)).toBeDefined();
  expect(within(card).getByText(/1.70/)).toBeDefined();
  const noTrial = screen.getByLabelText("Round RND-1");
  expect(within(noTrial).getByText("No version tried")).toBeDefined();
  expect(within(noTrial).getByText("No verdict")).toBeDefined();
  expect(
    within(noTrial).getByText("No approvals or rejections."),
  ).toBeDefined();
});

it("lists recipe versions with a diff and shows the SVG chart", async () => {
  renderImprovement({
    "GET /api/rounds": [],
    "GET /api/recipes": [
      recipeVersion({
        version: 2,
        recipe: "1. New recipe.",
        reason: "Better recipe.",
        proposed_by: "Improver",
        approved_by: "Dana Whitfield",
        diff: ["-1. Old recipe.", "+1. New recipe."],
      }),
      recipeVersion(),
    ],
    "GET /api/config/versions": [
      configVersion({
        version: 1,
        held_out_scores: { accuracy: 0.8, grade: 1.5 },
      }),
      configVersion({
        version: 2,
        held_out_scores: { accuracy: 0.9, grade: 1.8 },
      }),
      configVersion({ version: 3, held_out_scores: null }),
    ],
  });
  await screen.findByRole("heading", { name: "Improvement" });
  const recipe2 = screen.getByLabelText("Recipe version 2");
  expect(within(recipe2).getByText("Better recipe.")).toBeDefined();
  expect(within(recipe2).getByText(/Improver/)).toBeDefined();
  const recipeDiff = within(recipe2).getByLabelText("Recipe version 2 diff");
  expect(recipeDiff.textContent).toContain("-1. Old recipe.");
  expect(recipeDiff.textContent).toContain("+1. New recipe.");
  const recipe1 = screen.getByLabelText("Recipe version 1");
  expect(within(recipe1).getByText("The initial recipe.")).toBeDefined();

  const svg = screen.getByRole("img", {
    name: "Held-out accuracy and grade by version",
  });
  expect(svg.querySelectorAll("polyline")).toHaveLength(2);
  expect(within(svg).getByText("v1")).toBeDefined();
  expect(within(svg).getByText("v2")).toBeDefined();
  expect(within(svg).queryByText("v3")).toBeNull();
  expect(within(svg).getByText("Version 1 accuracy 80.0%")).toBeDefined();
  expect(within(svg).getByText("Version 2 grade 1.80")).toBeDefined();
});

it("shows loading, empty and error states with a next step", async () => {
  const pending = vi.fn(() => new Promise<Response>(() => undefined));
  vi.stubGlobal("fetch", pending);
  render(withSession(<Improvement />));
  expect(await screen.findByText("Loading rounds and results")).toBeDefined();
  cleanup();
  vi.unstubAllGlobals();

  renderImprovement({
    "GET /api/rounds": [],
    "GET /api/recipes": [],
    "GET /api/config/versions": [],
  });
  expect(
    await screen.findByText(
      "No rounds yet. Start a round to improve the claim agent.",
    ),
  ).toBeDefined();
  expect(screen.getByText("No recipe versions yet.")).toBeDefined();
  expect(
    screen.getByText(
      "No held-out scores yet. Start a round to evaluate a version.",
    ),
  ).toBeDefined();
  cleanup();
  vi.unstubAllGlobals();

  const fetch = stubFetch({});
  render(withSession(<Improvement />));
  expect(
    await screen.findByText("Error: No route GET /api/rounds"),
  ).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  await waitFor(() => {
    const roundCalls = fetch.mock.calls.filter(
      (call) => call[0] === "/api/rounds",
    );
    expect(roundCalls.length).toBeGreaterThanOrEqual(2);
  });
});
