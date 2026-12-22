import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// In Docker the API runs in the "backend" container; locally it is on localhost.
const apiTarget = process.env.API_PROXY_TARGET ?? "http://localhost:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // The dev server forwards /api to FastAPI, so the browser sees one origin and needs no CORS.
    proxy: { "/api": { target: apiTarget, changeOrigin: true } },
  },
  test: {
    include: ["src/**/*.test.{ts,tsx}"],
    environment: "jsdom",
    setupFiles: ["src/test/setup.ts"],
    restoreMocks: true,
    testTimeout: 20_000,
  },
});
