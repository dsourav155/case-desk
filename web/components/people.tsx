"use client";

import { Button } from "@openuidev/react-ui/Button";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Confirm } from "@/components/confirm";
import { Listing } from "@/components/listing";
import { When } from "@/components/when";
import { useDesk } from "@/components/workspace-frame";
import { type MemberView, membersListAll, membersRemove } from "@/lib/api";
import { resultOf } from "@/lib/problem";
import { useList, whole } from "@/lib/use-list";

const idOf = (member: MemberView) => member.user_id;

export function People({
	me,
	onChange,
}: {
	me: string | undefined;
	onChange: () => void;
}) {
	const { workspace } = useDesk();
	const router = useRouter();
	const path = { workspace_id: workspace.id };
	const list = useList(idOf, async () => whole(await membersListAll({ path })));
	const [removing, setRemoving] = useState<MemberView>();
	const leaving = removing?.user_id === me;

	async function remove({ user_id }: MemberView) {
		const { problem } = resultOf(
			await membersRemove({ path: { ...path, user_id } }),
		);
		if (problem) return problem;
		if (user_id === me) return router.push("/") as undefined;
		list.setItems((all) => all?.filter((it) => it.user_id !== user_id));
		onChange();
	}

	return (
		<section className="flex flex-col gap-3">
			<h2 className="font-semibold text-xl">People</h2>
			<p className="text-muted text-sm">
				This list shows user ids, because names never leave the sign-in part of
				the app. Everyone can see their own id on the start page.
			</p>
			<Listing list={list} empty="Nobody is in this workspace.">
				{(member) => {
					const mine = member.user_id === me;
					return (
						<li
							key={idOf(member)}
							className="flex items-start justify-between gap-4 py-3"
						>
							<div>
								<p className="wrap-anywhere">{mine ? "You" : member.user_id}</p>
								<p className="text-muted text-sm">
									{member.role} · since <When at={member.created_at} />
								</p>
							</div>
							<Button
								variant="secondary"
								size="small"
								buttonType="destructive"
								aria-label={mine ? undefined : `Remove ${member.user_id}`}
								onClick={() => setRemoving(member)}
							>
								{mine ? "Leave" : "Remove"}
							</Button>
						</li>
					);
				}}
			</Listing>
			{removing && (
				<Confirm
					title={
						leaving ? "Leave this workspace?" : `Remove ${removing.user_id}?`
					}
					action={leaving ? "Leave" : "Remove"}
					onConfirm={() => remove(removing)}
					onClose={() => setRemoving(undefined)}
				>
					{leaving ? (
						<p>You will need an invite to come back.</p>
					) : (
						<p>
							They can't open anything here from now on. If they may have an
							open invite link, cancel that too, or they can come back with it.
						</p>
					)}
				</Confirm>
			)}
		</section>
	);
}
