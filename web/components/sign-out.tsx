"use client";

import { Button } from "@openuidev/react-ui/Button";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { signOut } from "@/lib/session";

export function SignOut() {
	const router = useRouter();
	const [failed, setFailed] = useState(false);

	async function leave() {
		if (await signOut()) router.refresh();
		else setFailed(true);
	}

	return (
		<>
			<Button variant="secondary" size="small" onClick={leave}>
				Sign out
			</Button>
			{failed && <p role="alert">Signing out didn't work. Please try again.</p>}
		</>
	);
}
