import { readFileSync } from "node:fs";
import { join } from "node:path";
import {
	cleanup,
	fireEvent,
	render,
	screen,
	waitFor,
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
} from "vitest";
import { Search } from "@/components/search";
import { WorkspaceFrame } from "@/components/workspace-frame";
import { NO_ANSWER, SAMPLE_QUESTIONS } from "@/lib/sample-questions";

const W = "http://localhost:8000/v1/workspaces/w1";
const DOC = "01JZ0000000000000000000001";
const root = join(import.meta.dirname, "../..");
const sample = (name: string) =>
	readFileSync(join(root, `api/tests/fixtures/answers/${name}.txt`), "utf8");
const ok = (data: unknown) =>
	HttpResponse.json({ ok: true, data, error: null, request_id: "r" });

let asked: string[] = [];
let isSample = true;
const server = setupServer();
beforeAll(() => {
	// jsdom has no dialogs. Focus is tested in a real browser.
	HTMLDialogElement.prototype.showModal = function () {
		this.open = true;
	};
	HTMLDialogElement.prototype.close = function () {
		this.open = false;
		this.dispatchEvent(new Event("close"));
	};
	Element.prototype.scrollIntoView = () => {};
	server.listen({ onUnhandledFrame: "error" });
});
beforeEach(() => {
	asked = [];
	isSample = true;
	server.use(
		http.get("*/api/auth/token", () => new HttpResponse(null, { status: 401 })),
		http.get(W, () =>
			ok({
				id: "w1",
				name: "Sample case",
				is_sample: isSample,
				role: "viewer",
			}),
		),
	);
});
afterEach(() => {
	cleanup();
	server.resetHandlers();
});
afterAll(() => server.close());

function reply(...bodies: (string | ReadableStream)[]) {
	server.use(
		http.post(`${W}/answers`, async ({ request }) => {
			asked.push(((await request.json()) as { question: string }).question);
			return new HttpResponse(bodies.length > 1 ? bodies.shift() : bodies[0]);
		}),
	);
}
async function open() {
	const view = render(
		<WorkspaceFrame id="w1">
			<Search />
		</WorkspaceFrame>,
	);
	await screen.findByRole("heading", { name: "Sample case" });
	return view;
}
function ask(question = "What fell?") {
	const box = screen.getByRole("searchbox");
	fireEvent.change(box, { target: { value: question } });
	fireEvent.submit(box.closest("form") as HTMLFormElement);
}
const chips = () => screen.queryAllByRole("button", { name: /^Source: / });

/** A stream that the test sends piece by piece. */
function byHand() {
	let controller: ReadableStreamDefaultController;
	const body = new ReadableStream({
		start(c) {
			controller = c;
		},
	});
	const [...events] = sample("answered").split("\n\n").filter(Boolean);
	return {
		body,
		send: () =>
			controller.enqueue(new TextEncoder().encode(`${events.shift()}\n\n`)),
		cut: () => controller.close(),
	};
}

test("shows each step, and each sentence as soon as it arrives", async () => {
	const { body, send } = byHand();
	reply(body);
	await open();
	ask();
	for (const stage of [/searching/i, /reading/i, /writing/i]) {
		send();
		await screen.findByText(stage);
	}
	expect(chips()).toHaveLength(0);
	send();
	await screen.findByText("The oil pressure fell to 9.");
	expect(screen.queryByText("The captain declared an emergency.")).toBeNull();
	expect(screen.getByText(/writing/i)).toBeTruthy();
	send();
	const second = await screen.findByText("The captain declared an emergency.");
	expect(second.closest('[aria-live="polite"]')).toBeTruthy();
	send();
	await screen.findByText(/word for word/i);
	expect(screen.queryByText(/writing/i)).toBeNull();
	expect(chips().map((chip) => chip.getAttribute("aria-label"))).toEqual([
		"Source: Report, page 1",
		"Source: Report, page 2",
	]);
	expect(asked).toEqual(["What fell?"]);
});

