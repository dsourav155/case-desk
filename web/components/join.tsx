"use client";

import { Button } from "@openuidev/react-ui/Button";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ProblemNote } from "@/components/problem-note";
import { Slow } from "@/components/slow";
import { invitesAccept } from "@/lib/api";
import { workspacePath } from "@/lib/links";
import { type Problem, resultOf } from "@/lib/problem";
import { startGitHubSignIn } from "@/lib/session";

const KEPT = "invite";

/** Takes the secret out of the address. This tab keeps it while its owner signs in. */
function takeToken(): string {
	const token = location.hash.slice(1);
	if (token) {
		sessionStorage.setItem(KEPT, token);
		history.replaceState(null, "", location.pathname);
	}
	return sessionStorage.getItem(KEPT) ?? "";
}

export function Join({
	signedIn,
	github,
}: {
	/** With an account: visitors can't join. */
	signedIn: boolean;
	github: boolean;
}) {
	const router = useRouter();
	const [token, setToken] = useState<string>();
	const [busy, setBusy] = useState(false);
	const [problem, setProblem] = useState<Problem>();
	useEffect(() => setToken(takeToken()), []);

	async function join(token: string) {
		setBusy(true);
		const result = resultOf(await invitesAccept({ body: { token } }));
		setBusy(false);
		if (result.problem) return setProblem(result.problem);
		sessionStorage.removeItem(KEPT);
		router.push(workspacePath(result.value.id));
	}

	async function signIn() {
		setBusy(true);
		const url = await startGitHubSignIn("/invite");
		if (url) return location.assign(url);
		setBusy(false);
		setProblem({ message: "Signing in didn't work. Please try again." });
	}

	if (token === undefined) return <p role="status">Opening the invite…</p>;
	if (!token)
		return (
			<p>This link isn't complete. Copy all of it, or ask for a new one.</p>
		);
	return (
		<>
			<p>
				Someone invited you to a workspace. You will be able to read its
				documents, search them and ask questions.
			</p>
			{signedIn ? (
				<div>
					<Button onClick={() => join(token)} disabled={busy}>
						Join
					</Button>
				</div>
			) : github ? (
				<>
					<p>Joining needs an account, so sign in first.</p>
					<div>
						<Button onClick={signIn} disabled={busy}>
							Sign in with GitHub
						</Button>
					</div>
					<p className="text-muted text-sm">
						We keep your name, email address and picture.
					</p>
				</>
			) : (
				<p>Joining needs an account, but GitHub isn't set up here.</p>
			)}
			{busy && (
				<p role="status">
					One moment…
					<Slow />
				</p>
			)}
			{problem && <ProblemNote problem={problem} />}
		</>
	);
}
