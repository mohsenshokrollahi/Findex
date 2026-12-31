export const API = "/api/v1";

export type Detail = { field?: string; reason?: string };

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly traceId = "",
    readonly details: Detail[] = [],
    readonly retryAfter?: number,
  ) {
    super(message);
  }
}

/** Where a signed-out person goes; the sign-in page itself never redirects. */
export function signInRedirect(path: string): string | null {
  return path.startsWith("/login") ? null : `/login?next=${encodeURIComponent(path)}`;
}

export async function toError(r: Response): Promise<ApiError> {
  const e = (await r.json().catch(() => ({})))?.error ?? {};
  const text = r.status === 429 ? `Too many requests. Try again in ${e.retry_after_seconds ?? 10} seconds.` : e.message;
  return new ApiError(r.status, e.code ?? "INTERNAL", text ?? "The server did not answer. Try again in a moment.", e.trace_id, e.details, e.retry_after_seconds);
}

export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  let r: Response;
  try {
    r = await fetch(API + path, { credentials: "same-origin", cache: "no-store", ...init });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, "OFFLINE", "Can't reach the server. Check your connection and try again.");
  }
  if (r.ok) return r;
  const err = await toError(r);
  if (r.status === 401) {
    const to = signInRedirect(window.location.pathname + window.location.search);
    if (to) window.location.assign(to);
  }
  throw err;
}

export async function api<T = void>(path: string, method = "GET", body?: unknown): Promise<T> {
  const r = await apiFetch(path, body === undefined ? { method } : { method, body: JSON.stringify(body), headers: { "Content-Type": "application/json" } });
  return (r.status === 204 ? undefined : await r.json()) as T;
}

export async function download(path: string, body: unknown, filename: string): Promise<void> {
  const r = await apiFetch(path, { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" } });
  saveBlob(await r.blob(), filename);
}

export function saveBlob(blob: Blob, filename: string): void {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
}
