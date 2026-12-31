"use client";

import { Button } from "@openuidev/react-ui/Button";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { workspacesListMine } from "@/lib/api";
import { workspacePath } from "@/lib/links";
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
			{github && (
				<button
					type="button"
					onClick={goToGitHub}
					disabled={busy}
					className="cell rule-t cursor-pointer"
				>
					Sign in with GitHub
				</button>
			)}
			<p className="rule-t px-5 py-3 text-sm">
				Three public NTSB reports. The sample needs no account.
				{github &&
					" With GitHub, we keep your name, email address and picture."}
			</p>
		</div>
	);
}
