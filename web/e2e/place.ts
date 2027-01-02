import { createHmac, randomUUID } from "node:crypto";
import { AxeBuilder } from "@axe-core/playwright";
import { test as base, expect, type Page } from "@playwright/test";
import pg from "pg";
import type { Place } from "../tests/built/place";

export { expect };

/** Every test also fails if the browser reports an error, such as something the policy blocks. */
export const test = base.extend<{ place: Place; complaints: string[] }>({
	// biome-ignore lint/correctness/noEmptyPattern: Playwright reads the names from here
	place: async ({}, use) => use(JSON.parse(process.env.PLACE ?? "")),
	baseURL: async ({ place }, use) => use(place.address),
	complaints: [
		async ({ page }, use) => {
			const complaints: string[] = [];
			page.on("console", (message) => {
				if (message.type() === "error") complaints.push(message.text());
			});
			page.on("pageerror", (error) => complaints.push(error.message));
			await use(complaints);
			expect(complaints).toEqual([]);
		},
		{ auto: true },
	],
});

/** Signs someone in as if they had come back from GitHub. Their user id. */
export async function signIn(page: Page, place: Place): Promise<string> {
	const id = randomUUID();
	const token = randomUUID();
	const web = new pg.Client(place.database);
	await web.connect();
	await web.query(
		`INSERT INTO auth."user" (id, name, email, "emailVerified", "isAnonymous")
			VALUES ($1, 'Ann', $1 || '@example.com', true, false)`,
		[id],
	);
	await web.query(
		`INSERT INTO auth.session (id, "expiresAt", token, "updatedAt", "userId")
			VALUES ($1, now() + interval '1 hour', $2, now(), $3)`,
		[randomUUID(), token, id],
	);
	await web.end();
	const secret = place.secrets.BETTER_AUTH_SECRET ?? "";
	const signature = createHmac("sha256", secret).update(token).digest("base64");
	await page.context().addCookies([
		{
			name: "better-auth.session_token",
			value: encodeURIComponent(`${token}.${signature}`),
			url: place.address,
		},
	]);
	return id;
}

export async function signInAsOwner(page: Page, place: Place): Promise<string> {
	const id = await signIn(page, place);
	const api = new pg.Client(place.apiDatabase);
	await api.connect();
	await api.query(
		"INSERT INTO app.memberships (workspace_id, user_id, role) VALUES ($1, $2, 'owner')",
		[place.private, id],
	);
	await api.end();
	return id;
}

/** Asks the API directly, as whoever is signed in. */
export async function api(page: Page, place: Place, method: string, path = "") {
	const { token } = await (await page.request.get("/api/auth/token")).json();
	return page.request.fetch(
		`${place.api}/v1/workspaces/${place.private}${path}`,
		{ method, headers: { authorization: `Bearer ${token}` } },
	);
}

/**
 * The API reads only a few files at once, and asks others to try again. The tests run side by
 * side, so they do what it asks.
 */
export async function whenFree<T extends { status(): number }>(
	send: () => Promise<T>,
): Promise<T> {
	for (let tries = 0; ; tries++) {
		const reply = await send();
		if (reply.status() !== 503 || tries === 20) return reply;
		await new Promise((resolve) => setTimeout(resolve, 250));
	}
}

/** The same for uploads from the page itself. */
export async function uploadWhenFree(page: Page, place: Place) {
	const documents = `${place.api}/v1/workspaces/${place.private}/documents`;
	await page.route(documents, async (route) => {
		if (route.request().method() !== "POST") return route.continue();
		await route.fulfill({ response: await whenFree(() => route.fetch()) });
	});
}

/** Uploads a text document and waits until it can be searched. */
export async function upload(
	page: Page,
	place: Place,
	name: string,
	text: string,
) {
	const { token } = await (await page.request.get("/api/auth/token")).json();
	const documents = `${place.api}/v1/workspaces/${place.private}/documents`;
	const headers = { authorization: `Bearer ${token}` };
	const sent = await whenFree(() =>
		page.request.post(documents, {
			headers: {
				...headers,
				"content-type": "application/octet-stream",
				"x-file-name": encodeURIComponent(name),
			},
			data: Buffer.from(text),
		}),
	);
	expect(sent.ok()).toBe(true);
	const { id } = (await sent.json()).data;
	await expect
		.poll(async () => {
			const reply = await page.request.get(`${documents}/${id}`, { headers });
			return (await reply.json()).data.status;
		})
		.toBe("ready");
}

/** What the checker finds wrong, as "rule: element". Its rules are those of WCAG 2.2, A and AA. */
export async function mistakes(page: Page, screen: string) {
	const { violations } = await new AxeBuilder({ page })
		.withTags([
			"wcag2a",
			"wcag2aa",
			"wcag21a",
			"wcag21aa",
			"wcag22aa",
			"best-practice",
		])
		.analyze();
	return violations.flatMap(({ id, nodes }) =>
		nodes.map((it) => `${screen} · ${id}: ${it.target}`),
	);
}
