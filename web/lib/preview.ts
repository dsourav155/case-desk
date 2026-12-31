export interface Part {
	text: string;
	/** It is one of the question's words. */
	matches: boolean;
}

export interface Preview {
	parts: Part[];
	/** The part to read, in characters from the start of the passage. */
	start: number;
	end: number;
	/** The first of the question's words in it. */
	at: number;
}

const WINDOW = 480; // characters: about what a result shows
const LEAD = 80; // at most this much before the first word that matches
const WORD = /[\p{L}\p{N}]+/gu;
const COMMON = new Set(
	`a about all an and any are at be been by can could did do does for from had has have how in
	into is it its many me much of on or s should some t tell that the their there these they this
	those to was were what when where which who whom whose why will with would`.split(
		/\s+/,
	),
);

/** "crashed" and "crashes" count as "crash". Rough, but only the preview depends on it. */
function root(word: string): string {
	const lower = word.toLowerCase();
	const short = lower.replace(/(?:ing|ed|es|e|s)$/, "");
	return short.length >= 3 ? short : lower;
}

/** A passage from the place where most of the question's words stand together. */
export function preview(question: string, passage: string): Preview {
	const wanted = new Set(
		(question.match(WORD) ?? [])
			.filter((word) => !COMMON.has(word.toLowerCase()))
			.map(root),
	);
	const matches = Array.from(passage.matchAll(WORD), (match) => ({
		start: match.index,
		end: match.index + match[0].length,
		root: root(match[0]),
	})).filter((word) => wanted.has(word.root));

	const at = bestPlace(matches);
	const start = startOf(passage, at);
	const end = matches.length ? endOf(passage, start) : passage.length;
	const parts: Part[] = [];
	const add = (text: string, matches: boolean) =>
		text && parts.push({ text: text.replace(/\s+/g, " "), matches });
	add(start ? "…" : "", false);
	let done = start;
	for (const match of matches) {
		if (match.start < start) continue;
		add(passage.slice(done, match.start), false);
		add(passage.slice(match.start, match.end), true);
		done = match.end;
	}
	add(passage.slice(done), false);
	// The API counts characters. JavaScript counts some of them (emoji) as two.
	const count = (to: number) => Array.from(passage.slice(0, to)).length;
	return { parts, start: count(start), end: count(end), at: count(at) };
}

function bestPlace(matches: { start: number; end: number; root: string }[]) {
	const times = new Map<string, number>();
	for (const { root } of matches) times.set(root, (times.get(root) ?? 0) + 1);
	let best = { start: 0, score: 0 };
	for (const { start } of matches) {
		const near = matches.filter(
			(other) => other.start >= start && other.end <= start + WINDOW / 2,
		);
		let score = 0;
		// A word that is all over the passage says little about this place.
		for (const root of new Set(near.map((other) => other.root)))
			score += 1 / (times.get(root) ?? 1);
		if (score > best.score) best = { start, score };
	}
	return best.start;
}

/** Goes back to the start of the sentence, or if that is far away, of a word. */
function startOf(text: string, place: number): number {
	if (place <= LEAD) return 0;
	const before = text.slice(place - LEAD, place);
	const sentence = [...before.matchAll(/[.?!]\s+(?=[\p{Lu}\p{N}])/gu)].at(-1);
	if (sentence) return place - LEAD + sentence.index + sentence[0].length;
	return place - LEAD + before.search(/\s/) + 1;
}

/** Where the sentence ends that is cut off in the result, or if that is far away, a word. */
function endOf(text: string, start: number): number {
	const cut = start + WINDOW;
	if (cut >= text.length) return text.length;
	const sentence = text.slice(cut, cut + WINDOW).search(/[.?!](?=\s|$)/);
	if (sentence >= 0) return cut + sentence + 1;
	return start + text.slice(start, cut).search(/\s\S*$/);
}
