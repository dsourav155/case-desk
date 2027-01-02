import {
	api,
	expect,
	mistakes,
	signIn,
	signInAsOwner,
	test,
	upload,
	uploadWhenFree,
	whenFree,
} from "./place";

test("an owner uploads a file, asks about it, and deletes it", async ({
	page,
	place,
}) => {
	await signInAsOwner(page, place);
	await uploadWhenFree(page, place);
	await page.goto(`/w/${place.private}`);
	await page.getByRole("link", { name: "Documents" }).click();
	const quote = "rudder cable was worn";
	const line = { c: [{ id: "S1", q: quote }], s: "The rudder cable was worn." };
	await page.getByLabel("File").setInputFiles({
		name: "Bericht Übung.txt",
		mimeType: "text/plain",
		buffer: Buffer.from(`The ${quote}.\nSAY ${JSON.stringify(line)}`),
	});
	await page.getByRole("button", { name: "Upload" }).click();
	await expect(
		page.getByText("Bericht Übung.txt can be searched now."),
	).toBeVisible();

	await page.getByRole("link", { name: "Ask", exact: true }).click();
	await page.getByRole("searchbox").fill("What about the rudder cable?");
	await page.getByRole("searchbox").press("Enter");
	const sentence = page.getByText(line.s, { exact: true });
	await expect(sentence).toBeVisible();

	await page.getByRole("link", { name: "Documents" }).click();
	const button = page.getByRole("button", { name: "Delete Bericht Übung.txt" });
	await button.click();
	const dialog = page.getByRole("dialog");
	await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
	await page.keyboard.press("Escape");
	await expect(button).toBeFocused();
	await button.click();
	await dialog.getByRole("button", { name: "Delete" }).click();
	await expect(page.getByText("Bericht Übung.txt was deleted.")).toBeVisible();
	await page.getByRole("link", { name: "Ask", exact: true }).click();
	await expect(sentence).toHaveCount(0);
});

test("the browser itself refuses a web address that isn't https", async ({
	page,
	place,
}) => {
	await signInAsOwner(page, place);
	await page.goto(`/w/${place.private}/documents`);
	let sent = 0;
	page.on("request", (it) => {
		if (it.method() === "POST" && it.url().endsWith("/documents")) sent++;
	});
	await page.getByLabel("File").setInputFiles({
		name: "a.txt",
		mimeType: "text/plain",
		buffer: Buffer.from("some words"),
	});
	const box = page.getByLabel(/Web address/);
	await box.fill("http://example.org/a.pdf");
	await page.getByRole("button", { name: "Upload" }).click();
	expect(await box.evaluate((it: HTMLInputElement) => it.validity.valid)).toBe(
		false,
	);
	expect(sent).toBe(0);
});

test("an invite lets one person in as a viewer, and removing them works at once", async ({
	page,
	place,
	browser,
	complaints,
}) => {
	await signInAsOwner(page, place);
	await page.goto(`/w/${place.private}/settings`);
	await page.getByRole("button", { name: "Make an invite link" }).click();
	const link = await page.getByLabel("Invite link").inputValue();
	const secret = new URL(link).hash.slice(1);
	expect(secret.length).toBeGreaterThan(40);

	const other = await browser.newContext({ baseURL: place.address });
	const guest = await other.newPage();
	const addresses: string[] = [];
	guest.on("request", (it) => addresses.push(it.url()));
	await guest.goto(link);
	await expect(
		guest.getByRole("button", { name: "Sign in with GitHub" }),
	).toBeVisible();
	const id = await signIn(guest, place);
	await guest.goto("/invite"); // where GitHub sends people back to
	await guest.getByRole("button", { name: "Join" }).click();
	await expect(
		guest.getByRole("heading", { name: "Private case" }),
	).toBeVisible();
	// Playwright leaves the part after the # in the first address, a server never gets it.
	expect(addresses.filter((it) => it.split("#")[0]?.includes(secret))).toEqual(
		[],
	);

	// A viewer: no controls, and the API refuses whatever the screen shows.
	await expect(guest.getByRole("link", { name: "Settings" })).toHaveCount(0);
	await guest.goto(`/w/${place.private}/settings`);
	await expect(
		guest.getByText("Only owners can see the settings."),
	).toBeVisible();
	for (const [method, path] of [
		["GET", "/members"],
		["GET", "/audit"],
		["GET", "/usage"],
		["POST", "/invites"],
		["DELETE", `/members/${id}`],
	] as const)
		expect((await api(guest, place, method, path)).status()).toBe(403);

	await page.reload();
	await page.getByRole("button", { name: `Remove ${id}` }).click();
	await page
		.getByRole("dialog")
		.getByRole("button", { name: "Remove" })
		.click();
	await expect(page.getByText("You removed a member").first()).toBeVisible();
	expect((await api(guest, place, "GET")).status()).toBe(404);
	await other.close();
	expect(complaints).toEqual([]);
});

