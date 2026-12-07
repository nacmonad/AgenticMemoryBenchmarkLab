import type { NextConfig } from "next";

const isStaticExport = process.env.NEXT_EXPORT === "1";

const nextConfig: NextConfig = {
  output: isStaticExport ? "export" : "standalone",
  basePath: process.env.NEXT_BASE_PATH || "",
  images: { unoptimized: true },
  trailingSlash: isStaticExport,
};

export default nextConfig;
