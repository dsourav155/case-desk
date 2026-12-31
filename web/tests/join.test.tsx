import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { setupServer } from "msw/node";
import {
	afterAll,
	afterEach,
	beforeAll,
	beforeEach,
	expect,
	test,
	vi,
} from "vitest";
import { Join } from "@/components/join";
import { ok, refuse, signedOut } from "./helpers";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
const ACCEPT = "http://localhost:8000/v1/invites/accept";

const server = setupServer();
beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
beforeEach(() => {
	server.use(signedOut);
	sessionStorage.clear();
	history.replaceState(null, "", "/invite#s3cret");
});
afterEach(() => {
	cleanup();
	server.resetHandlers();
	push.mockClear();
});
afterAll(() => {
	history.replaceState(null, "", "/");
	server.close();
});

test("joining sends the secret in the body and opens the workspace", async () => {
	let body: unknown;
	server.use(
		http.post(ACCEPT, async ({ request }) => {
			body = await request.json();
			return ok({ id: "w1", name: "Private case" });
		}),
	);
	render(<Join signedIn github />);
	const button = await screen.findByRole("button", { name: "Join" });
	expect(location.href).not.toContain("s3cret");
	fireEvent.click(button);
	await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/w/w1"));
	expect(body).toEqual({ token: "s3cret" });
	expect(sessionStorage).toHaveLength(0);
});

test("nobody joins by only opening the link", async () => {
	render(<Join signedIn github />); // a request would fail this test
	await screen.findByRole("button", { name: "Join" });
	expect(push).not.toHaveBeenCalled();
});

test("signing in comes back here, and GitHub never sees the secret", async () => {
	let sent = "";
	server.use(
		http.post("*/api/auth/sign-in/social", async ({ request }) => {
			sent = await request.text();
			return new HttpResponse(null, { status: 500 });
		}),
	);
	render(<Join signedIn={false} github />);
	fireEvent.click(
		await screen.findByRole("button", { name: "Sign in with GitHub" }),
	);
	expect(await screen.findByRole("alert")).toBeTruthy();
	expect(JSON.parse(sent)).toEqual({
		provider: "github",
		callbackURL: "/invite",
	});
	cleanup();
	// Back from GitHub: the address has no secret any more, but this tab still knows it.
	render(<Join signedIn github />);
	expect(await screen.findByRole("button", { name: "Join" })).toBeTruthy();
});

test("a used link says so", async () => {
	server.use(
		http.post(ACCEPT, () =>
			refuse(
				"NOT_FOUND",
				404,
				"This link doesn't work any more. Ask for a new one.",
			),
		),
	);
	render(<Join signedIn github />);
	fireEvent.click(await screen.findByRole("button", { name: "Join" }));
	expect((await screen.findByRole("alert")).textContent).toContain(
		"doesn't work any more",
	);
});

test("a link without its secret can't be used", async () => {
	history.replaceState(null, "", "/invite");
	render(<Join signedIn github />);
	expect(await screen.findByText(/link isn't complete/)).toBeTruthy();
	expect(screen.queryByRole("button")).toBeNull();
});

test("without GitHub settings there is no button that can't work", async () => {
	render(<Join signedIn={false} github={false} />);
	expect(await screen.findByText(/GitHub isn't set up/)).toBeTruthy();
	expect(screen.queryByRole("button")).toBeNull();
});
