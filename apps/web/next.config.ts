import path from "node:path";
import type { NextConfig } from "next";

// Server-side origin of the FastAPI process. Override when the API is not on
// the default local port.
const API_ORIGIN = (
  process.env.API_PROXY_URL ?? "http://127.0.0.1:8000"
).replace(/\/$/, "");

const nextConfig: NextConfig = {
  reactStrictMode: true,
  outputFileTracingRoot: path.join(__dirname),
  experimental: {
    // Chat responses stream for tens of seconds; keep proxy timeouts generous.
    proxyTimeout: 120_000,
  },
  async rewrites() {
    // Same-origin /api/* keeps the JWT cookie first-party, so it works with
    // SameSite=Lax and does not depend on CORS credentials.
    return [{ source: "/api/:path*", destination: `${API_ORIGIN}/:path*` }];
  },
};

export default nextConfig;
