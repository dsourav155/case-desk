import { Card } from "@openuidev/react-ui/Card";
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
		<ol className="flex flex-col gap-4">
			{passages.map((passage) => (
				<li key={passage.passage_id}>
					<Card variant="sunk" width="full">
						<Link
							className="font-semibold underline"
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
						<p className="wrap-anywhere line-clamp-6">{passage.text}</p>
					</Card>
				</li>
			))}
		</ol>
	);
}
