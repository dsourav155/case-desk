import Link from "next/link";
import type { Problem } from "@/lib/problem";

export function ProblemNote({ problem }: { problem: Problem }) {
	return (
		<p role="alert">
			{problem.message}
			{problem.code === "UNAUTHENTICATED" && (
				<>
					{" "}
					<Link href="/" className="underline">
						Sign in
					</Link>
				</>
			)}
		</p>
	);
}
