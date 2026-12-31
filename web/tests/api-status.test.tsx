import { cleanup, render, screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, expect, test, vi } from "vitest";
import { ApiStatus } from "@/components/api-status";

const HEALTH = "http://localhost:8000/health";
const server = setupServer();
beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
afterEach(() => {
	cleanup();
	server.resetHandlers();
});
afterAll(() => server.close());

test("says nothing of itself while all is well", async () => {
	let asked = 0;
	server.use(
		http.get(HEALTH, () => {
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
])("says so when the API %s", async (_, reply) => {
	server.use(http.get(HEALTH, reply));
	render(<ApiStatus>Three reports.</ApiStatus>);
	expect(await screen.findByText("The server can't be reached")).toBeTruthy();
	expect(screen.queryByText("Three reports.")).toBeNull();
});
