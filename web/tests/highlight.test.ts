import { expect, test } from "vitest";
import { joinLines, splitPage } from "@/lib/highlight";

// The page is characters 100 to 110 of its document.
const cut = (start?: number, end?: number, text = "0123456789") =>
	splitPage(text, 100, start, end);

test.each([
	["in the middle", 103, 106, ["012", "345", "6789"]],
	["at the start", 100, 102, ["", "01", "23456789"]],
	["at the end", 108, 110, ["01234567", "89", ""]],
	["the whole page", 100, 110, ["", "0123456789", ""]],
])("a quote %s", (_, start, end, [before, marked, after]) => {
	const page = cut(start, end);
	expect(page).toEqual({
		before,
		marked,
		after,
		startsEarlier: false,
		goesOn: false,
	});
});

test("a quote that goes on to the next page", () => {
	expect(cut(107, 125)).toEqual({
		before: "0123456",
		marked: "789",
		after: "",
		startsEarlier: false,
		goesOn: true,
	});
});

test("a quote that started on the page before", () => {
	expect(cut(90, 103)).toEqual({
		before: "",
		marked: "012",
		after: "3456789",
		startsEarlier: true,
		goesOn: false,
	});
});

test("a quote longer than the page", () => {
	const page = cut(90, 130);
	expect(page).toMatchObject({
		marked: "0123456789",
		startsEarlier: true,
		goesOn: true,
	});
});

test("a blank page in the middle of a quote still leads both ways", () => {
	expect(cut(90, 130, "")).toMatchObject({
		marked: "",
		startsEarlier: true,
		goesOn: true,
	});
	expect(cut(10, 20, "")).toMatchObject({
		startsEarlier: false,
		goesOn: false,
	});
});

test("characters that JavaScript counts as two don't move the highlight", () => {
	expect(cut(102, 104, "😀𝑥ab c")).toMatchObject({
		before: "😀𝑥",
		marked: "ab",
		after: " c",
	});
	expect(cut(100, 101, "😀b")).toMatchObject({ marked: "😀", after: "b" });
	expect(cut(105, 110, "😀😀😀😀😀56789")).toMatchObject({
		marked: "56789",
		goesOn: false,
	});
});

test.each([
	["no quote", undefined, undefined],
	["half a quote", 103, undefined],
	["an empty one", 103, 103],
	["one that ends before it starts", 106, 103],
	["one before this page", 10, 20],
	["one after this page", 200, 210],
])("%s marks nothing and shows the whole page", (_, start, end) => {
	const page = cut(start, end);
	expect(page).toMatchObject({
		marked: "",
		startsEarlier: false,
		goesOn: false,
	});
	expect(page.before + page.after).toBe("0123456789");
});

const LONG = "a line that a report broke off because it had reached the margin";

test("lines that only end at the margin are joined, and nothing moves", () => {
	const text = `${LONG}\nand it goes on here`;
	expect(joinLines(text)).toBe(`${LONG} and it goes on here`);
	const many = `Title\n${LONG}\n${LONG}.\nNext\n\n${LONG}\n\nEnd 😀\n${LONG}\nlast`;
	const joined = joinLines(many);
	expect(joined).toHaveLength(many.length);
	expect(joined.replaceAll(" ", "\n")).toBe(many.replaceAll(" ", "\n"));
	expect(joined).toBe(
		`Title\n${LONG} ${LONG}.\nNext\n\n${LONG}\n\nEnd 😀\n${LONG} last`,
	);
});

test("short lines, empty lines and the ends of sentences stay", () => {
	for (const text of [
		"Speed 120\nHeight 300",
		`${LONG}\n\nA new part`,
		`${LONG}.\nA new sentence`,
		`${LONG}:\n1. First`,
		`${LONG}\n`,
	])
		expect(joinLines(text)).toBe(text);
});
