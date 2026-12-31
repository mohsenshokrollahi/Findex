import { writeFileSync } from "node:fs";
// @ts-expect-error Node runs this file directly and needs the extension
import { toMarkdown } from "../lib/manual.ts";

writeFileSync(new URL("../../docs/USER-MANUAL.md", import.meta.url), toMarkdown());
