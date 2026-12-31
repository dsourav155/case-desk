"use client";

import type { ReactNode } from "react";
import { type Awake, useAwake } from "@/lib/awake";

const TROUBLE: Partial<Record<Awake, { text: string; dot: string }>> = {
	asleep: {
		text: "Waking up the server. This can take a minute.",
		dot: "bg-marked animate-pulse motion-reduce:animate-none",
	},
	unreachable: { text: "The server can't be reached", dot: "bg-[#d3220f]" },
};

/** Says so when the server sleeps or is gone. `children` stand there the rest of the time. */
export function ApiStatus({ children }: { children: ReactNode }) {
	const trouble = TROUBLE[useAwake()];
	return (
		<div className="rule-t px-5 py-3 text-sm">
			{/* Always there, so that screen readers notice when the words in it change. */}
			<p role="status" className="flex items-center gap-2">
				{trouble && (
					<>
						<span
							aria-hidden
							className={`size-2.5 rounded-full ${trouble.dot}`}
						/>
						{trouble.text}
					</>
				)}
			</p>
			{!trouble && children}
		</div>
	);
}
