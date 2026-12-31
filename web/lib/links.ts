import type { Route } from "next";

export const workspacePath = (workspace: string) =>
	`/w/${encodeURIComponent(workspace)}` as Route;

/** A page of a document in the app, with the quote to highlight, if any. */
export function sourcePath(
	workspace: string,
	document: string,
	page: number,
	start?: number,
	end?: number,
): Route {
	const quote =
		start === undefined || end === undefined
			? ""
			: `&start=${start}&end=${end}`;
	return `${workspacePath(workspace)}/documents/${encodeURIComponent(document)}?page=${page}${quote}` as Route;
}

/** The address of the original, if it is one that is safe to link to. */
export function safeAddress(address: string | null): URL | undefined {
	const url = address ? URL.parse(address) : null;
	return url?.protocol === "https:" ? url : undefined;
}
