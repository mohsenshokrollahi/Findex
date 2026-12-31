import { api, apiFetch, ApiError } from "./api";
import type { Upload } from "./types";

export type UploadMeta = { display_name: string; licence: string };
type Options = { chunk: number; signal?: AbortSignal; onProgress?: (done: number) => void; wait?: (ms: number) => Promise<void>; resume?: Upload };

/** Sends a model file in parts. After a break it asks the server how much arrived and continues from there. */
export async function uploadModel(file: File, meta: UploadMeta, o: Options): Promise<Upload> {
  const wait = o.wait ?? ((ms) => new Promise((r) => setTimeout(r, ms)));
  const up = o.resume ?? (await api<Upload>("/admin/model-uploads", "POST", { ...meta, filename: file.name, size_bytes: file.size }));
  let at = up.received_bytes;
  let failures = 0;
  while (at < file.size) {
    o.signal?.throwIfAborted();
    try {
      const r = await apiFetch(`/admin/model-uploads/${up.id}/chunk`, {
        method: "PUT", signal: o.signal, body: file.slice(at, at + o.chunk), headers: { "Upload-Offset": String(at), "Content-Type": "application/octet-stream" },
      });
      at = ((await r.json()) as Upload).received_bytes;
      failures = 0;
      o.onProgress?.(at);
    } catch (e) {
      const retry = e instanceof ApiError && (e.status === 0 || e.status === 409 || e.status === 429 || e.status >= 500);
      if (!retry || ++failures > 8) throw e;
      await wait(Math.min(1000 * 2 ** failures, 30_000));
      const now = await api<Upload>(`/admin/model-uploads/${up.id}`).catch(() => null);
      if (now) at = now.received_bytes;
    }
  }
  return api<Upload>(`/admin/model-uploads/${up.id}/complete`, "POST");
}
