import { act, cleanup, render, screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, expect, test, vi } from "vitest";
import { ApiStatus } from "@/components/api-status";
import { workspacesListMine } from "@/lib/api";

const AWAKE = "http://localhost:8000/awake";
const server = setupServer();
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
afterEach(() => {
	vi.useRealTimers();
	cleanup();
	server.resetHandlers();
});
afterAll(() => server.close());

test("says nothing of itself while all is well", async () => {
	let asked = 0;
	server.use(
		http.get(AWAKE, () => {
			asked++;
			return HttpResponse.json({
				ok: true,
				data: { status: "ok" },
				request_id: "r",
			});
		}),
	);
	render(<ApiStatus>Three reports.</ApiStatus>);
	const quiet = () => {
		expect(screen.getByRole("status").textContent).toBe("");
		expect(screen.getByText("Three reports.")).toBeTruthy();
	};
	quiet();
	await vi.waitFor(() => expect(asked).toBe(1));
	await new Promise((resolve) => setTimeout(resolve, 50));
	quiet();
});

test.each([
	["is off", () => HttpResponse.error()],
	["fails", () => HttpResponse.json({ ok: false }, { status: 500 })],
])(
	"first takes an API that %s for asleep, and gives up in the end",
	async (_, reply) => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		server.use(http.get(AWAKE, reply));
		render(<ApiStatus>Three reports.</ApiStatus>);
		await pass(3500);
		expect(screen.getByRole("status").textContent).toMatch(/waking up/i);
		expect(screen.queryByText("Three reports.")).toBeNull();
		await pass(80_000);
		expect(screen.getByRole("status").textContent).toMatch(/waking up/i);
		await pass(10_000);
		expect(screen.getByText("The server can't be reached")).toBeTruthy();
	},
);

test.each([
	["a reply", 200, true],
	["a refusal", 401, true],
	["a failure", 503, false],
])(
	"%s to anything else shows whether it is awake",
	async (_, status, awake) => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		server.use(
			http.get(AWAKE, () => HttpResponse.error()), // as an ad blocker does
			http.get(
				"*/api/auth/token",
				() => new HttpResponse(null, { status: 401 }),
			),
			http.get("http://localhost:8000/v1/workspaces", () =>
				HttpResponse.json({ ok: status === 200, data: [] }, { status }),
			),
		);
		render(<ApiStatus>Three reports.</ApiStatus>);
		await pass(3500);
		expect(screen.queryByText("Three reports.")).toBeNull();
		await act(() => workspacesListMine());
		expect(screen.queryByText("Three reports.") !== null).toBe(awake);
		await pass(100_000);
		expect(screen.queryByText("Three reports.") !== null).toBe(awake);
	},
);

test("one request that gets lost isn't worth a word", async () => {
	let asked = 0;
	server.use(
		http.get(AWAKE, () =>
			++asked === 1
				? HttpResponse.error()
				: HttpResponse.json({
						ok: true,
						data: { status: "ok" },
						request_id: "r",
					}),
		),
	);
	render(<ApiStatus>Three reports.</ApiStatus>);
	const said = new Set<string | null>();
	const status = screen.getByRole("status");
	const watch = new MutationObserver(() => said.add(status.textContent));
	watch.observe(status, { childList: true, subtree: true });
	await vi.waitFor(() => expect(asked).toBe(2));
	await new Promise((resolve) => setTimeout(resolve, 50));
	watch.disconnect();
	expect([...said]).toEqual([]);
	expect(screen.getByText("Three reports.")).toBeTruthy();
});
