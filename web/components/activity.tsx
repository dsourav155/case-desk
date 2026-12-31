"use client";

import { Listing } from "@/components/listing";
import { When } from "@/components/when";
import { useDesk } from "@/components/workspace-frame";
import { type AuditEntryView, auditListAll } from "@/lib/api";
import { resultOf } from "@/lib/problem";
import { useList } from "@/lib/use-list";

const ACTIONS: Record<string, string> = {
	upload: "uploaded a document",
	delete: "deleted a document",
	ask: "asked a question",
	settings: "changed the settings",
	invite: "made an invite",
	cancel_invite: "cancelled an invite",
	accept_invite: "joined with an invite",
	remove_member: "removed a member",
	expire_answers: "deleted expired answers",
};

const ACTORS: Record<string, string> = {
	cli: "The person who runs the app",
	retention: "The clean-up",
};

function inWords(entry: AuditEntryView, me: string | undefined): string {
	const { actor, action, result } = entry;
	const who = actor === me ? "You" : (ACTORS[actor] ?? actor);
	if (result === "refused")
		return `${who} tried something they may not do: ${action}`;
	return `${who} ${ACTIONS[action] ?? `did: ${action}`}`;
}

const idOf = (entry: AuditEntryView) =>
	`${entry.request_id} ${entry.actor} ${entry.action} ${entry.target} ${entry.created_at}`;

export function Activity({ me }: { me: string | undefined }) {
	const { workspace } = useDesk();
	const list = useList(idOf, async (cursor?: string) =>
		resultOf(
			await auditListAll({
				path: { workspace_id: workspace.id },
				query: { cursor },
			}),
		),
	);
	return (
		<section className="flex flex-col gap-3">
			<h2 className="font-semibold text-xl">Activity</h2>
			<p className="text-muted text-sm">
				Who did what, newest first. It never holds questions, answers or names.
			</p>
			<Listing list={list} empty="Nothing has happened yet.">
				{(entry) => (
					<li key={idOf(entry)} className="py-3">
						<p className="wrap-anywhere">{inWords(entry, me)}</p>
						<p className="wrap-anywhere text-muted text-sm">
							<When at={entry.created_at} time /> · {entry.target}
						</p>
					</li>
				)}
			</Listing>
		</section>
	);
}
