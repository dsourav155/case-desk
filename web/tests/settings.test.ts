import { expect, test } from "vitest";
import { readSettings } from "@/lib/settings";

const GOOD = {
	DATABASE_URL: "postgresql://web:web@127.0.0.1:5433/casedesk",
	BETTER_AUTH_URL: "http://localhost:3000",
	BETTER_AUTH_SECRET: "s".repeat(32),
	GITHUB_CLIENT_ID: "id",
	GITHUB_CLIENT_SECRET: "secret",
};

test("reads the settings", () => {
	expect(readSettings(GOOD)).toEqual({
		databaseUrl: GOOD.DATABASE_URL,
		origin: "http://localhost:3000",
		secret: GOOD.BETTER_AUTH_SECRET,
		github: { clientId: "id", clientSecret: "secret" },
	});
});

test("works without GitHub", () => {
	const settings = readSettings({
		...GOOD,
		GITHUB_CLIENT_ID: "",
		GITHUB_CLIENT_SECRET: "",
	});
	expect(settings.github).toBeNull();
});

test.each([
	["DATABASE_URL", ""],
	["BETTER_AUTH_SECRET", ""],
	["BETTER_AUTH_SECRET", "too short"],
	["BETTER_AUTH_URL", ""],
	["BETTER_AUTH_URL", "http://example.com"],
	["GITHUB_CLIENT_SECRET", ""],
	["GITHUB_CLIENT_ID", ""],
	// A database elsewhere must be reached over an encrypted connection.
	["DATABASE_URL", "postgresql://web:hidden@db.example.com/casedesk"],
	[
		"DATABASE_URL",
		"postgresql://web:hidden@db.example.com/casedesk?sslmode=disable",
	],
])("names %s when it is %j, and never shows a value", (name, value) => {
	expect(() => readSettings({ ...GOOD, [name]: value })).toThrow(name);
	expect(() => readSettings({ ...GOOD, [name]: value })).not.toThrow(
		/hidden|too short|sssss/,
	);
});

test("accepts a database elsewhere over an encrypted connection", () => {
	const url =
		"postgresql://web:hidden@db.example.com/casedesk?sslmode=verify-full";
	expect(readSettings({ ...GOOD, DATABASE_URL: url }).databaseUrl).toBe(url);
});
