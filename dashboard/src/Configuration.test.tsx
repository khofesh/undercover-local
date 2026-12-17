import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Configuration } from "./Configuration";
import { configVersion, stubFetch } from "./testing";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows the current version and every version with diffs and scores", async () => {
  stubFetch({
    "GET /api/config/versions": [
      configVersion({
        version: 2,
        current: true,
        instructions: "Line one.\nLine two changed.",
        model: "google/gemini-3.5-flash-lite",
        reasoning_effort: "minimal",
        reason: "Clearer rules.",
        proposed_by: "Improver",
        approved_by: "Dana Whitfield",
        diff: {
          instructions: ["-Old line", "+Line two changed."],
          model_before: "openai/gpt-6-luna",
          model_after: "google/gemini-3.5-flash-lite",
          reasoning_effort_before: "low",
          reasoning_effort_after: "minimal",
        },
        held_out_scores: {
          accuracy: 0.8,
          grade: 1.5,
          cost_per_claim: 0.0123,
          seconds_per_claim: 4.2,
          cost_of_mistakes: 100,
        },
      }),
      configVersion({
        version: 1,
        current: false,
        held_out_scores: { accuracy: null, grade: null },
      }),
    ],
  });
  render(<Configuration />);
  expect(
    await screen.findByRole("heading", { name: "Configuration" }),
  ).toBeDefined();
  expect(screen.getByText("Current version: version 2")).toBeDefined();
  const instructions = screen.getByLabelText("Claim instructions");
  expect(instructions.textContent).toContain("Line two changed.");
  expect(screen.queryByRole("textbox")).toBeNull();

  const v2 = screen.getByLabelText("Version 2");
  expect(within(v2).getByText("Current")).toBeDefined();
  expect(within(v2).getByText("Clearer rules.")).toBeDefined();
  expect(within(v2).getByText(/Dana Whitfield/)).toBeDefined();
  expect(within(v2).getByText(/openai\/gpt-6-luna/)).toBeDefined();
  expect(within(v2).getByText("80.0%")).toBeDefined();
  expect(within(v2).getByText("$0.0123")).toBeDefined();
  expect(within(v2).getByText("4.2s")).toBeDefined();
  const diff = within(v2).getByLabelText("Version 2 diff");
  expect(diff.textContent).toContain("-Old line");
  expect(diff.textContent).toContain("+Line two changed.");
  expect(within(v2).getByText(/Model:/)).toBeDefined();
  expect(within(v2).getByText("1.50")).toBeDefined();

  const v1 = screen.getByLabelText("Version 1");
  expect(within(v1).getByText("The initial configuration.")).toBeDefined();
  expect(within(v1).getAllByText("Not graded")).toHaveLength(2);
});

it("shows loading, empty and error states with a next step", async () => {
  stubFetch({
    "GET /api/config/versions": [configVersion({ held_out_scores: {} })],
  });
  render(<Configuration />);
  expect(await screen.findByText("No held-out scores yet.")).toBeDefined();
  cleanup();
  vi.unstubAllGlobals();

  stubFetch({});
  render(<Configuration />);
  expect(
    await screen.findByText("Error: No route GET /api/config/versions"),
  ).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
});
