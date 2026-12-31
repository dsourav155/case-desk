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
		<div className="flex flex-col gap-3">
			<div className="flex flex-wrap gap-3">
				<Button onClick={visit} disabled={state === "busy"}>
					Try the sample case
				</Button>
				{github && (
					<Button
						variant="secondary"
						onClick={goToGitHub}
						disabled={state === "busy"}
					>
						Sign in with GitHub
					</Button>
				)}
			</div>
			{state === "failed" && (
				<p role="alert">Signing in didn't work. Please try again.</p>
			)}
			<p className="text-muted text-sm">
				The sample needs no account.
				{github &&
					" With GitHub, we keep your name, email address and picture."}
			</p>
		</div>
	);
}
