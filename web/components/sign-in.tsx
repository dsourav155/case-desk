"use client";

import { Button } from "@openuidev/react-ui/Button";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { signInAsVisitor, startGitHubSignIn } from "@/lib/session";

export function SignIn({
	github,
	failed,
}: {
	github: boolean;
	failed: boolean;
}) {
	const router = useRouter();
	const [state, setState] = useState<"ready" | "busy" | "failed">(
		failed ? "failed" : "ready",
	);

	async function visit() {
		setState("busy");
		if (await signInAsVisitor()) router.refresh();
		else setState("failed");
	}

	async function goToGitHub() {
		setState("busy");
		const url = await startGitHubSignIn();
		if (url) location.assign(url);
		else setState("failed");
	}

	return (
		<div className="flex flex-col">
			{state === "failed" && (
				<p role="alert" className="p-5 pt-0">
					Signing in didn't work. Please try again.
				</p>
			)}
			<Button
				onClick={visit}
				disabled={state === "busy"}
				className="go rule-t!"
			>
				Try the sample case <span aria-hidden>→</span>
			</Button>
			{github && (
				<button
					type="button"
					onClick={goToGitHub}
					disabled={state === "busy"}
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
