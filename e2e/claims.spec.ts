import { expect, test, type APIRequestContext } from "@playwright/test";

async function decide(
  request: APIRequestContext,
  claimId: string,
  decision: string,
  payout: number,
) {
  expect((await request.post(`/api/claims/${claimId}/start`)).ok()).toBe(true);
  const response = await request.post(`/api/claims/${claimId}/decision`, {
    data: {
      decision,
      payout,
      reason: "Posted by the end-to-end test.",
      policy_section: "Section 5, Baggage and Personal Effects",
    },
  });
  expect(response.ok()).toBe(true);
}

test("the queue shows every claim", async ({ page }) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Claims queue" }),
  ).toBeVisible();
  await expect(page.locator("tbody tr")).toHaveCount(25);
});

test("a claim opens in full", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "CLM-1001" }).click();
  await expect(page).toHaveURL(/#\/claims\/CLM-1001$/);
  await expect(
    page.getByText("Meridian Air cancellation notice"),
  ).toBeVisible();
  await expect(page.getByText("UnderCover Premium")).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Run the agent" }),
  ).toBeVisible();
});

test("the agent's steps appear as it works", async ({ page, request }) => {
  await page.goto("/#/claims/CLM-1005");
  await expect(page.getByText("No steps yet")).toBeVisible();
  await request.post("/api/claims/CLM-1005/start");
  await request.post("/api/claims/CLM-1005/steps", {
    data: { kind: "tool_call", text: 'get_claim({"claim_id": "CLM-1005"})' },
  });
  await expect(
    page.getByText('get_claim({"claim_id": "CLM-1005"})'),
  ).toBeVisible();
  await expect(
    page.getByText("The agent is working on this claim"),
  ).toBeVisible();
});

test("a payout under the limit is decided and paid", async ({
  page,
  request,
}) => {
  await decide(request, "CLM-1006", "approve", 300);
  const paid = await request.post("/api/claims/CLM-1006/payment", {
    data: { amount: 300 },
  });
  expect(paid.ok()).toBe(true);
  await page.goto("/#/claims/CLM-1006");
  await expect(page.getByText("Approved", { exact: true })).toBeVisible();
  await expect(page.getByText(/^Paid \$300\.00/)).toBeVisible();
});

test("a payout over the limit waits for a handler's sign-off", async ({
  page,
  request,
}) => {
  await decide(request, "CLM-1008", "approve", 2000);
  const refused = await request.post("/api/claims/CLM-1008/payment", {
    data: { amount: 2000 },
  });
  expect(refused.status()).toBe(409);

  await page.goto("/#/claims/CLM-1008");
  await expect(page.getByText("Waiting for sign-off").first()).toBeVisible();
  await expect(page.getByText(/payment is held/)).toBeVisible();
  await page.getByLabel("Handler").selectOption({ label: "Marcus Oyelaran" });
  await page.getByRole("button", { name: "Sign off" }).click();
  await expect(page.getByText("In progress")).toBeVisible();
  await expect(
    page.getByText(/Signed off by Marcus Oyelaran on/),
  ).toBeVisible();
  await expect(page.getByText(/The agent is paying the claim/)).toBeVisible();

  const received = await request.get("http://127.0.0.1:8003/calls");
  expect(received.ok()).toBe(true);
  const calls = (await received.json()) as string[];
  expect(calls).toContain("CLM-1008");
});

test("a run and its to-dos show on the queue", async ({ page, request }) => {
  const response = await request.post("/api/runs", { data: { limit: 3 } });
  expect(response.ok()).toBe(true);
  const run = (await response.json()) as { run_id: string };
  const saved = await request.put(`/api/runs/${run.run_id}/todos`, {
    data: {
      todos: [
        { task: "Work CLM-1001", status: "in_progress" },
        { task: "Write the summary", status: "pending" },
      ],
    },
  });
  expect(saved.ok()).toBe(true);

  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Current run" }),
  ).toBeVisible();
  await expect(page.getByText("3 claims")).toBeVisible();
  const todos = page.getByLabel("Run to-dos");
  await expect(todos.getByText("Work CLM-1001")).toBeVisible();
  await expect(todos.getByText("In progress")).toBeVisible();
  await expect(todos.getByText("Write the summary")).toBeVisible();
  await expect(todos.getByText("To do")).toBeVisible();
});

test("a to-do update appears without a reload", async ({ page, request }) => {
  const response = await request.post("/api/runs", { data: { limit: 1 } });
  const run = (await response.json()) as { run_id: string };
  await request.put(`/api/runs/${run.run_id}/todos`, {
    data: { todos: [{ task: "Work CLM-1002", status: "pending" }] },
  });

  await page.goto("/");
  const todos = page.getByLabel("Run to-dos");
  await expect(todos.getByText("Work CLM-1002")).toBeVisible();
  await expect(todos.getByText("To do")).toBeVisible();

  await request.put(`/api/runs/${run.run_id}/todos`, {
    data: { todos: [{ task: "Work CLM-1002", status: "done" }] },
  });
  await expect(todos.getByText("Done")).toBeVisible({ timeout: 6000 });
});

test("a reading step shows under the sections read", async ({
  page,
  request,
}) => {
  await request.post("/api/claims/CLM-1010/start");
  await request.post("/api/claims/CLM-1010/steps", {
    data: { kind: "reading", text: "Claims manual: 9. Repeat claims" },
  });
  await page.goto("/#/claims/CLM-1010");
  await expect(
    page.getByRole("heading", { name: "Sections read" }),
  ).toBeVisible();
  await expect(
    page
      .getByLabel("Sections read")
      .getByText("Claims manual: 9. Repeat claims"),
  ).toBeVisible();
});

test("the instructions for the queue and a claim are read only", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByRole("link", { name: "Instructions" }).click();
  await expect(
    page.getByRole("heading", { name: "Running the queue" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Working a claim" }),
  ).toBeVisible();
  await expect(page.getByLabel("Queue instructions")).toContainText(
    "running the claims queue",
  );
  await expect(page.getByLabel("Claim instructions")).toContainText(
    "work one claim at a time",
  );
  await expect(page.getByRole("textbox")).toHaveCount(0);
});
