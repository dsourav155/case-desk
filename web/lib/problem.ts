import type { Code, Failure } from "@/lib/api/generated";

export interface Problem {
	code?: Code;
	message: string;
}

/** What went wrong, in words to show. Anything that isn't the API's own reply means no contact. */
export function problemOf(error: unknown, response?: Response): Problem {
	const known = (error as Partial<Failure> | undefined)?.error;
	if (!known?.message)
		return { message: "The API can't be reached right now. Please try again." };
	const wait = Number(response?.headers.get("Retry-After"));
	const message = wait
		? `${known.message} Wait ${inWords(wait)}.`
		: known.message;
	return { code: known.code, message };
}

export interface Reply<T> {
	data?: { data: T };
	error?: unknown;
	response?: Response;
}

/** What the API gave, or what went wrong. */
export function resultOf<T>({
	data,
	error,
	response,
}: Reply<T>):
	| { value: T; problem?: undefined }
	| { value?: undefined; problem: Problem } {
	return data ? { value: data.data } : { problem: problemOf(error, response) };
}

function inWords(seconds: number): string {
	const [size, unit] =
		seconds < 100
			? [1, "second"]
			: seconds < 6000
				? [60, "minute"]
				: [3600, "hour"];
	const count = Math.ceil(seconds / size);
	return `${count} ${unit}${count === 1 ? "" : "s"}`;
}
