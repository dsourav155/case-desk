import {
	act,
	cleanup,
	fireEvent,
	render,
	screen,
} from "@testing-library/react";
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
import ErrorPage from "@/app/error";
import { ApiStatus } from "@/components/api-status";
import { Documents } from "@/components/documents";
import { Folder } from "@/components/folder";
import { Search } from "@/components/search";
import { SourcePage } from "@/components/source-page";
import { WorkspaceFrame } from "@/components/workspace-frame";
import { Workspaces } from "@/components/workspaces";
import {
	addDialogs,
	ok,
	openDesk,
	refuse,
	signedOut,
	W,
	workspaceFor,
} from "./helpers";

vi.mock("next/navigation", () => ({
	usePathname: () => "/",
	useRouter: () => ({ refresh() {} }),
}));

const AWAKE = "http://localhost:8000/awake";
const LIST = "http://localhost:8000/v1/workspaces";
const server = setupServer();
beforeAll(() => {
	addDialogs();
	server.listen({ onUnhandledFrame: "error" });
});
beforeEach(() => server.use(signedOut));
afterEach(() => {
	vi.useRealTimers();
	cleanup();
	server.resetHandlers();
});
afterAll(() => server.close());

/** An address that answers only when told to. */
function held(address: string, reply: () => Response) {
	let release = () => {};
	const wait = new Promise<void>((resolve) => {
		release = resolve;
	});
	server.use(
		http.get(address, async () => {
			await wait;
			return reply();
		}),
	);
	return () => act(async () => release());
}
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
const picture = (container: HTMLElement) =>
	container.querySelector("img")?.getAttribute("src");
const again = () => screen.getByRole("button", { name: "Try again" });

test("the folder sleeps while the server does, and wakes up with it", async () => {
	vi.useFakeTimers({ shouldAdvanceTime: true });
	const answer = held(AWAKE, () => ok({ status: "ok" }));
	const { container } = render(
		<>
			<Folder />
			<ApiStatus>All is well.</ApiStatus>
		</>,
	);
	expect(picture(container)).toContain("hero");
	await pass(1000);
	expect(screen.getByRole("status").textContent).toBe("");
	await pass(2500);
	expect(screen.getByRole("status").textContent).toMatch(/waking up/i);
	expect(picture(container)).toContain("sleep");
	await answer();
	expect(await screen.findByText("All is well.")).toBeTruthy();
	expect(picture(container)).toContain("hero");
});

test("an API that can't be reached is asked again, until it answers", async () => {
	vi.useFakeTimers({ shouldAdvanceTime: true });
	let asked = 0;
	server.use(
		http.get(AWAKE, () =>
			++asked < 22 ? HttpResponse.error() : ok({ status: "ok" }),
		),
	);
	const { container, unmount } = render(
		<>
			<Folder />
			<ApiStatus>All is well.</ApiStatus>
		</>,
	);
	await pass(95_000);
	expect(screen.getByText("The server can't be reached")).toBeTruthy();
	expect(picture(container)).toContain("sleep");
	await pass(12_000);
	expect(await screen.findByText("All is well.")).toBeTruthy();
	expect(asked).toBe(22);
	await pass(30_000);
	expect(asked).toBe(22);
	unmount();
});

test("nobody is asked any more once the page is left", async () => {
	vi.useFakeTimers({ shouldAdvanceTime: true });
	let asked = 0;
	server.use(
		http.get(AWAKE, () => {
			asked++;
			return HttpResponse.error();
		}),
	);
	const { unmount } = render(<ApiStatus>All is well.</ApiStatus>);
	await pass(3500);
	expect(screen.getByRole("status").textContent).toMatch(/waking up/i);
	unmount();
	await pass(30_000);
	expect(asked).toBe(2); // at once, and half a second later
});

test("a workspace that takes long to open says why", async () => {
	vi.useFakeTimers({ shouldAdvanceTime: true });
	const answer = held(W, () =>
		ok({ id: "w1", name: "Private case", role: "viewer" }),
	);
	const { container } = render(<WorkspaceFrame id="w1">inside</WorkspaceFrame>);
	expect(screen.getByRole("status").textContent).toBe("Opening the case…");
	await pass(3500);
	expect(screen.getByRole("status").textContent).toMatch(/can take a minute/);
	expect(picture(container)).toContain("sleep");
	await answer();
	expect(await screen.findByText("inside")).toBeTruthy();
	expect(picture(container)).toBeUndefined();
});

