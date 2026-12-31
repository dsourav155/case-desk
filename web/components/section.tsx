import type { ReactNode } from "react";

/** One subject of a page: its name on the left, what there is to do on the right. */
export function Section({
	title,
	note,
	children,
}: {
	title: string;
	note?: string;
	children: ReactNode;
}) {
	return (
		<section className="rule-b grid gap-x-10 gap-y-4 grid-cols-[minmax(0,1fr)] p-5 py-7 last:border-b-0 lg:grid-cols-[1fr_2fr]">
			<div className="flex flex-col gap-3">
				<h2 tabIndex={-1} className="heading">
					{title}
				</h2>
				{note && <p className="max-w-prose text-muted">{note}</p>}
			</div>
			<div className="flex min-w-0 flex-col gap-4">{children}</div>
		</section>
	);
}
