import type { NextConfig } from "next";

const config: NextConfig = { reactStrictMode: true, output: "standalone", poweredByHeader: false, images: { unoptimized: true }, turbopack: { root: __dirname } };
export default config;
