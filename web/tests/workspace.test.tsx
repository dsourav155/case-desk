import {
	cleanup,
	fireEvent,
	render,
	screen,
	within,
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
import { Search } from "@/components/search";
import { SourcePage } from "@/components/source-page";
import { WorkspaceFrame } from "@/components/workspace-frame";

const W = "http://localhost:8000/v1/workspaces/w1";
const ok = (data: unknown) =>
	HttpResponse.json({ ok: true, data, error: null, request_id: "r" });
const refuse = (code: string, status: number, message: string) =>
	HttpResponse.json(
		{ ok: false, data: null, error: { code, message }, request_id: "r" },
		{ status },
	);
const passage = {
	passage_id: "p1",
	document_id: "d1",
	document_name: "Colgan Air 3407",
	page: 14,
	start_offset: 103,
	end_offset: 106,
	text: "The captain's inappropriate response",
	score: 0.03,
	original_url: "https://www.ntsb.gov/reports/AAR1001.pdf#page=14",
};
const page = {
	document_id: "d1",
	document_name: "Colgan Air 3407",
	page_count: 20,
	number: 14,
	start_offset: 100,
	text: "0123456789",
	original_url: passage.original_url,
};

const scrolled = vi.fn(async () => {}); // newer browsers return a promise
const server = setupServer();
beforeAll(() => {
	Element.prototype.scrollIntoView = scrolled;
	server.listen({ onUnhandledFrame: "error" });
});
beforeEach(() =>
	server.use(
		http.get("*/api/auth/token", () => new HttpResponse(null, { status: 401 })),
		http.get(W, () =>
			ok({ id: "w1", name: "Sample case", is_sample: true, role: "viewer" }),
		),
	),
);
afterEach(() => {
	cleanup();
	server.resetHandlers();
	scrolled.mockClear();
});
afterAll(() => server.close());

const results = (passages: object[], degraded = false) =>
	http.post(`${W}/search`, () => ok({ passages, degraded }));

async function openSearch() {
	const view = render(
		<WorkspaceFrame id="w1">
			<Search />
		</WorkspaceFrame>,
	);
	await screen.findByRole("heading", { name: "Sample case" });
	return view;
}

/** A paragraph with exactly this text, also if some of its words are in bold. */
const whole = (text: string) => (_: string, element: Element | null) =>
	element?.tagName === "P" && element.textContent === text;

function ask(question: string) {
	fireEvent.change(screen.getByLabelText("Ask or search the documents"), {
		target: { value: question },
	});
	fireEvent.click(screen.getByRole("button", { name: "Find pages" }));
}

test("a result leads to its place on the page, and the question is in no address", async () => {
	let sent: unknown;
	server.use(
		http.post(`${W}/search`, async ({ request }) => {
			sent = await request.json();
			return ok({ passages: [passage], degraded: false });
		}),
	);
	await openSearch();
	ask("captain's response");
	const link = await screen.findByRole("link", {
		name: "Colgan Air 3407, page 14",
	});
	expect(link.getAttribute("href")).toBe(
		"/w/w1/documents/d1?page=14&start=103&end=106",
	);
	expect(screen.getByRole("listitem").textContent).toContain(passage.text);
	expect(sent).toEqual({ question: "captain's response" });
	expect(location.href).not.toContain("captain");
});

test("nothing is sent for an empty question", async () => {
	await openSearch();
	ask("   ");
	expect(screen.queryByText("Searching…")).toBeNull();
});

test.each(["Find pages", "Ask"])(
	"%s with an empty box says what to do",
	async (name) => {
		await openSearch();
		const box = screen.getByLabelText("Ask or search the documents");
		expect(screen.queryByRole("alert")).toBeNull();
		fireEvent.click(screen.getByRole("button", { name }));
		expect(screen.getByRole("alert").textContent).toBe(
			"Type a question first.",
		);
		expect(document.activeElement).toBe(box);
		fireEvent.change(box, { target: { value: "c" } });
		expect(screen.queryByRole("alert")).toBeNull();
	},
);

test("a result shows the part that fits, and says how to get an answer", async () => {
	const text = `${"SMS safety management system. ".repeat(30)}The Colgan crash killed 50.`;
	server.use(results([{ ...passage, text }]));
	await openSearch();
	ask("Colgan crash");
	const item = await screen.findByRole("listitem");
	expect(item.textContent).toContain("…The Colgan crash killed 50.");
	expect(item.textContent).not.toContain("SMS");
	const bold = Array.from(item.querySelectorAll("b"), (b) => b.textContent);
	expect(bold).toEqual(["Colgan", "crash"]);
	expect(screen.getByText("1 passage that may help.")).toBeTruthy();
	// Typing the next question leaves these results as they are.
	fireEvent.change(screen.getByLabelText("Ask or search the documents"), {
		target: { value: "SMS" },
	});
	expect(item.querySelectorAll("b")).toHaveLength(2);
});

test("one press gets an answer to the question the pages were found for", async () => {
	const asked: unknown[] = [];
	server.use(
		results([passage]),
		http.post(`${W}/answers`, async ({ request }) => {
			asked.push(await request.json());
			return refuse("RATE_LIMITED", 429, "Too many requests.");
		}),
	);
	await openSearch();
	ask("captain");
	const button = await screen.findByRole("button", {
		name: "Get an answer instead",
	});
	const box = screen.getByLabelText<HTMLInputElement>(
		"Ask or search the documents",
	);
	fireEvent.change(box, { target: { value: "something else" } });
	fireEvent.click(button);
	await screen.findByText("Too many requests.");
	expect(asked).toEqual([{ question: "captain" }]);
	expect(box.value).toBe("captain");
	expect(
		screen.queryByRole("button", { name: "Get an answer instead" }),
	).toBeNull();
});

test("no pages: nothing to get an answer from", async () => {
	server.use(results([]));
	await openSearch();
	ask("zebra");
	await screen.findByText(/nothing found/i);
	expect(screen.queryByRole("button", { name: /answer instead/ })).toBeNull();
});

test("a result opens the page its words are on, and only those are highlighted", async () => {
	const first = "SMS safety management system. ".repeat(30); // 900 characters, on page 14
	const second = "The Colgan crash killed 50.";
	server.use(
		results([
			{
				...passage,
				start_offset: 1000,
				end_offset: 1000 + first.length + second.length,
				text: first + second,
				more_pages: [{ number: 15, start_offset: 1900 }],
			},
		]),
	);
	await openSearch();
	ask("Colgan crash");
	const later = await screen.findByRole("link", { name: /page 15$/ });
	expect(later.getAttribute("href")).toBe(
		"/w/w1/documents/d1?page=15&start=1900&end=1927",
	);
	cleanup();
	await openSearch();
	ask("management");
	const link = await screen.findByRole("link", { name: /page 14$/ });
	expect(link.getAttribute("href")).toContain("page=14&start=1000&end=1");
});

test("a highlight never begins on the page before the one that opens", async () => {
	const text = `${"x ".repeat(100)}Colgan crash.`;
	const more_pages = [{ number: 15, start_offset: 290 }];
	server.use(
		results([
			{ ...passage, start_offset: 100, end_offset: 313, text, more_pages },
		]),
	);
	await openSearch();
	ask("Colgan");
	const link = await screen.findByRole("link", { name: /page 15$/ });
	expect(link.getAttribute("href")).toContain("page=15&start=290&end=313");
});

test("says when nothing fits, and when only words were compared", async () => {
	server.use(results([]));
	await openSearch();
	ask("zebra");
	expect(await screen.findByText(/nothing found/i)).toBeTruthy();
	server.use(results([passage], true));
	ask("captain");
	expect(await screen.findByText(/by words only/i)).toBeTruthy();
});

test("a problem is shown in the API's words, and the next search works", async () => {
	server.use(
		http.post(`${W}/search`, () =>
			refuse("RATE_LIMITED", 429, "Too many requests."),
		),
	);
	await openSearch();
	ask("captain");
	expect((await screen.findByRole("alert")).textContent).toBe(
		"Too many requests.",
	);
	server.use(http.post(`${W}/search`, () => HttpResponse.error()));
	ask("captain");
	await vi.waitFor(() =>
		expect(screen.getByRole("alert").textContent).toMatch(/reached/),
	);
	server.use(results([passage]));
	ask("captain");
	expect(await screen.findByText(whole(passage.text))).toBeTruthy();
	expect(screen.queryByRole("alert")).toBeNull();
});

test("a slow first search can't replace the results of the second", async () => {
	let finishFirst = () => {};
	const first = new Promise<void>((resolve) => {
		finishFirst = resolve;
	});
	let answered = false;
	server.use(
		http.post(`${W}/search`, async ({ request }) => {
			const { question } = (await request.json()) as { question: string };
			if (question === "slow") {
				await first;
				answered = true;
			}
			return ok({
				passages: [{ ...passage, text: `about ${question}` }],
				degraded: false,
			});
		}),
	);
	await openSearch();
	ask("slow");
	ask("fast");
	expect(await screen.findByText(whole("about fast"))).toBeTruthy();
	finishFirst();
	await vi.waitFor(() => expect(answered).toBe(true));
	await new Promise((resolve) => setTimeout(resolve, 50));
	expect(screen.queryByText(whole("about slow"))).toBeNull();
});

test("coming back from a source page finds the results still there", async () => {
	server.use(results([passage]));
	const { rerender } = await openSearch();
	ask("captain");
	await screen.findByText(whole(passage.text));
	rerender(<WorkspaceFrame id="w1">a source page</WorkspaceFrame>);
	expect(screen.queryByText(whole(passage.text))).toBeNull();
	rerender(
		<WorkspaceFrame id="w1">
			<Search />
		</WorkspaceFrame>,
	);
	expect(screen.getByText(whole(passage.text))).toBeTruthy();
	expect(
		screen.getByLabelText<HTMLInputElement>("Ask or search the documents")
			.value,
	).toBe("captain");
});

test("a workspace I can't open shows why, and nothing else", async () => {
	server.use(http.get(W, () => refuse("NOT_FOUND", 404, "Not found.")));
	render(<WorkspaceFrame id="w1">inside</WorkspaceFrame>);
	expect((await screen.findByRole("alert")).textContent).toContain(
		"Not found.",
	);
	expect(screen.queryByText("inside")).toBeNull();
});

test("someone signed out is sent to the start page", async () => {
	server.use(
		http.get(W, () => refuse("UNAUTHENTICATED", 401, "Sign in first.")),
	);
	render(<WorkspaceFrame id="w1">inside</WorkspaceFrame>);
	const alert = await screen.findByRole("alert");
	expect(
		within(alert).getByRole("link", { name: "Sign in" }).getAttribute("href"),
	).toBe("/");
});

const showPage = (view: object, start?: number, end?: number, number = 14) => {
	server.use(
		http.get(`${W}/documents/d1/pages/${number}`, () =>
			ok({ ...page, ...view }),
		),
	);
	return render(
		<SourcePage
			workspace="w1"
			document="d1"
			number={number}
			start={start}
			end={end}
		/>,
	);
};

test("the quote is highlighted and scrolled to", async () => {
	const { container } = showPage({}, 103, 106);
	expect(
		await screen.findByRole("heading", { name: "Colgan Air 3407" }),
	).toBeTruthy();
	expect(container.querySelector("mark")?.textContent).toBe("345");
	expect(container.querySelector("[data-page-text]")?.textContent).toBe(
		"0123456789",
	);
	expect(scrolled).toHaveBeenCalledOnce();
});

test("opening and leaving a highlighted page gives no errors", async () => {
	const complaints = vi.spyOn(console, "error");
	const { container, unmount } = showPage({}, 103, 106);
	await vi.waitFor(() => expect(container.querySelector("mark")).toBeTruthy());
	unmount();
	expect(complaints).not.toHaveBeenCalled();
	complaints.mockRestore();
});

test("a quote across two pages can be followed", async () => {
	showPage({}, 107, 125);
	const link = await screen.findByRole("link", {
		name: "The quote goes on, on page 15",
	});
	expect(link.getAttribute("href")).toBe(
		"/w/w1/documents/d1?page=15&start=107&end=125",
	);
	cleanup();
	const { container } = showPage(
		{ number: 15, start_offset: 111 },
		107,
		125,
		15,
	);
	const back = await screen.findByRole("link", {
		name: "The quote starts on page 14",
	});
	expect(back.getAttribute("href")).toBe(
		"/w/w1/documents/d1?page=14&start=107&end=125",
	);
	expect(container.querySelector("mark")?.textContent).toBe("0123456789");
});

test("HTML in a document is shown as text", async () => {
	const text = "<img src=x onerror=alert(1)><b>bold</b>";
	const { container } = showPage({ text }, 100, 104);
	expect((await screen.findByText("<img")).tagName).toBe("MARK");
	expect(container.querySelector("[data-page-text]")?.textContent).toBe(text);
	expect(container.querySelector("img, b")).toBeNull();
});

test("the original opens in a new tab, at the page, without telling it where from", async () => {
	showPage({});
	const link = await screen.findByRole("link", { name: /original/i });
	expect(link.textContent).toContain("www.ntsb.gov");
	expect(link.textContent).toContain("page 14");
	expect(link.getAttribute("href")).toBe(page.original_url);
	expect(link.getAttribute("target")).toBe("_blank");
	expect(link.getAttribute("rel")).toBe("noopener noreferrer");
});

test.each([
	null,
	"http://www.ntsb.gov/a.pdf#page=14",
	"javascript:alert(1)",
	"nonsense",
])("no link to an original at %s", async (original_url) => {
	showPage({ original_url });
	await screen.findByRole("heading", { name: "Colgan Air 3407" });
	expect(screen.queryByRole("link", { name: /original/i })).toBeNull();
});

test.each([
	[1, null, 2],
	[20, 19, null],
	[7, 6, 8],
])("page %i of 20 has the right neighbours", async (number, before, after) => {
	showPage({ number }, undefined, undefined, number);
	await screen.findByText(`Page ${number} of 20`);
	const target = (name: string) =>
		screen.queryByRole("link", { name })?.getAttribute("href");
	const to = (n: number | null) => n && `/w/w1/documents/d1?page=${n}`;
	expect(target("Previous page") ?? null).toBe(to(before));
	expect(target("Next page") ?? null).toBe(to(after));
});

test("a page that isn't there, and one without text, say so", async () => {
	server.use(
		http.get(`${W}/documents/d1/pages/99`, () =>
			refuse("NOT_FOUND", 404, "Not found."),
		),
	);
	render(<SourcePage workspace="w1" document="d1" number={99} />);
	expect((await screen.findByRole("alert")).textContent).toContain(
		"Not found.",
	);
	cleanup();
	showPage({ text: "" });
	expect(await screen.findByText(/no text on this page/i)).toBeTruthy();
});
