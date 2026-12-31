import Link from "next/link";
import type { ReactNode } from "react";

/** The frame around every screen: the name of the app, a bar, and what is inside. */
export function Shell({
	bar,
	children,
}: {
	/** What stands in the bar. Without it, the link about your data does. */
	bar?: ReactNode;
	children: ReactNode;
}) {
	return (
		<>
			<a
				href="#content"
				className="sr-only focus:not-sr-only focus:absolute focus:top-0 focus:left-0 focus:z-20 focus:bg-ink focus:px-5 focus:py-3 focus:text-page"
			>
				Skip to the content
			</a>
			<div className="rule flex min-h-0 flex-1 flex-col">
				<header className="rule-b flex shrink-0 flex-wrap items-stretch">
					<Link
						href="/"
						className="cell mr-auto font-semibold text-2xl tracking-tight"
					>
						case-desk
					</Link>
					{bar ?? (
						<Link href="/privacy" className="cell rule-l">
							What happens to your data
						</Link>
					)}
				</header>
				<main
					id="content"
					tabIndex={-1}
					className="relative flex min-h-0 flex-1 flex-col outline-none"
				>
					{children}
				</main>
			</div>
			{bar && (
				<footer className="shrink-0 pt-2 text-sm">
					<Link href="/privacy" className="underline">
						What happens to your data
					</Link>
				</footer>
			)}
		</>
	);
}

/** Words on the left and a picture on the right, or below on a small screen. */
export function Split({
	picture,
	more = false,
	children,
}: {
	picture: ReactNode;
	/** Something follows. It starts at the bottom of a wide screen, so that people see it. */
	more?: boolean;
	children: ReactNode;
}) {
	return (
		<div
			className={`grid flex-1 grid-cols-[minmax(0,1fr)] lg:grid-cols-[minmax(26rem,36%)_1fr] ${more ? "lg:min-h-[calc(100dvh-7.85rem)]" : ""}`}
		>
			<div className="flex flex-col">{children}</div>
			<div className="relative min-h-72 max-lg:rule-t lg:rule-l">{picture}</div>
		</div>
	);
}
