"use client";

import { Button } from "@openuidev/react-ui/Button";
import { Input } from "@openuidev/react-ui/Input";
import Link from "next/link";
import { type FormEvent, useState } from "react";
import { ProblemNote } from "@/components/problem-note";
import { Scene } from "@/components/scene";
import { type DocumentView, documentsUpload } from "@/lib/api";
import { type Problem, resultOf } from "@/lib/problem";

const MAX_MB = 20;

export function Upload({
	workspace,
	onUploaded,
}: {
	workspace: string;
	onUploaded: (document: DocumentView, isNew: boolean) => void;
}) {
	const [file, setFile] = useState<File>();
	const [address, setAddress] = useState("");
	const [busy, setBusy] = useState(false);
	const [problem, setProblem] = useState<Problem>();

	async function submit(event: FormEvent<HTMLFormElement>) {
		event.preventDefault();
		if (!file || busy) return;
		if (file.size > MAX_MB * 1024 * 1024) {
			// The API refuses it too, but only after some of it was sent.
			setProblem({ message: `This file is larger than ${MAX_MB} MB.` });
			return;
		}
		const form = event.currentTarget;
		const source = address.trim();
		setBusy(true);
		setProblem(undefined);
		const reply = await documentsUpload({
			path: { workspace_id: workspace },
			headers: {
				"x-file-name": encodeURIComponent(file.name.toWellFormed()),
				...(source && { "x-source-url": source }),
			},
			body: file,
		});
		setBusy(false);
		const result = resultOf(reply);
		if (result.problem) return setProblem(result.problem);
		form.reset();
		setFile(undefined);
		setAddress("");
		onUploaded(result.value, reply.response?.status === 202);
	}

	return (
		<form onSubmit={submit} className="flex flex-col">
			<div className="relative h-48 sm:h-72 lg:h-88">
				<Scene name={busy ? "read" : "hungry"} />
			</div>
			<div className="rule-t rule-b flex flex-col gap-2 bg-marked p-5">
				<h2 className="heading pb-2">Feed me a file</h2>
				<label htmlFor="file">File</label>
				{/* The browser also takes a file that is dropped here. */}
				<input
					id="file"
					type="file"
					accept=".pdf,.txt,.md,application/pdf,text/plain"
					required
					aria-describedby="file-limits"
					onChange={(event) => setFile(event.target.files?.[0])}
					className="rule max-w-full cursor-pointer border-dashed! px-3 py-5 file:mr-3 file:cursor-pointer file:bg-ink file:px-4 file:py-2 file:font-medium file:text-page"
				/>
				<p id="file-limits" className="text-sm">
					A PDF or plain text, up to {MAX_MB} MB and 500 pages. A case holds
					about 500 pages in all. Scans without text can't be read.
				</p>
			</div>
			<div className="flex flex-col gap-3 p-5">
				<label htmlFor="address">Web address of the original (optional)</label>
				<Input
					id="address"
					aria-describedby="address-use"
					type="url"
					pattern="https://.*"
					title="An address that starts with https://"
					placeholder="https://"
					maxLength={2000}
					value={address}
					onChange={(event) => setAddress(event.target.value)}
				/>
				<p id="address-use" className="text-muted text-sm">
					For a file that is also online. Quotes then link to the original. This
					doesn't fetch the file, so choose it above as well.
				</p>
				<p className="text-sm">
					We keep the text, not the file. The text and the file's name go to
					Cloudflare's AI, so only upload what you may share with it.{" "}
					<Link href="/privacy" className="underline">
						What happens to your data
					</Link>
				</p>
				<div>
					<Button type="submit" size="large" disabled={busy}>
						Upload
					</Button>
				</div>
				{busy && <p role="status">Uploading, and reading the text…</p>}
				{problem && <ProblemNote problem={problem} />}
			</div>
		</form>
	);
}
