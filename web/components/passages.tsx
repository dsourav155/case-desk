import Link from "next/link";
import type { PassageView } from "@/lib/api";
import { sourcePath } from "@/lib/links";

export const BY_WORDS_ONLY =
	"Found by words only, because comparing by meaning isn't available right now.";

export function Passages({
	workspace,
	passages,
}: {
	workspace: string;
	passages: PassageView[];
}) {
	return (
		<ol className="rule-t">
			{passages.map((passage) => (
				<li
					key={passage.passage_id}
					className="rule-b flex flex-col items-start gap-2 p-5"
				>
					<Link
						className="wrap-anywhere font-semibold text-lg underline"
						href={sourcePath(
							workspace,
							passage.document_id,
							passage.page,
							passage.start_offset,
							passage.end_offset,
						)}
					>
						{passage.document_name}, page {passage.page}
					</Link>
					<p className="wrap-anywhere line-clamp-6 max-w-prose font-serif">
						{passage.text}
					</p>
				</li>
			))}
		</ol>
	);
}
