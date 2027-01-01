import {
	cleanup,
	fireEvent,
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
import { UsageSection } from "@/components/usage";
import { inDollars, inSeconds } from "@/lib/amounts";
import { ok, openDesk, refuse, signedOut, W, workspaceFor } from "./helpers";

vi.mock("next/navigation", () => ({ usePathname: () => "/w/w1/settings" }));

const used = {
	today_neurons: 32,
	daily_neurons: 5000,
	resets_at: "2027-01-02T00:00:00Z",
	days: 30,
	calls: 40,
	answers: 12,
	input_tokens: 36_372,
	output_tokens: 1296,
	list_price_usd: 0.004026,
	spent_usd: 0,
	first_sentence: { median_ms: 1412, p95_ms: 3060 },
	whole_answer: { median_ms: 2450, p95_ms: 12_400 },
};

const server = setupServer();
beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
beforeEach(() => server.use(signedOut, workspaceFor("owner")));
afterEach(() => {
	cleanup();
	server.resetHandlers();
});
afterAll(() => server.close());

const gives = (more: object = {}) =>
	http.get(`${W}/usage`, () => ok({ ...used, ...more }));
/** The value beside a name, once it has been loaded. */
const beside = (name: string) =>
	waitFor(() => {
		const value = screen.getByText(name, { selector: "dt" }).nextElementSibling;
		expect(value?.textContent).not.toBe("…");
		return value?.textContent;
	});

test("shows what was used, what it would have cost, and that nothing was spent", async () => {
	server.use(gives());
	await openDesk(<UsageSection />);
	expect(await beside("Actually spent")).toBe("$0");
	expect(await beside("At list price")).toBe("$0.0040");
	expect(await beside("New answers")).toBe("12");
	expect(await beside("Tokens read")).toBe("36,372");
	expect(await beside("Tokens written")).toBe("1,296");
	expect(await beside("Today")).toBe("32 of 5,000 units");
	const section = screen
		.getByRole("heading", { name: "Usage and cost" })
		.closest("section") as HTMLElement;
	expect(within(section).getByText(/last 30 days/)).toBeTruthy();
	expect(
		section.querySelector('time[datetime="2027-01-02T00:00:00Z"]'),
	).toBeTruthy();
});

test("times are given as a median and the slowest few", async () => {
	server.use(gives());
	await openDesk(<UsageSection />);
	expect(await beside("First sentence")).toBe(
		"half within 1.4 s, 95% within 3.1 s",
	);
	expect(await beside("Whole answer")).toBe(
		"half within 2.5 s, 95% within 12.4 s",
	);
});

test("before the first answer there are no times to show", async () => {
	server.use(
		gives({
			answers: 0,
			list_price_usd: 0,
			first_sentence: null,
			whole_answer: null,
		}),
	);
	await openDesk(<UsageSection />);
	expect(await beside("First sentence")).toBe("Nothing to measure yet");
	expect(await beside("Whole answer")).toBe("Nothing to measure yet");
	expect(await beside("At list price")).toBe("$0");
});

test("if it can't be loaded it says so, and can be tried again", async () => {
	server.use(
		http.get(`${W}/usage`, () => refuse("UNAVAILABLE", 503, "Not now.")),
	);
	await openDesk(<UsageSection />);
	expect((await screen.findByRole("alert")).textContent).toContain("Not now.");
	server.use(gives());
	fireEvent.click(screen.getByRole("button", { name: "Try again" }));
	expect(screen.queryByRole("alert")).toBeNull(); // at once, or nobody sees that it tries
	expect(await beside("New answers")).toBe("12");
});

test.each([
	[0, "$0"],
	[0.00001, "less than $0.0001"],
	[0.0001, "$0.0001"],
	[0.00402, "$0.0040"],
	[0.99994, "$0.9999"],
	[1, "$1.00"],
	[12.345, "$12.35"],
])("%d dollars are written as %s", (amount, words) => {
	expect(inDollars(amount)).toBe(words);
});

test.each([
	[0, "0.0 s"],
	[1449, "1.4 s"],
	[61_000, "61.0 s"],
])("%d ms are written as %s", (ms, words) => {
	expect(inSeconds(ms)).toBe(words);
});
