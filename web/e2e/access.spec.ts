import type { Page } from "@playwright/test";
import { api, expect, mistakes, signInAsOwner, test, upload } from "./place";

const say = (quote: string, sentence: string) =>
	`SAY ${JSON.stringify({ c: [{ id: "S1", q: quote }], s: sentence })}`;
const DOCUMENT = `The landing gear was fully down. The right engine was on fire.
${say("landing gear was fully down", "The gear was down.")}
${say("right engine was on fire", "The right engine burned.")}`;

for (const [size, width] of [
	["wide", 1280],
	["narrow", 375],
] as const)
	test(`the checker finds nothing wrong on any ${size} screen`, async ({
		page,
		place,
		complaints,
	}) => {
		test.setTimeout(60_000);
		await page.setViewportSize({ width, height: 800 });
		const found: string[] = [];
		const check = async (screen: string) =>
			found.push(...(await mistakes(page, screen)));

		await page.goto("/");
		await page.getByText(/three public crash reports/).waitFor();
		await check("start");
		await page.goto("/privacy");
		await check("privacy");
		await page.goto("/nowhere");
		await check("not found");
		complaints.splice(0); // the browser reports the 404

		await signInAsOwner(page, place);
		await upload(page, place, "gear.txt", DOCUMENT);
		await page.goto("/");
		await page.getByRole("link", { name: "Private case" }).waitFor();
		await check("workspaces");
		await page.goto("/invite");
		await page.getByText(/isn't complete/).waitFor();
		await check("invite");

		await page.goto(`/w/${place.private}`);
		const box = page.getByRole("searchbox");
		await box.waitFor();
		await check("ask");
		await box.fill("What about the landing gear?");
		await box.press("Enter");
		await page.getByText(/word for word/).waitFor();
		await check("answer");
		await page
			.getByRole("button", { name: /^Source/ })
			.first()
			.click();
		await page.locator("mark").waitFor();
		await check("source");
		await page.keyboard.press("Escape");
		await box.fill("engine");
		await page.getByRole("button", { name: "Find pages" }).click();
		await page.getByText(/best first/).waitFor();
		await check("passages");
		await page
			.getByRole("link", { name: /gear\.txt/ })
			.first()
			.click();
		await page.locator("[data-page-text]").waitFor();
		await check("page of a document");

		await page.goto(`/w/${place.private}/documents`);
		await page.getByRole("button", { name: "Delete gear.txt" }).click();
		await check("delete");
		await page.keyboard.press("Escape");
		await check("documents");
		await page.goto(`/w/${place.private}/settings`);
		await page.getByRole("button", { name: "Make an invite link" }).click();
		await page.getByLabel("Invite link").waitFor();
		await check("settings");

		await page.route("**/answers", (route) => route.abort());
		await page.goto(`/w/${place.private}`);
		await box.fill("What broke?");
		await box.press("Enter");
		await page.getByRole("alert").getByText(/lost/).waitFor();
		await check("failed answer");
		complaints.splice(0);
		expect(found).toEqual([]);
	});

/** What has the focus, by its name. */
const focused = (page: Page) =>
	page.evaluate(() => {
		const it = document.activeElement;
		return it?.getAttribute("aria-label") ?? it?.textContent ?? "";
	});

/** Presses Tab until something has the focus, as someone without a mouse does. */
async function tabTo(page: Page, name: RegExp) {
	for (let i = 0; i < 40; i++) {
		await page.keyboard.press("Tab");
		if (name.test(await focused(page))) return;
	}
	throw new Error(`Tab never got to ${name}`);
}

test("from the start to a source with only the keyboard", async ({
	page,
	place,
}) => {
	await signInAsOwner(page, place);
	await upload(page, place, "gear.txt", DOCUMENT);
	await page.goto("/");
	await page.getByRole("link", { name: "Private case" }).waitFor();
	await page.keyboard.press("Tab");
	expect(await focused(page)).toBe("Skip to the content");
	await page.keyboard.press("Enter");
	await tabTo(page, /^Private case$/);
	await page.keyboard.press("Enter");
	await page.getByRole("searchbox").waitFor();
	await expect(page).toHaveTitle("Ask · case-desk");
	for (let i = 0; i < 40; i++) {
		await page.keyboard.press("Tab");
		if (
			await page
				.getByRole("searchbox")
				.evaluate((it) => it === document.activeElement)
		)
			break;
	}
	await page.keyboard.type("Was the gear down?");
	await page.keyboard.press("Enter");
	await page.getByText(/word for word/).waitFor();
	await page.keyboard.press("Shift+Tab");
	await tabTo(page, /^Close$/);
	// The source opened by itself, so there is no place to go back to but its own button.
	await page.keyboard.press("Enter");
	await expect(page.getByRole("dialog")).toHaveCount(0);
	await expect.poll(() => focused(page)).toBe("Source: gear.txt, page 1");
	await page.keyboard.press("Enter");
	await expect(page.getByRole("dialog").locator("mark")).toBeVisible();
	// The text can be scrolled without a mouse.
	await tabTo(page, /^Text of page 1$/);
});

test("the focus stays near when what had it goes away", async ({
	page,
	place,
}) => {
	await signInAsOwner(page, place);
	await upload(page, place, "gone.txt", "Nothing to keep here.");
	await page.goto(`/w/${place.private}/documents`);
	await page.getByRole("button", { name: "Delete gone.txt" }).press("Enter");
	await page
		.getByRole("dialog")
		.getByRole("button", { name: "Delete" })
		.press("Enter");
	await expect(page.getByText("gone.txt was deleted.")).toBeVisible();
	await expect(page.getByRole("heading", { name: "Documents" })).toBeFocused();

	expect((await api(page, place, "POST", "/invites")).ok()).toBe(true);
	await page.goto(`/w/${place.private}/settings`);
	const cancel = page.getByRole("button", { name: /^Cancel the invite/ });
	await cancel.first().waitFor();
	const before = await cancel.count();
	await cancel.first().press("Enter");
	await expect(cancel).toHaveCount(before - 1);
	await expect(page.getByRole("heading", { name: "Invites" })).toBeFocused();
});

test("a ready question moves the focus to its answer", async ({ page }) => {
	await page.goto("/");
	await page.getByRole("button", { name: "Try the sample case" }).click();
	await page.getByRole("button", { name: /Colgan Air crash/ }).press("Enter");
	await expect(
		page.getByRole("heading", { name: /Colgan Air crash/ }),
	).toBeFocused();
});

test("a sleeping server is told apart from a broken one", async ({
	page,
	place,
	complaints,
}) => {
	let wake = () => {};
	const asleep = new Promise<void>((resolve) => {
		wake = resolve;
	});
	await page.route(`${place.api}/awake`, async (route) => {
		await asleep;
		await route.continue();
	});
	await page.goto("/");
	const button = page.getByRole("button", { name: "Try the sample case" });
	const before = await button.boundingBox();
	await expect(page.getByText(/Waking up the server/)).toBeVisible();
	// Nobody misses the button because the words below it changed.
	expect(await button.boundingBox()).toEqual(before);
	const folder = page.locator("main img").first();
	await expect(folder).toHaveAttribute("src", /sleep/);
	expect(await mistakes(page, "asleep")).toEqual([]);
	wake();
	await expect(page.getByText(/three public crash reports/)).toBeVisible();
	await expect(folder).toHaveAttribute("src", /hero/);
	expect(complaints).toEqual([]);
});

test("an ad blocker doesn't make the server look asleep", async ({
	page,
	place,
	complaints,
}) => {
	await page.route(`${place.api}/{health,awake}`, (route) =>
		route.abort("blockedbyclient"),
	);
	await signInAsOwner(page, place);
	await page.goto("/");
	await page.getByRole("link", { name: "Private case" }).waitFor();
	await page.waitForTimeout(4000); // longer than it waits before it says so
	await expect(page.getByText(/Waking up|can't be reached/)).toHaveCount(0);
	await expect(page.locator("main img").first()).toHaveAttribute("src", /hero/);
	complaints.splice(0); // the browser reports what was blocked
});