test("a workspace that didn't open can be tried again", async () => {
	server.use(http.get(W, () => HttpResponse.error()));
	render(<WorkspaceFrame id="w1">inside</WorkspaceFrame>);
	expect((await screen.findByRole("alert")).textContent).toMatch(/reached/);
	server.use(workspaceFor("viewer"));
	fireEvent.click(again());
	expect(await screen.findByText("inside")).toBeTruthy();
	expect(screen.queryByRole("alert")).toBeNull();
});

test.each([
	["NOT_FOUND", 404],
	["FORBIDDEN", 403],
	["UNAUTHENTICATED", 401],
])(
	"trying again isn't offered where it can't help: %s",
	async (code, status) => {
		server.use(http.get(W, () => refuse(code, status, "No.")));
		render(<WorkspaceFrame id="w1">inside</WorkspaceFrame>);
		await screen.findByRole("alert");
		expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
	},
);

test("my workspaces can be loaded again", async () => {
	server.use(http.get(LIST, () => HttpResponse.error()));
	render(<Workspaces />);
	await screen.findByRole("alert");
	server.use(
		http.get(LIST, () => ok([{ id: "w1", name: "Mine", role: "owner" }])),
	);
	fireEvent.click(again());
	expect(await screen.findByRole("link", { name: "Mine" })).toBeTruthy();
	expect(screen.queryByRole("alert")).toBeNull();
});

test("a list can be loaded again", async () => {
	server.use(
		workspaceFor("viewer"),
		http.get(`${W}/documents`, () => HttpResponse.error()),
	);
	await openDesk(<Documents />);
	await screen.findByRole("alert");
	server.use(
		http.get(`${W}/documents`, () => ok({ items: [], next_cursor: null })),
	);
	fireEvent.click(again());
	expect(await screen.findByText("There are no documents yet.")).toBeTruthy();
	expect(screen.queryByRole("alert")).toBeNull();
});

test("a page of a document can be loaded again", async () => {
	const address = `${W}/documents/d1/pages/1`;
	server.use(
		workspaceFor("viewer"),
		http.get(address, () => HttpResponse.error()),
	);
	await openDesk(<SourcePage workspace="w1" document="d1" number={1} />);
	await screen.findByRole("alert");
	server.use(
		http.get(address, () =>
			ok({
				document_id: "d1",
				document_name: "Report",
				number: 1,
				page_count: 1,
				start_offset: 0,
				text: "Some words.",
				original_url: null,
			}),
		),
	);
	fireEvent.click(again());
	expect(await screen.findByText("Some words.")).toBeTruthy();
});

function type(question: string) {
	fireEvent.change(screen.getByRole("searchbox"), {
		target: { value: question },
	});
}

test("a search can be tried again", async () => {
	server.use(
		workspaceFor("viewer"),
		http.post(`${W}/search`, () => HttpResponse.error()),
	);
	await openDesk(<Search />);
	type("oil");
	fireEvent.click(screen.getByRole("button", { name: "Find pages" }));
	await screen.findByRole("alert");
	server.use(
		http.post(`${W}/search`, () => ok({ passages: [], degraded: false })),
	);
	fireEvent.click(again());
	expect(await screen.findByText(/Nothing found/)).toBeTruthy();
});

test("without allowance left, searching is offered in place of asking again", async () => {
	const searched: string[] = [];
	server.use(
		workspaceFor("viewer"),
		http.post(`${W}/answers`, () =>
			refuse(
				"BUDGET_EXCEEDED",
				429,
				"Today's free allowance is used up. Try again tomorrow.",
			),
		),
		http.post(`${W}/search`, async ({ request }) => {
			searched.push(((await request.json()) as { question: string }).question);
			return ok({ passages: [], degraded: true });
		}),
	);
	await openDesk(<Search />);
	type("Why did the oil leak?");
	fireEvent.click(screen.getByRole("button", { name: "Ask" }));
	expect((await screen.findByRole("alert")).textContent).toMatch(/tomorrow/);
	expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
	type("something else");
	fireEvent.click(screen.getByRole("button", { name: "Find pages instead" }));
	expect(await screen.findByText(/Nothing found/)).toBeTruthy();
	expect(searched).toEqual(["Why did the oil leak?"]);
});

test("a page that breaks says so, without the reason, and can be tried again", () => {
	const retry = vi.fn();
	render(<ErrorPage error={new Error("secret table")} retry={retry} />);
	expect(screen.getByRole("heading", { level: 1 })).toBeTruthy();
	expect(document.body.textContent).not.toContain("secret");
	fireEvent.click(again());
	expect(retry).toHaveBeenCalledOnce();
});
