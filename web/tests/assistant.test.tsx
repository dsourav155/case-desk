import { readFileSync } from "node:fs";
import { join } from "node:path";
import {
	act,
	cleanup,
	fireEvent,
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
	vi,
} from "vitest";
import { Search } from "@/components/search";
import { LIVE_QUESTION, SAMPLE_QUESTIONS } from "@/lib/sample-questions";
import {
	addDialogs,
	ok,
	openDesk,
	signedOut,
	W,
	workspaceFor,
} from "./helpers";

const sample = (name: string) =>
	readFileSync(
		join(import.meta.dirname, `../../api/tests/fixtures/answers/${name}.txt`),
		"utf8",
	);

let asked: object[] = [];
const server = setupServer();
beforeAll(() => {
	addDialogs();
	server.listen({ onUnhandledFrame: "error" });
});
beforeEach(() => {
	asked = [];
	server.use(signedOut, workspaceFor("viewer"));
});
afterEach(() => {
	vi.useRealTimers();
	cleanup();
	server.resetHandlers();
});
afterAll(() => server.close());

/** A workspace with live items. The hub is asleep for the first questions about it. */
function withHub({
	asleep = 0,
	...more
}: {
	asleep?: number;
	is_sample?: boolean;
} = {}) {
	const woken = { times: 0 };
	server.use(
		workspaceFor("viewer", { hub_enabled: true, ...more }),
		http.get(`${W}/live`, () => ok({ is_awake: ++woken.times > asleep })),
	);
	return woken;
}
function reply(...bodies: (string | ReadableStream)[]) {
	server.use(
		http.post(`${W}/answers`, async ({ request }) => {
			asked.push((await request.json()) as object);
			return new HttpResponse(bodies.length > 1 ? bodies.shift() : bodies[0]);
		}),
	);
}
const assistant = () =>
	screen.getByRole<HTMLInputElement>("checkbox", { name: "Use the assistant" });
function ask(question = "engine") {
	const box = screen.getByRole("searchbox");
	fireEvent.change(box, { target: { value: question } });
	fireEvent.submit(box.closest("form") as HTMLFormElement);
}
const steps = () =>
	within(screen.getByRole("list", { name: "What the assistant did" }))
		.getAllByRole("listitem")
		.map((step) => step.textContent);
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

test("the assistant is only used when it is switched on", async () => {
	reply(sample("answered"));
	await openDesk(<Search />);
	expect(assistant().checked).toBe(false);
	ask();
	await screen.findByText(/word for word/);
	expect(screen.queryByRole("list", { name: /assistant did/ })).toBeNull();
	fireEvent.click(assistant());
	ask();
	await waitFor(() => expect(asked).toHaveLength(2));
	expect(asked).toEqual([
		{ question: "engine" },
		{ question: "engine", mode: "assistant" },
	]);
});

test("the switch says what it adds, and live news only where there is any", async () => {
	await openDesk(<Search />);
	const hint = () =>
		document.getElementById(assistant().getAttribute("aria-describedby") ?? "")
			?.textContent;
	expect(hint()).toMatch(/up to four times/);
	expect(hint()).not.toMatch(/news/);
	cleanup();
	withHub();
	await openDesk(<Search />);
	expect(hint()).toMatch(/live tech news/);
});

test("each step appears as soon as it is over", async () => {
	withHub();
	const [...events] = sample("assistant").split("\n\n").filter(Boolean);
	let controller: ReadableStreamDefaultController;
	reply(
		new ReadableStream({
			start(c) {
				controller = c;
			},
		}),
	);
	const send = () =>
		controller.enqueue(new TextEncoder().encode(`${events.shift()}\n\n`));
	await openDesk(<Search />);
	fireEvent.click(assistant());
	ask();
	await waitFor(() => expect(asked).toHaveLength(1));
	send();
	await screen.findByText("Looking things up…");
	const all = [
		"Searched the documents0.4 s",
		"Searched live news0.4 s",
		"Opened a news item0.4 s",
	];
	for (const count of [1, 2, 3]) {
		send();
		await waitFor(() => expect(steps()).toEqual(all.slice(0, count)));
	}
	for (const _ of [...events]) send();
	await screen.findByText(/word for word in its source/);
	expect(steps()).toEqual(all); // still there afterwards
});

