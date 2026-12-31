"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { ProblemNote } from "@/components/problem-note";
import { documentsGetPage, type PageView } from "@/lib/api";
import { splitPage } from "@/lib/highlight";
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
		<>
			<Link href={workspacePath(place.workspace)} className="underline">
				Back to your question
			</Link>
			<SourceText {...place} />
		</>
	);
}

/** Give it a `key` for each place, so that it starts afresh. */
export function SourceText(place: Place) {
	const { workspace, document, number } = place;
	const [page, setPage] = useState<PageView | { problem: Problem }>();
	useEffect(() => {
		documentsGetPage({
			path: { workspace_id: workspace, document_id: document, number },
		}).then(({ data, error, response }) =>
			setPage(data?.data ?? { problem: problemOf(error, response) }),
		);
	}, [workspace, document, number]);

	if (!page) return <p role="status">Opening the page…</p>;
	if ("problem" in page) return <ProblemNote problem={page.problem} />;
	return <Text page={page} {...place} />;
}

function Text({ page, workspace, start, end }: Place & { page: PageView }) {
	const { number, page_count, document_id } = page;
	const original = safeAddress(page.original_url);
	const { before, marked, after, startsEarlier, goesOn } = splitPage(
		page.text,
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
			<h2 className="font-semibold text-xl">{page.document_name}</h2>
			{/* Stays in view, because the page scrolls down to the quote. */}
			<div className="sticky top-0 flex flex-wrap gap-x-6 gap-y-1 bg-page py-3 text-sm">
				<span>
					Page {number} of {page_count}
				</span>
				{number > 1 && (
					<Link href={to(number - 1)} className="underline">
						Previous page
					</Link>
				)}
				{number < page_count && (
					<Link href={to(number + 1)} className="underline">
						Next page
					</Link>
				)}
				{original && (
					<a
						href={original.href}
						target="_blank"
						rel="noopener noreferrer"
						className="underline"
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
					className="wrap-anywhere whitespace-pre-wrap text-sm leading-6"
				>
					{before}
					{marked && (
						<mark ref={quote} className="bg-marked text-ink">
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
		</>
	);
}
