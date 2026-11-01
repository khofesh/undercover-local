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
  await page.getByRole("button", { name: "Sign off and pay" }).click();
  await expect(page.getByText(/signed off by Marcus Oyelaran/)).toBeVisible();
  await expect(page.getByText(/^Paid \$2,000\.00/)).toBeVisible();
});

test("the instructions are read only", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "Instructions" }).click();
  await expect(page.getByLabel("Agent instructions")).toContainText(
    "You are the UnderCover Agent",
  );
  await expect(page.getByRole("textbox")).toHaveCount(0);
});
