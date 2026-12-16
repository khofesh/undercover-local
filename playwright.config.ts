import { mkdirSync, rmSync } from "node:fs";
import { defineConfig } from "@playwright/test";

// The end-to-end tests use a fresh database of their own, removed before each
// run by the main process (workers load this file too, with a worker index).
const database = "e2e/test-results/e2e.db";
if (!process.env.TEST_WORKER_INDEX) {
  mkdirSync("e2e/test-results", { recursive: true });
  rmSync(database, { force: true });
}

export default defineConfig({
  testDir: "e2e",
  outputDir: "e2e/test-results/output",
  reporter: "list",
  use: { baseURL: "http://localhost:5174" },
  webServer: [
    {
      command: "uv run -m uvicorn backend.main:app --port 8100",
      url: "http://127.0.0.1:8100/api/health",
      reuseExistingServer: false,
      env: { UNDERCOVER_DB: database },
    },
    {
      command: "npx vite dashboard --port 5174 --strictPort",
      url: "http://localhost:5174",
      reuseExistingServer: false,
      env: { UNDERCOVER_BACKEND: "http://127.0.0.1:8100" },
    },
  ],
});
