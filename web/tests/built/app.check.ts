import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, inject, test } from "vitest";

const root = join(import.meta.dirname, "../..");
const { address, api: API, sample } = inject("place");
const INSIDE = `/w/${sample}`;
const SOURCE = `/w/${sample}/documents/${sample}?page=1&start=0&end=5`;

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
	[INSIDE, 200],
	[SOURCE, 200],
	[`${INSIDE}/documents`, 200],
	[`${INSIDE}/settings`, 200],
	["/invite", 200],
	["/privacy", 200],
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
	expect(reply.headers.get("x-version")).toBe("0123456");
});

test.each([
	"/",
	INSIDE,
	SOURCE,
	`${INSIDE}/documents`,
	`${INSIDE}/settings`,
	"/invite",
	"/privacy",
	"/no-such-page",
])("%s has nothing the browser would block", async (path) => {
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
});

test("scripts and styles have the headers too", async () => {
	const html = await (await fetch(address)).text();
	const file = html.match(/\/_next\/static\/[^"]+\.css/)?.[0];
	const reply = await fetch(address + file);
	expect(reply.status).toBe(200);
	expect(reply.headers.get("x-content-type-options")).toBe("nosniff");
});

test.each([
	[INSIDE, "Ask · case-desk"],
	[SOURCE, "Source · case-desk"],
	[`${INSIDE}/documents`, "Documents · case-desk"],
	[`${INSIDE}/settings`, "Settings · case-desk"],
	["/invite", "Join a case · case-desk"],
])("%s has the title %s", async (path, title) => {
	expect(await (await fetch(address + path)).text()).toContain(
		`<title>${title}</title>`,
	);
});
