import { Card } from "@openuidev/react-ui/Card";
import { headers } from "next/headers";
import { ApiStatus } from "@/components/api-status";
import { SignIn } from "@/components/sign-in";
import { SignOut } from "@/components/sign-out";
import { Workspaces } from "@/components/workspaces";
import { getAuth } from "@/lib/auth";

export default async function Home({ searchParams }: PageProps<"/">) {
	const auth = getAuth();
	const session = await auth.api.getSession({
		headers: await headers(),
		query: { disableRefresh: true }, // a page can't set the renewed cookie
	});
	const visitor = session?.user.isAnonymous;
	return (
		<Card variant="sunk" width="full">
			<h1 className="font-semibold text-3xl">case-desk</h1>
			<p className="text-muted">
				Ask questions about your documents. Every sentence of the answer links
				to the quote it comes from.
			</p>
			{session ? (
				<>
					<h2 className="font-semibold text-xl">Your workspaces</h2>
					<Workspaces />
					<div className="flex flex-wrap items-center gap-3 text-muted text-sm">
						<span>
							{visitor
								? "You are a visitor."
								: `Signed in as ${session.user.name}.`}
						</span>
						<SignOut />
					</div>
					{!visitor && (
						<p className="text-muted text-sm">
							Your user id: {session.user.id}
						</p>
					)}
				</>
			) : (
				<SignIn
					github={auth.options.socialProviders.github !== undefined}
					failed={(await searchParams).error !== undefined}
				/>
			)}
			<ApiStatus />
		</Card>
	);
}
