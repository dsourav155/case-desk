import type { Metadata } from "next";
import localFont from "next/font/local";
import { connection } from "next/server";
import "./globals.css";

export const metadata: Metadata = {
	title: { default: "case-desk", template: "%s · case-desk" },
	description:
		"Ask questions about your documents and check every sentence against its source.",
};

const grotesk = localFont({
	src: "../fonts/familjen-grotesk.woff2",
	weight: "400 700",
	variable: "--font-grotesk",
});
const source = localFont({
	src: "../fonts/source-serif-4.woff2",
	weight: "400",
	variable: "--font-source",
	adjustFontFallback: "Times New Roman",
	preload: false, // only documents are set in it
});

export default async function RootLayout({
	children,
}: {
	children: React.ReactNode;
}) {
	// Every page is made on request, because each one carries its own nonce.
	await connection();
	return (
		<html
			lang="en"
			data-openui-theme="light"
			className={`${grotesk.variable} ${source.variable}`}
		>
			{/* A page with data-fit is as tall as a wide screen, and its parts scroll by themselves. */}
			<body className="flex min-h-[max(100dvh,34rem)] flex-col bg-page p-2 font-sans text-ink sm:p-3 lg:p-5 lg:has-[[data-fit]]:h-dvh">
				{children}
			</body>
		</html>
	);
}
