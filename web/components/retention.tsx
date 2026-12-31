"use client";

import { Button } from "@openuidev/react-ui/Button";
import { Input } from "@openuidev/react-ui/Input";
import { type FormEvent, useState } from "react";
import { Confirm } from "@/components/confirm";
import { ProblemNote } from "@/components/problem-note";
import { useDesk } from "@/components/workspace-frame";
import { workspacesChange } from "@/lib/api";
import { wholeNumber } from "@/lib/numbers";
import { type Problem, resultOf } from "@/lib/problem";

export function Retention({ onChange }: { onChange: () => void }) {
	const { workspace, setWorkspace, forget } = useDesk();
	const { retention_days, answer_retention_days } = workspace;
	const [documentDays, setDocumentDays] = useState(`${retention_days ?? ""}`);
	const [answerDays, setAnswerDays] = useState(`${answer_retention_days}`);
	const [asking, setAsking] = useState(false);
	const [saved, setSaved] = useState(false);
	const [problem, setProblem] = useState<Problem>();

	// The browser has checked the boxes by the time the form is sent.
	const documents = wholeNumber(documentDays) ?? null;
	const answers = wholeNumber(answerDays) ?? answer_retention_days;
	const change = {
		...(documents !== retention_days && { retention_days: documents }),
		...(answers !== answer_retention_days && {
			answer_retention_days: answers,
		}),
	};
	const fewer = [
		documents !== null &&
			documents < (retention_days ?? Number.POSITIVE_INFINITY) &&
			`documents older than ${inDays(documents)}, with every answer that used them`,
		answers < answer_retention_days &&
			`saved answers older than ${inDays(answers)}`,
	].filter((it) => it !== false);

	async function save(): Promise<Problem | undefined> {
		const result = resultOf(
			await workspacesChange({
				path: { workspace_id: workspace.id },
				body: change,
			}),
		);
		if (result.problem) return result.problem;
		if (fewer.length > 0) forget();
		setWorkspace(result.value);
		setSaved(true);
		onChange();
	}

	async function submit(event: FormEvent) {
		event.preventDefault();
		setProblem(undefined);
		if (fewer.length > 0) setAsking(true);
		else setProblem(await save());
	}

	return (
		<section className="flex flex-col gap-3">
			<h2 className="font-semibold text-xl">How long things are kept</h2>
			<form
				onSubmit={submit}
				onChange={() => setSaved(false)}
				className="flex flex-col gap-3"
			>
				<label htmlFor="document-days">
					Days to keep documents (empty means for ever)
				</label>
				<Days
					id="document-days"
					value={documentDays}
					onChange={setDocumentDays}
				/>
				<label htmlFor="answer-days">Days to keep saved answers</label>
				<Days
					id="answer-days"
					value={answerDays}
					onChange={setAnswerDays}
					required
				/>
				<div>
					<Button type="submit" disabled={Object.keys(change).length === 0}>
						Save
					</Button>
				</div>
			</form>
			<p role="status">{saved && "Saved."}</p>
			{problem && <ProblemNote problem={problem} />}
			{asking && (
				<Confirm
					title="Keep them for less time?"
					action="Keep them for less time"
					onConfirm={save}
					onClose={() => setAsking(false)}
				>
					<p>
						This deletes {fewer.join(", and ")}. That starts at once and counts
						for what is there already. It can't be undone.
					</p>
				</Confirm>
			)}
		</section>
	);
}

const inDays = (count: number) => `${count} ${count === 1 ? "day" : "days"}`;

function Days({
	id,
	value,
	onChange,
	required,
}: {
	id: string;
	value: string;
	onChange: (value: string) => void;
	required?: boolean;
}) {
	return (
		<Input
			id={id}
			type="number"
			min={1}
			max={3650}
			step={1}
			required={required}
			value={value}
			onChange={(event) => onChange(event.target.value)}
		/>
	);
}
