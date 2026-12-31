type Call = { method: string; path: string; body: unknown; headers: Record<string, string> };

/** Replaces fetch. Keys look like "GET /models"; a function answer receives the call. */
export function mockApi(routes: Record<string, unknown>) {
  const calls: Call[] = [];
  globalThis.fetch = (async (url: string, init: RequestInit = {}) => {
    const path = url.replace("/api/v1", "");
    const method = init.method ?? "GET";
    const call = { method, path, body: typeof init.body === "string" ? JSON.parse(init.body) : init.body, headers: (init.headers ?? {}) as Record<string, string> };
    calls.push(call);
    const key = `${method} ${path}` in routes ? `${method} ${path}` : `${method} ${path.split("?")[0]}`;
    if (!(key in routes)) throw new Error(`unexpected call ${key}`);
    const r = routes[key];
    const v = typeof r === "function" ? r(call) : r;
    return v && typeof v === "object" && "ok" in v ? v : reply(v);
  }) as never;
  return calls;
}

export const reply = (v: unknown, status = 200) => ({ ok: status < 400, status, json: async () => v, blob: async () => new Blob([]) });
export const fail = (status: number, code: string, message: string, details: unknown[] = []) => reply({ error: { code, message, trace_id: "t-1", details } }, status);

export function stream(events: [string, unknown][], split = 7) {
  const bytes = new TextEncoder().encode(": open\n\n" + events.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join(""));
  let at = 0;
  return { ok: true, status: 200, body: new ReadableStream({ pull(c) { if (at >= bytes.length) c.close(); else { c.enqueue(bytes.slice(at, at + split)); at += split; } } }) };
}
