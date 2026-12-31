/** The address when it is https (or this computer) with nothing after it, or null. */
export function plainAddress(value: string | undefined): string | null {
	if (!value || !URL.canParse(value)) return null;
	const url = new URL(value);
	const local = url.hostname === "localhost" || url.hostname === "127.0.0.1";
	const safe = url.protocol === "https:" || (url.protocol === "http:" && local);
	return safe && url.href === `${url.origin}/` ? url.origin : null;
}
