// Node's own files, because the pretend browser's can't be sent. A real browser test does that.
import { File } from "node:buffer";
import {
	cleanup,
	fireEvent,
	render,
	screen,
	waitFor,
	within,
} from "@testing-library/react";
import { http } from "msw";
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
import { Documents } from "@/components/documents";
import { Search } from "@/components/search";
import { WorkspaceFrame } from "@/components/workspace-frame";
import {
	addDialogs,
	ok,
	openDesk,
	refuse,
	signedOut,
	W,
	workspaceFor,
} from "./helpers";

vi.mock("next/navigation", () => ({ usePathname: () => "/w/w1/documents" }));

const D = `${W}/documents`;
const report = {
	id: "d1",
	name: "report.pdf",
	source_url: null,
	mime: "application/pdf",
	page_count: 3,
	char_count: 900,
	status: "ready",
	error_code: null,
	created_at: "2026-12-30T10:00:00Z",
};
const list = (items: object[], next_cursor: string | null = null) =>
	http.get(D, () => ok({ items, next_cursor }));

const server = setupServer();
beforeAll(() => {
	addDialogs();
	server.listen({ onUnhandledFrame: "error" });
});
beforeEach(() => server.use(signedOut, workspaceFor("owner")));
afterEach(() => {
	vi.useRealTimers();
	cleanup();
	server.resetHandlers();
});
afterAll(() => server.close());

const row = (name: string) =>
	screen.getByRole("link", { name }).closest("li") as HTMLElement;

function choose(file: File, address = "") {
	fireEvent.change(screen.getByLabelText("File"), {
		target: { files: [file] },
	});
	fireEvent.change(screen.getByLabelText(/Web address/), {
		target: { value: address },
	});
	const button = screen.getByRole("button", { name: "Upload" });
	fireEvent.submit(button.closest("form") as HTMLFormElement);
}

test("lists the documents, each leading to its first page", async () => {
	server.use(
		list([report, { ...report, id: "d2", name: "one.txt", page_count: 1 }]),
	);
	await openDesk(<Documents />);
	const link = await screen.findByRole("link", { name: "report.pdf" });
	expect(link.getAttribute("href")).toBe("/w/w1/documents/d1?page=1");
	expect(row("report.pdf").textContent).toContain("3 pages");
	expect(row("report.pdf").textContent).toContain("Ready");
	expect(row("one.txt").textContent).toMatch(/1 page\b/);
});

test("says when there are none, and when they can't be loaded", async () => {
	server.use(list([]));
	await openDesk(<Documents />);
	expect(await screen.findByText("There are no documents yet.")).toBeTruthy();
	cleanup();
	server.use(http.get(D, () => refuse("UNAVAILABLE", 503, "Not now.")));
	await openDesk(<Documents />);
	expect((await screen.findByRole("alert")).textContent).toBe("Not now.");
});

test("a long list is loaded in parts", async () => {
	const asked: (string | null)[] = [];
	server.use(
		http.get(D, ({ request }) => {
			const cursor = new URL(request.url).searchParams.get("cursor");
			asked.push(cursor);
			return cursor
				? ok({
						items: [{ ...report, id: "d2", name: "old.pdf" }],
						next_cursor: null,
					})
				: ok({ items: [report], next_cursor: "next" });
		}),
	);
	await openDesk(<Documents />);
	fireEvent.click(await screen.findByRole("button", { name: "Show more" }));
	expect(await screen.findByRole("link", { name: "old.pdf" })).toBeTruthy();
	expect(screen.getByRole("link", { name: "report.pdf" })).toBeTruthy();
	expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
	expect(asked).toEqual([null, "next"]);
});

test.each(["viewer", "visitor"])(
	"a %s sees no owner controls",
	async (role) => {
		server.use(workspaceFor(role), list([report]));
		await openDesk(<Documents />);
		await screen.findByRole("link", { name: "report.pdf" });
		expect(screen.queryByRole("button")).toBeNull();
		expect(screen.queryByLabelText("File")).toBeNull();
		expect(screen.queryByRole("link", { name: "Settings" })).toBeNull();
	},
);

test("an upload sends the file as it is, and shows it at once", async () => {
	let sent:
		| { name: string | null; source: string | null; text: string }
		| undefined;
	server.use(
		list([]),
		http.post(D, async ({ request }) => {
			sent = {
				name: request.headers.get("x-file-name"),
				source: request.headers.get("x-source-url"),
				text: await request.text(),
			};
			return ok({ ...report, name: "Übung 1.txt", status: "processing" }, 202);
		}),
	);
	await openDesk(<Documents />);
	choose(new File(["the text"], "Übung 1.txt"), "https://example.org/a.pdf");
	await screen.findByRole("link", { name: "Übung 1.txt" });
	expect(row("Übung 1.txt").textContent).toContain("Being made searchable");
	expect(sent).toEqual({
		name: "%C3%9Cbung%201.txt",
		source: "https://example.org/a.pdf",
		text: "the text",
	});
	expect(screen.queryByText("There are no documents yet.")).toBeNull();
});

