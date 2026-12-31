"use client";

import { useEffect, useState } from "react";
import { healthLive } from "@/lib/api";

const STATES = {
	waiting: { text: "Connecting to the API…", dot: "bg-marked" },
	connected: { text: "API connected", dot: "bg-[#0b9d58]" },
	unreachable: { text: "The API can't be reached", dot: "bg-[#d3220f]" },
} as const;

/** Whether the API answers. Asking also wakes it, because free hosting sleeps. */
export function ApiStatus() {
	const [state, setState] = useState<keyof typeof STATES>("waiting");
	useEffect(() => {
		healthLive().then(({ data }) =>
			setState(data ? "connected" : "unreachable"),
		);
	}, []);
	const { text, dot } = STATES[state];
	return (
		<div
			role="status"
			className="rule-t flex items-center gap-2 px-5 py-3 text-sm"
		>
			<span aria-hidden className={`size-2.5 rounded-full ${dot}`} />
			{text}
		</div>
	);
}
