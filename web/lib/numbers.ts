/** The number in an address such as `?page=14`, or undefined if it isn't a plain one. */
export function wholeNumber(
	value: string | string[] | undefined,
): number | undefined {
	return typeof value === "string" && /^\d{1,10}$/.test(value)
		? Number(value)
		: undefined;
}
