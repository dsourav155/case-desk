import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

/** Pictures come as Next.js gives them: an address and a size. */
const pictures = {
	name: "pictures",
	enforce: "pre" as const,
	load(id: string) {
		if (id.endsWith(".webp"))
			return `export default ${JSON.stringify({ src: id, width: 1, height: 1 })}`;
	},
};

export default defineConfig({
	plugins: [pictures, react()],
	resolve: { alias: { "@": import.meta.dirname } },
	test: {
		environment: "jsdom",
		setupFiles: ["tests/setup.ts"],
		include: ["tests/**/*.test.{ts,tsx}"],
		// Its files leave out ".js" when they load each other, which Node itself doesn't accept.
		server: { deps: { inline: [/@openuidev/] } },
	},
});
