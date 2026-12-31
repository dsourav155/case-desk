// @vitest-environment node
import { NextRequest } from "next/server";
import { afterEach, expect, test, vi } from "vitest";
import { proxy } from "@/proxy";

afterEach(() => vi.unstubAllEnvs());

function policy() {
	const reply = proxy(new NextRequest("http://localhost:3000/"));
	const text = reply.headers.get("content-security-policy") ?? "";
	const rules = Object.fromEntries(
		text.split("; ").map((rule) => {
			const [name = "", ...values] = rule.split(" ");
			return [name, values];
		}),
	);
	return { reply, text, rules };
}

test("only our own pages and the API are allowed", () => {
	vi.stubEnv("NODE_ENV", "production");
	const { rules } = policy();
	const nonce = rules["script-src"]?.[1];
	expect(nonce).toMatch(/^'nonce-[A-Za-z0-9+/=]{22,}'$/);
	expect(rules).toEqual({
		"default-src": ["'none'"],
		"script-src": ["'self'", nonce, "'strict-dynamic'"],
		"style-src": ["'self'", nonce],
		"img-src": ["'self'"],
		"font-src": ["'self'"],
		"connect-src": ["'self'", "http://localhost:8000"],
		"base-uri": ["'none'"],
		"form-action": ["'self'"],
		"frame-ancestors": ["'none'"],
	});
});

test("every page view gets its own nonce", () => {
	expect(policy().text).not.toBe(policy().text);
});

test("the page is told the same policy, so its scripts get the nonce", () => {
	const { reply, text } = policy();
	expect(
		reply.headers.get("x-middleware-request-content-security-policy"),
	).toBe(text);
});

test("looser rules exist only while developing", () => {
	vi.stubEnv("NODE_ENV", "development");
	expect(policy().text).toContain("unsafe-eval");
	vi.stubEnv("NODE_ENV", "production");
	expect(policy().text).not.toContain("unsafe");
});
