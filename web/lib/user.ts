import { headers } from "next/headers";
import { getAuth } from "@/lib/auth";

/** Who is signed in, for pages made on the server. */
export async function currentUser() {
	const session = await getAuth().api.getSession({
		headers: await headers(),
		query: { disableRefresh: true }, // a page can't set the renewed cookie
	});
	return session?.user;
}
