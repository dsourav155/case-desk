"use client";

import Link from "next/link";
import {
	createContext,
	type ReactNode,
	useCallback,
	useContext,
	useEffect,
	useMemo,
	useRef,
	useState,
} from "react";
import { ProblemNote } from "@/components/problem-note";
import {
	type SearchResults,
	searchPassages,
	type Workspace,
	workspacesGetOne,
} from "@/lib/api";
import { type Problem, problemOf } from "@/lib/problem";

type Found = SearchResults | { problem: Problem } | "searching" | undefined;

interface Desk {
	workspace: string;
	question: string;
	setQuestion: (question: string) => void;
	found: Found;
	search: (question: string) => Promise<void>;
}

const DeskContext = createContext<Desk | undefined>(undefined);

export function useDesk(): Desk {
	const desk = useContext(DeskContext);
	if (!desk) throw new Error("only inside a WorkspaceFrame");
	return desk;
}

/**
 * Around every page of one workspace. It stays while you move between those pages, so the last
 * search is still there when you come back. It is kept in memory only, never in an address.
 */
export function WorkspaceFrame({
	id,
	children,
}: {
	id: string;
	children: ReactNode;
}) {
	const [workspace, setWorkspace] = useState<
		Workspace | { problem: Problem }
	>();
	const [question, setQuestion] = useState("");
	const [found, setFound] = useState<Found>();
	const latest = useRef(0);

	useEffect(() => {
		workspacesGetOne({ path: { workspace_id: id } }).then(({ data, error }) =>
			setWorkspace(data?.data ?? { problem: problemOf(error) }),
		);
	}, [id]);

	const search = useCallback(
		async (question: string) => {
			latest.current += 1;
			const mine = latest.current;
			setFound("searching");
			const { data, error } = await searchPassages({
				path: { workspace_id: id },
				body: { question },
			});
			if (mine !== latest.current) return; // a newer search has replaced this one
			setFound(data?.data ?? { problem: problemOf(error) });
		},
		[id],
	);
	const desk = useMemo(
		() => ({ workspace: id, question, setQuestion, found, search }),
		[id, question, found, search],
	);

	return (
		<div className="flex flex-col gap-6">
			<Link href="/" className="text-muted text-sm underline">
				All workspaces
			</Link>
			{!workspace ? (
				<p role="status">Opening the workspace…</p>
			) : "problem" in workspace ? (
				<ProblemNote problem={workspace.problem} />
			) : (
				<DeskContext value={desk}>
					<h1 className="font-semibold text-3xl">{workspace.name}</h1>
					{children}
				</DeskContext>
			)}
		</div>
	);
}
