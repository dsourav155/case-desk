import type {
	AskEvent,
	CitationView,
	DoneView,
	LiveCitationView,
	Mode,
	SentenceView,
	StageView,
	StepView,
} from "@/lib/api";
import type { Problem } from "@/lib/problem";

/** An answer while it is being written, and afterwards. */
export interface Answer {
	question: string;
	mode: Mode;
	stage: StageView["stage"];
	/** What the assistant did so far. */
	steps: StepView[];
	sentences: SentenceView[];
	done?: DoneView;
	problem?: Problem;
}

export const asked = (question: string, mode: Mode): Answer => ({
	question,
	mode,
	stage: "searching",
	steps: [],
	sentences: [],
});

export function withEvent(answer: Answer, { event, data }: AskEvent): Answer {
	switch (event) {
		case "status":
			return { ...answer, stage: data.stage };
		case "step":
			return { ...answer, steps: [...answer.steps, data] };
		case "sentence":
			return { ...answer, sentences: [...answer.sentences, data] };
		case "done":
			return { ...answer, done: data };
		case "error":
			return { ...answer, problem: data };
		default:
			return answer; // a kind of event that came later than this version of the app
	}
}

export type Source = CitationView | LiveCitationView;

/** In the order of their letters. */
export const sourcesOf = (sentence: SentenceView): Source[] => [
	...sentence.citations,
	...sentence.live_citations,
];
