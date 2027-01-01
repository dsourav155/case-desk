"use client";

import { Button } from "@openuidev/react-ui/Button";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { Steps } from "@/components/assistant";
import { BY_WORDS_ONLY, Passages } from "@/components/passages";
import { ProblemNote } from "@/components/problem-note";
import { isWide, SourcePanel } from "@/components/source-panel";
import { inWords, When } from "@/components/when";
import { type Answer, type Source, sourcesOf } from "@/lib/answer";
import { letterOf } from "@/lib/letters";
import { missedLive, sawLive } from "@/lib/live";

const STAGES = {
	searching: "Searching the documents…",
	reading: "Reading the passages…",
	writing: "Writing, and checking every quote…",
};
const ASSISTANT_STAGES = {
	...STAGES,
	searching: "Looking things up…",
	reading: "Reading what was found…",
};

export function AnswerCard({
	workspace,
	answer,
	onRetry,
	onSearch,
}: {
	workspace: string;
	answer: Answer;
	onRetry: () => void;
	onSearch: () => void;
}) {
	const { question, mode, stage, steps, sentences, done, problem } = answer;
	const [source, setSource] = useState<{
		index: number;
		quiet: boolean;
		turn: number;
	}>();
	const unfinished = problem !== undefined || done?.status === "incomplete";
	const running = !done && !problem;
	const citations = sentences.flatMap(sourcesOf);
	const hasLive = citations.some((it) => "url" in it);
	const noNews = !running && missedLive(steps);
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

	// When whatever asked this is gone, such as a ready question, reading starts here.
	const heading = useRef<HTMLHeadingElement>(null);
	useEffect(() => {
		if (document.activeElement === document.body) heading.current?.focus();
	}, []);

	const chips = useRef<HTMLDivElement>(null);
	/** A source that opened by itself has no button to go back to, so its own gets the focus. */
	function close(index: number) {
		setSource(undefined);
		const at = document.activeElement;
		if (at === document.body || at?.closest("dialog"))
			chips.current?.querySelectorAll("button")[index]?.focus();
	}

	let count = 0;
	return (
		<section className="flex flex-1 flex-col">
			<h2
				ref={heading}
				tabIndex={-1}
				className="heading wrap-anywhere max-w-4xl p-5 pt-7 pb-8"
			>
				{question}
			</h2>
			<div className="mt-auto">
				{steps.length > 0 && <Steps steps={steps} />}
			</div>
			<div ref={chips} aria-live="polite">
				{sentences.map((sentence) => {
					const { ordinal, text } = sentence;
					const citations = sourcesOf(sentence);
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
			<div
				className={`rule-t flex flex-col items-start gap-3 px-5 py-3.5 ${done?.status === "not_found" ? "bg-marked" : ""}`}
			>
				{/* Always there, so that screen readers notice when the words in it change. */}
				<p
					role="status"
					className={
						done?.status === "not_found" ? "text-lg leading-snug" : "text-sm"
					}
				>
					{unfinished
						? sentences.length > 0
							? "The sentences above were checked, but the answer isn't complete."
							: done &&
								"I couldn't look everywhere, so I can't say whether there is an answer."
						: done
							? ending(done.status, hasLive, sawLive(steps) && !noNews)
							: (mode === "assistant" ? ASSISTANT_STAGES : STAGES)[stage]}
					{done?.closest.length ? " These passages come closest." : ""}
					{done?.cached && " This is a saved answer to the same question."}
					{done?.degraded && ` ${BY_WORDS_ONLY}`}
				</p>
				{noNews && (
					<p className="font-semibold text-sm">
						Live news couldn't be reached
						{hasLive
							? " every time, so some may be missing."
							: sentences.length > 0
								? ", so this is from the documents only."
								: "."}{" "}
						It may have been asleep.
					</p>
				)}
				{problem && <ProblemNote problem={problem} onRetry={onRetry} />}
				{problem?.code === "BUDGET_EXCEEDED" && (
					<Button variant="secondary" onClick={onSearch}>
						Find pages instead
					</Button>
				)}
				{(unfinished || noNews) && !problem && (
					<Button variant="secondary" onClick={onRetry}>
						Try again
					</Button>
				)}
			</div>
			{done && done.closest.length > 0 && (
				<Passages
					workspace={workspace}
					question={answer.question}
					passages={done.closest}
				/>
			)}
			{source && opened && (
				<SourcePanel
					key={source.turn}
					workspace={workspace}
					citation={opened}
					letter={letterOf(source.index)}
					quiet={source.quiet}
					onClose={() => close(source.index)}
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

function ending(
	status: "answered" | "not_found" | "incomplete",
	hasLive: boolean,
	lookedLive: boolean,
) {
	if (status === "not_found")
		return `There is no answer in the documents${lookedLive ? " or the live news" : ""}, as far as I can tell. So I won't make one up.`;
	return hasLive
		? "Every quote was found word for word in its source. Press a letter to see it, and check that the sentence says the same."
		: "Every quote was found word for word in the documents. Press a letter to see it on its page, and check that the sentence says the same.";
}

function Chip({
	letter,
	citation,
	current,
	onOpen,
}: {
	letter: string;
	citation: Source;
	current: boolean;
	onOpen: () => void;
}) {
	let what: { name: string; kind: string; label: string; more: ReactNode };
	if ("url" in citation) {
		const { title, fetched_at } = citation;
		what = {
			name: title,
			kind: "live news",
			label: `live news, ${title}, read ${inWords(fetched_at)}`,
			more: <When at={fetched_at} time="short" />,
		};
	} else {
		const { document_name: name, page } = citation;
		const kind = `page ${page}`;
		what = { name, kind, label: `${name}, ${kind}`, more: name };
	}
	// The button lies over the words, because they are in another order than its name.
	return (
		<div className="relative flex flex-col items-end text-right">
			<span aria-hidden className="font-semibold text-3xl leading-none">
				{letter}
			</span>
			<span
				aria-hidden
				className={`font-medium text-sm ${current ? "" : "underline"}`}
			>
				{what.kind}
			</span>
			<span
				aria-hidden
				className={`max-w-28 text-xs ${"url" in citation ? "" : "truncate"}`}
			>
				{what.more}
			</span>
			<button
				type="button"
				aria-label={`Source: ${what.label}`}
				aria-current={current || undefined}
				title={what.name}
				onClick={onOpen}
				className="absolute -inset-2 cursor-pointer"
			/>
		</div>
	);
}
