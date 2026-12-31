import type { TestProject } from "vitest/node";
import { type Place, startPlace } from "./place";

declare module "vitest" {
	export interface ProvidedContext {
		place: Place;
	}
}

export default async function setup(project: TestProject) {
	const { place, stop } = await startPlace("casedesk_test_web");
	project.provide("place", place);
	return stop;
}
