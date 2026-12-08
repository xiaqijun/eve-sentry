import { defineConfig } from "@playwright/test";

const url = "http://127.0.0.1:4178";
const executablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE;

export default defineConfig({
  testDir: "./e2e",
  testMatch: "**/*.browser.ts",
  workers: 2,
  reporter: "list",
  use: {
    baseURL: url,
    trace: "retain-on-failure",
    launchOptions: executablePath ? { executablePath } : undefined,
  },
  projects: [
    { name: "desktop", use: { viewport: { width: 1440, height: 900 } } },
    { name: "mobile", use: { viewport: { width: 390, height: 760 }, hasTouch: true, colorScheme: "dark" } },
    { name: "short-viewport", use: { viewport: { width: 390, height: 420 }, hasTouch: true } },
  ],
  webServer: {
    command: "npm run preview -- --host 127.0.0.1 --port 4178 --strictPort",
    url,
  },
});