test("fewer days ask first, and the new number stays", async ({
	page,
	place,
}) => {
	await signInAsOwner(page, place);
	await page.goto(`/w/${place.private}/settings`);
	const box = page.getByLabel("Days to keep saved answers");
	await box.fill("0");
	await page.getByRole("button", { name: "Save" }).click();
	await expect(page.getByRole("dialog")).toHaveCount(0); // 0 is no number of days
	await box.fill("29");
	await page.getByRole("button", { name: "Save" }).click();
	await page.getByRole("button", { name: "Keep them for less time" }).click();
	await expect(page.getByText("Saved.")).toBeVisible();
	await page.reload();
	await expect(box).toHaveValue("29");
	await box.fill("30");
	await page.getByRole("button", { name: "Save" }).click();
	await expect(page.getByText("Saved.")).toBeVisible();
});

test("the owner sees what an answer used, and that it cost nothing", async ({
	page,
	place,
}) => {
	await signInAsOwner(page, place);
	await upload(
		page,
		place,
		"pump.txt",
		`The fuel pump had stopped.
SAY ${JSON.stringify({ c: [{ id: "S1", q: "fuel pump had stopped" }], s: "The fuel pump had stopped." })}`,
	);
	await page.goto(`/w/${place.private}`);
	const box = page.getByRole("searchbox");
	await box.fill("Which pump had stopped?");
	await box.press("Enter");
	await expect(
		page.getByText("The fuel pump had stopped.").first(),
	).toBeVisible();
	await page.getByRole("link", { name: "Settings" }).click();
	const usage = page
		.locator("section")
		.filter({ has: page.getByRole("heading", { name: "Usage and cost" }) });
	const beside = (name: string) =>
		usage.locator("div", { has: page.getByText(name, { exact: true }) }).last();
	await expect(beside("Actually spent")).toContainText("$0");
	await expect(beside("New answers")).toContainText(/[1-9]/);
	await expect(beside("First sentence")).toContainText(/half within \d\.\d s/);
	await expect(beside("Today")).toContainText(/[1-9]\d* of 2,000 units/);
});

test("someone new makes a case and uploads to it, and can't make another", async ({
	page,
	place,
}) => {
	await signIn(page, place);
	await page.goto("/");
	await page.getByLabel("Name of your case").fill("Ann's case");
	expect(await mistakes(page, "new case")).toEqual([]);
	await page.getByRole("button", { name: "Make a case" }).click();
	await expect(page.getByRole("heading", { name: "Ann's case" })).toBeVisible();
	const documents = "**/v1/workspaces/*/documents";
	await page.route(documents, async (route) => {
		if (route.request().method() !== "POST") return route.continue();
		await route.fulfill({ response: await whenFree(() => route.fetch()) });
	});
	await page.getByLabel("File").setInputFiles({
		name: "valve.txt",
		mimeType: "text/plain",
		buffer: Buffer.from("The valve was open."),
	});
	await page.getByRole("button", { name: "Upload" }).click();
	await expect(page.getByText("valve.txt can be searched now.")).toBeVisible();

	await page.goto("/");
	await expect(page.getByRole("link", { name: "Ann's case" })).toBeVisible();
	await expect(page.getByRole("button", { name: "Make a case" })).toHaveCount(
		0,
	);
});

test("the form for a new case fits a small screen", async ({ page, place }) => {
	await signIn(page, place);
	await page.setViewportSize({ width: 320, height: 700 });
	await page.goto("/");
	await page.getByLabel("Name of your case").waitFor();
	expect(
		await page.evaluate(() => document.documentElement.scrollWidth),
	).toBeLessThanOrEqual(320);
});
