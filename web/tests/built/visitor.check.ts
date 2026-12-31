import { expect, inject, test } from "vitest";

const place = inject("place");
const { address, api } = place;

async function visitor() {
	const reply = await fetch(`${address}/api/auth/sign-in/anonymous`, {
		method: "POST",
		headers: { origin: address, "content-type": "application/json" },
		body: "{}",
	});
	expect(reply.status).toBe(200);
	const cookie = reply.headers.get("set-cookie")?.split(";")[0] ?? "";
	return { cookie };
}

async function tokenFor(cookie: string): Promise<string> {
	const reply = await fetch(`${address}/api/auth/token`, {
		headers: { cookie },
	});
	expect(reply.status).toBe(200);
	return (await reply.json()).token;
}

function ask(path: string, token: string, init: RequestInit = {}) {
	return fetch(api + path, {
		...init,
		headers: {
			authorization: `Bearer ${token}`,
			"content-type": "application/json",
		},
	});
}

test("a visitor can open the sample and nothing else", async () => {
	const token = await tokenFor((await visitor()).cookie);
	const mine = await (await ask("/v1/workspaces", token)).json();
	expect(mine.data).toMatchObject([{ id: place.sample, role: "visitor" }]);
	expect(
		(await ask(`/v1/workspaces/${place.sample}/documents`, token)).status,
	).toBe(200);
	expect(
		(await ask(`/v1/workspaces/${place.private}/documents`, token)).status,
	).toBe(404);
	const others = await ask(`/v1/workspaces/${place.private}`, token);
	expect((await others.json()).error.code).toBe("NOT_FOUND");
	const change = { method: "PATCH", body: '{"retention_days":1}' };
	expect(
		(await ask(`/v1/workspaces/${place.sample}`, token, change)).status,
	).toBe(403);
});

test("the token holds an id and a visitor flag, for five minutes", async () => {
	const token = await tokenFor((await visitor()).cookie);
	const [head = "", body = ""] = token.split(".");
	const read = (part: string) =>
		JSON.parse(Buffer.from(part, "base64url").toString());
	expect(read(head)).toEqual({ alg: "EdDSA", kid: expect.any(String) });
	const claims = read(body);
	expect(claims).toEqual({
		sub: expect.any(String),
		anon: true,
		iss: address,
		aud: "case-desk-api",
		iat: expect.any(Number),
		exp: claims.iat + 300,
	});
});

test("the start page knows who is signed in", async () => {
	expect(await (await fetch(address)).text()).toContain("Try the sample case");
	const { cookie } = await visitor();
	const html = await (await fetch(address, { headers: { cookie } })).text();
	expect(html).not.toContain("Try the sample case");
	expect(html).toContain("Sign out");
});

test("no session, no token", async () => {
	expect((await fetch(`${address}/api/auth/token`)).status).toBe(401);
	const { cookie } = await visitor();
	const out = await fetch(`${address}/api/auth/sign-out`, {
		method: "POST",
		headers: { origin: address, cookie, "content-type": "application/json" },
		body: "{}",
	});
	expect(out.status).toBe(200);
	expect(
		(await fetch(`${address}/api/auth/token`, { headers: { cookie } })).status,
	).toBe(401);
});

test("one address can't make visitors without end", async () => {
	const statuses: number[] = [];
	for (let count = 0; count < 11; count++) {
		const reply = await fetch(`${address}/api/auth/sign-in/anonymous`, {
			method: "POST",
			headers: {
				origin: address,
				"content-type": "application/json",
				"x-forwarded-for": "203.0.113.50",
			},
			body: "{}",
		});
		statuses.push(reply.status);
	}
	expect(statuses).toEqual([...Array(10).fill(200), 429]);
});
