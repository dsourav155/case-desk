import { expect, signInAsOwner, test, upload } from "./place";

const say = (quote: string, sentence: string) =>
	`SAY ${JSON.stringify({ c: [{ id: "S1", q: quote }], s: sentence })}`;
const DOCUMENT = `The main supply valve was open. The spare supply valve was shut.
${say("main supply valve was open", "The main supply valve was open.")}
${say("spare supply valve was shut", "The spare supply valve was shut.")}`;

test("on a wide screen the first source opens beside the answer, without taking the focus", async ({
	page,
	place,
}) => {
	await signInAsOwner(page, place);
	await upload(page, place, "valves.txt", DOCUMENT);
	await page.goto(`/w/${place.private}`);
	const box = page.getByRole("searchbox");
	await box.fill("Which valves were open?");
	await box.press("Enter");
	const panel = page.getByRole("dialog");
	await expect(panel.locator("mark")).toHaveText("main supply valve was open");
	await expect(box).toBeFocused();
	const chips = page.getByRole("button", { name: /^Source: / });
	await expect(chips).toHaveCount(2);
	await expect(chips.first()).toHaveAttribute("aria-current", "true");

	// Neither covers the other.
	const answer = await chips.first().boundingBox();
	const source = await panel.boundingBox();
	expect((answer?.x ?? 0) + (answer?.width ?? 0)).toBeLessThanOrEqual(
		source?.x ?? 0,
	);
	expect(source?.width).toBeGreaterThan(500);

	await chips.last().click();
	await expect(panel.locator("mark")).toHaveText("spare supply valve was shut");
	await expect(chips.last()).toHaveAttribute("aria-current", "true");
	await expect(chips.first()).not.toHaveAttribute("aria-current", "true");
	await page.keyboard.press("Escape");
	await expect(panel).toHaveCount(0);
	await expect(chips.last()).toBeFocused();

	// The box still works while a source is open, and a new question closes the old source.
	await chips.first().click();
	await expect(panel).toBeVisible();
	await box.fill("Which valve was shut?");
	await box.press("Enter");
	await expect(
		page.getByRole("heading", { name: "Which valve was shut?" }),
	).toBeVisible();
	await expect(panel.locator("mark")).toHaveText("main supply valve was open");
	await expect(box).toBeFocused();
});

test("on a small screen nothing opens by itself", async ({ page, place }) => {
	await signInAsOwner(page, place);
	await upload(page, place, "valves.txt", DOCUMENT);
	await page.setViewportSize({ width: 375, height: 700 });
	await page.goto(`/w/${place.private}`);
	await page.getByRole("searchbox").fill("Is any valve open?");
	await page.getByRole("button", { name: "Ask" }).click();
	await expect(page.getByText(/word for word/)).toBeVisible();
	await expect(page.getByRole("dialog")).toHaveCount(0);
});

test("every screen fits, wide and narrow, and looks the same in dark mode", async ({
	page,
	place,
}) => {
	await signInAsOwner(page, place);
	await page.emulateMedia({ colorScheme: "dark" });
	const inside = `/w/${place.private}`;
	for (const width of [320, 768, 1280]) {
		await page.setViewportSize({ width, height: 800 });
		for (const path of [
			"/",
			inside,
			`${inside}/documents`,
			`${inside}/settings`,
			"/invite",
			"/privacy",
		]) {
			await page.goto(path);
			await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
			await page.waitForLoadState("networkidle");
			const found = await page.evaluate(() => ({
				fits: document.documentElement.scrollWidth <= innerWidth,
				background: getComputedStyle(document.body).backgroundColor,
				pictures: [...document.images].every((it) => it.naturalWidth > 0),
				font: [...document.fonts].some((it) => it.status === "loaded"),
			}));
			expect(found, `${path} at ${width}`).toEqual({
				fits: true,
				background: "rgb(255, 255, 255)",
				pictures: true,
				font: true,
			});
		}
	}
});

