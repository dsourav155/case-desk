"use client";

import { Button } from "@openuidev/react-ui/Button";
import { Input } from "@openuidev/react-ui/Input";
import Link from "next/link";
import { type FormEvent, useState } from "react";
import { ProblemNote } from "@/components/problem-note";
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
		<form onSubmit={submit} className="flex flex-col gap-3">
			<label htmlFor="file">File</label>
			<input
				id="file"
				type="file"
				accept=".pdf,.txt,.md,application/pdf,text/plain"
				required
				aria-describedby="file-limits"
				onChange={(event) => setFile(event.target.files?.[0])}
				className="max-w-full cursor-pointer rounded-lg border border-line p-2 file:mr-3 file:cursor-pointer file:rounded-md file:border file:border-line file:px-3 file:py-1"
			/>
			<p id="file-limits" className="text-muted text-sm">
				A PDF or plain text, up to {MAX_MB} MB and 500 pages. Scans without text
				can't be read.
			</p>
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
			<p className="text-muted text-sm">
				We keep the text, not the file. The text and the file's name go to
				Cloudflare's AI, so only upload what you may share with it.{" "}
				<Link href="/privacy" className="underline">
					What happens to your data
				</Link>
			</p>
			<div>
				<Button type="submit" disabled={busy}>
					Upload
				</Button>
			</div>
			{busy && <p role="status">Uploading, and reading the text…</p>}
			{problem && <ProblemNote problem={problem} />}
		</form>
	);
}