test("a live source is marked as live, with the time it was read", async () => {
	withHub();
	reply(sample("assistant"));
	await openDesk(<Search />);
	fireEvent.click(assistant());
	ask();
	await screen.findByText(/word for word/);
	const [document, live] = screen.getAllByRole("button", { name: /^Source: / });
	expect(document?.getAttribute("aria-label")).toBe(
		"Source: Engine report, page 1",
	);
	expect(live?.getAttribute("aria-label")).toMatch(
		/^Source: live news, Oil line fitting recall, read .*2026/,
	);
	// Short beside the sentence, whole in the panel: there is little room.
	expect(live?.parentElement?.querySelector("time")?.textContent).not.toMatch(
		/2026/,
	);
	expect(live?.parentElement?.querySelector("time")?.dateTime).toBe(
		"2026-12-31T09:30:00Z",
	);
	expect(live?.parentElement?.textContent).toMatch(/^Blive news/);

	fireEvent.click(live as HTMLElement);
	const panel = await screen.findByRole("dialog");
	within(panel).getByRole("heading", { name: "Oil line fitting recall" });
	expect(panel.querySelector("mark")?.textContent).toBe(
		"Mechanics must replace them within 30 days",
	);
	expect(panel.querySelector("time")?.dateTime).toBe("2026-12-31T09:30:00Z");
	expect(panel.querySelector("time")?.textContent).toMatch(/2026/);
	const link = within(panel).getByRole("link", { name: /example\.com/ });
	expect(link.getAttribute("href")).toBe("https://example.com/news/1");
	expect(link.getAttribute("rel")).toBe("noopener noreferrer");
});

test.each(["javascript:alert(1)", "http://example.com/"])(
	"no link to an address that isn't safe: %s",
	async (address) => {
		withHub();
		reply(
			sample("assistant")
				.replace("https://example.com/news/1", address)
				.replace("Oil line fitting recall", "<b>Recall</b>"),
		);
		await openDesk(<Search />);
		ask();
		await screen.findByText(/word for word/);
		fireEvent.click(screen.getByRole("button", { name: /^Source: live news/ }));
		const panel = await screen.findByRole("dialog");
		within(panel).getByRole("heading", { name: "<b>Recall</b>" });
		expect(within(panel).queryByRole("link")).toBeNull();
	},
);

