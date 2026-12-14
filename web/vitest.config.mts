import { defineConfig } from "vitest/config";
import path from "node:path";

// tsconfig keeps jsx as "preserve" for Next; the component tests need it compiled, so vitest gets its own setting.
export default defineConfig({
  oxc: { jsx: { runtime: "automatic" } },
  resolve: { alias: { "@": path.resolve(__dirname) } },
  test: { include: ["tests/**/*.test.ts"] },
});
