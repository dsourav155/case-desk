import type { StepView } from "@/lib/api";
import type { Live } from "@/lib/live";

const TROUBLE = {
	waking: "Live news is waking up. This can take a minute.",
	unreachable:
		"Live news can't be reached right now. The documents still work.",
};

/** Lets the next question be looked up in several steps. */
export function AssistantSwitch({
	on,
	onChange,
	hasLive,
	live,
}: {
	on: boolean;
	onChange: (on: boolean) => void;
	hasLive: boolean;
	live: Live;
}) {
	return (
		<div className="flex items-start gap-3">
			<input
				id="assistant"
				type="checkbox"
				aria-describedby="assistant-hint"
				checked={on}
				onChange={(event) => onChange(event.target.checked)}
				className="mt-0.5 size-5 shrink-0 cursor-pointer accent-ink"
			/>
			<div>
				<label htmlFor="assistant" className="cursor-pointer font-semibold">
					Use the assistant
				</label>
				<p id="assistant-hint">
					Slower. It looks up to four times
					{hasLive ? ", in the documents and in live tech news." : "."}
				</p>
				{/* Always there, so that screen readers notice when the words in it change. */}
				<p role="status" className="font-semibold">
					{on && live && live !== "awake" && TROUBLE[live]}
				</p>
			</div>
		</div>
	);
}

const DID: Record<string, string> = {
	search_documents: "Searched the documents",
	hub_search: "Searched live news",
	hub_get_item: "Opened a news item",
	hub_recent_changes: "Looked at the newest news",
};
const WENT_WRONG = {
	refused: "wasn't allowed",
	failed: "didn't work",
	unavailable: "couldn't be reached",
	timed_out: "took too long",
};

/** What the assistant did, so that nobody has to guess where an answer comes from. */
export function Steps({ steps }: { steps: StepView[] }) {
	return (
		<ol aria-label="What the assistant did" className="text-sm">
			{steps.map(({ number, tool, outcome, duration_ms }) => (
				<li
					key={number}
					className="rule-t flex justify-between gap-5 px-5 py-2"
				>
					<span>{DID[tool] ?? "Asked for something else"}</span>
					<span className={outcome === "done" ? "" : "font-semibold"}>
						{outcome === "done"
							? `${(duration_ms / 1000).toFixed(1)} s`
							: WENT_WRONG[outcome]}
					</span>
				</li>
			))}
		</ol>
	);
}
