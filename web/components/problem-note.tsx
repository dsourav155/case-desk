import { Button } from "@openuidev/react-ui/Button";
import Link from "next/link";
import type { Problem } from "@/lib/problem";

/** Where the same request may work later. No code means that there was no contact. */
const PASSING: Problem["code"][] = [
	undefined,
	"RATE_LIMITED",
	"MODEL_ERROR",
	"MODEL_BUSY",
	"UNAVAILABLE",
	"INTERNAL_ERROR",
];

export function ProblemNote({
	problem,
	onRetry,
}: {
	problem: Problem;
	/** Offered only where it can help. */
	onRetry?: () => void;
}) {
	return (
		<div className="flex flex-col items-start gap-3">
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
			{onRetry && PASSING.includes(problem.code) && (
				<Button
					variant="secondary"
					onClick={(event) => {
						// The button goes away, and the focus shouldn't go with it.
						event.currentTarget.closest("main")?.focus({ preventScroll: true });
						onRetry();
					}}
				>
					Try again
				</Button>
			)}
		</div>
	);
}
