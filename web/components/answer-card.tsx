"use client";

import { Button } from "@openuidev/react-ui/Button";
import { useState } from "react";
import { BY_WORDS_ONLY, Passages } from "@/components/passages";
import { ProblemNote } from "@/components/problem-note";
import { SourcePanel } from "@/components/source-panel";
import type { Answer } from "@/lib/answer";
import type { CitationView } from "@/lib/api";

const STAGES = {
	searching: "Searching the documents…",
	reading: "Reading the passages…",
	writing: "Writing, and checking every quote…",
};

export function AnswerCard({
	workspace,
	answer,
	onRetry,
}: {
	workspace: string;
	answer: Answer;
	onRetry: () => void;
}) {
	const { question, stage, sentences, done, problem } = answer;
	const [source, setSource] = useState<CitationView>();
	const unfinished = problem !== undefined || done?.status === "incomplete";
	return (
		<section className="flex flex-col gap-4">
			<h2 className="wrap-anywhere font-semibold text-xl">{question}</h2>
			<div aria-live="polite" className="flex flex-col gap-4">
				{sentences.map(({ ordinal, text, citations }) => (
					<div key={ordinal} className="flex flex-col items-start gap-1">
						<p className="wrap-anywhere">{text}</p>
						{citations.map((citation) => (
							<Chip
								key={`${citation.document_id} ${citation.start_offset} ${citation.end_offset}`}
								citation={citation}
								onOpen={() => setSource(citation)}
							/>
						))}
					</div>
				))}
			</div>
			{/* Always there, so that screen readers notice when the words in it change. */}
			<p role="status" className="text-muted text-sm">
				{unfinished
					? sentences.length > 0 &&
						"The sentences above were checked, but the answer isn't complete."
					: done
						? ENDINGS[done.status]
						: STAGES[stage]}
				{done?.cached && " This is a saved answer to the same question."}
				{done?.degraded && ` ${BY_WORDS_ONLY}`}
			</p>
			{problem && <ProblemNote problem={problem} />}
			{unfinished && (
				<div>
					<Button variant="secondary" onClick={onRetry}>
						Try again
					</Button>
				</div>
			)}
			{done && done.closest.length > 0 && (
				<Passages workspace={workspace} passages={done.closest} />
			)}
			{source && (
				<SourcePanel
					workspace={workspace}
					citation={source}
					onClose={() => setSource(undefined)}
				/>
			)}
		</section>
	);
}

const ENDINGS = {
	answered:
		"Every quote was found word for word in the documents. Open it to check that the sentence says the same.",
	not_found:
		"There is no answer in the documents, as far as I can tell. These passages come closest.",
	incomplete: "",
};

function Chip({
	citation: { document_name, page },
	onOpen,
}: {
	citation: CitationView;
	onOpen: () => void;
}) {
	return (
		<button
			type="button"
			aria-label={`Source: ${document_name}, page ${page}`}
			title={document_name}
			onClick={onOpen}
			className="flex max-w-full cursor-pointer gap-1 rounded-full border border-line px-3 py-0.5 text-muted text-sm hover:text-ink"
		>
			<span className="max-w-72 truncate">{document_name}</span>
			<span className="shrink-0">· page {page}</span>
		</button>
	);
}
