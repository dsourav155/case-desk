import { cleanup, render, screen } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, expect, test } from "vitest";
import { ApiStatus } from "@/components/api-status";

const HEALTH = "http://localhost:8000/health";
const server = setupServer();
beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
afterEach(() => {
	cleanup();
	server.resetHandlers();
});
afterAll(() => server.close());

test("says so while waiting, then when the API answers", async () => {
	server.use(
		http.get(HEALTH, () =>
			HttpResponse.json({ ok: true, data: { status: "ok" }, request_id: "r" }),
		),
	);
	render(<ApiStatus />);
	expect(screen.getByRole("status").textContent).toBe("Connecting to the API…");
	expect(await screen.findByText("API connected")).toBeTruthy();
});

test.each([
	["is off", () => HttpResponse.error()],
	["fails", () => HttpResponse.json({ ok: false }, { status: 500 })],
])("says so when the API %s", async (_, reply) => {
	server.use(http.get(HEALTH, reply));
	render(<ApiStatus />);
	expect(await screen.findByText("The API can't be reached")).toBeTruthy();
});
