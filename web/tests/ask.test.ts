import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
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
import { type AskEvent, ask } from "@/lib/api";

// The same streams that the API's own tests compare its replies with.
const SAMPLES = join(import.meta.dirname, "../../api/tests/fixtures/answers");
const sample = (name: string) => readFileSync(join(SAMPLES, `${name}.txt`));
const URL = "http://localhost:8000/v1/workspaces/w1/answers";
const LOST = {
	event: "error",
	data: { message: expect.stringMatching(/connection was lost/i) },
};

const server = setupServer();
beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
beforeEach(() =>
	server.use(
		http.get("*/api/auth/token", () => new HttpResponse(null, { status: 401 })),
	),
);
afterEach(() => {
	server.resetHandlers();
	vi.useRealTimers();
	vi.unstubAllGlobals();
});
afterAll(() => server.close());

function stream(
	pieces: Uint8Array[],
	end: "close" | "break" | "hang" = "close",
) {
	return new ReadableStream<Uint8Array>({
		async pull(controller) {
			const piece = pieces.shift();
			if (piece) controller.enqueue(piece);
			else if (end === "close") controller.close();
			else if (end === "break") controller.error(new Error("cut"));
			else await new Promise(() => {});
		},
	});
}
/** Hands the pieces over exactly as they are. The pretend network would join them first. */
function answerWith(body: ReadableStream<Uint8Array>) {
	vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
		if (url !== URL) return new Response(null, { status: 401 });
		return new Response(
			new ReadableStream({
				async start(controller) {
					const stop = () => controller.error(new Error("aborted"));
					init?.signal?.addEventListener("abort", stop);
					const pieces = body as unknown as AsyncIterable<Uint8Array>;
					for await (const piece of pieces) controller.enqueue(piece);
					init?.signal?.removeEventListener("abort", stop);
					controller.close();
				},
			}),
		);
	});
}
const inPieces = (bytes: Uint8Array, size: number) =>
	Array.from({ length: Math.ceil(bytes.length / size) }, (_, i) =>
		bytes.slice(i * size, (i + 1) * size),
	);

async function all(signal = new AbortController().signal) {
	const events: AskEvent[] = [];
	for await (const event of ask("w1", "Why?", signal)) events.push(event);
	return events;
}

test.each(readdirSync(SAMPLES).map((file) => file.replace(".txt", "")))(
	"the stream '%s' is read the same however it is cut up",
	async (name) => {
		const text = sample(name).toString();
		const expected = [...text.matchAll(/event: (.+)\ndata: (.+)/g)].map(
			([, event, data]) => ({
				event,
				data: JSON.parse(data ?? ""),
			}),
		);
		expect(expected.length).toBeGreaterThan(2);
		for (const size of [1, 7, 100_000]) {
			answerWith(stream(inPieces(sample(name), size)));
			expect(await all()).toEqual(expected);
		}
		answerWith(stream([Buffer.from(text.replaceAll("\n", "\r\n"))]));
		expect(await all()).toEqual(expected);
	},
);

test("signs of life are skipped, and letters of more than one byte survive", async () => {
	const body =
		': ping\n\nevent: sentence\ndata: {"text":"Zoë 😀"}\n\n: ping\n\nevent: done\ndata: {}\n\n';
	answerWith(stream(inPieces(Buffer.from(body), 1)));
	expect(await all()).toEqual([
		{ event: "sentence", data: { text: "Zoë 😀" } },
		{ event: "done", data: {} },
	]);
});

test("the question goes in the body, with the token", async () => {
	let seen: Request | undefined;
	const claims = btoa(JSON.stringify({ iat: 0, exp: 300 }));
	server.use(
		http.get("*/api/auth/token", () =>
			HttpResponse.json({ token: `a.${claims}.c` }),
		),
		http.post(URL, ({ request }) => {
			seen = request.clone() as Request;
			return new HttpResponse(stream([sample("cached")]));
		}),
	);
	await all();
	expect(seen?.headers.get("authorization")).toBe(`Bearer a.${claims}.c`);
	expect(await seen?.json()).toEqual({ question: "Why?" });
	expect(seen?.url).toBe(URL);
});

test.each(["close", "break"] as const)(
	"a stream that ends too soon (%s) says so, and isn't asked again",
	async (end) => {
		let asked = 0;
		const half = sample("answered").subarray(0, 500);
		server.use(
			http.post(URL, () => {
				asked += 1;
				return new HttpResponse(stream([half], end));
			}),
		);
		const events = await all();
		expect(events.map(({ event }) => event)).toEqual(
			["status", "status", "status", "sentence", "error"].slice(-events.length),
		);
		expect(events.at(-1)).toEqual(LOST);
		expect(asked).toBe(1);
	},
);

test("no contact at all is an error too", async () => {
	server.use(http.post(URL, () => HttpResponse.error()));
	expect(await all()).toEqual([LOST]);
});

test("45 seconds of silence count as a lost connection", async () => {
	vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
	answerWith(stream([sample("answered").subarray(0, 60)], "hang"));
	const signal = new AbortController().signal;
	const events = ask("w1", "Why?", signal);
	expect((await events.next()).value).toMatchObject({ event: "status" });
	let ended = false;
	const last = events.next().finally(() => {
		ended = true;
	});
	await vi.advanceTimersByTimeAsync(44_000);
	expect(ended).toBe(false);
	await vi.advanceTimersByTimeAsync(2_000);
	expect((await last).value).toEqual(LOST);
});

test("a refusal says why, and how long to wait", async () => {
	const refuse = (wait?: string) =>
		http.post(URL, () =>
			HttpResponse.json(
				{
					ok: false,
					data: null,
					error: { code: "RATE_LIMITED", message: "Too many requests." },
					request_id: "r",
				},
				{ status: 429, headers: wait ? { "Retry-After": wait } : {} },
			),
		);
	const message = async () => {
		const [only, ...more] = await all();
		expect(more).toEqual([]);
		return only?.event === "error" ? only.data.message : undefined;
	};
	server.use(refuse());
	expect(await message()).toBe("Too many requests.");
	server.use(refuse("1"));
	expect(await message()).toBe("Too many requests. Wait 1 second.");
	server.use(refuse("40"));
	expect(await message()).toBe("Too many requests. Wait 40 seconds.");
	server.use(refuse("150"));
	expect(await message()).toBe("Too many requests. Wait 3 minutes.");
	server.use(refuse("80000"));
	expect(await message()).toBe("Too many requests. Wait 23 hours.");
});

test("stopping is silent", async () => {
	const stop = new AbortController();
	answerWith(stream([sample("answered").subarray(0, 60)], "hang"));
	const events: AskEvent[] = [];
	for await (const event of ask("w1", "Why?", stop.signal)) {
		events.push(event);
		stop.abort();
	}
	expect(events).toHaveLength(1);
});
