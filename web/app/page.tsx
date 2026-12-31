import { Card } from "@openuidev/react-ui/Card";
import { ApiStatus } from "@/components/api-status";

export default function Home() {
	return (
		<Card variant="sunk" width="full">
			<h1 className="font-semibold text-3xl">case-desk</h1>
			<p className="text-muted">
				Ask questions about your documents. Every sentence of the answer links
				to the quote it comes from.
			</p>
			<ApiStatus />
		</Card>
	);
}
