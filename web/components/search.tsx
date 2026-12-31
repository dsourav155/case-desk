"use client";

import Link from "next/link";
import type { FormEvent } from "react";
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
	const typed = question.trim();

	function submit(event: FormEvent) {
		event.preventDefault();
		if (typed) ask(typed);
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
									onClick={() => {
										setQuestion(sample);
										ask(sample);
									}}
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
					<Results workspace={workspace.id} {...shown.results} />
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
				className="rule-t sticky bottom-0 flex shrink-0 items-stretch bg-page"
			>
				<div className="min-w-0 flex-1 has-focus-visible:shadow-[inset_0_0_0_3px_#2440e0]">
					<label
						htmlFor="question"
						className="block px-5 pt-2.5 text-muted text-sm"
					>
						Ask or search the documents
					</label>
					<input
						id="question"
						type="search"
						maxLength={1000}
						value={question}
						onChange={(event) => setQuestion(event.target.value)}
						className="w-full px-5 pb-2.5 text-lg outline-none"
					/>
				</div>
				<button
					type="submit"
					className="cell cursor-pointer bg-ink text-page sm:px-8"
				>
					Ask
				</button>
				<button
					type="button"
					onClick={() => typed && search(typed)}
					className="cell cursor-pointer sm:px-6"
				>
					Search
				</button>
			</form>
		</div>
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
			<p role="status" className="p-5">
				{count === 0
					? "Nothing found. Try other words."
					: `${count} ${count === 1 ? "passage" : "passages"}, best first.`}
				{degraded && ` ${BY_WORDS_ONLY}`}
			</p>
			<Passages workspace={workspace} passages={passages} />
		</>
	);
}