test("a source opens beside the answer, with the quote highlighted, and closes again", async () => {
	reply(sample("answered"));
	server.use(
		http.get(`${W}/documents/${DOC}/pages/2`, () =>
			ok({
				document_id: DOC,
				document_name: "Report",
				page_count: 3,
				number: 2,
				start_offset: 60,
				text: "> The captain declared an emergency at 14:32.",
				original_url: null,
			}),
		),
	);
	await open();
	ask();
	await screen.findByText(/word for word/i);
	fireEvent.click(chips()[1] as HTMLElement);
	const panel = await screen.findByRole("dialog");
	await within(panel).findByRole("heading", { name: "Report" });
	expect(panel.querySelector("mark")?.textContent).toBe(
		"The captain declared an emergency",
	);
	expect(screen.getByText("The oil pressure fell to 9.")).toBeTruthy();
	(panel as HTMLDialogElement).close();
	await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
	fireEvent.click(chips()[1] as HTMLElement);
	expect(await screen.findByRole("dialog")).toBeTruthy();
});

test("a saved answer says that it is one", async () => {
	reply(sample("cached"));
	await open();
	ask();
	expect(await screen.findByText(/saved answer/i)).toBeTruthy();
});

test("nothing found: says so, and shows the closest passages", async () => {
	reply(sample("not_found"));
	await open();
	ask();
	expect(await screen.findByText(/no answer in the documents/i)).toBeTruthy();
	const link = screen.getByRole("link", { name: "Report, page 1" });
	expect(link.getAttribute("href")).toBe(
		`/w/w1/documents/${DOC}?page=1&start=0&end=105`,
	);
	expect(chips()).toHaveLength(0);
	expect(screen.queryByText(/word for word/i)).toBeNull();
});

test("an answer found by words only says so", async () => {
	reply(sample("answered").replace('"degraded":false', '"degraded":true'));
	await open();
	ask();
	expect(await screen.findByText(/by words only/i)).toBeTruthy();
});

