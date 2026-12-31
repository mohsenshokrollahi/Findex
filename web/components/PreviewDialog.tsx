"use client";
import { useEffect, useRef } from "react";
import { when } from "@/lib/format";
import { Dialog, Loading, useLoad } from "./ui";

type Preview = { title: string; path: string; source: string; modified_at: string | null; text: string; highlight: { start: number; end: number; page?: number; sheet?: string } | null; truncated: boolean };

export function PreviewDialog({ documentId, chunkId, onClose }: { documentId: string; chunkId?: string; onClose: () => void }) {
  const { data, error } = useLoad<Preview>(`/documents/${documentId}/preview${chunkId ? `?chunk=${chunkId}` : ""}`);
  const mark = useRef<HTMLElement>(null);
  useEffect(() => { mark.current?.scrollIntoView?.({ block: "center" }); }, [data]);
  const h = data?.highlight;
  return (
    <Dialog title={data?.title ?? "Document"} onClose={onClose} wide>
      <Loading of={data} error={error} />
      {data && <>
        <p className="muted small">{data.source}, {data.path}{h?.page ? `, page ${h.page}` : ""}{h?.sheet ? `, sheet ${h.sheet}` : ""}{data.modified_at ? `, changed ${when(data.modified_at)}` : ""}</p>
        <div className="preview" tabIndex={0} aria-label="Document text">{h ? <>{data.text.slice(0, h.start)}<mark ref={mark}>{data.text.slice(h.start, h.end)}</mark>{data.text.slice(h.end)}</> : data.text}</div>
        {data.truncated && <p className="small muted">This is the part around the passage, not the whole document.</p>}
      </>}
      <div className="row"><button className="btn" onClick={onClose}>Close</button></div>
    </Dialog>
  );
}
