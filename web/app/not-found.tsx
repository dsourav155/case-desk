import type { Metadata } from "next";
import Link from "next/link";
import { Scene } from "@/components/scene";
import { Shell, Split } from "@/components/shell";

export const metadata: Metadata = { title: "Page not found" };

export default function NotFound() {
	return (
		<Shell>
			<Split picture={<Scene name="search" />}>
				<h1 className="title flex-1 p-5 pt-7 pb-12">Page not found</h1>
				<Link href="/" className="go rule-t flex">
					Go to the start page
				</Link>
			</Split>
		</Shell>
	);
}
