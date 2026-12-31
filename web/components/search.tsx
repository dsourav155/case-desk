"use client";

import { Button } from "@openuidev/react-ui/Button";
import Link from "next/link";
import { type FormEvent, useRef, useState } from "react";
import { AnswerCard } from "@/components/answer-card";
import { BY_WORDS_ONLY, Passages } from "@/components/passages";
import { ProblemNote } from "@/components/problem-note";
import { useDesk } from "@/components/workspace-frame";
import type { SearchResults } from "@/lib/api";
import { documentsPath } from "@/lib/links";
import { SAMPLE_QUESTIONS } from "@/lib/sample-questions";

/** One box for both: asking gives an answer, searching gives the passages themselves. */
export function Search() {
	const { workspace, question, setQuestion, shown, search, ask } = useDesk();
	const [empty, setEmpty] = useState(false);
	const box = useRef<HTMLInputElement>(null);

	function go(what: typeof ask) {
		const typed = question.trim();
		if (typed) what(typed);
		else {
			setEmpty(true);
			box.current?.focus();
		}
	}

	/** For a question that isn't typed: a ready one, or the one these pages were found for. */
	function askThis(chosen: string) {
		setQuestion(chosen);
		setEmpty(false);
		ask(chosen);
	}

	function submit(event: FormEvent) {
		event.preventDefault();
		go(ask);
	}

	return (
		// Leaves the right half free while a source is there.
		<div
			data-fit
			className="flex min-h-0 flex-1 flex-col lg:has-[[data-beside]]:mr-[50%]"
		>
			<div className="flex min-h-0 flex-1 flex-col lg:overflow-y-auto">
				{!shown && (
					<h2 className="title flex-1 p-5 pt-7 pb-12">
						What do you want to know?
					</h2>
				)}
				{!shown && !workspace.is_sample && (
					<p className="p-5 text-lg">
						Answers come only from the{" "}
						<Link href={documentsPath(workspace.id)} className="underline">
							files in this workspace
						</Link>
						.
					</p>
				)}
				{!shown && workspace.is_sample && (
					<ul aria-label="Questions to try">
						{SAMPLE_QUESTIONS.map((sample) => (
							<li key={sample} className="rule-t">
								<button
									type="button"
									className="cell w-full cursor-pointer py-3 text-left text-lg leading-snug"
									onClick={() => askThis(sample)}
								>
									{sample}
								</button>
							</li>
						))}
					</ul>
				)}
				{shown?.kind === "searching" && (
					<p role="status" className="p-5">
						Searching…
					</p>
				)}
				{shown?.kind === "failed" && (
					<div className="p-5">
						<ProblemNote
							problem={shown.problem}
							onRetry={() => search(shown.question)}
						/>
					</div>
				)}
				{shown?.kind === "passages" && (
					<Results
						workspace={workspace.id}
						question={shown.question}
						onAsk={() => askThis(shown.question)}
						{...shown.results}
					/>
				)}
				{shown?.kind === "answer" && (
					<AnswerCard
						workspace={workspace.id}
						answer={shown.answer}
						onRetry={() => ask(shown.answer.question)}
						onSearch={() => search(shown.answer.question)}
					/>
				)}
			</div>
			<form
				onSubmit={submit}
				className="rule-t sticky bottom-0 flex shrink-0 flex-wrap items-stretch bg-page"
			>
				<div className="min-w-0 basis-full sm:flex-1 sm:basis-0 has-focus-visible:shadow-[inset_0_0_0_3px_#2440e0]">
					<div className="flex flex-wrap gap-x-3 px-5 pt-2.5 text-sm">
						<label htmlFor="question" className="text-muted">
							Ask or search the documents
						</label>
						{empty && (
							<p id="empty" role="alert" className="font-semibold">
								Type a question first.
							</p>
						)}
					</div>
					<input
						ref={box}
						id="question"
						aria-describedby={empty ? "empty" : undefined}
						type="search"
						maxLength={1000}
						value={question}
						onChange={(event) => {
							setQuestion(event.target.value);
							setEmpty(false);
						}}
						className="w-full px-5 pb-2.5 text-lg outline-none"
					/>
				</div>
				<button
					type="submit"
					className="cell flex-1 cursor-pointer justify-center bg-ink text-page sm:flex-none sm:px-8"
				>
					Ask
				</button>
				<button
					type="button"
					onClick={() => go(search)}
					className="cell flex-1 cursor-pointer justify-center max-sm:rule-t sm:flex-none sm:px-6"
				>
					Find pages
				</button>
			</form>
		</div>
	);
}

function Results({
	workspace,
	question,
	passages,
	degraded,
	onAsk,
}: SearchResults & {
	workspace: string;
	question: string;
	onAsk: () => void;
}) {
	const count = passages.length;
	return (
		<>
			<div className="flex flex-wrap items-center justify-between gap-3 p-5">
				<p role="status">
					{count === 0
						? "Nothing found. Try other words."
						: count === 1
							? "1 passage that may help."
							: `${count} passages that may help, best first.`}
					{degraded && ` ${BY_WORDS_ONLY}`}
				</p>
				{count > 0 && (
					<Button variant="secondary" onClick={onAsk}>
						Get an answer instead
					</Button>
				)}
			</div>
			<Passages workspace={workspace} question={question} passages={passages} />
		</>
	);
}
