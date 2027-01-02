import type { NextConfig } from "next";

// Which version this is, if the host says so while building.
const commit = process.env.VERCEL_GIT_COMMIT_SHA;
const version = commit ? [{ key: "X-Version", value: commit.slice(0, 7) }] : [];

export default {
	poweredByHeader: false,
	// Or the dev server writes files into this folder.
	agentRules: false,
	experimental: { agentUpgrade: false },
	typedRoutes: true,
	turbopack: { root: import.meta.dirname },
	// The content security policy is in proxy.ts, because it differs for every page view.
	headers: async () => [
		{
			source: "/:path*",
			headers: [
				...version,
				{ key: "X-Content-Type-Options", value: "nosniff" },
				{ key: "X-Frame-Options", value: "DENY" },
				{ key: "Referrer-Policy", value: "no-referrer" },
				{
					key: "Permissions-Policy",
					value: "camera=(), geolocation=(), microphone=()",
				},
			],
		},
	],
} satisfies NextConfig;
