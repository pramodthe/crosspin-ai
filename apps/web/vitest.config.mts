/**
 * Vitest settings for the web app's tests.
 *
 * Most tests load pure modules by relative path and need nothing. Tests that
 * render a component to HTML (`react-dom/server`) need the app's `@/` path
 * alias and JSX compiled with React's automatic runtime, as Next does.
 */
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

export default defineConfig({
  resolve: { alias: { "@": fileURLToPath(new URL("./", import.meta.url)) } },
  esbuild: { jsx: "automatic" },
  test: { include: ["tests/**/*.test.{ts,tsx}"] },
});
