import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  resolve: { alias: { "@": `${import.meta.dirname}/src` } },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["src/test/setup.ts"],
    // Times are shown in the reader's own zone; the tests fix that zone.
    env: { TZ: "UTC" },
    unstubGlobals: true,
    // A role query over the whole squad table is slow in jsdom, more so on a busy machine.
    testTimeout: 20_000,
  },
});
