import { getMigrations } from "better-auth/db/migration";
import { HttpResponse, http } from "msw";
import { setupServer } from "msw/node";
import pg from "pg";
import {
	afterAll,
	afterEach,
	beforeAll,
	beforeEach,
	expect,
	inject,
	test,
} from "vitest";
import { createAuth, handle } from "@/lib/auth";

const { database } = inject("place");
const ORIGIN = "https://desk.example.com";
const settings = {
	databaseUrl: database,
	origin: ORIGIN,
	secret: "x".repeat(32),
	github: { clientId: "app-id", clientSecret: "app-secret" },
};
const auth = createAuth(settings);
const db = new pg.Pool({ connectionString: database });
let person = { id: 7, login: "ann", name: "Ann", email: "ann@example.com" };

const github = setupServer(
	http.post("https://github.com/login/oauth/access_token", () =>
		HttpResponse.json({
			access_token: "github-token",
			token_type: "bearer",
			scope: "read:user",
		}),
	),
	http.get("https://api.github.com/user", () =>
		HttpResponse.json({ ...person, avatar_url: "https://example.com/a.png" }),
	),
	http.get("https://api.github.com/user/emails", () =>
		HttpResponse.json([{ email: person.email, primary: true, verified: true }]),
	),
);
beforeAll(() => github.listen({ onUnhandledFrame: "error" }));
// The signing key stays: the running app uses it too, with another secret.
beforeEach(() => db.query('DELETE FROM auth.jwks; DELETE FROM auth."user"'));
afterEach(() => db.query("DELETE FROM auth.jwks"));
afterAll(async () => {
	github.close();
	await db.end();
	await auth.options.database.end();
});

/** A browser with cookies, talking to the app without a network. */
function browser() {
	const cookies = new Map<string, string>();
	const seen: string[] = [];
	async function open(
		path: string,
		body?: object,
		headers: Record<string, string> = {},
	) {
		const reply = await handle(
			auth,
			new Request(
				path.startsWith("http") ? path : `${ORIGIN}/api/auth${path}`,
				{
					method: body ? "POST" : "GET",
					headers: {
						origin: ORIGIN,
						"content-type": "application/json",
						"user-agent": "a-browser",
						"x-forwarded-for": "203.0.113.9",
						cookie: [...cookies]
							.map(([name, value]) => `${name}=${value}`)
							.join("; "),
						...headers,
					},
					body: body && JSON.stringify(body),
				},
			),
		);
		for (const line of reply.headers.getSetCookie()) {
			seen.push(line);
			const [, name = "", value = ""] = line.match(/^([^=]+)=([^;]*)/) ?? [];
			if (value) cookies.set(name, value);
			else cookies.delete(name);
		}
		return reply;
	}
	async function signInWithGitHub() {
		const start = await open("/sign-in/social", {
			provider: "github",
			callbackURL: "/",
		});
		const { url } = await start.json();
		const state = new URL(url).searchParams.get("state");
		return {
			url: new URL(url),
			back: await open(`/callback/github?code=c&state=${state}`),
		};
	}
	async function claims() {
		const { token } = await (await open("/token")).json();
		return JSON.parse(Buffer.from(token.split(".")[1], "base64url").toString());
	}
	return { open, seen, signInWithGitHub, claims };
}

const rows = async (query: string) => (await db.query(query)).rows;

test("the database has exactly what the installed library expects", async () => {
	const { toBeCreated, toBeAdded } = await getMigrations(auth.options);
	expect(toBeCreated).toEqual([]);
	expect(toBeAdded).toEqual([]);
});

test("a member signs in with GitHub, and we ask for no more than a profile", async () => {
	const ann = browser();
	const { url, back } = await ann.signInWithGitHub();
	expect(url.origin + url.pathname).toBe(
		"https://github.com/login/oauth/authorize",
	);
	expect(url.searchParams.get("scope")?.split(" ").sort()).toEqual([
		"read:user",
		"user:email",
	]);
	expect(url.searchParams.get("redirect_uri")).toBe(
		`${ORIGIN}/api/auth/callback/github`,
	);
	expect(back.status).toBe(302);
	expect(back.headers.get("location")).toBe("/");
	const [user] = await rows('SELECT id, name, email FROM auth."user"');
	expect(user).toMatchObject({ name: "Ann", email: "ann@example.com" });
	expect(await ann.claims()).toMatchObject({ sub: user.id, anon: false });
});

