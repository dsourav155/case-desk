import { type ChildProcess, execFileSync, spawn } from "node:child_process";
import { createServer } from "node:net";
import { join } from "node:path";
import pg from "pg";
import type { TestProject } from "vitest/node";

const web = join(import.meta.dirname, "../..");
const api = join(web, "../api");
const HOST = "127.0.0.1:5433";
const NAME = "casedesk_test_web";
const SAMPLE = "01JZ00000000000000000SAMPE";
const PRIVATE = "01JZ000000000000000PR1VATE";
const database = (user: string, name = NAME) =>
	`postgresql://${user}:${user}@${HOST}/${name}`;

export interface Place {
	address: string;
	api: string;
	database: string;
	sample: string;
	private: string;
	/** What the app's server knows. None of it may reach a browser. */
	secrets: Record<string, string>;
}

declare module "vitest" {
	export interface ProvidedContext {
		place: Place;
	}
}

function freePort(): Promise<number> {
	return new Promise((resolve) => {
		const server = createServer().listen(0, "127.0.0.1", () => {
			const { port } = server.address() as { port: number };
			server.close(() => resolve(port));
		});
	});
}

async function answers(url: string) {
	for (let tries = 0; tries < 200; tries++) {
		if (
			await fetch(url)
				.then((r) => r.ok)
				.catch(() => false)
		)
			return;
		await new Promise((resolve) => setTimeout(resolve, 100));
	}
	throw new Error(`${url} didn't start`);
}

async function sql(url: string, ...queries: string[]) {
	const client = new pg.Client(url);
	await client.connect();
	for (const query of queries) await client.query(query);
	await client.end();
}

/** The real thing: a fresh database, the API, and a finished build of the web app. */
export default async function setup(project: TestProject) {
	const running: ChildProcess[] = [];
	const stop = async () => {
		for (const child of running) {
			if (child.exitCode !== null) continue;
			const gone = new Promise((resolve) => child.once("exit", resolve));
			child.kill();
			await gone;
		}
		await sql(
			database("migrator", "postgres"),
			`DROP DATABASE IF EXISTS ${NAME}`,
		);
	};
	try {
		await stop(); // left over, if the last run was interrupted
		await sql(database("migrator", "postgres"), `CREATE DATABASE ${NAME}`);
		execFileSync(join(api, ".venv/bin/alembic"), ["upgrade", "head"], {
			cwd: api,
			env: { ...process.env, MIGRATION_DATABASE_URL: database("migrator") },
			stdio: "pipe",
		});
		await sql(
			database("api"),
			`INSERT INTO app.workspaces (id, name, is_sample)
				VALUES ('${SAMPLE}', 'Sample case', true), ('${PRIVATE}', 'Private case', false)`,
		);
		const apiPort = await freePort();
		const place: Place = {
			address: `http://127.0.0.1:${await freePort()}`,
			api: `http://127.0.0.1:${apiPort}`,
			database: database("web"),
			sample: SAMPLE,
			private: PRIVATE,
			secrets: {
				BETTER_AUTH_SECRET: `planted-secret-${"x".repeat(32)}`,
				GITHUB_CLIENT_ID: "github-app-id",
				GITHUB_CLIENT_SECRET: "planted-secret-github",
			},
		};
		const env = {
			...process.env,
			...place.secrets,
			DATABASE_URL: `${place.database}?application_name=planted-secret`,
			BETTER_AUTH_URL: place.address,
			NODE_ENV: "production" as const,
			NEXT_PUBLIC_API_URL: place.api,
			NEXT_TELEMETRY_DISABLED: "1",
		};
		const next = join(web, "node_modules/next/dist/bin/next");
		execFileSync(process.execPath, [next, "build"], {
			cwd: web,
			env,
			stdio: "pipe",
		});
		const port = new URL(place.address).port;
		running.push(
			spawn(process.execPath, [next, "start", "-H", "127.0.0.1", "-p", port], {
				cwd: web,
				env,
				stdio: "ignore",
			}),
			spawn(
				join(api, ".venv/bin/casedesk"),
				["serve", "--port", `${apiPort}`],
				{
					cwd: api,
					env: {
						PATH: process.env.PATH,
						NODE_ENV: "test",
						DATABASE_URL: database("api"),
						CASE_ENV: "test",
						CASE_WEB_ORIGIN: place.address,
					},
					stdio: "ignore",
				},
			),
		);
		await Promise.all([answers(place.address), answers(`${place.api}/ready`)]);
		project.provide("place", place);
	} catch (error) {
		await stop();
		throw error;
	}
	return stop;
}
