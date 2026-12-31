"use client";

import { Button } from "@openuidev/react-ui/Button";
import { Input } from "@openuidev/react-ui/Input";
import { useState } from "react";
import { Listing } from "@/components/listing";
import { ProblemNote } from "@/components/problem-note";
import { When } from "@/components/when";
import { useDesk } from "@/components/workspace-frame";
import {
	type InviteView,
	invitesCancel,
	invitesCreate,
	invitesListOpen,
} from "@/lib/api";
import { inviteAddress } from "@/lib/links";
import { type Problem, resultOf } from "@/lib/problem";
import { useList, whole } from "@/lib/use-list";

const idOf = (invite: InviteView) => invite.id;

export function Invites({ onChange }: { onChange: () => void }) {
	const { workspace } = useDesk();
	const path = { workspace_id: workspace.id };
	const list = useList(idOf, async () =>
		whole(await invitesListOpen({ path })),
	);
	const [made, setMade] = useState<{ id: string; link: string }>();
	const [copied, setCopied] = useState(false);
	const [problem, setProblem] = useState<Problem>();

	async function make() {
		const result = resultOf(await invitesCreate({ path }));
		setProblem(result.problem);
		if (result.problem) return;
		const { token, ...invite } = result.value;
		list.setItems((all = []) => [invite, ...all]);
		setMade({ id: invite.id, link: inviteAddress(token) });
		setCopied(false);
		onChange();
	}

	async function cancel({ id }: InviteView) {
		const result = resultOf(
			await invitesCancel({ path: { ...path, invite_id: id } }),
		);
		setProblem(result.problem);
		if (result.problem) return;
		list.setItems((all) => all?.filter((it) => it.id !== id));
		if (made?.id === id) setMade(undefined);
		onChange();
	}

	async function copy(link: string) {
		await navigator.clipboard.writeText(link).then(
			() => setCopied(true),
			() => setProblem({ message: "Copying didn't work. Select the link." }),
		);
	}

	return (
		<section className="flex flex-col gap-3">
			<h2 className="font-semibold text-xl">Invites</h2>
			<p className="text-muted text-sm">
				A link lets one person in, once, within 7 days. They can read, search
				and ask, but not change anything. We send no email: pass it on yourself.
			</p>
			<div>
				<Button variant="secondary" onClick={make}>
					Make an invite link
				</Button>
			</div>
			{made && (
				<div className="flex flex-col gap-2">
					<label htmlFor="invite">Invite link</label>
					<div className="flex gap-3">
						<Input
							id="invite"
							readOnly
							value={made.link}
							onFocus={(event) => event.target.select()}
						/>
						<Button onClick={() => copy(made.link)}>Copy</Button>
					</div>
					<p className="text-muted text-sm">
						Copy it now, because it is shown only once.
					</p>
				</div>
			)}
			<p role="status">{copied && "Copied."}</p>
			{problem && <ProblemNote problem={problem} />}
			<Listing list={list} empty="There are no open invites.">
				{(invite) => (
					<li
						key={idOf(invite)}
						className="flex items-start justify-between gap-4 py-3"
					>
						<p>
							Made <When at={invite.created_at} time />, works until{" "}
							<When at={invite.expires_at} time />
						</p>
						<Button
							variant="secondary"
							size="small"
							aria-label={`Cancel the invite ${invite.id}`}
							onClick={() => cancel(invite)}
						>
							Cancel
						</Button>
					</li>
				)}
			</Listing>
		</section>
	);
}
