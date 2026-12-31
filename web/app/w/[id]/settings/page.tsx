import type { Metadata } from "next";
import { WorkspaceSettings } from "@/components/workspace-settings";
import { currentUser } from "@/lib/user";

export const metadata: Metadata = { title: "Settings" };

export default async function SettingsPage() {
	return <WorkspaceSettings me={(await currentUser())?.id} />;
}
