import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = { title: "Page not found" };

export default function NotFound() {
	return (
		<>
			<h1 className="font-semibold text-3xl">Page not found</h1>
			<Link href="/" className="underline">
				Go to the start page
			</Link>
		</>
	);
}
