// @vitest-environment node
import { execFileSync } from "node:child_process";
import { mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, expect, test } from "vitest";

const root = join(import.meta.dirname, "..");
const fresh = mkdtempSync(join(tmpdir(), "case-desk-client-"));
afterAll(() => rmSync(fresh, { recursive: true }));

const contents = (folder: string) =>
	Object.fromEntries(
		readdirSync(folder, { recursive: true, withFileTypes: true })
			.filter((entry) => entry.isFile())
			.map((entry) => join(entry.parentPath, entry.name))
			.map((file) => [file.slice(folder.length), readFileSync(file, "utf8")]),
	);

test("the client matches the API description (if not: make client)", () => {
	execFileSync("pnpm", ["exec", "openapi-ts", "--silent", "--output", fresh], {
		cwd: root,
	});
	const saved = contents(join(root, "lib/api/generated"));
	expect(Object.keys(saved).length).toBeGreaterThan(5);
	expect(saved).toEqual(contents(fresh));
}, 30_000);
