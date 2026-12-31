import { expect, test } from "vitest";
import { letterOf } from "@/lib/letters";

test.each([
	[0, "A"],
	[25, "Z"],
	[26, "AA"],
	[27, "AB"],
	[701, "ZZ"],
	[702, "AAA"],
])("source %i is %s", (index, letter) => {
	expect(letterOf(index)).toBe(letter);
});