test("dark mode changes no colour, not even of a button or a box", async ({
	page,
	place,
}) => {
	await signInAsOwner(page, place);
	const colours = () =>
		page.evaluate(() =>
			[...document.body.querySelectorAll("*")].map((it) => {
				const { color, backgroundColor, borderTopColor } = getComputedStyle(it);
				return `${it.tagName} ${color} ${backgroundColor} ${borderTopColor}`;
			}),
		);
	for (const path of ["documents", "settings"]) {
		await page.emulateMedia({ colorScheme: "light" });
		await page.goto(`/w/${place.private}/${path}`);
		await expect(
			page.getByRole("textbox").or(page.getByRole("spinbutton")).first(),
		).toBeVisible();
		await page.waitForLoadState("networkidle");
		const light = await colours();
		await page.emulateMedia({ colorScheme: "dark" });
		// Long enough for a button's colours to have changed.
		await page.waitForTimeout(300);
		expect(await colours(), path).toEqual(light);
	}
});

test("the folder keeps still for people who prefer less movement", async ({
	page,
}) => {
	const eyes = page.locator('img[src*="hero-eyes"]');
	await page.emulateMedia({ reducedMotion: "reduce" });
	const asked: string[] = [];
	page.on("request", (request) => asked.push(request.url()));
	await page.goto("/");
	await page.waitForLoadState("networkidle");
	await expect(eyes).toBeHidden();
	await expect(page.getByRole("button", { name: /animation/ })).toHaveCount(0);
	expect(asked.filter((url) => url.includes("hero-eyes"))).toEqual([]);
});

test("the folder looks around, until someone stops it", async ({ page }) => {
	await page.goto("/");
	const eyes = page.locator('img[src*="hero-eyes"]');
	await expect(eyes).toBeVisible();
	await expect
		.poll(() => eyes.evaluate((it: HTMLImageElement) => it.naturalWidth))
		.toBeGreaterThan(0);
	const { x = 0, y = 0, width = 0 } = (await eyes.boundingBox()) ?? {};
	const clip = { x, y, width: width - 80, height: 500 };
	/** How many different pictures there are to see in about as long as one round takes. */
	async function looks() {
		const seen = new Set<string>();
		for (let i = 0; i < 12; i++) {
			seen.add((await page.screenshot({ clip })).toString("base64"));
			await page.waitForTimeout(350);
		}
		return seen.size;
	}
	expect(await looks()).toBeGreaterThan(2);
	await page.getByRole("button", { name: "Stop the animation" }).click();
	await expect(eyes).toBeHidden();
	expect(await looks()).toBe(1);
	await page.getByRole("button", { name: "Play the animation" }).click();
	await expect(eyes).toBeVisible();
});

test("nothing jumps on a phone while a page is loading", async ({
	page,
	place,
}) => {
	await signInAsOwner(page, place);
	await page.setViewportSize({ width: 375, height: 700 });
	// Slow enough that what stands there before the answer is really drawn.
	await page.route(`${place.api}/**`, async (route) => {
		await new Promise((resolve) => setTimeout(resolve, 300));
		await route.continue();
	});
	for (const path of ["", "/documents", "/settings"]) {
		await page.goto(`/w/${place.private}${path}`);
		await page.getByRole("heading", { name: "Private case" }).waitFor();
		await page.waitForLoadState("networkidle");
		const moved = await page.evaluate(
			() =>
				new Promise<number>((resolve) => {
					let sum = 0;
					new PerformanceObserver((list) => {
						for (const it of list.getEntries())
							sum += (it as PerformanceEntry & { value: number }).value;
					}).observe({ type: "layout-shift", buffered: true });
					setTimeout(() => resolve(sum), 200);
				}),
		);
		// Browsers call up to 0.1 good.
		expect(moved, path).toBeLessThan(0.1);
	}
});

test("the browser's tab has a picture", async ({ page }) => {
	await page.goto("/");
	const icon = page.locator('link[rel="icon"]').first();
	const reply = await page.request.get(
		(await icon.getAttribute("href")) ?? "/none",
	);
	expect(reply.headers()["content-type"]).toContain("image/svg");
});
