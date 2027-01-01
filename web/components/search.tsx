"use client";

import { Button } from "@openuidev/react-ui/Button";
import Link from "next/link";
import { type FormEvent, useRef, useState } from "react";
import { AnswerCard } from "@/components/answer-card";
import { AssistantSwitch } from "@/components/assistant";
import { BY_WORDS_ONLY, Passages } from "@/components/passages";
import { ProblemNote } from "@/components/problem-note";
import { useDesk } from "@/components/workspace-frame";
import type { Mode, SearchResults } from "@/lib/api";
import { documentsPath } from "@/lib/links";
import { missedLive, useLive } from "@/lib/live";
import {
	LIVE_QUESTION,
	NO_ANSWER,
	SAMPLE_QUESTIONS,
} from "@/lib/sample-questions";

/** One box for both: asking gives an answer, searching gives the passages themselves. */
export function Search() {
	const desk = useDesk();
	const { workspace, question, setQuestion, mode, setMode, shown } = desk;
	const { search, ask } = desk;
	const hasLive = workspace.hub_enabled;
	const live = useLive(
		workspace.id,
		hasLive,
		shown?.kind === "answer" && missedLive(shown.answer.steps),
	);
	const [empty, setEmpty] = useState(false);
	const box = useRef<HTMLInputElement>(null);

	function go(what: (question: string) => void) {
		const typed = question.trim();
		if (typed) what(typed);
		else {
			setEmpty(true);
			box.current?.focus();
		}
	}

	/** For a question that isn't typed: a ready one, or the one these pages were found for. */
	function askThis(chosen: string, mode: Mode) {
		setMode(mode);
		setQuestion(chosen);
		setEmpty(false);
		ask(chosen, mode);
	}

	function submit(event: FormEvent) {
		event.preventDefault();
		go((typed) => ask(typed, mode));
	}

	return (
		// Leaves the right half free while a source is there.
		<div
			data-fit
			className="flex min-h-0 flex-1 flex-col lg:has-[[data-beside]]:mr-[50%]"
		>
			<div className="flex min-h-0 flex-1 flex-col lg:overflow-y-auto">
				{!shown && (
					<h2 className="title max-w-5xl flex-1 text-balance p-5 pt-7 pb-8">
						{workspace.is_sample
							? "Ask about three plane and helicopter crash reports."
							: "What do you want to know?"}
					</h2>
				)}
				{!shown && !workspace.is_sample && (
					<p className="p-5 text-lg">
						Answers come only from the{" "}
						<Link href={documentsPath(workspace.id)} className="underline">
							files in this case
						</Link>
						.
					</p>
				)}
				{!shown && workspace.is_sample && (
					<>
						<p className="p-5 text-lg">
							595 pages, so you don't have to read them. Pick a question, or
							type your own.
						</p>
						<ReadyQuestions onAsk={askThis} hasLive={hasLive} />
					</>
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
						onAsk={() => askThis(shown.question, mode)}
						{...shown.results}
					/>
				)}
				{shown?.kind === "answer" && (
					<AnswerCard
						workspace={workspace.id}
						answer={shown.answer}
						onRetry={() => ask(shown.answer.question, shown.answer.mode)}
						onSearch={() => search(shown.answer.question)}
					/>
				)}
				{shown?.kind === "answer" &&
					(shown.answer.done || shown.answer.problem) &&
					workspace.is_sample && (
						<ReadyQuestions
							onAsk={askThis}
							hasLive={hasLive}
							except={shown.answer.question}
						/>
					)}
			</div>
			<form
				onSubmit={submit}
				className="rule-t sticky bottom-0 flex shrink-0 flex-wrap items-stretch bg-page"
			>
				<div className="min-w-0 flex-1 has-focus-visible:shadow-[inset_0_0_0_3px_#2440e0]">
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
					className="cell cursor-pointer justify-center bg-ink px-8 text-page"
				>
					Ask
				</button>
				<div className="rule-t flex w-full flex-wrap justify-between gap-x-10 gap-y-1 px-5 py-2 text-sm">
					<AssistantSwitch
						on={mode === "assistant"}
						onChange={(on) => setMode(on ? "assistant" : "documents")}
						hasLive={hasLive}
						live={live}
					/>
					<p>
						Ask gives you a short answer with proof. Rather read it yourself?{" "}
						<button
							type="button"
							onClick={() => go(search)}
							className="cursor-pointer py-1 font-semibold underline"
						>
							Find pages
						</button>
					</p>
				</div>
			</form>
		</div>
	);
}

/** Questions with an answer that is ready, one that has none, and one for the assistant. */
function ReadyQuestions({
	onAsk,
	hasLive,
	except,
}: {
	onAsk: (question: string, mode: Mode) => void;
	hasLive: boolean;
	except?: string;
}) {
	return (
		<ul aria-label="Questions to try">
			{[...SAMPLE_QUESTIONS, NO_ANSWER, ...(hasLive ? [LIVE_QUESTION] : [])]
				.filter((question) => question !== except)
				.map((question) => (
					<li key={question} className="rule-t">
						<button
							type="button"
							className="cell w-full cursor-pointer flex-wrap justify-between gap-x-5 py-3 text-left text-lg leading-snug"
							onClick={() =>
								onAsk(
									question,
									question === LIVE_QUESTION ? "assistant" : "documents",
								)
							}
						>
							{question}
							{question === NO_ANSWER && (
								<span className="font-normal text-sm">
									Not in the reports. See what it says.
								</span>
							)}
							{question === LIVE_QUESTION && (
								<span className="font-normal text-sm">
									Not in the reports. The assistant looks in live news.
								</span>
							)}
						</button>
					</li>
				))}
		</ul>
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
