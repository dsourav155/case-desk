import { useSyncExternalStore } from "react";
import { healthAwake } from "@/lib/api";
import { client } from "@/lib/api/generated/client.gen";

/** `asleep`: no answer yet. Free hosting takes up to a minute to start. */
export type Awake = "waiting" | "asleep" | "connected" | "unreachable";

export const PATIENCE = 3000; // ms before saying that the server may be asleep
const GIVE_UP = 90_000; // ms before saying that it isn't just asleep
const ASK_AGAIN = 5000; // ms
const FIRST_AGAIN = 500; // ms, because one lost request is often just that

const listeners = new Set<() => void>();
let state: Awake = "waiting";
let timers: ReturnType<typeof setTimeout>[] = [];
let round = 0; // tells late answers from the current ones

function become(next: Awake) {
	state = next;
	for (const listener of listeners) listener();
}

function stop() {
	round++;
	timers.forEach(clearTimeout);
	timers = [];
}

async function ask(wait = FIRST_AGAIN) {
	const mine = round;
	const { data } = await healthAwake();
	if (mine !== round) return;
	if (data) connected();
	else timers.push(setTimeout(ask, wait, ASK_AGAIN));
}

function connected() {
	stop();
	become("connected");
}

// Whatever else the API answers proves it too, even if something in the browser blocks our asking.
client.interceptors.response.use((reply) => {
	if (reply.status < 500 && listeners.size > 0 && state !== "connected")
		connected();
	return reply;
});

/** Asks while anyone wants to know. */
function subscribe(listener: () => void) {
	if (listeners.size === 0) {
		state = "waiting";
		timers = [
			setTimeout(become, PATIENCE, "asleep"),
			setTimeout(become, GIVE_UP, "unreachable"),
		];
		ask();
	}
	listeners.add(listener);
	return () => {
		listeners.delete(listener);
		if (listeners.size === 0) stop();
	};
}

/** Whether the API answers. Asking also wakes it. However many ask, it is asked once. */
export const useAwake = () =>
	useSyncExternalStore<Awake>(
		subscribe,
		() => state,
		() => "waiting",
	);
