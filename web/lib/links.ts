import type { Route } from "next";

/** The code of this app. */
export const CODE = "https://github.com/dsourav155/case-desk";

export const workspacePath = (workspace: string) =>
	`/w/${encodeURIComponent(workspace)}` as Route;

export const documentsPath = (workspace: string) =>
	`${workspacePath(workspace)}/documents` as Route;

export const settingsPath = (workspace: string) =>
	`${workspacePath(workspace)}/settings` as Route;

/** What follows the # is never sent to a server, so the secret can't end up in a log. */
export const inviteAddress = (token: string) =>
	`${location.origin}/invite#${token}`;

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
