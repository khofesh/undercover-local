import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { applyTheme, storedTheme } from "./theme";
import { Settings } from "./Settings";
import {
  settingsData,
  signedInHandler,
  stubFetch,
  withSession,
} from "./testing";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
  document.documentElement.removeAttribute("data-theme");
});

it("shows every setting, the models and the history", async () => {
  const settings = settingsData({
    updated: {
      ...settingsData().updated,
      approval_limit: {
        updated_by: "Dana Whitfield",
        updated_at: "2026-12-02 09:00:00",
      },
    },
    history: [
      {
        key: "approval_limit",
        old_value: 1000,
        new_value: 900,
        updated_by: "Dana Whitfield",
        updated_at: "2026-12-02 09:00:00",
      },
    ],
  });
  stubFetch({ "GET /api/settings": settings });
  render(withSession(<Settings />));
  expect(
    await screen.findByRole("heading", { name: "Settings" }),
  ).toBeDefined();
  expect(screen.getByLabelText("Approval limit")).toHaveProperty(
    "value",
    "1000",
  );
  expect(screen.getByLabelText("Accuracy floor")).toHaveProperty(
    "value",
    "0.6",
  );
  expect(screen.getByLabelText("Grade floor")).toHaveProperty("value", "1");
  expect(screen.getByLabelText("Accuracy noise")).toHaveProperty(
    "value",
    "0.1",
  );
  expect(screen.getByLabelText("Time per claim tolerance")).toHaveProperty(
    "value",
    "0.25",
  );
  expect(screen.getByLabelText("Spending limit per round")).toHaveProperty(
    "value",
    "0.5",
  );
  expect(screen.getByLabelText("Evaluation concurrency")).toHaveProperty(
    "value",
    "25",
  );
  expect(screen.getByText(/Last changed by Dana Whitfield/)).toBeDefined();
  const models = screen.getByRole("region", { name: "Allowed models panel" });
  expect(within(models).getByText("openai/gpt-6-luna")).toBeDefined();
  expect(within(models).getByText("none, low, medium")).toBeDefined();
  expect(within(models).getByText("$0.10")).toBeDefined();
  expect(within(models).getByText("$0.50")).toBeDefined();
  const history = screen.getByRole("region", {
    name: "Settings history panel",
  });
  expect(within(history).getByText("Approval limit")).toBeDefined();
  expect(within(history).getByText("1000")).toBeDefined();
  expect(within(history).getByText("900")).toBeDefined();
});

it("confirms and saves a setting change as an authorized handler", async () => {
  const table: Record<string, unknown> = {
    "GET /api/settings": settingsData(),
  };
  const fetch = stubFetch(table);
  render(withSession(<Settings />));
  const input = await screen.findByLabelText("Approval limit");
  fireEvent.change(input, { target: { value: "900" } });
  const panel = screen.getByRole("region", { name: "Approval limit panel" });
  fireEvent.click(within(panel).getByRole("button", { name: "Save" }));
  expect(
    screen.getByRole("dialog", { name: "Change Approval limit?" }),
  ).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(fetch).not.toHaveBeenCalledWith(
    "/api/settings/approval_limit",
    expect.anything(),
  );

  fireEvent.click(within(panel).getByRole("button", { name: "Save" }));
  table["POST /api/settings/approval_limit"] = settingsData({
    approval_limit: 900,
  });
  table["GET /api/settings"] = settingsData({ approval_limit: 900 });
  fireEvent.click(screen.getByRole("button", { name: "Save change" }));
  await waitFor(() => {
    expect(fetch).toHaveBeenCalledWith(
      "/api/settings/approval_limit",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ value: 900 }),
      }),
    );
  });
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  expect(await screen.findByLabelText("Approval limit")).toHaveProperty(
    "value",
    "900",
  );
});

it("saves a group setting and shows save errors", async () => {
  const fetch = stubFetch({
    "GET /api/settings": settingsData(),
  });
  fetch.mockImplementation((path: string, init?: RequestInit) => {
    if (path === "/api/settings" && !init?.method) {
      return Promise.resolve(new Response(JSON.stringify(settingsData())));
    }
    if (path === "/api/settings/objectives" && init?.method === "POST") {
      return Promise.resolve(
        new Response(JSON.stringify({ detail: "Invalid value" }), {
          status: 422,
        }),
      );
    }
    return Promise.resolve(
      new Response(JSON.stringify({ detail: `No route ${path}` }), {
        status: 404,
      }),
    );
  });
  render(withSession(<Settings />));
  fireEvent.change(await screen.findByLabelText("Accuracy floor"), {
    target: { value: "0.7" },
  });
  const panel = screen.getByRole("region", { name: "Objectives panel" });
  fireEvent.click(within(panel).getByRole("button", { name: "Save" }));
  fireEvent.click(screen.getByRole("button", { name: "Save change" }));
  expect(await screen.findByText("Error: Invalid value")).toBeDefined();
  expect(screen.getByRole("dialog")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("explains that an unauthorized handler cannot change settings", async () => {
  stubFetch({ "GET /api/settings": settingsData() });
  render(
    withSession(
      <Settings />,
      signedInHandler({
        handler_id: "HND-02",
        name: "Marcus Oyelaran",
        role: "Claims Handler",
        email: "marcus.oyelaran@undercover.example",
        can_approve_over_limit: false,
      }),
    ),
  );
  expect(
    await screen.findByText(/Marcus Oyelaran cannot change settings/),
  ).toBeDefined();
  expect(screen.getByLabelText("Approval limit")).toHaveProperty(
    "disabled",
    true,
  );
  expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
});

it("shows loading, empty history and error states", async () => {
  stubFetch({ "GET /api/settings": settingsData() });
  render(withSession(<Settings />));
  expect(
    await screen.findByText("No settings have been changed yet."),
  ).toBeDefined();
  cleanup();
  vi.unstubAllGlobals();

  stubFetch({});
  render(withSession(<Settings />));
  expect(
    await screen.findByText("Error: No route GET /api/settings"),
  ).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
});

it("switches and remembers the appearance in this browser", async () => {
  stubFetch({ "GET /api/settings": settingsData() });
  render(withSession(<Settings />));
  const select = await screen.findByLabelText("Appearance");
  expect((select as HTMLSelectElement).value).toBe("system");
  expect(document.documentElement.hasAttribute("data-theme")).toBe(false);
  fireEvent.change(select, { target: { value: "dark" } });
  expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
  expect(localStorage.getItem("undercover-theme")).toBe("dark");
  expect(storedTheme()).toBe("dark");
  fireEvent.change(select, { target: { value: "light" } });
  expect(document.documentElement.getAttribute("data-theme")).toBe("light");
  fireEvent.change(select, { target: { value: "system" } });
  expect(document.documentElement.hasAttribute("data-theme")).toBe(false);
  expect(storedTheme()).toBe("system");
  applyTheme("dark", false);
  expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
  expect(storedTheme()).toBe("system");
  localStorage.setItem("undercover-theme", "invalid");
  expect(storedTheme()).toBe("system");
});
