"use client";

import { Button } from "@openuidev/react-ui/Button";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Confirm } from "@/components/confirm";
import { Listing } from "@/components/listing";
import { Upload } from "@/components/upload";
import { When } from "@/components/when";
import { useDesk } from "@/components/workspace-frame";
import {
	type DocumentView,
	documentsDelete,
	documentsGetOne,
	documentsListAll,
} from "@/lib/api";
import { sourcePath } from "@/lib/links";
import { resultOf } from "@/lib/problem";
import { useList } from "@/lib/use-list";

const LOOK_AGAIN = 3000; // ms. A user may make 60 requests a minute.

const STATES = {
	processing: "Being made searchable…",
	ready: "Ready",
	failed: "This didn't work. Delete it and upload it again.",
};

/** A document that can't be finished today is still "processing". */
const WAITING =
	"Today's free allowance is used up. This goes on by itself tomorrow.";

const idOf = (document: DocumentView) => document.id;

export function Documents() {
	const { workspace, forget } = useDesk();
	const owner = workspace.role === "owner";
	const list = useList(idOf, async (cursor?: string) =>
		resultOf(
			await documentsListAll({
				path: { workspace_id: workspace.id },
				query: { cursor },
			}),
		),
	);
	const { items, setItems } = list;
	const [news, setNews] = useState("");
	const [deleting, setDeleting] = useState<DocumentView>();
	const [turn, setTurn] = useState(0);

	// Looks at one unfinished document at a time, each in its turn.
	useEffect(() => {
		const unfinished = (items ?? []).filter((it) => it.status === "processing");
		const next = unfinished[turn % unfinished.length];
		if (!next) return;
		const timer = setTimeout(async () => {
			const { value, problem } = resultOf(
				await documentsGetOne({
					path: { workspace_id: workspace.id, document_id: next.id },
				}),
			);
			if (value)
				setItems((all) => all?.map((it) => (it.id === value.id ? value : it)));
			if (value?.status === "ready")
				setNews(`${value.name} can be searched now.`);
			if (problem?.code === "NOT_FOUND")
				setItems((all) => all?.filter((it) => it.id !== next.id));
			setTurn(turn + 1);
		}, LOOK_AGAIN);
		return () => clearTimeout(timer);
	}, [items, setItems, turn, workspace.id]);

	function uploaded(document: DocumentView, isNew: boolean) {
		setNews(isNew ? "" : `This file is here already, as ${document.name}.`);
		if (isNew) setItems((all = []) => [document, ...all]);
	}

	async function remove({ id, name }: DocumentView) {
		const { problem } = resultOf(
			await documentsDelete({
				path: { workspace_id: workspace.id, document_id: id },
			}),
		);
		if (problem) return problem;
		forget();
		setItems((all) => all?.filter((it) => it.id !== id));
		setNews(`${name} was deleted.`);
	}

	return (
		<div
			className={`grid flex-1 grid-cols-[minmax(0,1fr)] ${owner ? "lg:grid-cols-[1fr_minmax(26rem,34%)]" : ""}`}
		>
			{owner && (
				<section
					aria-label="Add a document"
					className="max-lg:rule-b lg:order-last lg:rule-l"
				>
					<Upload workspace={workspace.id} onUploaded={uploaded} />
				</section>
			)}
			<section className="flex min-w-0 flex-col gap-4 p-5 pt-7">
				<h2 tabIndex={-1} className="title pb-6">
					Documents
				</h2>
				{/* Always there, so that screen readers notice when the words in it change. */}
				<p role="status">{news}</p>
				<Listing list={list} empty="There are no documents yet.">
					{(document) => (
						<li
							key={idOf(document)}
							className="flex items-start justify-between gap-4 py-4"
						>
							<div>
								<Link
									href={sourcePath(workspace.id, document.id, 1)}
									className="wrap-anywhere font-semibold text-lg underline"
								>
									{document.name}
								</Link>
								<p className="text-muted text-sm">
									{document.page_count}{" "}
									{document.page_count === 1 ? "page" : "pages"} · added{" "}
									<When at={document.created_at} /> ·{" "}
									{document.status === "processing" &&
									document.error_code === "BUDGET_EXCEEDED"
										? WAITING
										: STATES[document.status]}
								</p>
							</div>
							{owner && (
								<Button
									variant="secondary"
									size="small"
									buttonType="destructive"
									aria-label={`Delete ${document.name}`}
									onClick={() => setDeleting(document)}
								>
									Delete
								</Button>
							)}
						</li>
					)}
				</Listing>
			</section>
			{deleting && (
				<Confirm
					title={`Delete ${deleting.name}?`}
					action="Delete"
					onConfirm={() => remove(deleting)}
					onClose={() => setDeleting(undefined)}
				>
					<p>
						Its text goes, and so does every saved answer that used it, for
						everyone. This can't be undone.
					</p>
				</Confirm>
			)}
		</div>
	);
}
