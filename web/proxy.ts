import { type NextRequest, NextResponse } from "next/server";
import { API_URL } from "@/lib/api-url";

/** Tells the browser what a page may load: our own files and the API, nothing else. */
export function proxy(request: NextRequest) {
	const developing = process.env.NODE_ENV === "development";
	const nonce = `'nonce-${btoa(crypto.randomUUID())}'`;
	const policy = [
		"default-src 'none'",
		`script-src 'self' ${nonce} 'strict-dynamic'${developing ? " 'unsafe-eval'" : ""}`,
		`style-src 'self' ${developing ? "'unsafe-inline'" : nonce}`,
		"img-src 'self'",
		"font-src 'self'",
		`connect-src 'self' ${API_URL}`,
		"base-uri 'none'",
		"form-action 'self'",
		"frame-ancestors 'none'",
	].join("; ");
	// Next.js reads the nonce from the request and puts it on its own scripts.
	const headers = new Headers(request.headers);
	headers.set("Content-Security-Policy", policy);
	const reply = NextResponse.next({ request: { headers } });
	reply.headers.set("Content-Security-Policy", policy);
	return reply;
}

export const config = { matcher: "/((?!_next/static|_next/image).*)" };
