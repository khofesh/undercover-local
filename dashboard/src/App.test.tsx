import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { claim, stubFetch, summary } from "./testing";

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

it("shows the instructions for the queue and a claim, read only", async () => {
  stubFetch({
    "GET /api/claims": [],
    "GET /api/instructions": {
      queue: "You are running the claims queue.",
      claim: "You are working one claim.",
    },
  });
  render(<App />);
  await go("#/instructions");
  expect(
    screen.getByRole("heading", { name: "Running the queue" }),
  ).toBeDefined();
  expect(
    screen.getByRole("heading", { name: "Working a claim" }),
  ).toBeDefined();
  const queue = await screen.findByLabelText("Queue instructions");
  expect(queue.tagName).toBe("PRE");
  expect(queue.textContent).toBe("You are running the claims queue.");
  expect(screen.getByLabelText("Claim instructions").textContent).toBe(
    "You are working one claim.",
  );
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
