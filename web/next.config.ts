import type { NextConfig } from "next";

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
