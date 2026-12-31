import type { Metadata } from "next";
import { WorkspaceFrame } from "@/components/workspace-frame";

export const metadata: Metadata = {
	title: { default: "Search", template: "%s · case-desk" },
};

export default async function Layout({
	params,
	children,
}: LayoutProps<"/w/[id]">) {
	const { id } = await params;
	return (
		<WorkspaceFrame key={id} id={id}>
			{children}
		</WorkspaceFrame>
	);
}
