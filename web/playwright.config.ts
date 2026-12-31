import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
	testDir: "e2e",
	outputDir: "node_modules/.cache/playwright", // pictures of failures, never committed
	globalSetup: "./e2e/setup.ts",
	forbidOnly: !!process.env.CI,
	reporter: "list",
	timeout: 20_000,
	use: { ...devices["Desktop Chrome"], screenshot: "only-on-failure" },
});
