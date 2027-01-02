import { ApiStatus } from "@/components/api-status";
import { Example } from "@/components/example";
import { Folder } from "@/components/folder";
import { Shell, Split } from "@/components/shell";
import { SignIn } from "@/components/sign-in";
import { SignOut } from "@/components/sign-out";
import { Workspaces } from "@/components/workspaces";
import { getAuth } from "@/lib/auth";
import { CODE } from "@/lib/links";
import { currentUser } from "@/lib/user";

export default async function Home({ searchParams }: PageProps<"/">) {
	const auth = getAuth();
	const user = await currentUser();
	const github = auth.options.socialProviders.github !== undefined;
	const visitor = user?.isAnonymous;
	return (
		<Shell>
			<Split picture={<Folder />} more={!user}>
				{user ? (
					<>
						<h1 className="title p-5 pt-7 pb-12">Your cases</h1>
						<Workspaces canMake={!visitor} />
						<div className="rule-t mt-auto flex flex-col items-start gap-3 p-5">
							<p className="wrap-anywhere">
								{visitor ? "You are a visitor." : `Signed in as ${user.name}.`}
								{visitor &&
									github &&
									" To use your own documents, sign out, then sign in with GitHub."}
							</p>
							{!visitor && (
								<p className="wrap-anywhere text-muted text-sm">
									Your user id: {user.id}
								</p>
							)}
							<SignOut />
						</div>
					</>
				) : (
					<>
						<div className="flex flex-1 flex-col justify-between gap-10 p-5 pt-7 pb-8">
							<h1 className="title text-balance">
								No claim without its{" "}
								<span className="-ml-[0.12em] mt-[0.14em] block w-fit bg-marked px-[0.12em] pt-[0.06em] pb-[0.14em]">
									evidence.
								</span>
							</h1>
							<p className="max-w-md text-xl leading-snug">
								Ask about your documents. Each sentence of the answer comes with
								the exact quote behind it, on the page it came from.
							</p>
						</div>
						<SignIn
							github={github}
							failed={(await searchParams).error !== undefined}
						/>
					</>
				)}
				<ApiStatus>
					{user ? (
						<a
							href={CODE}
							target="_blank"
							rel="noopener noreferrer"
							className="underline"
						>
							See how it's built (GitHub, new tab)
						</a>
					) : (
						"The sample case is three public crash reports. No account needed."
					)}
				</ApiStatus>
			</Split>
			{!user && <Example />}
		</Shell>
	);
}
