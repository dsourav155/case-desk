import {
	cleanup,
	fireEvent,
	screen,
	waitFor,
	within,
} from "@testing-library/react";
import { http } from "msw";
import { setupServer } from "msw/node";
import type { ReactNode } from "react";
import {
	afterAll,
	afterEach,
	beforeAll,
	beforeEach,
	expect,
	test,
	vi,
} from "vitest";
import { Search } from "@/components/search";
import { WorkspaceFrame } from "@/components/workspace-frame";
import { WorkspaceSettings } from "@/components/workspace-settings";
import {
	addDialogs,
	ok,
	openDesk,
	refuse,
	signedOut,
	W,
	workspaceFor,
} from "./helpers";

const push = vi.fn();
vi.mock("next/navigation", () => ({
	usePathname: () => "/w/w1/settings",
	useRouter: () => ({ push }),
}));

const at = "2026-12-30T10:00:00Z";
const me = { user_id: "me", role: "owner", created_at: at };
const bob = { user_id: "bob", role: "viewer", created_at: at };
const invite = { id: "i1", role: "viewer", expires_at: at, created_at: at };
const entry = (more: object) => ({
	actor: "me",
	action: "upload",
	target: "d1",
	result: "done",
	request_id: "r",
	created_at: at,
	...more,
});

const server = setupServer();
beforeAll(() => {
	addDialogs();
	server.listen({ onUnhandledFrame: "error" });
});
beforeEach(() =>
	server.use(
		signedOut,
		workspaceFor("owner"),
		http.get(`${W}/members`, () => ok([me, bob])),
		http.get(`${W}/invites`, () => ok([])),
		http.get(`${W}/audit`, () => ok({ items: [], next_cursor: null })),
		http.get(`${W}/usage`, () =>
			ok({
				today_neurons: 7,
				daily_neurons: 2000,
				resets_at: "2027-01-02T00:00:00Z",
				days: 30,
				calls: 0,
				answers: 0,
				input_tokens: 0,
				output_tokens: 0,
				list_price_usd: 0,
				spent_usd: 0,
				first_sentence: null,
				whole_answer: null,
			}),
		),
	),
);
afterEach(() => {
	cleanup();
	server.resetHandlers();
	push.mockClear();
});
afterAll(() => server.close());

const open = () => openDesk(<WorkspaceSettings me="me" />);
const part = (name: string) =>
	screen.getByRole("heading", { name }).closest("section") as HTMLElement;

test("a viewer sees no owner controls, and nothing is asked for", async () => {
	server.resetHandlers(); // so that asking for members would fail
	server.use(signedOut, workspaceFor("viewer"));
	await open();
	expect(screen.getByText("Only owners can see the settings.")).toBeTruthy();
	expect(screen.queryByRole("button")).toBeNull();
	expect(screen.queryByRole("link", { name: "Settings" })).toBeNull();
});

test("an owner sees the use first", async () => {
	await open();
	expect(await screen.findByText(/7 of 2,000 units/)).toBeTruthy();
	const names = screen.getAllByRole("heading", { level: 2 });
	expect(names[0]?.textContent).toBe("Usage and cost");
});

function setDays(label: RegExp, days: string) {
	fireEvent.change(screen.getByLabelText(label), { target: { value: days } });
}
const save = () =>
	fireEvent.click(screen.getByRole("button", { name: "Save" }));

function takeChanges() {
	const sent: object[] = [];
	server.use(
		http.patch(W, async ({ request }) => {
			const body = (await request.json()) as object;
			sent.push(body);
			return ok({
				id: "w1",
				name: "Private case",
				is_sample: false,
				role: "owner",
				retention_days: null,
				answer_retention_days: 30,
				...body,
			});
		}),
	);
	return sent;
}

