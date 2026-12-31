import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, signInAsOwner, test, upload } from "./place";

const QUOTE = "engine oil pressure dropped to 9 psi";
// The stand-in model repeats what the document tells it to say. The second line's quote is in
// no document (here it has a letter in code), so that sentence must never be seen.
const say = (quote: string, sentence: string) =>
	`SAY ${JSON.stringify({ c: [{ id: "S1", q: quote }], s: sentence })}`;
const DOCUMENT = `The left ${QUOTE} at 14:32.
${say(QUOTE, "The oil pressure fell to 9 psi.")}
${say("the pilot was asleep", "The pilot slept.").replace("pilot was", "p\\u0069lot was")}`;

test("from a document to a cited answer to the highlighted source, by keyboard", async ({
	page,
	place,
}) => {
	await signInAsOwner(page, place);
	await upload(page, place, "report.txt", DOCUMENT);
	await page.goto("/");
	await page.getByRole("link", { name: "Private case" }).press("Enter");
	const box = page.getByRole("searchbox");
	await box.fill("What happened to the oil pressure?");
	await box.press("Enter");

	await expect(
		page.getByText("The oil pressure fell to 9 psi.", { exact: true }),
	).toBeVisible();
	await expect(page.getByText(/word for word/)).toBeVisible();
	await expect(page.getByText("The pilot slept.", { exact: true })).toHaveCount(
		0,
	);

	const chip = page.getByRole("button", { name: "Source: report.txt, page 1" });
	await chip.press("Enter");
	const panel = page.getByRole("dialog");
	await expect(panel.locator("mark")).toHaveText(QUOTE);
	await expect(panel.locator("mark")).toBeInViewport();
	expect(
		await panel.evaluate((it) => it.contains(document.activeElement)),
	).toBe(true);
	await page.keyboard.press("Escape");
	await expect(panel).toHaveCount(0);
	await expect(chip).toBeFocused();
	expect(page.url()).not.toContain("oil");
});

test("a dropped connection can be tried again", async ({
	page,
	place,
	complaints,
}) => {
	await signInAsOwner(page, place);
	await upload(page, place, "report.txt", DOCUMENT);
	await page.goto(`/w/${place.private}`);
	await page.route("**/answers", (route) => route.abort("connectionreset"));
	await page.getByRole("searchbox").fill("Which pressure dropped?");
	await page.getByRole("button", { name: "Ask" }).click();
	await expect(page.getByText(/connection was lost/)).toBeVisible();
	expect(complaints.splice(0)).toEqual([
		expect.stringContaining("ERR_CONNECTION_RESET"),
	]);

	await page.unroute("**/answers");
	await page.getByRole("button", { name: "Try again" }).click();
	await expect(
		page.getByText("The oil pressure fell to 9 psi.", { exact: true }),
	).toBeVisible();
	await expect(page.getByText(/connection was lost/)).toHaveCount(0);
});

test("a visitor asks a ready question about the sample", async ({ page }) => {
	await page.goto("/");
	await page.getByRole("button", { name: "Try the sample case" }).click();
	await page.getByRole("button", { name: /Colgan Air crash/ }).click();
	// This sample has no documents.
	await expect(page.getByText(/no answer in the documents/)).toBeVisible();

	// Back at the start, there is still a way in.
	await page.goBack();
	await page
		.getByRole("button", { name: "Try the sample case" })
		.or(page.getByRole("link", { name: "Sample case" }))
		.click();
	await expect(page.getByRole("heading", { name: /^Ask about/ })).toBeVisible();
});

test("a connection that drops halfway keeps what was checked", async ({
	page,
	place,
}) => {
	await signInAsOwner(page, place);
	await page.goto(`/w/${place.private}`);
	// The browser gets the start of a real stream, and then it just ends.
	const start = readFileSync(
		join(import.meta.dirname, "../../api/tests/fixtures/answers/answered.txt"),
		"utf8",
	).split("\n\n");
	await page.route("**/answers", (route) =>
		route.fulfill({
			headers: {
				"access-control-allow-origin": place.address,
				"content-type": "text/event-stream",
			},
			body: `${start.slice(0, 4).join("\n\n")}\n\n`,
		}),
	);
	await page.getByRole("searchbox").fill("What fell?");
	await page.getByRole("button", { name: "Ask" }).click();
	await expect(page.getByText("The oil pressure fell to 9.")).toBeVisible();
	await expect(page.getByText(/connection was lost/)).toBeVisible();
	await expect(page.getByText(/isn't complete/)).toBeVisible();
});

test("on a small screen the source can always be closed", async ({
	page,
	place,
}) => {
	await signInAsOwner(page, place);
	await upload(page, place, "report.txt", DOCUMENT);
	await page.setViewportSize({ width: 375, height: 300 });
	await page.goto(`/w/${place.private}`);
	await page.getByRole("searchbox").fill("What about the oil pressure?");
	await page.getByRole("button", { name: "Ask" }).click();
	await page.getByRole("button", { name: /^Source/ }).click();
	const panel = page.getByRole("dialog");
	await expect(panel.locator("mark")).toBeInViewport();
	await expect(panel.getByRole("button", { name: "Close" })).toBeInViewport({
		ratio: 1,
	});
	await panel.getByRole("button", { name: "Close" }).click();
	await expect(panel).toHaveCount(0);
});