test("an incomplete answer keeps its sentences and can be asked again", async () => {
	reply(sample("incomplete"), sample("answered"));
	await open();
	ask();
	expect(await screen.findByText(/isn't complete/i)).toBeTruthy();
	expect(screen.getByText("The oil pressure fell to 9.")).toBeTruthy();
	fireEvent.click(screen.getByRole("button", { name: "Try again" }));
	expect(
		await screen.findByText("The captain declared an emergency."),
	).toBeTruthy();
	expect(asked).toEqual(["What fell?", "What fell?"]);
});

test("an error shows the API's words and can be tried again", async () => {
	reply(sample("error"), sample("answered"));
	await open();
	ask();
	expect((await screen.findByRole("alert")).textContent).toContain(
		"The AI model is busy.",
	);
	expect(screen.queryByText(/isn't complete/i)).toBeNull();
	fireEvent.click(screen.getByRole("button", { name: "Try again" }));
	await screen.findByText("The captain declared an emergency.");
	expect(screen.queryByRole("alert")).toBeNull();
});

test("a dropped connection keeps the sentences, and nothing is asked again by itself", async () => {
	const { body, send, cut } = byHand();
	reply(body, sample("answered"));
	await open();
	ask();
	for (let count = 0; count < 5; count++) send();
	await screen.findByText("The oil pressure fell to 9.");
	cut();
	expect((await screen.findByRole("alert")).textContent).toMatch(
		/connection was lost/i,
	);
	expect(screen.getByText("The oil pressure fell to 9.")).toBeTruthy();
	expect(screen.getByText(/isn't complete/i)).toBeTruthy();
	expect(asked).toHaveLength(1);
	// Trying again asks the same question, whatever is in the box by now.
	fireEvent.change(screen.getByRole("searchbox"), {
		target: { value: "other" },
	});
	fireEvent.click(screen.getByRole("button", { name: "Try again" }));
	await screen.findByText(/word for word/i);
	expect(asked).toEqual(["What fell?", "What fell?"]);
	expect(screen.getAllByText("The oil pressure fell to 9.")).toHaveLength(1);
});

test("a new question stops the one before", async () => {
	const { body, send } = byHand();
	reply(body, sample("cached"));
	await open();
	ask("first");
	send();
	await screen.findByText(/searching/i);
	ask("second");
	await screen.findByText(/saved answer/i);
	for (let count = 0; count < 4; count++) {
		try {
			send();
		} catch {} // the reader has gone
	}
	await new Promise((resolve) => setTimeout(resolve, 50));
	expect(screen.queryByText("The captain declared an emergency.")).toBeNull();
	expect(screen.getByRole("heading", { name: "second" })).toBeTruthy();
});

test("leaving the workspace stops the model", async () => {
	let stopped = false;
	const body = new ReadableStream({
		cancel() {
			stopped = true;
		},
	});
	reply(body);
	const { unmount } = await open();
	ask();
	await waitFor(() => expect(asked).toHaveLength(1));
	await new Promise((resolve) => setTimeout(resolve, 20));
	unmount();
	await waitFor(() => expect(stopped).toBe(true));
});

test("the sample offers its ready questions, other workspaces don't", async () => {
	expect(SAMPLE_QUESTIONS).toEqual(
		JSON.parse(readFileSync(join(root, "samples/questions.json"), "utf8")),
	);
	reply(sample("cached"));
	await open();
	const [first = ""] = SAMPLE_QUESTIONS;
	fireEvent.click(screen.getByRole("button", { name: first }));
	await screen.findByText(/saved answer/i);
	expect(asked).toEqual([first]);
	expect(screen.getByRole<HTMLInputElement>("searchbox").value).toBe(first);
	cleanup();
	isSample = false;
	await open();
	expect(screen.queryByRole("button", { name: first })).toBeNull();
});

test("the first screen says what is in the sample, and what each button gives", async () => {
	await open();
	expect(
		screen.getByRole("heading", {
			name: "Ask about three plane and helicopter crash reports.",
		}),
	).toBeTruthy();
	expect(screen.getByText(/595 pages/)).toBeTruthy();
	expect(screen.getByText(/short answer with proof/i)).toBeTruthy();
	expect(screen.getByText(/read it yourself/i)).toBeTruthy();
	cleanup();
	isSample = false;
	await open();
	expect(screen.queryByText(/595 pages/)).toBeNull();
	expect(screen.getByText(/short answer with proof/i)).toBeTruthy();
});

test("one ready question has no answer, and nothing is made up", async () => {
	expect([NO_ANSWER]).toEqual(
		JSON.parse(readFileSync(join(root, "samples/no-answer.json"), "utf8")),
	);
	reply(
		sample("cached")
			.replace(/event: sentence\n.*\n\n/g, "")
			.replace('"status":"answered"', '"status":"not_found"'),
	);
	await open();
	const odd = screen.getByRole("button", { name: /favorite food/ });
	expect(odd.textContent).toMatch(/not in the reports/i);
	fireEvent.click(odd);
	expect(await screen.findByText(/no answer in the documents/i)).toBeTruthy();
	expect(asked).toEqual([NO_ANSWER]);
	expect(screen.queryByText(/come closest/)).toBeNull();
	expect(screen.queryByText(/word for word/)).toBeNull();
});

test("after an answer, the other ready questions are offered", async () => {
	const { body, send } = byHand();
	reply(body, sample("cached"));
	await open();
	const [first = "", second = ""] = SAMPLE_QUESTIONS;
	const button = (name: string) => screen.queryByRole("button", { name });
	fireEvent.click(button(first) as HTMLElement);
	send();
	await screen.findByText(/searching/i);
	expect(button(second)).toBeNull(); // not while the answer is still coming
	for (let count = 0; count < 5; count++) send();
	await waitFor(() => expect(button(second)).toBeTruthy());
	expect(button(first)).toBeNull();
	fireEvent.click(button(second) as HTMLElement);
	await screen.findByText(/saved answer/i);
	expect(asked).toEqual([first, second]);
	expect(button(first)).toBeTruthy();
	cleanup();
	isSample = false;
	reply(sample("cached"));
	await open();
	ask();
	await screen.findByText(/saved answer/i);
	expect(button(first)).toBeNull();
});

test("HTML in an answer is shown as text", async () => {
	reply(
		sample("answered").replace(
			"The oil pressure fell to 9.",
			"<img src=x onerror=alert(1)>",
		),
	);
	const { container } = await open();
	ask();
	expect(await screen.findByText("<img src=x onerror=alert(1)>")).toBeTruthy();
	expect(container.querySelector("img")).toBeNull();
});
