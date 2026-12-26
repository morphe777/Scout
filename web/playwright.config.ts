import { defineConfig, devices } from "@playwright/test";

// End-to-end through the real server, on a throw-away database, with invented data.
// Run with e2e/run.sh: it starts the servers and gives the one-time code (E2E_SETUP_CODE).
export default defineConfig({
  testDir: "e2e",
  workers: 1,
  timeout: 30_000,
  use: {
    actionTimeout: 5_000,
    baseURL: "http://localhost:4649",
    locale: "fr-FR",
    timezoneId: "America/New_York",
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] } },
    { name: "iphone", use: { ...devices["iPhone 13"], browserName: "chromium" } },
  ],
});
