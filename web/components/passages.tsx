import Link from "next/link";
import { Fragment } from "react";
import type { PassageView } from "@/lib/api";
import { sourcePath } from "@/lib/links";
import { preview } from "@/lib/preview";

export const BY_WORDS_ONLY =
	"Found by words only, because comparing by meaning isn't available right now.";

export function Passages({
	workspace,
	question,
	passages,
}: {
	workspace: string;
	/** The words to show in bold. */
	question: string;
	passages: PassageView[];
}) {
	return (
		<ol className="rule-t">
			{passages.map((passage) => (
				<Result
					key={passage.passage_id}
					workspace={workspace}
					question={question}
					passage={passage}
				/>
			))}
		</ol>
	);
}

function Result({
	workspace,
	question,
	passage,
}: {
	workspace: string;
	question: string;
	passage: PassageView;
}) {
	const { parts, start, end, at } = preview(question, passage.text);
	const from = passage.start_offset;
	// A passage can run over onto other pages. The link leads to the one with the shown words.
	const later = passage.more_pages?.findLast(
		(page) => page.start_offset <= from + at,
	);
	const number = later?.number ?? passage.page;
	return (
		<li className="rule-b flex flex-col items-start gap-2 p-5">
			<Link
				className="wrap-anywhere font-semibold text-lg underline"
				href={sourcePath(
					workspace,
					passage.document_id,
					number,
					Math.max(from + start, later?.start_offset ?? 0),
					Math.min(from + end, passage.end_offset),
				)}
			>
				{passage.document_name}, page {number}
			</Link>
			<p className="wrap-anywhere line-clamp-8 max-w-prose font-serif">
				{parts.map((part, n) =>
					part.matches ? (
						// biome-ignore lint/suspicious/noArrayIndexKey: the parts never move
						<b key={n} className="font-sans font-semibold">
							{part.text}
						</b>
					) : (
						// biome-ignore lint/suspicious/noArrayIndexKey: the parts never move
						<Fragment key={n}>{part.text}</Fragment>
					),
				)}
			</p>
		</li>
	);
}
