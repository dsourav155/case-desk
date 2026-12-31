import { API_URL } from "@/lib/api-url";
import { getToken } from "@/lib/session";
import { client } from "./generated/client.gen";

client.setConfig({ baseUrl: API_URL, auth: getToken });

export { type AskEvent, ask } from "./ask";
// The one way to call the API. The folder beside this file is written by `make client`.
export * from "./generated";
