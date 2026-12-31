const LAPTOP = "http://localhost:8000";

/** Where the API is. It ends up in the page's security policy, so only a plain address will do. */
export function readApiUrl(
	value: string | undefined,
	production: boolean,
): string {
	if (!value && !production) return LAPTOP;
	const url = URL.canParse(value ?? "") ? new URL(value ?? "") : null;
	const local = url?.hostname === "localhost" || url?.hostname === "127.0.0.1";
	const safe =
		url?.protocol === "https:" || (url?.protocol === "http:" && local);
	if (!url || !safe || url.href !== `${url.origin}/`) {
		throw new Error(
			"NEXT_PUBLIC_API_URL must be the API's https address, without a path",
		);
	}
	return url.origin;
}

// Written out in full, because Next.js replaces this exact text when it builds.
export const API_URL = readApiUrl(
	process.env.NEXT_PUBLIC_API_URL,
	process.env.NODE_ENV === "production",
);
