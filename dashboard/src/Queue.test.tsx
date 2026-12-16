import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Queue } from "./Queue";
import { dispatch, dispatchClaim, stubFetch, summary } from "./testing";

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

it("starts a dispatch with the chosen number of claim agents", async () => {
  const fetch = stubFetch({
    "GET /api/claims": [],
    "POST /api/dispatches": { run_id: "RUN-1" },
  });
  render(<Queue />);
  const selector = await screen.findByLabelText("Claim agents at once");
  expect((selector as HTMLSelectElement).value).toBe("3");
  expect(within(selector).getAllByRole("option")).toHaveLength(25);
  fireEvent.change(selector, { target: { value: "7" } });
  fireEvent.click(screen.getByRole("button", { name: "Start dispatch" }));
  await waitFor(() => {
    expect(fetch).toHaveBeenCalledWith(
      "/api/dispatches",
      expect.objectContaining({ body: JSON.stringify({ n: 7 }) }),
    );
  });
});

it("shows the service-unavailable and refusal messages", async () => {
  const messages = [
    { status: 503, detail: "The agent service is not running." },
    { status: 409, detail: "A dispatch or evaluation is already running." },
  ];
  for (const reply of messages) {
    const fetch = stubFetch({ "GET /api/claims": [] });
    fetch.mockImplementation((path: string, init?: RequestInit) => {
      if (path === "/api/claims") {
        return Promise.resolve(new Response(JSON.stringify([])));
      }
      if (path === "/api/dispatches" && init?.method === "POST") {
        return Promise.resolve(
          new Response(JSON.stringify({ detail: reply.detail }), {
            status: reply.status,
          }),
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify({ detail: `No route GET ${path}` }), {
          status: 404,
        }),
      );
    });
    render(<Queue />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Start dispatch" }),
    );
    expect(await screen.findByText(new RegExp(reply.detail))).toBeDefined();
    cleanup();
    vi.unstubAllGlobals();
  }
});

it("shows when there is no dispatch yet", async () => {
  stubFetch({ "GET /api/claims": [] });
  render(<Queue />);
  expect(await screen.findByText("No dispatch yet")).toBeDefined();
});

it("shows a running dispatch with its claims, cost and time", async () => {
  stubFetch({
    "GET /api/claims": [],
    "GET /api/dispatches/current": dispatch({
      n: 5,
      claims: [
        dispatchClaim({
          claim_id: "CLM-1001",
          status: "decided",
          decision: "approve",
          payout: 420,
        }),
        dispatchClaim({
          claim_id: "CLM-1002",
          status: "in_progress",
          summary: "Lost baggage",
        }),
      ],
    }),
  });
  render(<Queue />);
  expect(await screen.findByText("2026-11-27 10:00:00")).toBeDefined();
  expect(screen.getByText("Running")).toBeDefined();
  expect(screen.getByText("5 claim agents")).toBeDefined();
  expect(screen.getByText("$0.0123")).toBeDefined();
  expect(screen.getByText("1.5s")).toBeDefined();
  expect(screen.getByText("2.5s")).toBeDefined();
  expect(screen.getByRole("link", { name: "CLM-1001" })).toBeDefined();
  expect(screen.getByRole("link", { name: "CLM-1002" })).toBeDefined();
  expect(screen.getByText("Approved")).toBeDefined();
  expect(screen.getByText("$420.00")).toBeDefined();
  expect(screen.getByText("Lost baggage")).toBeDefined();
});

it("shows a finished dispatch's summary and a stopped dispatch", async () => {
  const summaryBlock = {
    approved: 2,
    declined: 1,
    referred: 1,
    awaiting_signoff: [{ claim_id: "CLM-1002", payout: 1500 }],
    left_for_handler: ["CLM-1005"],
    in_progress: ["CLM-1006"],
  };
  stubFetch({
    "GET /api/claims": [],
    "GET /api/dispatches/current": dispatch({
      status: "finished",
      finished_at: "2026-11-27 10:05:00",
      claims: [dispatchClaim()],
      summary: summaryBlock,
    }),
  });
  render(<Queue />);
  const panel = await screen.findByLabelText("Dispatch");
  expect(within(panel).getByText("Finished")).toBeDefined();
  const block = within(panel).getByLabelText("Dispatch summary");
  expect(within(block).getByText(/Approved/).textContent).toContain("2");
  expect(within(block).getByText(/Declined/).textContent).toContain("1");
  expect(within(block).getByText(/Referred/).textContent).toContain("1");
  expect(within(block).getByText("CLM-1002")).toBeDefined();
  expect(within(block).getByText("$1,500.00")).toBeDefined();
  expect(within(block).getByText("CLM-1005")).toBeDefined();
  expect(within(block).getByText("CLM-1006")).toBeDefined();
  cleanup();

  stubFetch({
    "GET /api/claims": [],
    "GET /api/dispatches/current": dispatch({
      status: "stopped",
      claims: [],
      summary: {
        approved: 0,
        declined: 0,
        referred: 0,
        awaiting_signoff: [],
        left_for_handler: [],
        in_progress: ["CLM-1001"],
      },
    }),
  });
  render(<Queue />);
  expect(await screen.findByText("Stopped")).toBeDefined();
  expect(screen.getByText("No claims chosen yet")).toBeDefined();
  expect(screen.getAllByText("None")).toHaveLength(2);
});
