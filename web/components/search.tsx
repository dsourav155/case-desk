"use client";

import { Button } from "@openuidev/react-ui/Button";
import { Input } from "@openuidev/react-ui/Input";
import type { FormEvent } from "react";
import { AnswerCard } from "@/components/answer-card";
import { BY_WORDS_ONLY, Passages } from "@/components/passages";
import { ProblemNote } from "@/components/problem-note";
import { useDesk } from "@/components/workspace-frame";
import type { SearchResults } from "@/lib/api";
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
		<>
			<form onSubmit={submit} className="flex flex-col gap-2">
				<label htmlFor="question">Ask or search the documents</label>
				<Input
					id="question"
					type="search"
					maxLength={1000}
					value={question}
					onChange={(event) => setQuestion(event.target.value)}
				/>
				<div className="flex gap-3">
					<Button type="submit">Ask</Button>
					<Button
						type="button"
						variant="secondary"
						onClick={() => typed && search(typed)}
					>
						Search
					</Button>
				</div>
			</form>
			{!shown && workspace.is_sample && (
				<section className="flex flex-col items-start gap-2">
					<h2 className="text-muted text-sm">Or try one of these</h2>
					{SAMPLE_QUESTIONS.map((sample) => (
						<button
							key={sample}
							type="button"
							className="cursor-pointer text-left underline"
							onClick={() => {
								setQuestion(sample);
								ask(sample);
							}}
						>
							{sample}
						</button>
					))}
				</section>
			)}
			{shown?.kind === "searching" && <p role="status">Searching…</p>}
			{shown?.kind === "failed" && <ProblemNote problem={shown.problem} />}
			{shown?.kind === "passages" && (
				<Results workspace={workspace.id} {...shown.results} />
			)}
			{shown?.kind === "answer" && (
				<AnswerCard
					workspace={workspace.id}
					answer={shown.answer}
					onRetry={() => ask(shown.answer.question)}
				/>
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
				{degraded && ` ${BY_WORDS_ONLY}`}
			</p>
			<Passages workspace={workspace} passages={passages} />
		</>
	);
}
