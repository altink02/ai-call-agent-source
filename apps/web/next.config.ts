import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  /**
   * `infra/docker/Dockerfile.web` copies `.next/standalone` into the runtime image —
   * without this flag the build fails at that COPY step (the Dockerfile documents it).
   * Local `next dev` / `next start` are unaffected by standalone output.
   */
  output: "standalone",
};

export default nextConfig;
