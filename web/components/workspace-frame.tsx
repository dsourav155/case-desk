"use client";

import Link from "next/link";
import {
	createContext,
	type ReactNode,
	useContext,
	useEffect,
	useRef,
	useState,
} from "react";
import { ProblemNote } from "@/components/problem-note";
import { type Answer, asked, withEvent } from "@/lib/answer";
import {
	ask as askApi,
	type SearchResults,
	searchPassages,
	type Workspace,
	workspacesGetOne,
} from "@/lib/api";
import { type Problem, problemOf } from "@/lib/problem";

type Shown =
	| { kind: "searching" }
	| { kind: "failed"; problem: Problem }
	| { kind: "passages"; results: SearchResults }
	| { kind: "answer"; answer: Answer };

interface Desk {
	workspace: Workspace;
	question: string;
	setQuestion: (question: string) => void;
	shown: Shown | undefined;
	search: (question: string) => Promise<void>;
	ask: (question: string) => Promise<void>;
}

const DeskContext = createContext<Desk | undefined>(undefined);

export function useDesk(): Desk {
	const desk = useContext(DeskContext);
	if (!desk) throw new Error("only inside a WorkspaceFrame");
	return desk;
}

/**
 * Around every page of one workspace. It stays while you move between those pages, so the last
 * answer is still there when you come back. It is kept in memory only, never in an address.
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
	const [shown, setShown] = useState<Shown>();
	const running = useRef<AbortController>(undefined);

	useEffect(() => {
		workspacesGetOne({ path: { workspace_id: id } }).then(
			({ data, error, response }) =>
				setWorkspace(data?.data ?? { problem: problemOf(error, response) }),
		);
		return () => running.current?.abort();
	}, [id]);

	/** Stops whatever was running, because only the newest question counts. */
	function begin(): AbortSignal {
		running.current?.abort();
		running.current = new AbortController();
		return running.current.signal;
	}

	async function search(question: string) {
		const signal = begin();
		setShown({ kind: "searching" });
		const { data, error, response } = await searchPassages({
			path: { workspace_id: id },
			body: { question },
		});
		if (signal.aborted) return;
		setShown(
			data
				? { kind: "passages", results: data.data }
				: { kind: "failed", problem: problemOf(error, response) },
		);
	}

	async function ask(question: string) {
		const signal = begin();
		let answer = asked(question);
		setShown({ kind: "answer", answer });
		for await (const event of askApi(id, question, signal)) {
			if (signal.aborted) return;
			answer = withEvent(answer, event);
			setShown({ kind: "answer", answer });
		}
	}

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
				<DeskContext
					value={{ workspace, question, setQuestion, shown, search, ask }}
				>
					<h1 className="font-semibold text-3xl">{workspace.name}</h1>
					{children}
				</DeskContext>
			)}
		</div>
	);
}
