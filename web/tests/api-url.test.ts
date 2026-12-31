import { expect, test } from "vitest";
import { readApiUrl } from "@/lib/api-url";

test("a laptop needs no setting", () => {
	expect(readApiUrl(undefined, false)).toBe("http://localhost:8000");
});

test("a build without the address stops, instead of calling the visitor's own computer", () => {
	expect(() => readApiUrl(undefined, true)).toThrow("NEXT_PUBLIC_API_URL");
	expect(() => readApiUrl("", true)).toThrow("NEXT_PUBLIC_API_URL");
});

test.each([
	["https://api.example.com", "https://api.example.com"],
	["https://api.example.com/", "https://api.example.com"],
	["http://localhost:8011", "http://localhost:8011"],
	["http://127.0.0.1:8011", "http://127.0.0.1:8011"],
])("%s is fine", (value, expected) => {
	expect(readApiUrl(value, true)).toBe(expected);
});

test.each([
	"http://api.example.com",
	"http://localhost.example.com",
	"ftp://localhost",
	"https://api.example.com/v1",
	"https://user:pass@api.example.com",
	"https://api.example.com/?a=1",
	"https://api.example.com; script-src *",
	"not an address",
])("%s is refused", (value) => {
	expect(() => readApiUrl(value, true)).toThrow("NEXT_PUBLIC_API_URL");
});
