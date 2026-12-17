import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import type { Routes } from "./testing";
import {
  claim,
  configVersion,
  evaluation,
  evaluationDetail,
  settingsData,
  signedInHandler,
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

function signedIn(routes: Routes): Routes {
  return { "GET /api/session": signedInHandler(), ...routes };
}

it("shows the queue by default", async () => {
  stubFetch(signedIn({ "GET /api/claims": [summary()] }));
  render(<App />);
  expect(await screen.findByText("Claims queue")).toBeDefined();
  expect(screen.getByText("Dana Whitfield")).toBeDefined();
  expect(screen.getByText("Senior Claims Handler")).toBeDefined();
});

it("shows the configuration page, read only", async () => {
  stubFetch(
    signedIn({
      "GET /api/claims": [],
      "GET /api/config/versions": [
        configVersion({ instructions: "You are working one claim." }),
      ],
    }),
  );
  render(<App />);
  await go("#/configuration");
  expect(
    await screen.findByRole("heading", { name: "Configuration" }),
  ).toBeDefined();
  const instructions = await screen.findByLabelText("Claim instructions");
  expect(instructions.tagName).toBe("PRE");
  expect(instructions.textContent).toBe("You are working one claim.");
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(
    screen
      .getByRole("link", { name: "Configuration" })
      .getAttribute("aria-current"),
  ).toBe("page");
});

it("shows an error when the configuration cannot load", async () => {
  stubFetch(signedIn({ "GET /api/claims": [] }));
  render(<App />);
  await go("#/configuration");
  expect(
    await screen.findByText("Error: No route GET /api/config/versions"),
  ).toBeDefined();
});

it("shows the settings page", async () => {
  stubFetch(
    signedIn({
      "GET /api/claims": [],
      "GET /api/settings": settingsData(),
    }),
  );
  render(<App />);
  await go("#/settings");
  expect(
    await screen.findByRole("heading", { name: "Settings" }),
  ).toBeDefined();
  expect(
    screen.getByRole("link", { name: "Settings" }).getAttribute("aria-current"),
  ).toBe("page");
});

it("opens a claim", async () => {
  stubFetch(
    signedIn({ "GET /api/claims": [], "GET /api/claims/CLM-1001": claim() }),
  );
  render(<App />);
  await go("#/claims/CLM-1001");
  expect(
    await screen.findByRole("heading", { name: "CLM-1001" }),
  ).toBeDefined();
});

it("opens the scoreboard and an evaluation", async () => {
  stubFetch(
    signedIn({
      "GET /api/claims": [],
      "GET /api/evaluations": [evaluation()],
      "GET /api/evaluations/RUN-1": evaluationDetail(),
    }),
  );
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

it("shows the sign-in page for every route until signed in", async () => {
  const fetch = stubFetch({});
  fetch.mockImplementation((path: string) => {
    if (path === "/api/session") {
      return Promise.resolve(
        new Response(JSON.stringify({ detail: "Sign in required." }), {
          status: 401,
        }),
      );
    }
    return Promise.resolve(
      new Response(JSON.stringify({ detail: `No route GET ${path}` }), {
        status: 404,
      }),
    );
  });
  render(<App />);
  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeDefined();
  await go("#/scoreboard");
  expect(screen.getByRole("heading", { name: "Sign in" })).toBeDefined();
  await go("#/claims/CLM-1001");
  expect(screen.getByRole("heading", { name: "Sign in" })).toBeDefined();
});

it("signs in, shows the handler and signs out", async () => {
  const fetch = stubFetch({});
  fetch.mockImplementation((path: string, init?: RequestInit) => {
    if (path === "/api/session") {
      return Promise.resolve(
        new Response(JSON.stringify({ detail: "Sign in required." }), {
          status: 401,
        }),
      );
    }
    if (path === "/api/sign-in" && init?.method === "POST") {
      return Promise.resolve(new Response(JSON.stringify(signedInHandler())));
    }
    if (path === "/api/sign-out" && init?.method === "POST") {
      return Promise.resolve(
        new Response(JSON.stringify({ status: "signed out" })),
      );
    }
    if (path === "/api/claims") {
      return Promise.resolve(new Response(JSON.stringify([])));
    }
    return Promise.resolve(
      new Response(JSON.stringify({ detail: `No route ${path}` }), {
        status: 404,
      }),
    );
  });
  render(<App />);
  fireEvent.change(await screen.findByLabelText("Email"), {
    target: { value: "dana.whitfield@undercover.example" },
  });
  fireEvent.change(screen.getByLabelText("Password"), {
    target: { value: "test-handler-password" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByText("Dana Whitfield")).toBeDefined();
  expect(await screen.findByText("Claims queue")).toBeDefined();
  expect(fetch).toHaveBeenCalledWith(
    "/api/sign-in",
    expect.objectContaining({
      method: "POST",
      body: JSON.stringify({
        email: "dana.whitfield@undercover.example",
        password: "test-handler-password",
      }),
    }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeDefined();
  expect(fetch).toHaveBeenCalledWith(
    "/api/sign-out",
    expect.objectContaining({ method: "POST" }),
  );
});

it("shows the sign-in error from the backend", async () => {
  const fetch = stubFetch({});
  fetch.mockImplementation((path: string, init?: RequestInit) => {
    if (path === "/api/session") {
      return Promise.resolve(
        new Response(JSON.stringify({ detail: "Sign in required." }), {
          status: 401,
        }),
      );
    }
    if (path === "/api/sign-in" && init?.method === "POST") {
      return Promise.resolve(
        new Response(
          JSON.stringify({ detail: "Email or password is not correct." }),
          { status: 401 },
        ),
      );
    }
    return Promise.resolve(
      new Response(JSON.stringify({ detail: `No route ${path}` }), {
        status: 404,
      }),
    );
  });
  render(<App />);
  fireEvent.change(await screen.findByLabelText("Email"), {
    target: { value: "dana.whitfield@undercover.example" },
  });
  fireEvent.change(screen.getByLabelText("Password"), {
    target: { value: "wrong" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(
    await screen.findByText("Email or password is not correct."),
  ).toBeDefined();
});

it("shows a session error and lets the page try again", async () => {
  const fetch = stubFetch({});
  fetch
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValue(new Response(JSON.stringify(signedInHandler())));
  render(<App />);
  expect(await screen.findByText("Error: offline")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByText("Dana Whitfield")).toBeDefined();
});
