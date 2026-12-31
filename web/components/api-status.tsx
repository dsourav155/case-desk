"use client";

import { Tag } from "@openuidev/react-ui/Tag";
import { useEffect, useState } from "react";
import { healthLive } from "@/lib/api";

const STATES = {
	waiting: { text: "Connecting to the API…", variant: "neutral" },
	connected: { text: "API connected", variant: "success" },
	unreachable: { text: "The API can't be reached", variant: "danger" },
} as const;

/** Whether the API answers. Asking also wakes it, because free hosting sleeps. */
export function ApiStatus() {
	const [state, setState] = useState<keyof typeof STATES>("waiting");
	useEffect(() => {
		healthLive().then(({ data }) =>
			setState(data ? "connected" : "unreachable"),
		);
	}, []);
	return (
		<div role="status" className="flex">
			<Tag {...STATES[state]} />
		</div>
	);
}
