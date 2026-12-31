"use client";

import { Scene } from "@/components/scene";
import { Shell, Split } from "@/components/shell";

/** In place of a page that broke. The reason isn't shown, because it may hold anything. */
export default function ErrorPage({
	retry,
}: {
	error: unknown;
	retry: () => void;
}) {
	return (
		<Shell>
			<title>Something went wrong · case-desk</title>
			<Split picture={<Scene name="sleep" />}>
				<h1 className="title p-5 pt-7 pb-12">Something went wrong</h1>
				<p className="mt-auto p-5 text-lg" role="alert">
					This is our mistake, not yours. Trying again often helps.
				</p>
				<button
					type="button"
					onClick={() => retry()}
					className="go rule-t! flex cursor-pointer"
				>
					Try again
				</button>
			</Split>
		</Shell>
	);
}
