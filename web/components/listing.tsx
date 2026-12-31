import { Button } from "@openuidev/react-ui/Button";
import { type ReactNode, useEffect, useRef } from "react";
import { ProblemNote } from "@/components/problem-note";
import type { List } from "@/lib/use-list";

/** A list with its loading, empty and failed states, and a button for the next part. */
export function Listing<T>({
	list: { items, problem, more, again },
	empty,
	children,
}: {
	list: List<T>;
	empty: string;
	children: (item: T) => ReactNode;
}) {
	const rows = useRef<HTMLUListElement>(null);
	const from = useRef<number>(undefined); // the first row that "Show more" adds
	const count = items?.length ?? 0;
	useEffect(() => {
		const row =
			from.current !== undefined && rows.current?.children[from.current];
		if (!(row instanceof HTMLElement) || count === 0) return;
		from.current = undefined;
		row.tabIndex = -1;
		row.focus();
	}, [count]);
	return (
		<>
			{!items && !problem && <p role="status">Loading…</p>}
			{items?.length === 0 && <p>{empty}</p>}
			{items && items.length > 0 && (
				<ul ref={rows} className="rule-t [&>li]:rule-b">
					{items.map(children)}
				</ul>
			)}
			{problem && <ProblemNote problem={problem} onRetry={again} />}
			{more && (
				<div>
					<Button
						variant="secondary"
						onClick={() => {
							from.current = count;
							more();
						}}
					>
						Show more
					</Button>
				</div>
			)}
		</>
	);
}
