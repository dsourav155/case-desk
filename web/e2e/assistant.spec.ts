import pg from "pg";
import { expect, mistakes, signIn, test } from "./place";

const WORKSPACE = "01JZ0000000000000000000WS1";
const QUOTE = "Mechanics must replace them within 30 days";
// The stand-in model does what the question says: first a search in live news, then the answer.
const QUESTION = `CALL hub_search {"query": "fitting"} SAY ${JSON.stringify({
	c: [{ id: "S2", q: QUOTE }],
	s: "Fittings must be replaced within 30 days.",
})}`;

test("the assistant shows its steps and a live source, wide and narrow", async ({
	page,
	place,
}) => {
	const id = await signIn(page, place);
	const api = new pg.Client(place.apiDatabase);
	await api.connect();
	await api.query(
		"INSERT INTO app.workspaces (id, name, hub_enabled) VALUES ($1, 'News case', true)",
		[WORKSPACE],
	);
	await api.query(
		"INSERT INTO app.memberships (workspace_id, user_id, role) VALUES ($1, $2, 'viewer')",
		[WORKSPACE, id],
	);
	await api.end();

	await page.setViewportSize({ width: 320, height: 800 });
	await page.goto(`/w/${WORKSPACE}`);
	await page.getByRole("checkbox", { name: "Use the assistant" }).focus();
	await page.keyboard.press("Space");
	const box = page.getByRole("searchbox");
	await box.fill(QUESTION);
	await box.press("Enter");
	await expect(page.getByText(/word for word in its source/)).toBeVisible();
	await expect(
		page
			.getByRole("list", { name: "What the assistant did" })
			.getByRole("listitem"),
	).toHaveText([/^Searched the documents/, /^Searched live news/]);

	const found: string[] = [];
	for (const width of [320, 1280]) {
		await page.setViewportSize({ width, height: 800 });
		const chip = page.getByRole("button", { name: /^Source: live news/ });
		await chip.click();
		const panel = page.getByRole("dialog");
		await expect(panel.locator("mark")).toHaveText(QUOTE);
		await expect(panel.getByText(/^Live news, read /)).toBeVisible();
		await expect(panel.getByRole("link")).toHaveAttribute(
			"href",
			"https://example.com/news/1",
		);
		found.push(...(await mistakes(page, `live source at ${width}`)));
		await page.keyboard.press("Escape");
		await expect(chip).toBeFocused();
		found.push(...(await mistakes(page, `steps at ${width}`)));
		expect(
			await page.evaluate(
				() => document.documentElement.scrollWidth <= innerWidth,
			),
		).toBe(true);
	}
	expect(found).toEqual([]);
});
