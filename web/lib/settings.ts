import { plainAddress } from "@/lib/address";

export interface Settings {
	databaseUrl: string;
	origin: string;
	secret: string;
	github: { clientId: string; clientSecret: string } | null;
}

/** The server's settings. A problem names the setting, never its value. */
export function readSettings(
	env: Record<string, string | undefined>,
): Settings {
	const databaseUrl = env.DATABASE_URL ?? "";
	if (!URL.canParse(databaseUrl))
		throw new Error("DATABASE_URL is missing or not an address");
	const { hostname, searchParams } = new URL(databaseUrl);
	const local = hostname === "localhost" || hostname === "127.0.0.1";
	if (!local && searchParams.get("sslmode") !== "verify-full") {
		throw new Error("DATABASE_URL must end with sslmode=verify-full");
	}
	const origin = plainAddress(env.BETTER_AUTH_URL);
	if (!origin)
		throw new Error(
			"BETTER_AUTH_URL must be this app's https address, without a path",
		);
	const secret = env.BETTER_AUTH_SECRET ?? "";
	if (secret.length < 32)
		throw new Error("BETTER_AUTH_SECRET needs at least 32 characters");
	const clientId = env.GITHUB_CLIENT_ID;
	const clientSecret = env.GITHUB_CLIENT_SECRET;
	if (!clientId !== !clientSecret) {
		throw new Error(
			"GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET belong together",
		);
	}
	return {
		databaseUrl,
		origin,
		secret,
		github: clientId && clientSecret ? { clientId, clientSecret } : null,
	};
}