test("keeping things longer is saved at once, and only what changed is sent", async () => {
	const sent = takeChanges();
	await open();
	setDays(/saved answers/i, "60");
	save();
	expect(await screen.findByText("Saved.")).toBeTruthy();
	expect(sent).toEqual([{ answer_retention_days: 60 }]);
	expect(screen.queryByRole("dialog")).toBeNull();
	expect(
		screen.getByRole<HTMLButtonElement>("button", { name: "Save" }).disabled,
	).toBe(true);
});

test("an emptied box keeps documents for ever", async () => {
	server.use(workspaceFor("owner", { retention_days: 90 }));
	const sent = takeChanges();
	await open();
	setDays(/documents/i, "");
	save();
	expect(await screen.findByText("Saved.")).toBeTruthy();
	expect(sent).toEqual([{ retention_days: null }]);
});

test.each([
	[/documents/i, "documents", { retention_days: 7 }],
	[/saved answers/i, "answers", { answer_retention_days: 7 }],
])("fewer days for %s ask first", async (label, what, change) => {
	const sent = takeChanges();
	await open();
	setDays(label, "7");
	save();
	const dialog = await screen.findByRole("dialog");
	expect(dialog.textContent).toContain(what);
	expect(dialog.textContent).toMatch(/can't be undone/i);
	fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
	await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
	expect(sent).toEqual([]);
	save();
	fireEvent.click(
		await screen.findByRole("button", { name: "Keep them for less time" }),
	);
	expect(await screen.findByText("Saved.")).toBeTruthy();
	expect(sent).toEqual([change]);
});

test("the last owner can't be removed, and the API's reason is shown", async () => {
	server.use(
		http.delete(`${W}/members/me`, () =>
			refuse("CONFLICT", 409, "The last owner can't be removed."),
		),
	);
	await open();
	fireEvent.click(await screen.findByRole("button", { name: "Leave" }));
	const dialog = await screen.findByRole("dialog");
	fireEvent.click(within(dialog).getByRole("button", { name: "Leave" }));
	expect((await within(dialog).findByRole("alert")).textContent).toBe(
		"The last owner can't be removed.",
	);
	expect(push).not.toHaveBeenCalled();
});

test("leaving takes you to the start page", async () => {
	server.use(http.delete(`${W}/members/me`, () => ok(me)));
	await open();
	fireEvent.click(await screen.findByRole("button", { name: "Leave" }));
	const dialog = await screen.findByRole("dialog");
	fireEvent.click(within(dialog).getByRole("button", { name: "Leave" }));
	await waitFor(() => expect(push).toHaveBeenCalledWith("/"));
});

test("a member is removed after a question, which warns about open links", async () => {
	server.use(http.delete(`${W}/members/bob`, () => ok(bob)));
	await open();
	fireEvent.click(await screen.findByRole("button", { name: "Remove bob" }));
	const dialog = await screen.findByRole("dialog");
	expect(dialog.textContent).toMatch(/open invite/i);
	fireEvent.click(within(dialog).getByRole("button", { name: "Remove" }));
	await waitFor(() =>
		expect(screen.queryByRole("button", { name: "Remove bob" })).toBeNull(),
	);
	expect(part("People").textContent).toContain("You");
});

test("a new invite shows its link once, with the secret after a #", async () => {
	const copied = vi.fn(async () => {});
	Object.defineProperty(navigator, "clipboard", {
		value: { writeText: copied },
		configurable: true,
	});
	server.use(
		http.post(`${W}/invites`, () => ok({ ...invite, token: "s3cret-token" })),
	);
	await open();
	fireEvent.click(
		await screen.findByRole("button", { name: "Make an invite link" }),
	);
	const link = `${location.origin}/invite#s3cret-token`;
	expect(
		(await screen.findByLabelText<HTMLInputElement>("Invite link")).value,
	).toBe(link);
	fireEvent.click(screen.getByRole("button", { name: "Copy" }));
	expect(await screen.findByText("Copied.")).toBeTruthy();
	expect(copied).toHaveBeenCalledWith(link);
	expect(
		screen.getByRole("button", { name: /Cancel the invite/ }),
	).toBeTruthy();
});

test("a cancelled invite is gone, with its link", async () => {
	server.use(
		http.post(`${W}/invites`, () => ok({ ...invite, token: "s3cret-token" })),
		http.delete(`${W}/invites/i1`, () => ok(invite)),
	);
	await open();
	fireEvent.click(
		await screen.findByRole("button", { name: "Make an invite link" }),
	);
	fireEvent.click(
		await screen.findByRole("button", { name: /Cancel the invite/ }),
	);
	expect(await screen.findByText("There are no open invites.")).toBeTruthy();
	expect(screen.queryByLabelText("Invite link")).toBeNull();
});

test("an invite that can't be cancelled says why", async () => {
	server.use(
		http.get(`${W}/invites`, () => ok([invite])),
		http.delete(`${W}/invites/i1`, () =>
			refuse("NOT_FOUND", 404, "Not found."),
		),
	);
	await open();
	fireEvent.click(
		await screen.findByRole("button", { name: /Cancel the invite/ }),
	);
	expect((await screen.findByRole("alert")).textContent).toBe("Not found.");
});

test("the log is told in words, newest first, and in parts", async () => {
	server.use(
		http.get(`${W}/audit`, ({ request }) =>
			new URL(request.url).searchParams.get("cursor")
				? ok({ items: [entry({ actor: "cli" })], next_cursor: null })
				: ok({
						items: [
							entry({}),
							entry({ actor: "bob", action: "ask", result: "accepted" }),
							entry({ actor: "bob", action: "audit", result: "refused" }),
							entry({ actor: "retention", action: "expire_answers" }),
							entry({ action: "something_new" }),
						],
						next_cursor: "5",
					}),
		),
	);
	await open();
	await screen.findByText("You uploaded a document");
	const log = part("Activity");
	const lines = () =>
		within(log)
			.getAllByRole("listitem")
			.map((line) => line.querySelector("p")?.textContent);
	expect(lines()).toEqual([
		"You uploaded a document",
		"bob asked a question",
		"bob tried something they may not do: audit",
		"The clean-up deleted expired answers",
		"You did: something_new",
	]);
	fireEvent.click(within(log).getByRole("button", { name: "Show more" }));
	await waitFor(() => expect(lines()).toHaveLength(6));
	expect(lines()[5]).toBe("The person who runs the app uploaded a document");
});

test("the log is read again after a change", async () => {
	let read = 0;
	server.use(
		http.get(`${W}/audit`, () => {
			read++;
			return ok({ items: [], next_cursor: null });
		}),
	);
	takeChanges();
	await open();
	await waitFor(() => expect(read).toBe(1));
	setDays(/saved answers/i, "31");
	save();
	await waitFor(() => expect(read).toBe(2));
});

test.each([
	["7", 0],
	["60", 1],
])(
	"with %s days, the last answer on screen is kept %i times",
	async (days, kept) => {
		takeChanges();
		server.use(
			http.post(`${W}/search`, () => ok({ passages: [], degraded: false })),
		);
		const { rerender } = await openDesk(<Search />);
		fireEvent.change(screen.getByRole("searchbox"), {
			target: { value: "oil" },
		});
		fireEvent.click(screen.getByRole("button", { name: "Find pages" }));
		await screen.findByText(/nothing found/i);
		const show = (page: ReactNode) =>
			rerender(<WorkspaceFrame id="w1">{page}</WorkspaceFrame>);
		show(<WorkspaceSettings me="me" />);
		setDays(/saved answers/i, days);
		save();
		if (!kept)
			fireEvent.click(
				await screen.findByRole("button", { name: "Keep them for less time" }),
			);
		await screen.findByText("Saved.");
		show(<Search />);
		expect(screen.queryAllByText(/nothing found/i)).toHaveLength(kept);
	},
);
