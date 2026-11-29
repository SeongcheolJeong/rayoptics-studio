import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  workers: 1,
  timeout: 90_000,
  use: {
    channel: process.env.STUDIO_BROWSER_CHANNEL,
    viewport: { width: 1440, height: 900 },
  },
  reporter: "list",
});
