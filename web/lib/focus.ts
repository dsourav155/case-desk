/**
 * Remembers what has the focus. Call the result after a change: if that thing is gone, the
 * focus goes to the heading of its section. Otherwise the browser starts at the top again.
 */
export function rememberPlace(): () => void {
	const at = document.activeElement;
	const section = at?.closest("section");
	return () => {
		if (!at?.isConnected)
			section?.querySelector<HTMLElement>("h2[tabindex]")?.focus();
	};
}