test("without a web address none is sent", async () => {
	let source: string | null = "not asked";
	server.use(
		list([]),
		http.post(D, ({ request }) => {
			source = request.headers.get("x-source-url");
			return ok(report, 202);
		}),
	);
	await openDesk(<Documents />);
	choose(new File(["x"], "report.pdf"), "  ");
	await screen.findByRole("link", { name: "report.pdf" });
	expect(source).toBeNull();
});

test("a file that is there already isn't listed twice", async () => {
	server.use(
		list([report]),
		http.post(D, () => ok(report)),
	);
	await openDesk(<Documents />);
	await screen.findByRole("link", { name: "report.pdf" });
	choose(new File(["x"], "copy.pdf"));
	expect(
		await screen.findByText("This file is here already, as report.pdf."),
	).toBeTruthy();
	expect(screen.getAllByRole("link", { name: "report.pdf" })).toHaveLength(1);
});

test("a refused file says why, and another can be tried", async () => {
	server.use(
		list([]),
		http.post(D, () =>
			refuse("ENCRYPTED_FILE", 422, "This file is protected by a password."),
		),
	);
	await openDesk(<Documents />);
	choose(new File(["x"], "locked.pdf"));
	expect((await screen.findByRole("alert")).textContent).toBe(
		"This file is protected by a password.",
	);
	server.use(http.post(D, () => ok(report, 202)));
	choose(new File(["y"], "report.pdf"));
	await screen.findByRole("link", { name: "report.pdf" });
	expect(screen.queryByRole("alert")).toBeNull();
});

test("a file that is too large isn't sent at all", async () => {
	server.use(list([]));
	await openDesk(<Documents />);
	const file = new File(["x"], "huge.pdf");
	Object.defineProperty(file, "size", { value: 20 * 1024 * 1024 + 1 });
	choose(file);
	expect((await screen.findByRole("alert")).textContent).toContain("20 MB");
});

test("the list follows a document until it is ready, and drops one that is gone", async () => {
	vi.useFakeTimers({ shouldAdvanceTime: true });
	const busy = { ...report, status: "processing" };
	const asked: string[] = [];
	server.use(
		list([busy, { ...busy, id: "d2", name: "gone.pdf" }]),
		http.get(`${D}/:id`, ({ params }) => {
			asked.push(String(params.id));
			return params.id === "d1"
				? ok(report)
				: refuse("NOT_FOUND", 404, "Not found.");
		}),
	);
	render(
		<WorkspaceFrame id="w1">
			<Documents />
		</WorkspaceFrame>,
	);
	await vi.waitFor(() => row("gone.pdf"));
	await vi.waitFor(
		() => expect(row("report.pdf").textContent).toContain("Ready"),
		5000,
	);
	expect(screen.getByText("report.pdf can be searched now.")).toBeTruthy();
	await vi.waitFor(
		() => expect(screen.queryByRole("link", { name: "gone.pdf" })).toBeNull(),
		5000,
	);
	const before = asked.length;
	await vi.advanceTimersByTimeAsync(10_000);
	expect(asked).toHaveLength(before);
	expect([...asked].sort()).toEqual(["d1", "d2"]);
});

test("a failed document says what to do", async () => {
	server.use(
		list([{ ...report, status: "failed", error_code: "INTAKE_FAILED" }]),
	);
	await openDesk(<Documents />);
	await screen.findByRole("link", { name: "report.pdf" });
	expect(row("report.pdf").textContent).toMatch(
		/delete it and upload it again/i,
	);
});

test("a document that waits for the next day's allowance says so", async () => {
	server.use(
		list([{ ...report, status: "processing", error_code: "BUDGET_EXCEEDED" }]),
	);
	await openDesk(<Documents />);
	await screen.findByRole("link", { name: "report.pdf" });
	expect(row("report.pdf").textContent).toMatch(
		/free allowance is used up.*goes on by itself tomorrow/i,
	);
	expect(row("report.pdf").textContent).not.toMatch(/being made searchable/i);
});

