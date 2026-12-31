import { HttpResponse, http } from "msw";
import { setupServer } from "msw/node";
import {
	afterAll,
	afterEach,
	beforeAll,
	beforeEach,
	expect,
	test,
	vi,
} from "vitest";
import { workspacesListMine } from "@/lib/api";
import { getToken, signOut } from "@/lib/session";

const MINUTE = 60_000;
let given = 0;

/** A token as the server makes it. Only its times matter to the page. */
function token(name: string, serverTime = Date.now()) {
	const iat = Math.floor(serverTime / 1000);
	return `head.${btoa(JSON.stringify({ iat, exp: iat + 300, name }))}.signature`;
}

const server = setupServer();
beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
beforeEach(async () => {
	given = 0;
	vi.useFakeTimers({ toFake: ["Date"], now: new Date("2027-01-01T12:00:00Z") });
	server.use(
		http.get("*/api/auth/token", () =>
			HttpResponse.json({ token: token(`t${++given}`) }),
		),
		http.post("*/api/auth/sign-out", () =>
			HttpResponse.json({ success: true }),
		),
	);
	await signOut();
});
afterEach(() => {
	server.resetHandlers();
	vi.useRealTimers();
});
afterAll(() => server.close());

test("a token is used again while it is good", async () => {
	const first = await getToken();
	vi.setSystemTime(Date.now() + 4 * MINUTE);
	expect(await getToken()).toBe(first);
	expect(given).toBe(1);
});

test("a token about to run out is quietly replaced", async () => {
	const first = await getToken();
	vi.setSystemTime(Date.now() + 4.6 * MINUTE);
	expect(await getToken()).not.toBe(first);
	expect(given).toBe(2);
});

test("a computer whose clock is wrong doesn't matter", async () => {
	server.use(
		http.get("*/api/auth/token", () => {
			given++;
			return HttpResponse.json({ token: token("t", Date.now() - 60 * MINUTE) });
		}),
	);
	await getToken();
	await getToken();
	expect(given).toBe(1);
});

test("several calls at once ask for one token", async () => {
	const all = await Promise.all([getToken(), getToken(), getToken()]);
	expect(new Set(all).size).toBe(1);
	expect(given).toBe(1);
});

test("several calls that find an old token ask for one new one", async () => {
	await getToken();
	vi.setSystemTime(Date.now() + 5 * MINUTE);
	const all = await Promise.all([getToken(), getToken(), getToken()]);
	expect(new Set(all).size).toBe(1);
	expect(given).toBe(2);
});

test("signed out means no token, and signing in later works", async () => {
	server.use(
		http.get(
			"*/api/auth/token",
			() => new HttpResponse(null, { status: 401 }),
			{ once: true },
		),
	);
	expect(await getToken()).toBeUndefined();
	expect(await getToken()).toBeDefined();
});

test("one failure doesn't stick", async () => {
	server.use(
		http.get("*/api/auth/token", () => HttpResponse.error(), { once: true }),
	);
	expect(await getToken()).toBeUndefined();
	expect(await getToken()).toBeDefined();
});

test("signing out forgets the token", async () => {
	await getToken();
	await signOut();
	await getToken();
	expect(given).toBe(2);
});

test("signing out while a token is on its way forgets that one too", async () => {
	const early = getToken();
	await signOut();
	const late = await getToken();
	expect(late).not.toBe(await early);
});

test("API calls carry the token, and it is saved nowhere", async () => {
	let header: string | null = null;
	server.use(
		http.get("http://localhost:8000/v1/workspaces", ({ request }) => {
			header = request.headers.get("authorization");
			return HttpResponse.json({ ok: true, data: [], request_id: "r" });
		}),
	);
	await workspacesListMine();
	expect(header).toBe(`Bearer ${await getToken()}`);
	expect(localStorage).toHaveLength(0);
	expect(sessionStorage).toHaveLength(0);
	expect(document.cookie).toBe("");
});
