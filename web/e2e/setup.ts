import { startPlace } from "../tests/built/place";

export default async function setup() {
	const { place, stop } = await startPlace("casedesk_test_e2e");
	process.env.PLACE = JSON.stringify(place);
	return stop;
}
