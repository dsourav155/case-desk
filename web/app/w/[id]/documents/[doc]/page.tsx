import type { Metadata } from "next";
import { SourcePage } from "@/components/source-page";
import { wholeNumber } from "@/lib/numbers";

export const metadata: Metadata = { title: "Source" };

export default async function DocumentPage({
	params,
	searchParams,
}: PageProps<"/w/[id]/documents/[doc]">) {
	const { id, doc } = await params;
	const query = await searchParams;
	const place = {
		workspace: id,
		document: doc,
		number: wholeNumber(query.page) ?? 1,
		start: wholeNumber(query.start),
		end: wholeNumber(query.end),
	};
	return <SourcePage key={JSON.stringify(place)} {...place} />;
}
