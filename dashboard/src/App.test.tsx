import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import {
  claim,
  evaluation,
  evaluationDetail,
  stubFetch,
  summary,
} from "./testing";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

async function go(hash: string) {
  await act(async () => {
    window.location.hash = hash;
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    await Promise.resolve();
  });
}

it("shows the queue by default", async () => {
  stubFetch({ "GET /api/claims": [summary()] });
  render(<App />);
  expect(await screen.findByText("Claims queue")).toBeDefined();
});

it("shows the claim instructions, read only", async () => {
  stubFetch({
    "GET /api/claims": [],
    "GET /api/instructions": { claim: "You are working one claim." },
  });
  render(<App />);
  await go("#/instructions");
  expect(
    screen.getByRole("heading", { name: "Working a claim" }),
  ).toBeDefined();
  expect(screen.queryByText("Running the queue")).toBeNull();
  const instructions = await screen.findByLabelText("Claim instructions");
  expect(instructions.tagName).toBe("PRE");
  expect(instructions.textContent).toBe("You are working one claim.");
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(
    screen
      .getByRole("link", { name: "Instructions" })
      .getAttribute("aria-current"),
  ).toBe("page");
});

it("shows an error when the instructions cannot load", async () => {
  stubFetch({ "GET /api/claims": [] });
  render(<App />);
  await go("#/instructions");
  expect(
    await screen.findByText("Error: No route GET /api/instructions"),
  ).toBeDefined();
});

it("opens a claim", async () => {
  stubFetch({ "GET /api/claims": [], "GET /api/claims/CLM-1001": claim() });
  render(<App />);
  await go("#/claims/CLM-1001");
  expect(
    await screen.findByRole("heading", { name: "CLM-1001" }),
  ).toBeDefined();
});

it("opens the scoreboard and an evaluation", async () => {
  stubFetch({
    "GET /api/claims": [],
    "GET /api/evaluations": [evaluation()],
    "GET /api/evaluations/RUN-1": evaluationDetail(),
  });
  render(<App />);
  await go("#/scoreboard");
  const link = await screen.findByRole("link", { name: "RUN-1" });
  expect(link.getAttribute("href")).toBe("#/scoreboard/RUN-1");
  expect(
    screen
      .getByRole("link", { name: "Scoreboard" })
      .getAttribute("aria-current"),
  ).toBe("page");
  await go("#/scoreboard/RUN-1");
  expect(
    await screen.findByRole("heading", { name: "Evaluation" }),
  ).toBeDefined();
  expect(
    screen
      .getByRole("link", { name: "EVAL-abc-CLM-1007" })
      .getAttribute("href"),
  ).toBe("#/claims/EVAL-abc-CLM-1007");
});
