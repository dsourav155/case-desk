import { expect, test } from "vitest";
import { wholeNumber } from "@/lib/numbers";

test.each([
	["0", 0],
	["14", 14],
	["2000000000", 2000000000],
])("%s is a number", (value, expected) => {
	expect(wholeNumber(value)).toBe(expected);
});

test.each([
	undefined,
	"",
	" ",
	"-1",
	"1.5",
	"1e3",
	"0x10",
	"14abc",
	"9".repeat(20),
	["1", "2"],
])("%j is not", (value) => {
	expect(wholeNumber(value)).toBeUndefined();
});
