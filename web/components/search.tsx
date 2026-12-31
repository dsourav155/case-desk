"use client";

import { Button } from "@openuidev/react-ui/Button";
import { Card } from "@openuidev/react-ui/Card";
import { Input } from "@openuidev/react-ui/Input";
import Link from "next/link";
import type { FormEvent } from "react";
import { ProblemNote } from "@/components/problem-note";
import { useDesk } from "@/components/workspace-frame";
import type { SearchResults } from "@/lib/api";
import { sourcePath } from "@/lib/links";

export function Search() {
	const { workspace, question, setQuestion, found, search } = useDesk();

	function submit(event: FormEvent) {
		event.preventDefault();
		const asked = question.trim();
		if (asked) search(asked);
	}

	return (
		<>
			<form onSubmit={submit} className="flex flex-col gap-2">
				<label htmlFor="question">Search the documents</label>
				<div className="flex gap-3">
					<Input
						id="question"
						type="search"
						maxLength={1000}
						value={question}
						onChange={(event) => setQuestion(event.target.value)}
					/>
					<Button type="submit">Search</Button>
				</div>
			</form>
			{found === "searching" ? (
				<p role="status">Searching…</p>
			) : (
				found &&
				("problem" in found ? (
					<ProblemNote problem={found.problem} />
				) : (
					<Results workspace={workspace} {...found} />
				))
			)}
		</>
	);
}

function Results({
	workspace,
	passages,
	degraded,
}: SearchResults & { workspace: string }) {
	const count = passages.length;
	return (
		<>
			<p role="status" className="text-muted text-sm">
				{count === 0
					? "Nothing found. Try other words."
					: `${count} ${count === 1 ? "passage" : "passages"}, best first.`}
				{degraded &&
					" Found by words only, because comparing by meaning isn't available right now."}
			</p>
			<ol className="flex flex-col gap-4">
				{passages.map((passage) => (
					<li key={passage.passage_id}>
						<Card variant="sunk" width="full">
							<Link
								className="font-semibold underline"
								href={sourcePath(
									workspace,
									passage.document_id,
									passage.page,
									passage.start_offset,
									passage.end_offset,
								)}
							>
								{passage.document_name}, page {passage.page}
							</Link>
							<p className="wrap-anywhere line-clamp-6">{passage.text}</p>
						</Card>
					</li>
				))}
			</ol>
		</>
	);
}
