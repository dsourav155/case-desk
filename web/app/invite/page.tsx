import type { Metadata } from "next";
import { Join } from "@/components/join";
import { getAuth } from "@/lib/auth";
import { currentUser } from "@/lib/user";

export const metadata: Metadata = { title: "Join a workspace" };

export default async function InvitePage() {
	const user = await currentUser();
	return (
		<div className="flex flex-col gap-4">
			<h1 className="font-semibold text-3xl">Join a workspace</h1>
			<Join
				signedIn={user !== undefined && !user.isAnonymous}
				github={getAuth().options.socialProviders.github !== undefined}
			/>
		</div>
	);
}
