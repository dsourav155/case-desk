const SPARE = 30_000; // replaced this long before it runs out, so none expires on its way

interface Held {
	token?: string;
	until: number;
}

let held: Promise<Held> | undefined;

async function fetchToken(): Promise<Held> {
	const asked = Date.now();
	const reply = await fetch("/api/auth/token").catch(() => undefined);
	if (!reply?.ok) return { until: 0 };
	const { token }: { token: string } = await reply.json();
	const { iat, exp } = JSON.parse(atob(token.split(".")[1] ?? ""));
	// Only how long it lasts counts, because this computer's clock may be wrong.
	return { token, until: asked + (exp - iat) * 1000 - SPARE };
}

/** The token for the API, or undefined when signed out. Kept in this page's memory only. */
export async function getToken(): Promise<string | undefined> {
	const before = held;
	if (before) {
		const { token, until } = await before;
		if (Date.now() < until) return token;
	}
	// Someone else may have asked for a new one while we waited.
	if (held === before) held = fetchToken();
	return (await held)?.token;
}

async function post(path: string, body: object): Promise<Response | undefined> {
	const reply = await fetch(`/api/auth${path}`, {
		method: "POST",
		headers: { "Content-Type": "application/json" },
		body: JSON.stringify(body),
	}).catch(() => undefined);
	held = undefined; // it belonged to whoever was here before
	return reply?.ok ? reply : undefined;
}

/** Whether this page has a token already. Asks nobody. */
export async function isSignedIn(): Promise<boolean> {
	return (await held)?.token !== undefined;
}

/** Whether it worked. */
export async function signInAsVisitor(): Promise<boolean> {
	return (await post("/sign-in/anonymous", {})) !== undefined;
}

/** GitHub's page to go to, or undefined if it didn't work. It sends people back to `back`. */
export async function startGitHubSignIn(
	back = "/",
): Promise<string | undefined> {
	const reply = await post("/sign-in/social", {
		provider: "github",
		callbackURL: back,
	});
	return reply && (await reply.json()).url;
}

export async function signOut(): Promise<boolean> {
	return (await post("/sign-out", {})) !== undefined;
}
