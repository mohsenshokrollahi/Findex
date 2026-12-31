import { readFileSync } from "fs";
import { api, signInRedirect } from "@/lib/api";
import { bytes, reasons, sourceStatus, when } from "@/lib/format";
import { MANUAL, moduleForPath, toMarkdown } from "@/lib/manual";
import { inline, parse, safeUrl } from "@/lib/markdown";
import { readEvents } from "@/lib/sse";
import { uploadModel } from "@/lib/upload";
import { generatePassword, lines, passwordProblem, rows, safeNext } from "@/lib/validation";
import { fail, mockApi, reply, stream } from "./helpers";

test("markdown blocks", () => {
  const b = parse("# Title\n\nHello **big** *slow* `x`[1]\n- a\n- b\n\n3. c\n```bash\nls [2]\n```");
  expect(b.map((x) => x.t)).toEqual(["h", "p", "list", "list", "code"]);
  expect(b[1]).toMatchObject({ c: [{ v: "Hello " }, { t: "bold", v: "big" }, { v: " " }, { t: "italic", v: "slow" }, { v: " " }, { t: "code", v: "x" }, { t: "cite", n: 1 }] });
  expect(b[3]).toMatchObject({ ordered: true, start: 3 });
  expect(b[4]).toMatchObject({ v: "ls [2]" });
});
test("only web links become links", () => {
  for (const u of ["javascript:alert(1)", "data:text/html,x", "//evil.test", "https://user@evil.test", "file:///etc"]) expect(safeUrl(u)).toBeNull();
  expect(inline("[x](javascript:alert)")).toEqual([{ t: "text", v: "x" }]);
  expect(inline("[site](https://a.test/p)")[0]).toMatchObject({ t: "link", host: "a.test" });
});
test("html stays text", () => expect(parse("<img src=x onerror=alert(1)>")).toEqual([{ t: "p", c: [{ t: "text", v: "<img src=x onerror=alert(1)>" }] }]));
test("hostile markdown is quick", () => {
  const t = Date.now();
  for (const s of ["*".repeat(20000), "[".repeat(20000), "`a".repeat(10000), "**a".repeat(10000)]) parse(s);
  expect(Date.now() - t).toBeLessThan(2000);
});
test("events survive any split", async () => {
  for (const n of [1, 3, 1000]) {
    const got = [];
    for await (const e of readEvents(stream([["token", { text: "é\n1" }], ["done", { a: 1 }]], n).body as never)) got.push(e);
    expect(got).toEqual([{ event: "token", data: { text: "é\n1" } }, { event: "done", data: { a: 1 } }]);
  }
});
test("api errors carry code, reference and field reasons", async () => {
  mockApi({ "POST /x": fail(400, "VALIDATION_ERROR", "Some fields are not valid", [{ field: "config.path", reason: "folder_not_found" }]) });
  const e = await api("/x", "POST", {}).catch((x) => x);
  expect(e).toMatchObject({ status: 400, code: "VALIDATION_ERROR", traceId: "t-1" });
  expect(reasons(e)).toEqual(["Path doesn't exist on the server"]);
});
test("a lost connection reads well", async () => {
  globalThis.fetch = (async () => { throw new TypeError("Failed to fetch"); }) as never;
  await expect(api("/x")).rejects.toThrow("Can't reach the server");
});
test("sign-in redirects stay inside Findex", () => {
  expect(signInRedirect("/history?x=1")).toBe("/login?next=%2Fhistory%3Fx%3D1");
  expect(signInRedirect("/login")).toBeNull();
  for (const bad of ["//evil.test", "/\\evil.test", "https://evil.test", "javascript:1", null, "/login?next=/", "/a\\b", "/\t/evil.test"]) expect(safeNext(bad)).toBe("/");
  expect(safeNext("/?c=1")).toBe("/?c=1");
});
test("passwords", () => {
  expect(passwordProblem("short")).toBeTruthy();
  expect(passwordProblem("x".repeat(12))).toBeNull();
  const p = generatePassword();
  expect(p).toMatch(/^[a-zA-Z2-9]{20}$/);
  expect(generatePassword()).not.toBe(p);
});
test("lists and patterns", () => {
  expect(lines("pdf, docx\n md ")).toEqual(["pdf", "docx", "md"]);
  expect(rows("*.{pdf,doc}\n\n a ")).toEqual(["*.{pdf,doc}", "a"]);
});
test("formatting", () => {
  expect([bytes(500), bytes(1536), bytes(3 * 1024 ** 3)]).toEqual(["500 B", "1.5 KB", "3.0 GB"]);
  expect(when(null)).toBe("Never");
  expect(when("2026-03-01T10:05:00", new Date("2026-03-02T09:00:00"))).toBe("Yesterday, 10:05");
  expect(sourceStatus({ status: "enabled", jobs_open: 1, last_scan_at: null }).text).toBe("Indexing, 1 file left");
  expect(sourceStatus({ status: "failed", jobs_open: 1, last_scan_at: null }).tone).toBe("bad");
});
test("upload resumes after a break", async () => {
  let have = 0;
  let broke = false;
  const calls = mockApi({
    "POST /admin/model-uploads": () => ({ id: "u", received_bytes: 0 }),
    "PUT /admin/model-uploads/u/chunk": (c: { headers: Record<string, string>; body: Blob }) => {
      if (have === 4 && !broke) { broke = true; have = 6; return fail(503, "X", "down"); }
      expect(Number(c.headers["Upload-Offset"])).toBe(have);
      have += c.body.size;
      return reply({ id: "u", received_bytes: have });
    },
    "GET /admin/model-uploads/u": () => ({ id: "u", received_bytes: have }),
    "POST /admin/model-uploads/u/complete": () => ({ id: "u", state: "verifying" }),
  });
  const seen: number[] = [];
  const r = await uploadModel(new File(["0123456789"], "m.gguf"), { display_name: "M", licence: "MIT" }, { chunk: 4, wait: async () => {}, onProgress: (n) => seen.push(n) });
  expect(r.state).toBe("verifying");
  expect(seen).toEqual([4, 10]);
  expect(calls[0].body).toEqual({ display_name: "M", licence: "MIT", filename: "m.gguf", size_bytes: 10 });
});
test("the manual covers every page and the written copy is current", () => {
  for (const p of ["/", "/history", "/account", "/admin/dashboard", "/admin/sources", "/admin/models", "/admin/users", "/admin/index-versions", "/admin/settings", "/security/acl", "/security/approvals", "/security/audit", "/security/sensitive", "/security/exclusions", "/security/dsr", "/security/retention"]) expect(moduleForPath(p)).toBeDefined();
  expect(new Set(MANUAL.map((m) => m.id)).size).toBe(MANUAL.length);
  expect(readFileSync("../docs/USER-MANUAL.md", "utf8")).toBe(toMarkdown());
});
