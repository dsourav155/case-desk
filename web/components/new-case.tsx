"use client";

import { Button } from "@openuidev/react-ui/Button";
import { Input } from "@openuidev/react-ui/Input";
import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";
import { ProblemNote } from "@/components/problem-note";
import { Slow } from "@/components/slow";
import { workspacesCreate } from "@/lib/api";
import { documentsPath } from "@/lib/links";
import { type Problem, resultOf } from "@/lib/problem";

/** For someone without a case of their own. Leads to where its documents are added. */
export function NewCase() {
	const router = useRouter();
	const [name, setName] = useState("");
	const [busy, setBusy] = useState(false);
	const [problem, setProblem] = useState<Problem>();

	async function submit(event: FormEvent) {
		event.preventDefault();
		if (busy) return;
		setBusy(true);
		setProblem(undefined);
		const result = resultOf(
			await workspacesCreate({ body: { name: name.trim() } }),
		);
		if (result.problem) {
			setBusy(false);
			return setProblem(result.problem);
		}
		router.push(documentsPath(result.value.id));
	}

	return (
		<form onSubmit={submit} className="flex flex-col gap-3 p-5 py-7">
			<h2 className="heading">Use your own documents</h2>
			<label htmlFor="case-name">Name of your case</label>
			<div className="flex gap-3">
				<Input
					id="case-name"
					aria-describedby="case-rules"
					required
					pattern=".*\S.*"
					title="A name"
					maxLength={80}
					value={name}
					onChange={(event) => setName(event.target.value)}
				/>
				<Button
					type="submit"
					disabled={busy}
					className="shrink-0 whitespace-nowrap"
				>
					Make a case
				</Button>
			</div>
			<p id="case-rules" className="text-muted text-sm">
				Only you can see it, unless you invite someone. You can have one.
				Documents in it are deleted after 30 days, which you can change in its
				settings.
			</p>
			{busy && (
				<p role="status">
					Making your case…
					<Slow />
				</p>
			)}
			{problem && <ProblemNote problem={problem} />}
		</form>
	);
}
