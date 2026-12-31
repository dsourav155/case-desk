import { plainAddress } from "@/lib/address";

const LAPTOP = "http://localhost:8000";

/** Where the API is. It ends up in the page's security policy, so only a plain address will do. */
export function readApiUrl(
	value: string | undefined,
	production: boolean,
): string {
	if (!value && !production) return LAPTOP;
	const address = plainAddress(value);
	if (address) return address;
	throw new Error(
		"NEXT_PUBLIC_API_URL must be the API's https address, without a path",
	);
}

// Written out in full, because Next.js replaces this exact text when it builds.
export const API_URL = readApiUrl(
	process.env.NEXT_PUBLIC_API_URL,
	process.env.NODE_ENV === "production",
);
