"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
	createContext,
	type ReactNode,
	useContext,
	useEffect,
	useRef,
	useState,
} from "react";
import { ProblemNote } from "@/components/problem-note";
import { Shell } from "@/components/shell";
import { type Answer, asked, withEvent } from "@/lib/answer";
import {
	ask as askApi,
	type SearchResults,
	searchPassages,
	type Workspace,
	workspacesGetOne,
} from "@/lib/api";
import { documentsPath, settingsPath, workspacePath } from "@/lib/links";
import { type Problem, problemOf } from "@/lib/problem";

type Shown =
	| { kind: "searching" }
	| { kind: "failed"; problem: Problem }
	| { kind: "passages"; results: SearchResults }
	| { kind: "answer"; answer: Answer };

interface Desk {
	workspace: Workspace;
	setWorkspace: (workspace: Workspace) => void;
	question: string;
	setQuestion: (question: string) => void;
	shown: Shown | undefined;
	search: (question: string) => Promise<void>;
	ask: (question: string) => Promise<void>;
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

	function forget() {
		running.current?.abort();
		setShown(undefined);
	}

	const opened = workspace && !("problem" in workspace) ? workspace : undefined;
	return (
		<Shell bar={<Bar workspace={opened} />}>
			{!workspace ? (
				<p role="status" className="p-5">
					Opening the workspace…
				</p>
			) : "problem" in workspace ? (
				<div className="p-5">
					<ProblemNote problem={workspace.problem} />
				</div>
			) : (
				<DeskContext
					value={{
						workspace,
						setWorkspace,
						question,
						setQuestion,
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

/** The workspace's name and its pages. On a small screen the pages get a line of their own. */
function Bar({ workspace }: { workspace: Workspace | undefined }) {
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
			{workspace && (
				<h1 className="cell wrap-anywhere min-w-0 max-w-full max-md:order-last max-md:w-full max-md:rule-t md:mr-auto md:rule-l">
					{workspace.name}
				</h1>
			)}
			<Link href="/" className="cell rule-l md:order-last">
				All workspaces
			</Link>
			{workspace && (
				<nav
					aria-label="Workspace"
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
