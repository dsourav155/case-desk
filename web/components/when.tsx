const DAY = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
const MINUTE = new Intl.DateTimeFormat(undefined, {
	dateStyle: "medium",
	timeStyle: "short",
});

const SHORT = new Intl.DateTimeFormat(undefined, {
	month: "short",
	day: "numeric",
	hour: "numeric",
	minute: "2-digit",
});

export const inWords = (at: string) => MINUTE.format(new Date(at));

/** A moment, in the reader's own language and time zone. */
export function When({
	at,
	time = false,
}: {
	at: string;
	time?: boolean | "short";
}) {
	const format = time === "short" ? SHORT : time ? MINUTE : DAY;
	return <time dateTime={at}>{format.format(new Date(at))}</time>;
}