test("deleting asks first, and does nothing if you change your mind", async () => {
	server.use(list([report])); // a delete that is sent would fail this test
	await openDesk(<Documents />);
	fireEvent.click(
		await screen.findByRole("button", { name: "Delete report.pdf" }),
	);
	const dialog = await screen.findByRole("dialog");
	expect(dialog.textContent).toContain("report.pdf");
	expect(dialog.textContent).toMatch(/can't be undone/i);
	expect(dialog.textContent).toMatch(/every saved answer/i);
	fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
	await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
	expect(screen.getByRole("link", { name: "report.pdf" })).toBeTruthy();
});

test("a deleted document leaves the list, and the last answer goes too", async () => {
	let deleted = 0;
	server.use(
		list([report]),
		http.post(`${W}/search`, () => ok({ passages: [], degraded: false })),
		http.delete(`${D}/d1`, () => {
			deleted++;
			return ok(report);
		}),
	);
	const { rerender } = await openDesk(<Search />);
	fireEvent.change(screen.getByRole("searchbox"), { target: { value: "oil" } });
	fireEvent.click(screen.getByRole("button", { name: "Find pages" }));
	await screen.findByText(/nothing found/i);
	rerender(
		<WorkspaceFrame id="w1">
			<Documents />
		</WorkspaceFrame>,
	);
	fireEvent.click(
		await screen.findByRole("button", { name: "Delete report.pdf" }),
	);
	fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
	expect(await screen.findByText("There are no documents yet.")).toBeTruthy();
	expect(screen.queryByRole("dialog")).toBeNull();
	expect(deleted).toBe(1);
	rerender(
		<WorkspaceFrame id="w1">
			<Search />
		</WorkspaceFrame>,
	);
	expect(screen.queryByText(/nothing found/i)).toBeNull();
});

test("a delete that fails says so, and the document stays", async () => {
	server.use(
		list([report]),
		http.delete(`${D}/d1`, () => refuse("UNAVAILABLE", 503, "Not now.")),
	);
	await openDesk(<Documents />);
	fireEvent.click(
		await screen.findByRole("button", { name: "Delete report.pdf" }),
	);
	const dialog = await screen.findByRole("dialog");
	fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
	expect((await within(dialog).findByRole("alert")).textContent).toBe(
		"Not now.",
	);
	expect(screen.getByRole("link", { name: "report.pdf" })).toBeTruthy();
});

test.each([
	["without it", []],
	["with it", [report]],
])(
	"a list that arrives after an upload, %s, shows it once",
	async (_, late) => {
		let arrive = () => {};
		const uploaded = new Promise<void>((resolve) => {
			arrive = resolve;
		});
		const old = { ...report, id: "d2", name: "old.pdf" };
		server.use(
			http.get(D, async () => {
				await uploaded;
				return ok({ items: [...late, old], next_cursor: null });
			}),
			http.post(D, () => ok(report, 202)),
		);
		await openDesk(<Documents />);
		choose(new File(["x"], "report.pdf"));
		await screen.findByRole("link", { name: "report.pdf" });
		arrive();
		await screen.findByRole("link", { name: "old.pdf" });
		expect(screen.getAllByRole("link", { name: "report.pdf" })).toHaveLength(1);
	},
);

test("pressing twice loads the next part once, and a failed part can be tried again", async () => {
	let asked = 0;
	server.use(
		http.get(D, ({ request }) => {
			if (!new URL(request.url).searchParams.get("cursor"))
				return ok({ items: [report], next_cursor: "next" });
			asked++;
			return asked === 1
				? refuse("UNAVAILABLE", 503, "Not now.")
				: ok({
						items: [{ ...report, id: "d2", name: "old.pdf" }],
						next_cursor: null,
					});
		}),
	);
	await openDesk(<Documents />);
	const more = await screen.findByRole("button", { name: "Show more" });
	fireEvent.click(more);
	expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
	expect((await screen.findByRole("alert")).textContent).toBe("Not now.");
	fireEvent.click(screen.getByRole("button", { name: "Show more" }));
	await screen.findByRole("link", { name: "old.pdf" });
	expect(screen.queryByRole("alert")).toBeNull();
	expect(asked).toBe(2);
});

test("a document that takes long doesn't hold up the news about another", async () => {
	vi.useFakeTimers({ shouldAdvanceTime: true });
	const busy = { ...report, status: "processing" };
	server.use(
		list([{ ...busy, id: "slow", name: "slow.pdf" }, busy]),
		http.get(`${D}/slow`, () => ok({ ...busy, id: "slow", name: "slow.pdf" })),
		http.get(`${D}/d1`, () => ok(report)),
	);
	render(
		<WorkspaceFrame id="w1">
			<Documents />
		</WorkspaceFrame>,
	);
	await vi.waitFor(
		() => expect(row("report.pdf").textContent).toContain("Ready"),
		20_000,
	);
	expect(row("slow.pdf").textContent).toContain("Being made searchable");
});

test("the web address is explained: it is a link, not a way to upload", async () => {
	server.use(list([]));
	await openDesk(<Documents />);
	const hint = screen
		.getByLabelText(/Web address/)
		.getAttribute("aria-describedby");
	expect(document.getElementById(hint ?? "")?.textContent).toMatch(
		/doesn't fetch the file/,
	);
});
