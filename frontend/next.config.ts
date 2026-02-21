import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactCompiler: true,
  httpAgentOptions: {
    keepAlive: true,
  },
  experimental: {
    proxyTimeout: 300_000, // 5 minutes — scenario evaluations can be long
  },
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: "http://localhost:8000/:path*",
      },
    ];
  },
};

export default nextConfig;
