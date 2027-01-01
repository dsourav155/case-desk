"use client";

import { useState } from "react";
import { Activity } from "@/components/activity";
import { Invites } from "@/components/invites";
import { People } from "@/components/people";
import { Retention } from "@/components/retention";
import { UsageSection } from "@/components/usage";
import { useDesk } from "@/components/workspace-frame";

/** For owners. The API refuses everyone else, whatever this screen shows. */
export function WorkspaceSettings({ me }: { me: string | undefined }) {
	const { workspace } = useDesk();
	const [changes, setChanges] = useState(0);
	const onChange = () => setChanges((count) => count + 1);
	if (workspace.role !== "owner")
		return <p className="p-5">Only owners can see the settings.</p>;
	return (
		<>
			<UsageSection />
			<Retention onChange={onChange} />
			<People me={me} onChange={onChange} />
			<Invites onChange={onChange} />
			{/* Starts afresh after a change, because that is in the log too. */}
			<Activity key={changes} me={me} />
		</>
	);
}
