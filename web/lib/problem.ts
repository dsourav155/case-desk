import type { Failure } from "@/lib/api";

export interface Problem {
	code?: Failure["error"]["code"];
	message: string;
}

/** What went wrong, in words to show. Anything that isn't the API's own reply means no contact. */
export function problemOf(error: unknown): Problem {
	const known = (error as Partial<Failure> | undefined)?.error;
	return known?.message
		? { code: known.code, message: known.message }
		: { message: "The API can't be reached right now. Please try again." };
}
