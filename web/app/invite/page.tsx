import type { Metadata } from "next";
import { Join } from "@/components/join";
import { Scene } from "@/components/scene";
import { Shell, Split } from "@/components/shell";
import { getAuth } from "@/lib/auth";
import { currentUser } from "@/lib/user";

export const metadata: Metadata = { title: "Join a workspace" };

export default async function InvitePage() {
	const user = await currentUser();
	return (
		<Shell>
			<Split picture={<Scene name="read" />}>
				<h1 className="title p-5 pt-7 pb-12">Join a workspace</h1>
				<div className="mt-auto flex flex-col gap-4 p-5 text-lg">
					<Join
						signedIn={user !== undefined && !user.isAnonymous}
						github={getAuth().options.socialProviders.github !== undefined}
					/>
				</div>
			</Split>
		</Shell>
	);
}
