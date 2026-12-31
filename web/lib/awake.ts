import { useSyncExternalStore } from "react";
import { healthLive } from "@/lib/api";

/** `asleep`: no answer yet, but not refused either. Free hosting takes up to a minute to start. */
export type Awake = "waiting" | "asleep" | "connected" | "unreachable";

export const PATIENCE = 3000; // ms before saying that the server may be asleep
const ASK_AGAIN = 5000; // ms

const listeners = new Set<() => void>();
let state: Awake = "waiting";
let timer: ReturnType<typeof setTimeout> | undefined;
let round = 0; // tells late answers from the current ones

function become(next: Awake) {
	state = next;
	for (const listener of listeners) listener();
}

async function ask() {
	const mine = round;
	const { data } = await healthLive();
	if (mine !== round) return;
	clearTimeout(timer);
	become(data ? "connected" : "unreachable");
	if (!data) timer = setTimeout(ask, ASK_AGAIN);
}

/** Asks while anyone wants to know. */
function subscribe(listener: () => void) {
	if (listeners.size === 0) {
		state = "waiting";
		timer = setTimeout(() => become("asleep"), PATIENCE);
		ask();
	}
	listeners.add(listener);
	return () => {
		listeners.delete(listener);
		if (listeners.size > 0) return;
		round++;
		clearTimeout(timer);
	};
}

/** Whether the API answers. Asking also wakes it. However many ask, it is asked once. */
export const useAwake = () =>
	useSyncExternalStore<Awake>(
		subscribe,
		() => state,
		() => "waiting",
	);
