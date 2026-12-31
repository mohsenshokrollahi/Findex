import next from "eslint-config-next/core-web-vitals";
import typescript from "eslint-config-next/typescript";

const config = [{ ignores: [".next/**", "next-env.d.ts", "node_modules/**"] }, ...next, ...typescript,
  // a full page load after signing in or out drops everything the previous person had on screen
  { rules: { "@next/next/no-location-assign-relative-destination": "off" } }];
export default config;
