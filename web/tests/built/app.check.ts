import { type ChildProcess, execFileSync, spawn } from "node:child_process";
import { readdirSync, readFileSync } from "node:fs";
import { createServer } from "node:net";
import { join } from "node:path";
import { afterAll, beforeAll, expect, test, vi } from "vitest";

const root = join(import.meta.dirname, "../..");
const API = "https://api.example.com";
// What the app's server will know. None of it may reach a browser.
const SECRETS = {
	DATABASE_URL: "postgres://planted-secret-database",
	BETTER_AUTH_SECRET: "planted-secret-sign-in",
	GITHUB_CLIENT_SECRET: "planted-secret-github",
};
const env = {
	...process.env,
	...SECRETS,
	NODE_ENV: "production" as const,
	NEXT_PUBLIC_API_URL: API,
	NEXT_TELEMETRY_DISABLED: "1",
};
let app: ChildProcess;
let address: string;

function freePort(): Promise<number> {
	return new Promise((resolve) => {
		const server = createServer().listen(0, "127.0.0.1", () => {
			const { port } = server.address() as { port: number };
			server.close(() => resolve(port));
		});
	});
}

beforeAll(async () => {
	const next = join(root, "node_modules/next/dist/bin/next");
	execFileSync(process.execPath, [next, "build"], {
		cwd: root,
		env,
		stdio: "pipe",
	});
	const port = await freePort();
	address = `http://127.0.0.1:${port}`;
	app = spawn(
		process.execPath,
		[next, "start", "-H", "127.0.0.1", "-p", `${port}`],
		{
			cwd: root,
			env,
			stdio: "ignore",
		},
	);
	await vi.waitFor(
		async () => expect((await fetch(address)).status).toBe(200),
		20_000,
	);
});
afterAll(() => {
	app?.kill();
});

function browserFiles(): string[] {
	return readdirSync(join(root, ".next/static"), {
		recursive: true,
		withFileTypes: true,
	})
		.filter((entry) => entry.isFile())
		.map((entry) => join(entry.parentPath, entry.name));
}

test("nothing secret is in the files a browser gets", async () => {
	const files = browserFiles();
	expect(files.length).toBeGreaterThan(3);
	const texts = files.map((file) => readFileSync(file, "utf8"));
	texts.push(await (await fetch(address)).text());
	// The one setting meant for the browser is there, so the search itself works.
	expect(texts.some((text) => text.includes(API))).toBe(true);
	const leaks = texts.filter((text) => text.includes("planted-secret"));
	expect(leaks).toHaveLength(0);
});

test.each([
	["/", 200],
	["/no-such-page", 404],
])("%s has the security headers", async (path, status) => {
	const reply = await fetch(address + path);
	expect(reply.status).toBe(status);
	expect(reply.headers.get("content-security-policy")).toContain(
		`connect-src 'self' ${API};`,
	);
	expect(reply.headers.get("x-content-type-options")).toBe("nosniff");
	expect(reply.headers.get("x-frame-options")).toBe("DENY");
	expect(reply.headers.get("referrer-policy")).toBe("no-referrer");
	expect(reply.headers.get("x-powered-by")).toBeNull();
});

test.each(["/", "/no-such-page"])(
	"%s has nothing the browser would block",
	async (path) => {
		const reply = await fetch(address + path);
		const html = await reply.text();
		const nonce = reply.headers
			.get("content-security-policy")
			?.match(/'nonce-([^']+)'/)?.[1];
		const tags = html.match(/<(script|style)\b[^>]*>/g) ?? [];
		expect(tags.length).toBeGreaterThan(0);
		for (const tag of tags) expect(tag).toContain(`nonce="${nonce}"`);
		expect(html).not.toMatch(/<[^>]+\sstyle="/);
		expect(html).not.toMatch(/<[^>]+\son\w+="/);
	},
);

test("scripts and styles have the headers too", async () => {
	const html = await (await fetch(address)).text();
	const file = html.match(/\/_next\/static\/[^"]+\.css/)?.[0];
	const reply = await fetch(address + file);
	expect(reply.status).toBe(200);
	expect(reply.headers.get("x-content-type-options")).toBe("nosniff");
});
