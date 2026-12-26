import type { NextConfig } from "next";

const api = process.env.API_URL ?? "http://127.0.0.1:8020";

const config: NextConfig = {
  // The browser talks to one origin; compression would hold back the progress stream.
  compress: false,
  // The Docker image copies the standalone server; `next start` needs the normal build.
  output: process.env.STANDALONE ? "standalone" : undefined,
  rewrites: async () => [{ source: "/api/:path*", destination: `${api}/:path*` }],
};

export default config;
