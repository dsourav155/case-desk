"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ProblemNote } from "@/components/problem-note";
import { Slow } from "@/components/slow";
import { type Workspace, workspacesListMine } from "@/lib/api";
import { workspacePath } from "@/lib/links";

export function Workspaces() {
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
				Loading your workspaces…
				<Slow />
			</p>
		);
	if (found === "failed")
		return (
			<div className="px-5 pb-5">
				<ProblemNote
					problem={{ message: "Your workspaces can't be loaded right now." }}
					onRetry={load}
				/>
			</div>
		);
	if (found.length === 0)
		return <p className="px-5">There are no workspaces for you yet.</p>;
	return (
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
	);
}
