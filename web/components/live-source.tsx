import { When } from "@/components/when";
import type { LiveCitationView } from "@/lib/api";
import { safeAddress } from "@/lib/links";

/** A quote from live news. We keep only the quote, so the rest is on the site itself. */
export function LiveSource({
	title,
	url,
	fetched_at,
	quote,
}: LiveCitationView) {
	const original = safeAddress(url);
	return (
		<div className="flex flex-1 flex-col items-start gap-5 overflow-y-auto p-5 lg:px-9">
			<h2 className="wrap-anywhere font-semibold text-lg leading-snug">
				{title}
			</h2>
			<blockquote className="wrap-anywhere font-serif text-lg leading-relaxed">
				<mark className="box-decoration-clone bg-marked py-0.5 text-ink">
					{quote}
				</mark>
			</blockquote>
			<p className="text-sm">
				Live news, read <When at={fetched_at} time />. It may have changed since
				then.
			</p>
			{original && (
				<a
					href={original.href}
					target="_blank"
					rel="noopener noreferrer"
					className="wrap-anywhere text-sm underline"
				>
					Open original ({original.host}, new tab)
				</a>
			)}
		</div>
	);
}
