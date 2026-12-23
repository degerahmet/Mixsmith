import { existsSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

import { defineConfig, devices } from "@playwright/test";

/**
 * Browser tests against the real backend, with a new empty data folder for each run. The
 * assistant talks to a scripted server (fakeOllama.mjs), so no AI provider is needed and nothing touches your own projects.
 */
const API_PORT = 8011;
const WEB_PORT = 5183;
const MODEL_PORT = 8012;

// The workers read the same config, so the folder is chosen once and passed on.
process.env.E2E_DATA_DIR ??= mkdtempSync(join(tmpdir(), "mixsmith-e2e-"));
const venv = resolve(import.meta.dirname, "../backend/.venv/bin/python");
const python = process.env.MIXSMITH_PYTHON ?? (existsSync(venv) ? venv : "python");

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  // One local backend renders audio for every test.
  workers: process.env.CI ? 1 : 2,
  fullyParallel: false,
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: `http://127.0.0.1:${WEB_PORT}`,
    trace: "retain-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 1440, height: 900 },
        launchOptions: { args: ["--autoplay-policy=no-user-gesture-required"] },
      },
    },
  ],
  webServer: [
    {
      command: `node e2e/fakeOllama.mjs ${MODEL_PORT}`,
      url: `http://127.0.0.1:${MODEL_PORT}/api/version`,
      timeout: 10_000,
    },
    {
      command: `"${python}" -m alembic upgrade head && "${python}" -m uvicorn app.main:app --port ${API_PORT}`,
      cwd: "../backend",
      url: `http://127.0.0.1:${API_PORT}/health`,
      env: {
        DATA_DIR: process.env.E2E_DATA_DIR,
        CODEX_CLI_ENABLED: "false",
        // The tests never reach a model on this machine.
        OLLAMA_BASE_URL: `http://127.0.0.1:${MODEL_PORT}`,
      },
      timeout: 60_000,
    },
    {
      command: `npx vite --port ${WEB_PORT} --strictPort --host 127.0.0.1`,
      url: `http://127.0.0.1:${WEB_PORT}`,
      env: { API_PROXY_TARGET: `http://127.0.0.1:${API_PORT}` },
      timeout: 60_000,
    },
  ],
});
