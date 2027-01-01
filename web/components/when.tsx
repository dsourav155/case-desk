const DAY = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
const MINUTE = new Intl.DateTimeFormat(undefined, {
	dateStyle: "medium",
	timeStyle: "short",
});

export const inWords = (at: string) => MINUTE.format(new Date(at));

/** A moment, in the reader's own language and time zone. */
export function When({ at, time = false }: { at: string; time?: boolean }) {
	return (
		<time dateTime={at}>{(time ? MINUTE : DAY).format(new Date(at))}</time>
	);
}
