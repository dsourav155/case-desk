import { render, screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import type { ReactNode } from "react";
import { WorkspaceFrame } from "@/components/workspace-frame";

export const W = "http://localhost:8000/v1/workspaces/w1";
export const ok = (data: unknown, status = 200) =>
	HttpResponse.json(
		{ ok: true, data, error: null, request_id: "r" },
		{ status },
	);
export const refuse = (code: string, status: number, message: string) =>
	HttpResponse.json(
		{ ok: false, data: null, error: { code, message }, request_id: "r" },
		{ status },
	);

export const signedOut = http.get(
	"*/api/auth/token",
	() => new HttpResponse(null, { status: 401 }),
);
export const workspaceFor = (role: string, more: object = {}) =>
	http.get(W, () =>
		ok({
			id: "w1",
			name: "Private case",
			is_sample: false,
			role,
			retention_days: null,
			answer_retention_days: 30,
			...more,
		}),
	);

/** jsdom has no dialogs. Focus is tested in a real browser. */
export function addDialogs() {
	HTMLDialogElement.prototype.showModal = function () {
		this.open = true;
	};
	HTMLDialogElement.prototype.close = function () {
		this.open = false;
		this.dispatchEvent(new Event("close"));
	};
}

export async function openDesk(children: ReactNode) {
	const view = render(<WorkspaceFrame id="w1">{children}</WorkspaceFrame>);
	await screen.findByRole("heading", { name: "Private case" });
	return view;
}
