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
import { Example } from "@/components/example";
import { SignIn } from "@/components/sign-in";
import { Workspaces } from "@/components/workspaces";
import { EXAMPLE } from "@/lib/example";
import { SAMPLE_QUESTIONS } from "@/lib/sample-questions";
import { getToken, signOut } from "@/lib/session";

const refresh = vi.fn();
const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh, push }) }));

const LIST = "http://localhost:8000/v1/workspaces";
const sample = {
	id: "w1",
	name: "Sample case",
	is_sample: true,
	role: "viewer",
};
const list = (...data: object[]) =>
	http.get(LIST, () => HttpResponse.json({ ok: true, data, request_id: "r" }));

const server = setupServer();
beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
beforeEach(() =>
	server.use(
		http.get("*/api/auth/token", () => new HttpResponse(null, { status: 401 })),
		list(),
	),
);
afterEach(() => {
	cleanup();
	server.resetHandlers();
	refresh.mockClear();
	push.mockClear();
});
afterAll(() => server.close());

test("a visitor gets in with one click", async () => {
	let origin = 0;
	server.use(
		http.post("*/api/auth/sign-in/anonymous", () => {
			origin++;
			return HttpResponse.json({});
		}),
	);
	render(<SignIn github failed={false} />);
	fireEvent.click(screen.getByRole("button", { name: "Try the sample case" }));
	await vi.waitFor(() => expect(refresh).toHaveBeenCalledOnce());
	expect(origin).toBe(1);
});

test("the click leads straight into the sample case", async () => {
	const mine = { ...sample, id: "w2", is_sample: false };
	server.use(
		http.post("*/api/auth/sign-in/anonymous", () => HttpResponse.json({})),
		list(mine, sample),
	);
	render(<SignIn github failed={false} />);
	fireEvent.click(screen.getByRole("button", { name: "Try the sample case" }));
	expect(await screen.findByText("Opening the sample case…")).toBeTruthy();
	await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/w/w1"));
});

test("someone who is signed in already, and came back, gets in too", async () => {
	let again = 0;
	const body = btoa(JSON.stringify({ iat: 0, exp: 300 }));
	server.use(
		http.post("*/api/auth/sign-in/anonymous", () => {
			again++;
			return new HttpResponse(null, { status: 400 });
		}),
		http.post("*/api/auth/sign-out", () => HttpResponse.json({})),
		http.get("*/api/auth/token", () =>
			HttpResponse.json({ token: `a.${body}.c` }),
		),
		list(sample),
	);
	await getToken();
	render(<SignIn github failed={false} />);
	fireEvent.click(screen.getByRole("button", { name: "Try the sample case" }));
	await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/w/w1"));
	expect(screen.queryByRole("alert")).toBeNull();
	expect(again).toBe(0); // it would be refused
	await signOut();
});

test.each([
	["is refused", () => new HttpResponse(null, { status: 429 })],
	["can't be reached", () => HttpResponse.error()],
])("says so when signing in %s, and can be tried again", async (_, reply) => {
	server.use(http.post("*/api/auth/sign-in/anonymous", reply));
	render(<SignIn github failed={false} />);
	const button = screen.getByRole<HTMLButtonElement>("button", {
		name: "Try the sample case",
	});
	fireEvent.click(button);
	expect(button.disabled).toBe(true);
	expect((await screen.findByRole("alert")).textContent).toContain(
		"didn't work",
	);
	expect(button.disabled).toBe(false);
	expect(refresh).not.toHaveBeenCalled();
});

test("a GitHub sign-in that failed is reported", () => {
	render(<SignIn github failed />);
	expect(screen.getByRole("alert")).toBeTruthy();
});

test("without GitHub settings there is no GitHub button", () => {
	render(<SignIn github={false} failed={false} />);
	expect(screen.queryByRole("button", { name: /GitHub/ })).toBeNull();
	expect(
		screen.getByRole("button", { name: "Try the sample case" }),
	).toBeTruthy();
});

test("shows my workspaces", async () => {
	server.use(list(sample));
	render(<Workspaces />);
	const link = await screen.findByRole("link", { name: "Sample case" });
	expect(link.getAttribute("href")).toMatch(/^\/w\/./);
});

test("a name is shown as text, whatever it contains", async () => {
	server.use(list({ ...sample, name: "<img src=x>" }));
	const { container } = render(<Workspaces />);
	expect(await screen.findByText("<img src=x>")).toBeTruthy();
	expect(container.querySelector("img")).toBeNull();
});

test("says when there are none, and when they can't be loaded", async () => {
	server.use(list());
	render(<Workspaces />);
	expect(await screen.findByText(/no cases/i)).toBeTruthy();
	cleanup();
	server.use(http.get(LIST, () => HttpResponse.error()));
	render(<Workspaces />);
	expect(await screen.findByRole("alert")).toBeTruthy();
});

test("the example is one of the ready questions, and only its quote is marked", () => {
	const { container } = render(<Example />);
	expect(SAMPLE_QUESTIONS).toContain(EXAMPLE.question);
	expect(screen.getByRole("heading", { name: EXAMPLE.question })).toBeTruthy();
	expect(container.querySelector("mark")?.textContent).toBe(EXAMPLE.quote);
	expect(container.querySelector("blockquote")?.textContent).toBe(
		EXAMPLE.before + EXAMPLE.quote + EXAMPLE.after,
	);
	expect(screen.getByText(/page 159/)).toBeTruthy();
});

test.each([true, false])(
	"the code is one click away (GitHub sign-in: %s)",
	(github) => {
		render(<SignIn github={github} failed={false} />);
		const link = screen.getByRole("link", { name: /how it's built/ });
		expect(link.getAttribute("href")).toBe(
			"https://github.com/dsourav155/case-desk",
		);
		expect(link.getAttribute("rel")).toContain("noopener");
	},
);
