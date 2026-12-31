"use client";

import { Button } from "@openuidev/react-ui/Button";
import { useEffect, useState } from "react";
import { BY_WORDS_ONLY, Passages } from "@/components/passages";
import { ProblemNote } from "@/components/problem-note";
import { isWide, SourcePanel } from "@/components/source-panel";
import type { Answer } from "@/lib/answer";
import type { CitationView } from "@/lib/api";
import { letterOf } from "@/lib/letters";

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
	const [source, setSource] = useState<{
		index: number;
		quiet: boolean;
		turn: number;
	}>();
	const unfinished = problem !== undefined || done?.status === "incomplete";
	const running = !done && !problem;
	const citations = sentences.flatMap((it) => it.citations);
	const opened = source && citations[source.index];

	// Where there is room, the first source of a whole answer opens by itself, unless another
	// was opened already. A new question starts without one.
	const answered = done?.status === "answered";
	useEffect(() => {
		if (running) setSource(undefined);
	}, [running]);
	useEffect(() => {
		if (answered && isWide())
			setSource((now) => now ?? { index: 0, quiet: true, turn: 0 });
	}, [answered]);

	let count = 0;
	return (
		<section className="flex flex-1 flex-col">
			<h2 className="heading wrap-anywhere max-w-4xl p-5 pt-7 pb-8">
				{question}
			</h2>
			<div aria-live="polite" className="mt-auto">
				{sentences.map(({ ordinal, text, citations }) => {
					const first = count;
					count += citations.length;
					const chosen =
						source !== undefined &&
						source.index >= first &&
						source.index < count;
					return (
						<div
							key={ordinal}
							className={`rule-t flex items-start justify-between gap-5 p-5 ${chosen ? "bg-marked" : ""}`}
						>
							<p className="wrap-anywhere max-w-prose text-lg leading-snug">
								{text}
							</p>
							<div className="flex shrink-0 flex-col gap-3">
								{citations.map((citation, place) => {
									const index = first + place;
									return (
										<Chip
											key={index}
											letter={letterOf(index)}
											citation={citation}
											current={source?.index === index}
											onOpen={() =>
												setSource((now) => ({
													index,
													quiet: false,
													turn: (now?.turn ?? 0) + 1,
												}))
											}
										/>
									);
								})}
							</div>
						</div>
					);
				})}
			</div>
			{running && <Waiting />}
			<div className="rule-t flex flex-col items-start gap-3 px-5 py-3.5">
				{/* Always there, so that screen readers notice when the words in it change. */}
				<p role="status" className="text-sm">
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
					<Button variant="secondary" onClick={onRetry}>
						Try again
					</Button>
				)}
			</div>
			{done && done.closest.length > 0 && (
				<Passages workspace={workspace} passages={done.closest} />
			)}
			{source && opened && (
				<SourcePanel
					key={source.turn}
					workspace={workspace}
					citation={opened}
					letter={letterOf(source.index)}
					quiet={source.quiet}
					onClose={() => setSource(undefined)}
				/>
			)}
			{/* Keeps the place of the first source, so that nothing moves when it comes. */}
			{running && !opened && (
				<div
					data-beside
					className="absolute inset-y-0 right-0 hidden w-1/2 lg:rule-l lg:block"
				/>
			)}
		</section>
	);
}

/** Black bars, as in a censored document: nothing is shown before its quote was found. */
function Waiting() {
	return (
		<div
			aria-hidden
			className="rule-t flex animate-pulse flex-col gap-2.5 p-5 motion-reduce:animate-none"
		>
			<span className="h-5 w-11/12 bg-ink" />
			<span className="h-5 w-3/5 bg-ink" />
		</div>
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
	letter,
	citation: { document_name, page },
	current,
	onOpen,
}: {
	letter: string;
	citation: CitationView;
	current: boolean;
	onOpen: () => void;
}) {
	return (
		<button
			type="button"
			aria-label={`Source: ${document_name}, page ${page}`}
			aria-current={current || undefined}
			title={document_name}
			onClick={onOpen}
			className="-m-2 group flex cursor-pointer flex-col items-end p-2 text-right"
		>
			<span aria-hidden className="font-semibold text-3xl leading-none">
				{letter}
			</span>
			<span className="font-medium text-sm underline group-aria-[current]:no-underline">
				page {page}
			</span>
			<span className="max-w-28 truncate text-xs">{document_name}</span>
		</button>
	);
}
