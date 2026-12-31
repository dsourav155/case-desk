"use client";

import { useEffect, useState } from "react";
import { PATIENCE } from "@/lib/awake";

/** Whether this has been on the screen for longer than an awake server takes. */
export function useSlow(): boolean {
	const [slow, setSlow] = useState(false);
	useEffect(() => {
		const timer = setTimeout(() => setSlow(true), PATIENCE);
		return () => clearTimeout(timer);
	}, []);
	return slow;
}

export const WAKING =
	"The server may have been asleep. Waking it up can take a minute.";

/** Put it beside what says that something is loading. */
export const Slow = () => useSlow() && ` ${WAKING}`;