test("the same person gets the same id next time, also with a new address", async () => {
	const first = browser();
	await first.signInWithGitHub();
	person = { ...person, email: "new@example.com" };
	const second = browser();
	await second.signInWithGitHub();
	expect((await second.claims()).sub).toBe((await first.claims()).sub);
});

test("GitHub's token, the IP address and the browser are not kept", async () => {
	for (let times = 0; times < 2; times++) await browser().signInWithGitHub();
	const everything = JSON.stringify([
		await rows('SELECT * FROM auth."user"'),
		await rows("SELECT * FROM auth.account"),
		await rows("SELECT * FROM auth.session"),
		await rows("SELECT * FROM auth.verification"),
	]);
	expect(everything).toContain("example.com");
	for (const secret of ["github-token", "203.0.113.9", "a-browser"]) {
		expect(everything).not.toContain(secret);
	}
});

test("a visitor who signs in with GitHub becomes a member with a new id", async () => {
	const ann = browser();
	await ann.open("/sign-in/anonymous", {});
	const before = await ann.claims();
	expect(before.anon).toBe(true);
	await ann.signInWithGitHub();
	const after = await ann.claims();
	expect(after.anon).toBe(false);
	expect(after.sub).not.toBe(before.sub);
	expect(await rows('SELECT 1 FROM auth."user"')).toHaveLength(1);
});

test("the session cookie can't be read by scripts or sent by other sites", async () => {
	const ann = browser();
	await ann.open("/sign-in/anonymous", {});
	const cookie = ann.seen.find((line) => line.includes("session_token"));
	expect(cookie).toMatch(/^__Secure-/);
	for (const rule of ["HttpOnly", "Secure", "SameSite=Lax"])
		expect(cookie).toContain(rule);
});

test("yesterday's visitors are deleted when the next one comes", async () => {
	const old = browser();
	await old.open("/sign-in/anonymous", {});
	const member = browser();
	await member.signInWithGitHub();
	await db.query(
		`UPDATE auth."user" SET "createdAt" = now() - interval '25 hours'`,
	);
	const recent = browser();
	await recent.open("/sign-in/anonymous", {});
	await browser().open("/sign-in/anonymous", {});
	expect((await old.open("/token")).status).toBe(401);
	expect((await recent.open("/token")).status).toBe(200);
	expect((await member.open("/token")).status).toBe(200);
	expect(await rows("SELECT 1 FROM auth.session")).toHaveLength(3);
});

test("only the addresses we use exist", async () => {
	const ann = browser();
	await ann.open("/sign-in/anonymous", {});
	const closed = [
		"/get-session",
		"/list-sessions",
		"/list-accounts",
		"/ok",
		"/error",
		"/",
		"",
	];
	for (const path of closed)
		expect([path, (await ann.open(path)).status]).toEqual([path, 404]);
	for (const path of [
		"/update-user",
		"/sign-up/email",
		"/get-access-token",
		"/callback/google",
	]) {
		expect([path, (await ann.open(path, {})).status]).toEqual([path, 404]);
	}
});

test("another site can't sign someone in or out, or be the place to return to", async () => {
	const ann = browser();
	await ann.open("/sign-in/anonymous", {});
	const other = { origin: "https://evil.example.com" };
	expect((await ann.open("/sign-out", {}, other)).status).toBe(403);
	expect((await ann.open("/token")).status).toBe(200);
	const away = { provider: "github", callbackURL: "https://evil.example.com" };
	expect((await ann.open("/sign-in/social", away)).status).toBe(403);
});

test("a cancelled or made-up GitHub reply leads back to the start page", async () => {
	for (const query of ["error=access_denied", "code=c&state=made-up"]) {
		const reply = await browser().open(`/callback/github?${query}`);
		expect(reply.status).toBe(302);
		const to = new URL(reply.headers.get("location") ?? "", ORIGIN);
		expect(to.origin + to.pathname).toBe(`${ORIGIN}/`);
		expect(to.searchParams.has("error")).toBe(true);
	}
	expect(await rows('SELECT 1 FROM auth."user"')).toHaveLength(0);
});

test("without GitHub settings, only visitors can sign in", async () => {
	const visitorsOnly = createAuth({ ...settings, github: null });
	const reply = await handle(
		visitorsOnly,
		new Request(`${ORIGIN}/api/auth/sign-in/social`, {
			method: "POST",
			headers: { origin: ORIGIN, "content-type": "application/json" },
			body: JSON.stringify({ provider: "github" }),
		}),
	);
	expect(reply.status).toBe(404);
	await visitorsOnly.options.database.end();
});
