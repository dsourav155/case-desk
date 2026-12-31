import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";

export const metadata: Metadata = { title: "What happens to your data" };

export default function PrivacyPage() {
	return (
		<div className="flex flex-col gap-6">
			<Link href="/" className="text-muted text-sm underline">
				Start page
			</Link>
			<h1 className="font-semibold text-3xl">What happens to your data</h1>
			<Part title="What we store">
				<li>
					If you sign in with GitHub: your name, email address and picture.
					Visitors give no details.
				</li>
				<li>The text and the names of uploaded documents, not the files.</li>
				<li>
					Your questions and answers. Only you can see them, not even the
					workspace's owner.
				</li>
				<li>
					A log of who did what and when, for the workspace's owners. It shows
					that you asked something, but not what.
				</li>
			</Part>
			<Part title="What goes to Cloudflare">
				<li>
					Cloudflare runs the AI. It gets each document's text and name once, to
					make it searchable. For every question it gets the question and the
					passages that fit it best.
				</li>
				<li>It never gets your name, email address or user id from us.</li>
				<li>
					Cloudflare says that it doesn't train AI with this, and doesn't keep
					it once it has answered.{" "}
					<a
						href="https://developers.cloudflare.com/workers-ai/platform/data-usage/"
						target="_blank"
						rel="noopener noreferrer"
						className="underline"
					>
						Its own words (cloudflare.com, new tab)
					</a>
				</li>
			</Part>
			<Part title="When it is deleted">
				<li>
					A deleted document is gone from the app at once, together with every
					saved answer that used it.
				</li>
				<li>
					Saved answers are deleted after a number of days that the workspace's
					owner chooses, at first 30. A visitor's are deleted after 24 hours.
				</li>
				<li>
					The database keeps a history for repairs. Deleted data can stay in
					there for up to 6 more hours.
				</li>
				<li>The log of who did what isn't deleted.</li>
				<li>There is no button yet to delete your account.</li>
			</Part>
		</div>
	);
}

function Part({ title, children }: { title: string; children: ReactNode }) {
	return (
		<section className="flex flex-col gap-2">
			<h2 className="font-semibold text-xl">{title}</h2>
			<ul className="flex list-disc flex-col gap-2 pl-5">{children}</ul>
		</section>
	);
}
