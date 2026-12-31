"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ProblemNote } from "@/components/problem-note";
import { documentsGetPage, type PageView } from "@/lib/api";
import { joinLines, splitPage } from "@/lib/highlight";
import { safeAddress, sourcePath, workspacePath } from "@/lib/links";
import { type Problem, problemOf } from "@/lib/problem";

interface Place {
	workspace: string;
	document: string;
	number: number;
	start?: number;
	end?: number;
}

/** One page of a document, as a page of its own. */
export function SourcePage(place: Place) {
	return (
		<div data-fit className="flex min-h-0 flex-1 flex-col">
			<Link
				href={workspacePath(place.workspace)}
				className="cell rule-b shrink-0 underline"
			>
				Back to your question
			</Link>
			<SourceText {...place} />
		</div>
	);
}

/** Give it a `key` for each place, so that it starts afresh. */
export function SourceText(place: Place) {
	const { workspace, document, number } = place;
	const [page, setPage] = useState<PageView | { problem: Problem }>();
	const load = useCallback(async () => {
		setPage(undefined);
		const { data, error, response } = await documentsGetPage({
			path: { workspace_id: workspace, document_id: document, number },
		});
		setPage(data?.data ?? { problem: problemOf(error, response) });
	}, [workspace, document, number]);
	useEffect(() => {
		load();
	}, [load]);

	if (!page)
		return (
			<p role="status" className="p-5 lg:px-9">
				Opening the page…
			</p>
		);
	if ("problem" in page)
		return (
			<div className="p-5 lg:px-9">
				<ProblemNote problem={page.problem} onRetry={load} />
			</div>
		);
	return <Text page={page} {...place} />;
}

function Text({ page, workspace, start, end }: Place & { page: PageView }) {
	const { number, page_count, document_id } = page;
	const original = safeAddress(page.original_url);
	const { before, marked, after, startsEarlier, goesOn } = splitPage(
		joinLines(page.text),
		page.start_offset,
		start,
		end,
	);
	const quote = useRef<HTMLElement>(null);
	useEffect(() => {
		quote.current?.scrollIntoView({ block: "center" });
	}, []);
	const to = (n: number) => sourcePath(workspace, document_id, n);
	const follow = (n: number) =>
		sourcePath(workspace, document_id, n, start, end);

	return (
		<>
			{/* It can have the focus, so that the arrow keys scroll it in every browser. */}
			<section
				// biome-ignore lint/a11y/noNoninteractiveTabindex: for scrolling without a mouse
				tabIndex={0}
				aria-label={`Text of page ${number}`}
				className="flex min-h-0 flex-1 flex-col items-start gap-5 overflow-y-auto px-5 pb-8 focus-visible:-outline-offset-4 lg:px-9"
			>
				<div className="flex w-full flex-wrap items-baseline justify-between gap-x-6 gap-y-1 bg-page pt-5 pb-4 lg:sticky lg:top-0">
					<h2 className="wrap-anywhere font-semibold text-lg leading-snug">
						{page.document_name}
					</h2>
					{original && (
						<a
							href={original.href}
							target="_blank"
							rel="noopener noreferrer"
							className="wrap-anywhere text-sm underline"
						>
							Open original, page {number} ({original.host}, new tab)
						</a>
					)}
				</div>
				{startsEarlier && (
					<Link href={follow(number - 1)} className="underline">
						The quote starts on page {number - 1}
					</Link>
				)}
				{page.text ? (
					<div
						data-page-text
						className="wrap-anywhere whitespace-pre-wrap font-serif text-[0.9375rem] leading-relaxed"
					>
						{before}
						{marked && (
							<mark
								ref={quote}
								className="box-decoration-clone bg-marked py-0.5 text-ink"
							>
								{marked}
							</mark>
						)}
						{after}
					</div>
				) : (
					<p>There is no text on this page.</p>
				)}
				{goesOn && (
					<Link href={follow(number + 1)} className="underline">
						The quote goes on, on page {number + 1}
					</Link>
				)}
			</section>
			<div className="rule-t sticky bottom-0 flex shrink-0 flex-wrap bg-page">
				<span className="cell flex-1 whitespace-nowrap max-sm:px-3 max-sm:text-sm lg:pl-9">
					Page {number} of {page_count}
				</span>
				{number > 1 && (
					<Link
						href={to(number - 1)}
						className="cell rule-l max-sm:px-3 max-sm:text-sm"
					>
						Previous page
					</Link>
				)}
				{number < page_count && (
					<Link
						href={to(number + 1)}
						className="cell rule-l max-sm:px-3 max-sm:text-sm"
					>
						Next page
					</Link>
				)}
			</div>
		</>
	);
}
