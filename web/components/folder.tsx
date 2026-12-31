"use client";

import { Scene } from "@/components/scene";
import { useAwake } from "@/lib/awake";

/** The folder on the start page. It sleeps while the server does. */
export function Folder() {
	const awake = useAwake();
	const asleep = awake === "asleep" || awake === "unreachable";
	return <Scene name={asleep ? "sleep" : "search"} />;
}
