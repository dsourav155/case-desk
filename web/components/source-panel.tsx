"use client";

import { type KeyboardEvent, useEffect, useRef } from "react";
import { LiveSource } from "@/components/live-source";
import { SourceText } from "@/components/source-page";
import type { Source } from "@/lib/answer";

/** Whether there is room for a source beside the answer. The same width as `lg:` in the styles. */
export const isWide = () =>
	window.matchMedia?.("(min-width: 64rem)").matches ?? false;

/**
 * The page or the news item a quote is from: beside the answer on a wide screen, over it on a small one. The
 * browser moves the focus in, and back again. Give it a `key` for each source.
 */
export function SourcePanel({
	workspace,
	citation,
	letter,
	quiet,
	onClose,
}: {
	workspace: string;
	citation: Source;
	letter: string;
	/** It opened by itself, so the focus stays where it is. */
	quiet: boolean;
	onClose: () => void;
}) {
	const dialog = useRef<HTMLDialogElement>(null);
	useEffect(() => {
		if (!dialog.current) return;
		if (quiet) dialog.current.open = true;
		else if (isWide()) dialog.current.show();
		else dialog.current.showModal();
	}, [quiet]);

	/** The browser does this by itself only for a dialog that covers the page. */
	function closeOnEscape(event: KeyboardEvent<HTMLDialogElement>) {
		if (event.key !== "Escape") return;
		event.preventDefault();
		event.currentTarget.close();
	}

	return (
		<dialog
			ref={dialog}
			data-beside
			onClose={onClose}
			onKeyDown={closeOnEscape}
			aria-label="Source"
			className="fixed inset-0 z-10 m-0 h-dvh max-h-none w-full max-w-none flex-col bg-page text-ink open:flex lg:right-0 lg:left-auto lg:w-1/2 lg:rule-l lg:[&:not(:modal)]:absolute lg:[&:not(:modal)]:h-full"
		>
			{/* Outside the part that scrolls, so that it is always there. */}
			<form
				method="dialog"
				className="rule-b flex shrink-0 items-center justify-between pl-5 lg:pl-9"
			>
				<span aria-hidden className="font-semibold text-4xl leading-none">
					{letter}
				</span>
				<button type="submit" className="cell rule-l cursor-pointer">
					Close
				</button>
			</form>
			{"url" in citation ? (
				<LiveSource {...citation} />
			) : (
				<SourceText
					workspace={workspace}
					document={citation.document_id}
					number={citation.page}
					start={citation.start_offset}
					end={citation.end_offset}
				/>
			)}
		</dialog>
	);
}
