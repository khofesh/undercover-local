import { mkdirSync, rmSync } from "node:fs";
import { defineConfig } from "@playwright/test";

// The end-to-end tests use a fresh database of their own, removed before each
// run by the main process (workers load this file too, with a worker index).
const database = "e2e/test-results/e2e.db";
const checkpoints = "e2e/test-results/e2e-checkpoints.db";
if (!process.env.TEST_WORKER_INDEX) {
  mkdirSync("e2e/test-results", { recursive: true });
  rmSync(database, { force: true });
  rmSync(checkpoints, { force: true });
}

export default defineConfig({
  testDir: "e2e",
  outputDir: "e2e/test-results/output",
  reporter: "list",
  use: { baseURL: "http://localhost:5174" },
  webServer: [
    {
      command: "node e2e/judge-stub.mjs",
      url: "http://127.0.0.1:8004/health",
      reuseExistingServer: false,
    },
    {
      command: "node e2e/agent-stub.mjs",
      url: "http://127.0.0.1:8003/health",
      reuseExistingServer: false,
      env: { UNDERCOVER_BACKEND: "http://127.0.0.1:8100" },
    },
    {
      command: "uv run -m uvicorn backend.main:app --port 8100",
      url: "http://127.0.0.1:8100/api/health",
      reuseExistingServer: false,
      env: {
        UNDERCOVER_DB: database,
        UNDERCOVER_CHECKPOINTS: checkpoints,
        UNDERCOVER_AGENT: "http://127.0.0.1:8003",
        HANDLER_PASSWORD: "e2e-handler-password-123",
        OPENROUTER_JUDGE_URL: "http://127.0.0.1:8004",
        OPENROUTER_API_KEY: "e2e-key",
      },
    },
    {
      command: "npx vite dashboard --port 5174 --strictPort",
      url: "http://localhost:5174",
      reuseExistingServer: false,
      env: { UNDERCOVER_BACKEND: "http://127.0.0.1:8100" },
    },
  ],
});
