export interface MarkedPage {
	before: string;
	marked: string;
	after: string;
	/** The quote began on a page before this one. */
	startsEarlier: boolean;
	/** The quote ends on a page after this one. */
	goesOn: boolean;
}

/**
 * A page's text, cut where the quote starts and ends.
 *
 * All positions count characters from the start of the document, as the API does. JavaScript
 * counts some characters (emoji, some maths signs) as two, so the text is split up first.
 */
export function splitPage(
	text: string,
	pageStart: number,
	start?: number,
	end?: number,
): MarkedPage {
	const nothing = {
		before: text,
		marked: "",
		after: "",
		startsEarlier: false,
		goesOn: false,
	};
	if (start === undefined || end === undefined) return nothing;
	const characters = Array.from(text);
	const pageEnd = pageStart + characters.length;
	const startsEarlier = start < pageStart && end > pageStart;
	const goesOn = end > pageEnd && start < pageEnd;
	const from = Math.max(start - pageStart, 0);
	const to = Math.min(end - pageStart, characters.length);
	if (from >= to) return { ...nothing, startsEarlier, goesOn };
	return {
		before: characters.slice(0, from).join(""),
		marked: characters.slice(from, to).join(""),
		after: characters.slice(to).join(""),
		startsEarlier,
		goesOn,
	};
}

/**
 * Joins lines that ended only because the paper did: long ones that aren't the end of a
 * sentence. One character takes the place of one, so every position stays right.
 */
export const joinLines = (text: string) =>
	text.replace(/(?<=[^\n]{59}[^\n.:?!])\n(?=[^\n])/g, " ");