test("without the hub, the answer says that it is from the documents only", async () => {
	const woken = withHub();
	reply(sample("hub_down"), sample("assistant"));
	await openDesk(<Search />);
	fireEvent.click(assistant());
	ask();
	await screen.findByText(/Live news couldn't be reached/);
	expect(screen.getByText(/from the documents only/)).toBeTruthy();
	expect(screen.getByText("The pressure fell to 9.")).toBeTruthy();
	expect(steps()).toEqual([
		"Searched the documents0.4 s",
		"Searched live newscouldn't be reached",
	]);
	await waitFor(() => expect(woken.times).toBe(2)); // it may have gone to sleep
	fireEvent.click(assistant()); // trying again means the same way as before
	fireEvent.click(screen.getByRole("button", { name: "Try again" }));
	await screen.findByText("Fittings must be replaced within 30 days.");
	expect(screen.queryByText(/couldn't be reached/)).toBeNull();
	expect(asked).toEqual(
		Array(2).fill({ question: "engine", mode: "assistant" }),
	);
});

test.each([
	["refused", "wasn't allowed"],
	["failed", "didn't work"],
	["timed_out", "took too long"],
])("a step that was %s says so", async (outcome, words) => {
	withHub();
	reply(
		sample("hub_down")
			.replace("unavailable", outcome)
			.replace(
				"hub_search",
				outcome === "refused" ? "hub_get_item" : "hub_search",
			),
	);
	await openDesk(<Search />);
	ask();
	await screen.findByText(/word for word/);
	expect(steps().at(-1)).toContain(words);
	expect(screen.queryAllByText(/Live news couldn't be reached/)).toHaveLength(
		outcome === "refused" ? 0 : 1,
	);
});

const without = (name: string, status: string) =>
	sample(name)
		.replace(/event: sentence\n.*\n\n/g, "")
		.replace('"status":"answered"', `"status":"${status}"`);

test("something that isn't one of our steps is never shown in the model's words", async () => {
	withHub();
	reply(
		sample("hub_down")
			.replace("unavailable", "refused")
			.replace("hub_search", "unknown"),
	);
	await openDesk(<Search />);
	ask();
	await screen.findByText(/word for word/);
	expect(steps().at(-1)).toBe("Asked for something elsewasn't allowed");
});

test("nothing found says where it looked", async () => {
	withHub();
	reply(without("assistant", "not_found"), without("hub_down", "not_found"));
	await openDesk(<Search />);
	ask();
	await screen.findByText(/no answer in the documents or the live news/);
	ask();
	await screen.findByText(/no answer in the documents, as far/);
	expect(screen.getByText(/Live news couldn't be reached/)).toBeTruthy();
});

test("if it couldn't look everywhere, it doesn't say that there is no answer", async () => {
	const woken = withHub();
	reply(without("hub_down", "incomplete"));
	await openDesk(<Search />);
	ask();
	await screen.findByText(/can't say whether there is an answer/);
	expect(screen.queryByText(/There is no answer/)).toBeNull();
	expect(screen.getAllByRole("button", { name: "Try again" })).toHaveLength(1);
	await waitFor(() => expect(woken.times).toBe(2)); // not left for the next test
});

test("the hub is woken as soon as the case opens, and the switch says so", async () => {
	vi.useFakeTimers({ shouldAdvanceTime: true });
	const woken = withHub({ asleep: 2 });
	await openDesk(<Search />);
	await waitFor(() => expect(woken.times).toBe(1));
	expect(screen.queryByText(/waking up/)).toBeNull(); // not while it isn't used
	fireEvent.click(assistant());
	await screen.findByText(/Live news is waking up/);
	await pass(5100);
	expect(woken.times).toBe(2);
	expect(screen.getByText(/waking up/)).toBeTruthy();
	await pass(5100);
	await waitFor(() => expect(screen.queryByText(/waking up/)).toBeNull());
	await pass(20_000);
	expect(woken.times).toBe(3); // awake, so nobody asks any more
});

test("it stops trying after two minutes", async () => {
	vi.useFakeTimers({ shouldAdvanceTime: true });
	const woken = withHub({ asleep: 1000 });
	await openDesk(<Search />);
	fireEvent.click(assistant());
	await pass(130_000);
	await screen.findByText(/Live news can't be reached right now/);
	const { times } = woken;
	await pass(30_000);
	expect(woken.times).toBe(times);
});

test("leaving stops the waking", async () => {
	vi.useFakeTimers({ shouldAdvanceTime: true });
	const woken = withHub({ asleep: 1000 });
	const { unmount } = await openDesk(<Search />);
	await waitFor(() => expect(woken.times).toBe(1));
	unmount();
	await pass(20_000);
	expect(woken.times).toBe(1);
});

test("leaving while the hub is being asked stops it too", async () => {
	vi.useFakeTimers({ shouldAdvanceTime: true });
	withHub();
	let times = 0;
	let release = () => {};
	server.use(
		http.get(`${W}/live`, async () => {
			times++;
			await new Promise<void>((resolve) => {
				release = resolve;
			});
			return ok({ is_awake: false });
		}),
	);
	const { unmount } = await openDesk(<Search />);
	await waitFor(() => expect(times).toBe(1));
	unmount();
	release();
	await pass(20_000);
	expect(times).toBe(1);
});

test("the sample has a question for the assistant, if it has live news", async () => {
	server.use(workspaceFor("viewer", { is_sample: true }));
	await openDesk(<Search />);
	expect(screen.queryByRole("button", { name: /PostgreSQL/ })).toBeNull();
	cleanup();
	withHub({ is_sample: true });
	reply(sample("assistant"));
	await openDesk(<Search />);
	const live = screen.getByRole("button", { name: /PostgreSQL/ });
	expect(live.textContent).toMatch(/live news/);
	fireEvent.click(live);
	await screen.findByText(/word for word/);
	expect(assistant().checked).toBe(true);
	// The others have a ready answer, which the assistant would not use.
	const [first = ""] = SAMPLE_QUESTIONS;
	fireEvent.click(screen.getByRole("button", { name: first }));
	await waitFor(() => expect(asked).toHaveLength(2));
	expect(assistant().checked).toBe(false);
	expect(asked).toEqual([
		{ question: LIVE_QUESTION, mode: "assistant" },
		{ question: first },
	]);
});
