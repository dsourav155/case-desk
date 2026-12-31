import { defineConfig } from "vitest/config";

// Builds and starts the real app with a database and the API (needs make setup and make db-up).
export default defineConfig({
	resolve: { alias: { "@": import.meta.dirname } },
	test: {
		include: ["tests/built/*.check.ts"],
		globalSetup: "tests/built/setup.ts",
		// They share one database, and some of them empty the table of users.
		fileParallelism: false,
	},
});
