"use client";

import { type ReactNode, useCallback, useEffect, useState } from "react";
import { ProblemNote } from "@/components/problem-note";
import { Section } from "@/components/section";
import { When } from "@/components/when";
import { useDesk } from "@/components/workspace-frame";
import { count, inDollars, inSeconds } from "@/lib/amounts";
import { type TimesView, type UsageView, usageGetTotals } from "@/lib/api";
import { type Problem, resultOf } from "@/lib/problem";

export function UsageSection() {
	const { id } = useDesk().workspace;
	const [usage, setUsage] = useState<UsageView>();
	const [problem, setProblem] = useState<Problem>();

	const load = useCallback(async () => {
		setProblem(undefined);
		const found = resultOf(
			await usageGetTotals({ path: { workspace_id: id } }),
		);
		setUsage(found.value);
		setProblem(found.problem);
	}, [id]);
	useEffect(() => {
		load();
	}, [load]);

	return (
		<Section
			title="Usage and cost"
			note="The AI runs on free plans. The list price is what the same work would cost without them. Saved answers that are shown again use nothing."
		>
			{/* Always there, so that screen readers notice when the words in it change. */}
			<p role="status" className="sr-only">
				{!usage && !problem && "Loading…"}
			</p>
			{problem && <ProblemNote problem={problem} onRetry={load} />}
			{/* Drawn before the numbers are there, so that nothing below jumps when they come. */}
			{!problem && (
				<>
					<dl className="rule-t">
						<Row name="Today">
							{usage &&
								`${count(usage.today_neurons)} of ${count(usage.daily_neurons)} units`}
						</Row>
						<Row name="Starts again">
							{usage && <When at={usage.resets_at} time="short" />}
						</Row>
					</dl>
					<h3 className="font-semibold">In the last 30 days</h3>
					<dl className="rule-t">
						<Row name="Actually spent">
							{usage && inDollars(usage.spent_usd)}
						</Row>
						<Row name="At list price">
							{usage && inDollars(usage.list_price_usd)}
						</Row>
						<Row name="New answers">{usage && count(usage.answers)}</Row>
						<Row name="Tokens read">{usage && count(usage.input_tokens)}</Row>
						<Row name="Tokens written">
							{usage && count(usage.output_tokens)}
						</Row>
						<Row name="First sentence" long>
							{usage && times(usage.first_sentence)}
						</Row>
						<Row name="Whole answer" long>
							{usage && times(usage.whole_answer)}
						</Row>
					</dl>
				</>
			)}
		</Section>
	);
}

function times(found: TimesView | null): string {
	if (!found) return "Nothing to measure yet";
	return `half within ${inSeconds(found.median_ms)}, 95% within ${inSeconds(found.p95_ms)}`;
}

function Row({
	name,
	long,
	children,
}: {
	name: string;
	/** Takes two lines on a phone. */
	long?: boolean;
	children: ReactNode;
}) {
	return (
		<div className="rule-b grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)] gap-4 py-3">
			<dt className="text-muted">{name}</dt>
			<dd className={long ? "max-sm:min-h-12" : ""}>{children ?? "…"}</dd>
		</div>
	);
}
