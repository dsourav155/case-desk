"use client";

import { Button } from "@openuidev/react-ui/Button";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { ProblemNote } from "@/components/problem-note";
import { rememberPlace } from "@/lib/focus";
import type { Problem } from "@/lib/problem";

/** Asks before something that has no way back. It stays open until it worked. */
export function Confirm({
	title,
	action,
	onConfirm,
	onClose,
	children,
}: {
	title: string;
	/** What the button says. */
	action: string;
	onConfirm: () => Promise<Problem | undefined>;
	onClose: () => void;
	children: ReactNode;
}) {
	const dialog = useRef<HTMLDialogElement>(null);
	const [busy, setBusy] = useState(false);
	const [problem, setProblem] = useState<Problem>();
	const comeBack = useRef<() => void>(undefined);
	useEffect(() => {
		comeBack.current ??= rememberPlace();
		dialog.current?.showModal();
		return () => comeBack.current?.();
	}, []);

	async function confirm() {
		setBusy(true);
		const problem = await onConfirm();
		setProblem(problem);
		setBusy(false);
		if (!problem) dialog.current?.close();
	}

	return (
		<dialog
			ref={dialog}
			onClose={onClose}
			aria-label={title}
			className="rule m-auto max-w-md bg-page p-6 text-ink backdrop:bg-black/60"
		>
			<div className="flex flex-col gap-4">
				<h2 className="heading wrap-anywhere">{title}</h2>
				{children}
				{problem && <ProblemNote problem={problem} />}
				{/* The safe choice comes first, so that is where the focus starts. */}
				<div className="flex flex-wrap gap-3">
					<Button variant="secondary" onClick={() => dialog.current?.close()}>
						Cancel
					</Button>
					<Button buttonType="destructive" onClick={confirm} disabled={busy}>
						{action}
					</Button>
				</div>
			</div>
		</dialog>
	);
}
