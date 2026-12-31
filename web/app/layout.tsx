import type { Metadata } from "next";
import Link from "next/link";
import { connection } from "next/server";
import "./globals.css";

export const metadata: Metadata = {
	title: { default: "case-desk", template: "%s · case-desk" },
	description:
		"Ask questions about your documents and check every sentence against its source.",
};

export default async function RootLayout({
	children,
}: {
	children: React.ReactNode;
}) {
	// Every page is made on request, because each one carries its own nonce.
	await connection();
	return (
		<html lang="en">
			<body className="min-h-dvh bg-page font-sans text-ink">
				<main className="mx-auto max-w-3xl px-6 py-16">{children}</main>
				<footer className="mx-auto max-w-3xl px-6 pb-8 text-muted text-sm">
					<Link href="/privacy" className="underline">
						What happens to your data
					</Link>
				</footer>
			</body>
		</html>
	);
}
