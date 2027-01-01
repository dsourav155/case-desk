import { API_URL } from "@/lib/api-url";
import { type Problem, problemOf } from "@/lib/problem";
import { getToken } from "@/lib/session";
import type { AnswerEvent, ErrorEvent, Mode } from "./generated";

export type AskEvent =
	Exclude<AnswerEvent, ErrorEvent> | { event: "error"; data: Problem };

const SILENCE = 45_000; // the API sends a sign of life every 15 seconds

/**
 * Asks a question and gives the events as they arrive. The last one is always `done` or `error`,
 * unless the signal stops it.
 *
 * The generated client isn't used here: when the connection drops it asks again by itself, which
 * would use up the free allowance, and it loses the API's reason when a question is refused.
 */
export async function* ask(
	workspace: string,
	question: string,
	signal: AbortSignal,
	mode: Mode = "documents",
): AsyncGenerator<AskEvent> {
	const connection = new AbortController();
	const hangUp = () => connection.abort();
	signal.addEventListener("abort", hangUp);
	let silence: ReturnType<typeof setTimeout> | undefined;
	const heard = () => {
		clearTimeout(silence);
		silence = setTimeout(hangUp, SILENCE);
	};
	try {
		const token = await getToken();
		const reply = await fetch(
			`${API_URL}/v1/workspaces/${encodeURIComponent(workspace)}/answers`,
			{
				method: "POST",
				headers: {
					"Content-Type": "application/json",
					...(token && { Authorization: `Bearer ${token}` }),
				},
				body: JSON.stringify({
					question,
					...(mode !== "documents" && { mode }),
				}),
				signal: connection.signal,
			},
		);
		if (!reply.ok || !reply.body) {
			const refusal = await reply.json().catch(() => undefined);
			yield { event: "error", data: problemOf(refusal, reply) };
			return;
		}
		heard();
		for await (const event of readEvents(reply.body, heard)) {
			if (signal.aborted) return;
			yield event;
			if (event.event === "done" || event.event === "error") return;
		}
	} catch {
		// Cut off. Said below, unless we did it ourselves.
	} finally {
		clearTimeout(silence);
		signal.removeEventListener("abort", hangUp);
		hangUp();
	}
	if (!signal.aborted)
		yield {
			event: "error",
			data: { message: "The connection was lost. Please try again." },
		};
}

async function* readEvents(
	body: ReadableStream<Uint8Array>,
	heard: () => void,
): AsyncGenerator<AskEvent> {
	const reader = body.getReader();
	const decoder = new TextDecoder();
	let rest = "";
	for (;;) {
		const { done, value } = await reader.read();
		if (done) return;
		heard();
		rest += decoder.decode(value, { stream: true });
		const blocks = rest.split(/\r?\n\r?\n/);
		rest = blocks.pop() ?? ""; // not all here yet
		for (const block of blocks) {
			const lines = block.split(/\r?\n/);
			const field = (name: string) =>
				lines
					.find((line) => line.startsWith(`${name}: `))
					?.slice(name.length + 2);
			const data = field("data");
			if (data)
				yield { event: field("event"), data: JSON.parse(data) } as AskEvent;
		}
	}
}
