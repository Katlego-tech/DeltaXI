import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // The Docker image ships only the traced server, not node_modules.
  output: "standalone",
  // This folder is the whole app; without it Next guesses the root from lockfiles further up.
  turbopack: { root: import.meta.dirname },
  outputFileTracingRoot: import.meta.dirname,
};

export default nextConfig;
