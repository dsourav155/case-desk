"use client";

import { Button } from "@openuidev/react-ui/Button";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { workspacesListMine } from "@/lib/api";
import { CODE, workspacePath } from "@/lib/links";
import { isSignedIn, signInAsVisitor, startGitHubSignIn } from "@/lib/session";

export function SignIn({
	github,
	failed,
}: {
	github: boolean;
	failed: boolean;
}) {
	const router = useRouter();
	const [state, setState] = useState<"ready" | "opening" | "busy" | "failed">(
		failed ? "failed" : "ready",
	);

	async function visit() {
		setState("opening");
		// With the browser's back button, someone who is signed in can see this page again.
		if (!(await isSignedIn()) && !(await signInAsVisitor()))
			return setState("failed");
		const { data } = await workspacesListMine();
		const sample = data?.data.find((it) => it.is_sample);
		if (sample) router.push(workspacePath(sample.id));
		else router.refresh(); // the start page then shows what there is, or what went wrong
	}

	async function goToGitHub() {
		setState("busy");
		const url = await startGitHubSignIn();
		if (url) location.assign(url);
		else setState("failed");
	}

	const busy = state === "opening" || state === "busy";
	return (
		<div className="flex flex-col">
			{state === "failed" && (
				<p role="alert" className="p-5 pt-0">
					Signing in didn't work. Please try again.
				</p>
			)}
			<Button onClick={visit} disabled={busy} className="go rule-t!">
				{state === "opening" ? (
					"Opening the sample case…"
				) : (
					<>
						Try the sample case <span aria-hidden>→</span>
					</>
				)}
			</Button>
			<div className="rule-t flex flex-wrap">
				<a
					href={CODE}
					target="_blank"
					rel="noopener noreferrer"
					title="On GitHub, in a new tab"
					className="cell flex-1 whitespace-nowrap"
				>
					See how it's built
				</a>
				{github && (
					<button
						type="button"
						onClick={goToGitHub}
						disabled={busy}
						className="cell rule-l flex-1 cursor-pointer whitespace-nowrap"
					>
						Sign in with GitHub
					</button>
				)}
			</div>
		</div>
	);
}
