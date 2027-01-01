import { useEffect, useState } from "react";
import { type StepView, workspacesLive } from "@/lib/api";

const ASK_AGAIN = 5000; // ms
const GIVE_UP = 120_000; // ms. Waking takes about one minute

/** Whether live news can be read. `undefined`: not known yet. */
export type Live = "awake" | "waking" | "unreachable" | undefined;

/**
 * Wakes the server that has the live news, if this is wanted, and tells how far it is.
 * When `missed` becomes true, it may have gone back to sleep, so everything starts again.
 */
export function useLive(
	workspace: string,
	wanted: boolean,
	missed: boolean,
): Live {
	const [live, setLive] = useState<Live>();
	// biome-ignore lint/correctness/useExhaustiveDependencies: a miss starts it again
	useEffect(() => {
		if (!wanted) return;
		let left = false;
		let timer: ReturnType<typeof setTimeout>;
		const end = Date.now() + GIVE_UP;
		async function ask() {
			const { data } = await workspacesLive({
				path: { workspace_id: workspace },
			});
			if (left) return;
			if (data?.data.is_awake) return setLive("awake");
			if (Date.now() >= end) return setLive("unreachable");
			setLive("waking");
			timer = setTimeout(ask, ASK_AGAIN);
		}
		ask();
		return () => {
			left = true;
			clearTimeout(timer);
		};
	}, [workspace, wanted, missed]);
	return live;
}

const isLive = ({ tool }: StepView) => tool.startsWith("hub_");

/** Whether live news was asked for, and could not be had. */
export const missedLive = (steps: StepView[]) =>
	steps.some(
		(step) =>
			isLive(step) && step.outcome !== "done" && step.outcome !== "refused",
	);

export const sawLive = (steps: StepView[]) =>
	steps.some((step) => isLive(step) && step.outcome === "done");
