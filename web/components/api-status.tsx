"use client";

import { type Awake, useAwake } from "@/lib/awake";

const STATES: Record<Awake, { text: string; dot: string }> = {
	waiting: { text: "Connecting to the API…", dot: "bg-marked" },
	asleep: {
		text: "Waking up the server. This can take a minute.",
		dot: "bg-marked animate-pulse motion-reduce:animate-none",
	},
	connected: { text: "API connected", dot: "bg-[#0b9d58]" },
	unreachable: { text: "The API can't be reached", dot: "bg-[#d3220f]" },
};

export function ApiStatus() {
	const { text, dot } = STATES[useAwake()];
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
