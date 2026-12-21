import path from "node:path";
import { defineConfig } from "vitest/config";

/**
 * Test configuration for the dashboard.
 *
 * No React plugin: esbuild transforms JSX using the `"jsx": "react-jsx"` setting already in
 * tsconfig.json, which is all tests need (the plugin exists for fast refresh, not for builds).
 * The `@` alias mirrors tsconfig's `paths` so components can be imported exactly as Next does.
 */
export default defineConfig({
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname),
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./vitest.setup.ts"],
    include: ["**/*.test.ts", "**/*.test.tsx"],
    exclude: ["node_modules", ".next"],
  },
});
