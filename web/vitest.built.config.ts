import { defineConfig } from "vitest/config";

// Builds the real app and starts it, so it is slower than the other tests.
export default defineConfig({
	test: { include: ["tests/built/*.check.ts"], hookTimeout: 180_000 },
});
