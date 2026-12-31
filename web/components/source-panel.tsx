"use client";

import { Button } from "@openuidev/react-ui/Button";
import { useEffect, useRef } from "react";
import { SourceText } from "@/components/source-page";
import type { CitationView } from "@/lib/api";

/** The page a quote is on, beside the answer. The browser moves the focus in, and back again. */
export function SourcePanel({
	workspace,
	citation,
	onClose,
}: {
	workspace: string;
	citation: CitationView;
	onClose: () => void;
}) {
	const dialog = useRef<HTMLDialogElement>(null);
	useEffect(() => {
		dialog.current?.showModal();
	}, []);
	return (
		<dialog
			ref={dialog}
			onClose={onClose}
			aria-label="Source"
			className="mr-0 ml-auto h-dvh max-h-none w-full max-w-3xl flex-col bg-page text-ink backdrop:bg-black/50 open:flex"
		>
			{/* Outside the part that scrolls, so that it is always there. */}
			<form method="dialog" className="px-6 py-3">
				<Button type="submit" variant="secondary">
					Close
				</Button>
			</form>
			<div className="flex min-h-0 flex-col gap-4 overflow-y-auto px-6 pb-6">
				<SourceText
					workspace={workspace}
					document={citation.document_id}
					number={citation.page}
					start={citation.start_offset}
					end={citation.end_offset}
				/>
			</div>
		</dialog>
	);
}
