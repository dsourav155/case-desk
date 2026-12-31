import type { AskEvent, DoneView, SentenceView, StageView } from "@/lib/api";
import type { Problem } from "@/lib/problem";

/** An answer while it is being written, and afterwards. */
export interface Answer {
	question: string;
	stage: StageView["stage"];
	sentences: SentenceView[];
	done?: DoneView;
	problem?: Problem;
}

export const asked = (question: string): Answer => ({
	question,
	stage: "searching",
	sentences: [],
});

export function withEvent(answer: Answer, { event, data }: AskEvent): Answer {
	switch (event) {
		case "status":
			return { ...answer, stage: data.stage };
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
