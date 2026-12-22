import { defineConfig, devices } from "@playwright/test";

/**
 * The end-to-end test runs against a stack that is already up; it starts nothing itself.
 *
 *   E2E_BASE_URL     where the web app answers (default http://localhost:3000)
 *   E2E_CHROME_PATH  a Chrome to use instead of Playwright's own Chromium
 *
 * The stack may hold a real manager's data, so nothing that shows a page is kept: no trace,
 * screenshot or video, no page snapshot of a failed test, and a reporter that prints no page text.
 */
export default defineConfig({
  testDir: "e2e",
  forbidOnly: true,
  // One reader at a time: the stack is somebody's running app.
  workers: 1,
  timeout: 180_000,
  expect: { timeout: 20_000 },
  reporter: "./e2e/quiet-reporter.ts",
  // Playwright writes a snapshot of the page beside every failure; "never" deletes it again.
  preserveOutput: "never",
  use: {
    baseURL: process.env.E2E_BASE_URL || "http://localhost:3000",
    trace: "off",
    screenshot: "off",
    video: "off",
    launchOptions: { executablePath: process.env.E2E_CHROME_PATH || undefined },
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } },
    { name: "phone", use: { ...devices["Pixel 7"], viewport: { width: 390, height: 844 } } },
  ],
});
