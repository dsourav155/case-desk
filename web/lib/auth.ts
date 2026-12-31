import { betterAuth } from "better-auth";
import { anonymous, jwt } from "better-auth/plugins";
import pg from "pg";
import { readSettings, type Settings } from "@/lib/settings";

const HOUR = 60 * 60;

/** Sign-in with GitHub or as a visitor, and the short-lived tokens that the API checks. */
export function createAuth({ databaseUrl, origin, secret, github }: Settings) {
	const database = new pg.Pool({
		connectionString: databaseUrl,
		options: "-c search_path=auth",
		max: 3,
	});
	return betterAuth({
		database,
		baseURL: origin,
		secret,
		socialProviders: github ? { github } : {},
		onAPIError: { errorURL: `${origin}/` },
		logger: { level: "error" },
		telemetry: { enabled: false },
		// Refuses requests from other sites. Said out loud, because it is off by default in tests.
		advanced: { disableOriginCheck: false },
		// Counted in memory, so addresses are saved nowhere.
		rateLimit: {
			customRules: { "/sign-in/anonymous": { window: HOUR, max: 10 } },
		},
		plugins: [
			anonymous(),
			jwt({
				disableSettingJwtHeader: true,
				jwt: {
					issuer: origin,
					audience: "case-desk-api",
					expirationTime: "5m",
					// Without this, the token would hold the person's name and email address.
					definePayload: ({ user }) => ({ anon: user.isAnonymous === true }),
				},
			}),
		],
		// GitHub only tells us who someone is. We never act for them, so its token isn't kept.
		account: { updateAccountOnSignIn: false },
		databaseHooks: {
			account: {
				create: {
					before: async (account) => ({
						data: {
							...account,
							accessToken: null,
							refreshToken: null,
							idToken: null,
						},
					}),
				},
			},
			session: {
				create: {
					before: async (session) => ({
						data: { ...session, ipAddress: null, userAgent: null },
					}),
				},
			},
			user: {
				create: {
					before: async () => {
						// No clock runs here, so the next person in cleans up after old visitors.
						await database.query(
							`DELETE FROM "user" WHERE "isAnonymous" AND "createdAt" < now() - interval '1 day'`,
						);
					},
				},
			},
		},
	});
}

type Auth = ReturnType<typeof createAuth>;

// The library answers at about 30 addresses. One shows the session's secret to scripts.
const OPEN = new Set([
	"POST /sign-in/anonymous",
	"POST /sign-in/social",
	"GET /callback/github",
	"POST /sign-out",
	"GET /token",
	"GET /jwks",
]);

export async function handle(auth: Auth, request: Request): Promise<Response> {
	const path = new URL(request.url).pathname.replace(/^\/api\/auth/, "");
	if (!OPEN.has(`${request.method} ${path}`))
		return new Response(null, { status: 404 });
	return auth.handler(request);
}

let auth: Auth | undefined;

/** Made on first use, because a build has no settings. */
export function getAuth(): Auth {
	auth ??= createAuth(readSettings(process.env));
	return auth;
}
