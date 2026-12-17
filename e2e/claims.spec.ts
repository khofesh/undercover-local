import {
  expect,
  test,
  type APIRequestContext,
  type Page,
} from "@playwright/test";

const HANDLER_PASSWORD = "e2e-handler-password-123";
const DANA = "dana.whitfield@undercover.example";

async function signIn(page: Page, email = DANA) {
  await page.goto("/");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(HANDLER_PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(
    page.getByRole("heading", { name: "Claims queue" }),
  ).toBeVisible();
}

test.beforeEach(async ({ page }) => {
  await signIn(page);
});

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

test("starting a dispatch reaches the agent service with N", async ({
  page,
  request,
}) => {
  await page.goto("/");
  await page.getByLabel("Claim agents at once").selectOption("5");
  await page.getByRole("button", { name: "Start dispatch" }).click();
  await expect
    .poll(async () => {
      const response = await request.get("http://127.0.0.1:8003/starts");
      const starts = (await response.json()) as { kind: string; n: number }[];
      return starts.find((start) => start.kind === "dispatch");
    })
    .toMatchObject({ kind: "dispatch", n: 5 });
  await expect(page.getByText("The agent service is not running.")).toHaveCount(
    0,
  );
});

test("starting an evaluation reaches the agent service with set and tiny", async ({
  page,
  request,
}) => {
  await page.goto("/#/scoreboard");
  await expect(page.getByRole("heading", { name: "Scoreboard" })).toBeVisible();
  await page.getByLabel("Claim agents at once").selectOption("4");
  await page.getByLabel("Evaluation set").selectOption("held_out");
  await page.getByLabel("Claims to work").selectOption("tiny");
  await page.getByRole("button", { name: "Start evaluation" }).click();
  await expect
    .poll(async () => {
      const response = await request.get("http://127.0.0.1:8003/starts");
      const starts = (await response.json()) as {
        kind: string;
        n: number;
        set_name: string;
        tiny: boolean;
      }[];
      return starts.find((start) => start.kind === "evaluation");
    })
    .toMatchObject({
      kind: "evaluation",
      n: 4,
      set_name: "held_out",
      tiny: true,
    });
  await expect(page.getByText("The agent service is not running.")).toHaveCount(
    0,
  );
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

test("the header names the signed-in handler and signs out", async ({
  page,
}) => {
  await expect(page.getByText("Dana Whitfield")).toBeVisible();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await signIn(page, "marcus.oyelaran@undercover.example");
  await expect(page.getByText("Marcus Oyelaran")).toBeVisible();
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
  await page.getByRole("button", { name: "Sign off" }).click();
  await expect(page.getByText("In progress")).toBeVisible();
  await expect(page.getByText(/Signed off by Dana Whitfield on/)).toBeVisible();
  await expect(page.getByText(/The agent is paying the claim/)).toBeVisible();

  const received = await request.get("http://127.0.0.1:8003/calls");
  expect(received.ok()).toBe(true);
  const calls = (await received.json()) as string[];
  expect(calls).toContain("CLM-1008");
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

test("the claim configuration is read only", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "Configuration" }).click();
  await expect(
    page.getByRole("heading", { name: "Configuration" }),
  ).toBeVisible();
  await expect(page.getByLabel("Claim instructions")).toContainText(
    "work one claim at a time",
  );
  await expect(page.getByRole("textbox")).toHaveCount(0);
});

test("approving a waiting proposal creates a configuration version", async ({
  page,
  request,
}) => {
  const created = await request.post("/api/rounds/service", {
    data: { thread_id: "e2e-thread", started_by: "Dana Whitfield" },
  });
  expect(created.ok()).toBe(true);
  const round = (await created.json()) as { round_id: string };
  const saved = await request.post(
    `/api/rounds/service/${round.round_id}/proposal`,
    {
      data: {
        proposal_kind: "change",
        stage: "change_waiting",
        proposal: {
          instructions: "Add a general rule for delayed flights.",
          model: "openai/gpt-6-luna",
          reasoning_effort: "low",
          reason: "Clearer rule for delays.",
        },
      },
    },
  );
  expect(saved.ok()).toBe(true);

  await page.goto("/#/improvement");
  await expect(
    page.getByRole("heading", { name: "Improvement" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Change waiting for approval" }),
  ).toBeVisible();
  await expect(page.getByLabel("Change diff")).toContainText(
    "+Add a general rule for delayed flights.",
  );
  await page.getByRole("button", { name: "Approve" }).click();
  await page.getByRole("button", { name: "Approve proposal" }).click();
  await expect
    .poll(async () => {
      const response = await request.get("/api/config/versions");
      const versions = (await response.json()) as { version: number }[];
      return versions.length;
    })
    .toBeGreaterThan(1);

  await page.goto("/#/configuration");
  await expect(
    page.getByRole("heading", { name: "Configuration" }),
  ).toBeVisible();
  await expect(page.getByRole("article", { name: "Version 2" })).toContainText(
    "Add a general rule for delayed flights.",
  );
});

test("a signed-in handler changes a setting", async ({ page, request }) => {
  await page.goto("/#/settings");
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
  const panel = page.getByRole("region", { name: "Approval limit panel" });
  await panel.getByLabel("Approval limit").fill("900");
  await panel.getByRole("button", { name: "Save" }).click();
  await expect(
    page.getByRole("dialog", { name: "Change Approval limit?" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Save change" }).click();
  await expect
    .poll(async () => {
      const response = await request.get("/api/settings");
      const settings = (await response.json()) as { approval_limit: number };
      return settings.approval_limit;
    })
    .toBe(900);
  await expect(panel.getByLabel("Approval limit")).toHaveValue("900");
  await expect(
    page.getByRole("region", { name: "Settings history panel" }),
  ).toContainText("Dana Whitfield");
});

test("the theme switch persists in the browser", async ({ page }) => {
  await page.goto("/#/settings");
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
  const appearance = page.getByRole("combobox", { name: "Appearance" });
  await appearance.selectOption("dark");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.getByRole("combobox", { name: "Appearance" })).toHaveValue(
    "dark",
  );
  await page
    .getByRole("combobox", { name: "Appearance" })
    .selectOption("light");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page
    .getByRole("combobox", { name: "Appearance" })
    .selectOption("system");
  await expect(page.locator("html")).not.toHaveAttribute("data-theme");
});

test("an evaluation appears on the scoreboard and links to its copy page", async ({
  page,
  request,
}) => {
  const before = (await (await request.get("/api/claims")).json()) as {
    claim_id: string;
    status: string;
  }[];
  const created = await request.post("/api/runs", {
    data: {
      kind: "evaluation",
      n: 5,
      set_name: "evaluation",
      tiny: true,
      model: "openai/gpt-6-luna",
      reasoning_effort: "low",
    },
  });
  expect(created.ok()).toBe(true);
  const run = (await created.json()) as {
    run_id: string;
    claim_ids: string[];
  };
  expect(run.claim_ids).toHaveLength(5);
  const [first, second] = run.claim_ids;

  expect((await request.post(`/api/claims/${first}/start`)).ok()).toBe(true);
  expect(
    (
      await request.post(`/api/claims/${first}/decision`, {
        data: {
          decision: "approve",
          payout: 100,
          reason: "Covered.",
          policy_section: "Section 3, Trip Delay",
        },
      })
    ).ok(),
  ).toBe(true);
  expect(
    (
      await request.post(`/api/claims/${first}/payment`, {
        data: { amount: 100 },
      })
    ).ok(),
  ).toBe(true);
  expect(
    (
      await request.post(`/api/claims/${first}/model-calls`, {
        data: {
          run_id: run.run_id,
          model: "openai/gpt-6-luna",
          prompt_tokens: 100,
          completion_tokens: 10,
          total_tokens: 110,
          cost: 0.05,
        },
      })
    ).ok(),
  ).toBe(true);
  expect(
    (
      await request.post(`/api/claims/${first}/work`, {
        data: { run_id: run.run_id, seconds: 1.5 },
      })
    ).ok(),
  ).toBe(true);
  expect((await request.post(`/api/claims/${second}/start`)).ok()).toBe(true);
  expect(
    (
      await request.post(`/api/claims/${second}/decision`, {
        data: {
          decision: "decline",
          payout: 0,
          reason: "Not covered.",
          policy_section: "Section 4, General Exclusions",
        },
      })
    ).ok(),
  ).toBe(true);
  expect(
    (
      await request.post(`/api/claims/${second}/model-calls`, {
        data: {
          run_id: run.run_id,
          model: "openai/gpt-6-luna",
          prompt_tokens: 100,
          completion_tokens: 10,
          total_tokens: 110,
          cost: 0.05,
        },
      })
    ).ok(),
  ).toBe(true);
  expect(
    (
      await request.post(`/api/claims/${second}/work`, {
        data: { run_id: run.run_id, seconds: 2.5 },
      })
    ).ok(),
  ).toBe(true);
  expect(
    (
      await request.post(`/api/runs/${run.run_id}/finish`, {
        data: { status: "finished" },
      })
    ).ok(),
  ).toBe(true);

  await page.goto("/#/scoreboard");
  const link = page.getByRole("link", { name: run.run_id });
  await expect(link).toBeVisible();
  const row = page.locator("tr", { has: link });
  await expect(row).toContainText("Finished");
  await expect(row).toContainText("60.0%");
  await expect(row).toContainText("40.0%");
  await expect(row).toContainText("$150.00");
  await expect(row).toContainText("$0.02");
  await expect(row).toContainText("0.8s");
  await link.click();
  await expect(page).toHaveURL(new RegExp(`#/scoreboard/${run.run_id}$`));
  await expect(
    page.getByRole("heading", { name: "Evaluation", exact: true }),
  ).toBeVisible();
  const copyLink = page.getByRole("link", { name: first });
  await expect(copyLink).toBeVisible();
  const missRow = page.locator("tr", { has: copyLink });
  await expect(missRow.getByText("Miss")).toBeVisible();
  await copyLink.click();
  await expect(page).toHaveURL(new RegExp(`#/claims/${first}$`));
  await expect(page.getByRole("button", { name: "Sign off" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Run the agent" })).toHaveCount(
    0,
  );
  await expect(
    page.getByRole("link", { name: "View evaluation" }),
  ).toHaveAttribute("href", `#/scoreboard/${run.run_id}`);
  const after = (await (await request.get("/api/claims")).json()) as {
    claim_id: string;
    status: string;
  }[];
  expect(after).toEqual(before);
});
