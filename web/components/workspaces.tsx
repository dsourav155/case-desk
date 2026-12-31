"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { type Workspace, workspacesListMine } from "@/lib/api";
import { workspacePath } from "@/lib/links";

export function Workspaces() {
	const [found, setFound] = useState<Workspace[] | "loading" | "failed">(
		"loading",
	);
	useEffect(() => {
		workspacesListMine().then(({ data }) => setFound(data?.data ?? "failed"));
	}, []);

	if (found === "loading") return <p role="status">Loading your workspaces…</p>;
	if (found === "failed")
		return <p role="alert">Your workspaces can't be loaded right now.</p>;
	if (found.length === 0) return <p>There are no workspaces for you yet.</p>;
	return (
		<ul className="flex flex-col gap-2">
			{found.map(({ id, name, is_sample, role }) => (
				<li key={id} className="flex justify-between gap-4">
					<Link href={workspacePath(id)} className="underline">
						{name}
					</Link>
					<span className="text-muted">{is_sample ? "sample" : role}</span>
				</li>
			))}
		</ul>
	);
}
