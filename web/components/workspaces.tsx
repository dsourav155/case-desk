"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { NewCase } from "@/components/new-case";
import { ProblemNote } from "@/components/problem-note";
import { Slow } from "@/components/slow";
import { type Workspace, workspacesListMine } from "@/lib/api";
import { workspacePath } from "@/lib/links";

export function Workspaces({
	canMake = false,
}: {
	/** With an account: visitors can't have a case of their own. */
	canMake?: boolean;
}) {
	const [found, setFound] = useState<Workspace[] | "loading" | "failed">(
		"loading",
	);
	const load = useCallback(async () => {
		setFound("loading");
		const { data } = await workspacesListMine();
		setFound(data?.data ?? "failed");
	}, []);
	useEffect(() => {
		load();
	}, [load]);

	if (found === "loading")
		return (
			<p role="status" className="px-5">
				Loading your cases…
				<Slow />
			</p>
		);
	if (found === "failed")
		return (
			<div className="px-5 pb-5">
				<ProblemNote
					problem={{ message: "Your cases can't be loaded right now." }}
					onRetry={load}
				/>
			</div>
		);
	const hasOwn = found.some((it) => it.role === "owner" && !it.is_sample);
	const newCase = canMake && !hasOwn && <NewCase />;
	if (found.length === 0)
		return (
			<>
				<p className="px-5 pb-5">There are no cases for you yet.</p>
				{newCase}
			</>
		);
	return (
		<>
			<ul className="rule-b">
				{found.map(({ id, name, is_sample, role }) => (
					<li key={id} className="rule-t relative">
						<Link
							href={workspacePath(id)}
							className="go peer wrap-anywhere block pr-28"
						>
							{name}
						</Link>
						<span className="pointer-events-none absolute top-5 right-5 font-medium leading-9 peer-hover:text-page">
							{is_sample ? "sample" : role}
						</span>
					</li>
				))}
			</ul>
			{newCase}
		</>
	);
}
