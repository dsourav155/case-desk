import { expect, test } from "vitest";
import { preview } from "@/lib/preview";

const FILLER = "SAFO safety alert for operators SMS safety management system. ";
const whole = (question: string, text: string) =>
	preview(question, text)
		.parts.map((part) => part.text)
		.join("");
const bold = (question: string, text: string) =>
	preview(question, text)
		.parts.filter((part) => part.matches)
		.map((part) => part.text);

test("starts at the sentence with the words of the question", () => {
	const text = `${FILLER.repeat(12)}The Colgan airplane hit a house. All aboard were killed.`;
	expect(whole("How many people died in the Colgan crash?", text)).toBe(
		"…The Colgan airplane hit a house. All aboard were killed.",
	);
});

test("prefers the place where most of the words stand together", () => {
	const text = `The captain sat down. ${FILLER.repeat(8)}The captain ignored the stick shaker. ${FILLER.repeat(8)}`;
	expect(whole("captain stick shaker", text)).toMatch(/^…The captain ignored/);
});

test("a word that is everywhere counts less than a rare one", () => {
	const text = `${"The safety board met. ".repeat(20)}${"Rain fell. ".repeat(40)}A valve froze.`;
	expect(whole("safety board valve", text)).toBe("…A valve froze.");
});

test("a long sentence is cut between two words", () => {
	const text = `${"lorem ".repeat(100)}rudder cable snapped`;
	const shown = whole("rudder", text);
	expect(shown).toMatch(/^…lorem /);
	expect(shown.length).toBeLessThan(120);
	expect(shown).toContain("rudder cable snapped");
});

test("starts at the beginning if the words are near it, or nowhere", () => {
	const near = `An engine failed. ${FILLER.repeat(9)}`.trim();
	expect(whole("engine", near)).toBe(near);
	expect(whole("zebra", near)).toBe(near);
	expect(whole("zebra", "")).toBe("");
});

test.each([
	["crashes", "It crashed. A crash.", ["crashed", "crash"]],
	["What caused it?", "The probable cause", ["cause"]],
	["flight 3407", "Flight 3407, not 340", ["Flight", "3407"]],
	["captain's", "the captain’s seat", ["captain"]],
	["Übung", "eine ÜBUNG", ["ÜBUNG"]],
	["How was the of it", "How was the end of it", []],
	["cat", "concatenate", []],
	["(.*", "a (.* b", []],
])("the words of %j in %j", (question, text, expected) => {
	expect(bold(question, text)).toEqual(expected);
});

test("nothing after the start is lost or changed but line breaks", () => {
	const text = "The left\n\nengine <b>failed</b>  twice. 🛩 The end.";
	expect(whole("engine twice", text)).toBe(
		"The left engine <b>failed</b> twice. 🛩 The end.",
	);
});

/** What a page would highlight: positions count characters, not JavaScript's units. */
const marked = (question: string, text: string) => {
	const { start, end } = preview(question, text);
	return Array.from(text).slice(start, end).join("");
};

test("the part to highlight is what is shown, up to the end of a sentence", () => {
	const text = `🛩 ${FILLER.repeat(9)}The rudder jammed. ${"Rain fell. ".repeat(80)}`;
	const part = marked("rudder", text);
	expect(part).toMatch(/^The rudder jammed\. Rain fell\./);
	expect(part).toMatch(/fell\.$/);
	expect(part.length).toBeGreaterThanOrEqual(480); // not less than was shown
	expect(part.length).toBeLessThan(500);
	const { at } = preview("rudder", text);
	expect(
		Array.from(text)
			.slice(at, at + 6)
			.join(""),
	).toBe("rudder");
});

test("without a full stop the part ends with a whole word", () => {
	const text = `rudders ${"lorem ".repeat(200)}`;
	expect(marked("rudder", text)).toMatch(/^rudders .* lorem$/);
});

test("nothing matches: the whole passage", () => {
	const text = FILLER.repeat(20);
	expect(marked("zebra", text)).toBe(text);
});
