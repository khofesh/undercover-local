import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Queue } from "./Queue";
import { run, stubFetch, summary } from "./testing";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("lists the claims with their states and decisions", async () => {
  stubFetch({
    "GET /api/claims": [
      summary(),
      summary({
        claim_id: "CLM-1002",
        status: "decided",
        decision: "approve",
        payout: 1250,
      }),
      summary({ claim_id: "CLM-1003", status: "awaiting_signoff" }),
    ],
  });
  render(<Queue />);
  const link = await screen.findByRole("link", { name: "CLM-1002" });
  expect(link.getAttribute("href")).toBe("#/claims/CLM-1002");
  const row = link.closest("tr");
  if (!row) throw new Error("no row");
  expect(within(row).getByText("Approved")).toBeDefined();
  expect(within(row).getByText("$1,250.00")).toBeDefined();
  expect(screen.getAllByText("$420.00")).toHaveLength(3);
  expect(screen.getAllByText("Trip delay")).toHaveLength(3);
  expect(screen.getByLabelText("Waiting count").textContent).toBe("1");
  expect(screen.getByLabelText("Decided count").textContent).toBe("1");
  expect(screen.getByLabelText("In progress count").textContent).toBe("0");
  expect(screen.getByLabelText("Waiting for sign-off count").textContent).toBe(
    "1",
  );
});

it("shows an error when the backend is down", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  render(<Queue />);
  expect(await screen.findByText("Error: offline")).toBeDefined();
});

it("shows when there is no run yet", async () => {
  stubFetch({ "GET /api/claims": [] });
  render(<Queue />);
  expect(await screen.findByText("No run yet")).toBeDefined();
});

it("shows the current run with a chip for each to-do status", async () => {
  stubFetch({
    "GET /api/claims": [],
    "GET /api/runs/current": run({
      todos: [
        { task: "Work CLM-1001", status: "in_progress" },
        { task: "Work CLM-1002", status: "done" },
        { task: "Work CLM-1003", status: "handler" },
        { task: "Write the summary", status: "pending" },
      ],
    }),
  });
  render(<Queue />);
  expect(await screen.findByText("2026-11-27 10:00:00")).toBeDefined();
  expect(screen.getByText("5 claims")).toBeDefined();
  const todos = screen.getByLabelText("Run to-dos");
  expect(within(todos).getByText("In progress")).toBeDefined();
  expect(within(todos).getByText("Done")).toBeDefined();
  expect(within(todos).getByText("Left for a handler")).toBeDefined();
  expect(within(todos).getByText("To do")).toBeDefined();
  expect(within(todos).getByText("Work CLM-1003")).toBeDefined();
});

it("shows a finished run's summary", async () => {
  stubFetch({
    "GET /api/claims": [],
    "GET /api/runs/current": run({
      finished_at: "2026-11-27 10:05:00",
      summary: "Worked five claims, with one payout waiting for sign-off.",
    }),
  });
  render(<Queue />);
  expect(
    await screen.findByText(
      "Worked five claims, with one payout waiting for sign-off.",
    ),
  ).toBeDefined();
  expect(screen.getByRole("heading", { name: "Summary" })).toBeDefined();
});
