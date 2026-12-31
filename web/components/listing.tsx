import { Button } from "@openuidev/react-ui/Button";
import type { ReactNode } from "react";
import { ProblemNote } from "@/components/problem-note";
import type { List } from "@/lib/use-list";

/** A list with its loading, empty and failed states, and a button for the next part. */
export function Listing<T>({
	list: { items, problem, more },
	empty,
	children,
}: {
	list: List<T>;
	empty: string;
	children: (item: T) => ReactNode;
}) {
	return (
		<>
			{!items && !problem && <p role="status">Loading…</p>}
			{items?.length === 0 && <p>{empty}</p>}
			{items && items.length > 0 && (
				<ul className="flex flex-col divide-y divide-line">
					{items.map(children)}
				</ul>
			)}
			{problem && <ProblemNote problem={problem} />}
			{more && (
				<div>
					<Button variant="secondary" onClick={more}>
						Show more
					</Button>
				</div>
			)}
		</>
	);
}
