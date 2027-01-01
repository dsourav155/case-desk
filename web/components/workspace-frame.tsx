"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
	createContext,
	type ReactNode,
	useCallback,
	useContext,
	useEffect,
	useRef,
	useState,
} from "react";
import { ProblemNote } from "@/components/problem-note";
import { Scene } from "@/components/scene";
import { Shell, Split } from "@/components/shell";
import { useSlow, WAKING } from "@/components/slow";
import { type Answer, asked, withEvent } from "@/lib/answer";
import {
	ask as askApi,
	type Mode,
	type SearchResults,
	searchPassages,
	type Workspace,
	workspacesGetOne,
} from "@/lib/api";
import { documentsPath, settingsPath, workspacePath } from "@/lib/links";
import { type Problem, problemOf } from "@/lib/problem";

type Shown =
	| { kind: "searching" }
	| { kind: "failed"; question: string; problem: Problem }
	| { kind: "passages"; question: string; results: SearchResults }
	| { kind: "answer"; answer: Answer };

interface Desk {
	workspace: Workspace;
	setWorkspace: (workspace: Workspace) => void;
	question: string;
	setQuestion: (question: string) => void;
	/** How the next question is looked up. */
	mode: Mode;
	setMode: (mode: Mode) => void;
	shown: Shown | undefined;
	search: (question: string) => Promise<void>;
	ask: (question: string, mode: Mode) => Promise<void>;
	/** Clears the last answer, which may quote something that was just deleted. */
	forget: () => void;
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
	const [mode, setMode] = useState<Mode>("documents");
	const [shown, setShown] = useState<Shown>();
	const running = useRef<AbortController>(undefined);

	const open = useCallback(async () => {
		setWorkspace(undefined);
		const { data, error, response } = await workspacesGetOne({
			path: { workspace_id: id },
		});
		setWorkspace(data?.data ?? { problem: problemOf(error, response) });
	}, [id]);
	useEffect(() => {
		open();
		return () => running.current?.abort();
	}, [open]);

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
				? { kind: "passages", question, results: data.data }
				: { kind: "failed", question, problem: problemOf(error, response) },
		);
	}

	async function ask(question: string, mode: Mode) {
		const signal = begin();
		let answer = asked(question, mode);
		setShown({ kind: "answer", answer });
		for await (const event of askApi(id, question, signal, mode)) {
			if (signal.aborted) return;
			answer = withEvent(answer, event);
			setShown({ kind: "answer", answer });
		}
	}

	function forget() {
		running.current?.abort();
		setShown(undefined);
	}

	const opened = workspace && !("problem" in workspace) ? workspace : undefined;
	return (
		<Shell bar={<Bar workspace={opened} opening={!workspace} />}>
			{!workspace ? (
				<Opening />
			) : "problem" in workspace ? (
				<div className="flex flex-col gap-8 p-5 pt-7">
					<h1 className="title">This case didn't open</h1>
					<ProblemNote problem={workspace.problem} onRetry={open} />
				</div>
			) : (
				<DeskContext
					value={{
						workspace,
						setWorkspace,
						question,
						setQuestion,
						mode,
						setMode,
						shown,
						search,
						ask,
						forget,
					}}
				>
					{children}
				</DeskContext>
			)}
		</Shell>
	);
}

function Opening() {
	const slow = useSlow();
	return (
		<div role="status" className="flex flex-1 flex-col">
			{slow ? (
				<Split picture={<Scene name="sleep" />}>
					<h1 className="title flex-1 p-5 pt-7 pb-12">Opening the case…</h1>
					<p className="p-5 text-lg">{WAKING}</p>
				</Split>
			) : (
				<p className="p-5">Opening the case…</p>
			)}
		</div>
	);
}

/** The workspace's name and its pages. On a small screen the pages get a line of their own. */
function Bar({
	workspace,
	opening,
}: {
	workspace: Workspace | undefined;
	opening: boolean;
}) {
	const here = usePathname();
	const pages = workspace
		? [
				{ href: workspacePath(workspace.id), name: "Ask" },
				{ href: documentsPath(workspace.id), name: "Documents" },
				...(workspace.role === "owner"
					? [{ href: settingsPath(workspace.id), name: "Settings" }]
					: []),
			]
		: [];
	return (
		<>
			{/* Keeps the place of the two lines below, so that nothing jumps when they come. */}
			{opening && (
				<div className="rule-t order-last h-[calc(6.5rem+1.5px)] w-full md:hidden" />
			)}
			{workspace && (
				<h1 className="cell wrap-anywhere min-w-0 max-w-full max-md:order-last max-md:w-full max-md:rule-t md:mr-auto md:rule-l">
					{workspace.name}
				</h1>
			)}
			<Link href="/" className="cell rule-l md:order-last">
				All cases
			</Link>
			{workspace && (
				<nav
					aria-label="Case"
					className="flex max-md:order-last max-md:w-full max-md:rule-t"
				>
					{pages.map(({ href, name }) => (
						<Link
							key={name}
							href={href}
							aria-current={here === href ? "page" : undefined}
							className="cell justify-center max-md:flex-1 max-md:[&+a]:rule-l md:rule-l aria-[current=page]:bg-ink aria-[current=page]:text-page"
						>
							{name}
						</Link>
					))}
				</nav>
			)}
		</>
	);
}
