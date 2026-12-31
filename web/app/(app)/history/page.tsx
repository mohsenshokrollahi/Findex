"use client";
import Link from "next/link";
import { useState } from "react";
import { Confirm, Loading, Page, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import { when } from "@/lib/format";
import type { Conversation } from "@/lib/types";

export default function HistoryPage() {
  const { data, error, reload } = useLoad<Conversation[]>("/conversations");
  const [del, setDel] = useState<Conversation | "all" | null>(null);
  const [q, setQ] = useState("");
  const rows = data?.filter((c) => (c.title ?? "").toLowerCase().includes(q.toLowerCase()));
  return (
    <Page title="History" intro="Your earlier questions. Only you can see them." actions={!!data?.length && <><input className="pick" type="search" aria-label="Find a conversation" placeholder="Find a conversation" value={q} onChange={(e) => setQ(e.target.value)} /><button className="btn danger" onClick={() => setDel("all")}>Delete all</button></>}>
      <Loading of={data} error={error} />
      {rows && <div className="card">{rows.length ? <table><thead><tr><th>Question</th><th>Last used</th><th><span className="vh">Actions</span></th></tr></thead><tbody>
        {rows.map((c) => <tr key={c.id}><td><Link href={`/?c=${c.id}`}>{c.title}</Link></td><td className="muted">{when(c.last_used)}</td><td className="act"><button className="btn sm" aria-label={`Delete ${c.title}`} onClick={() => setDel(c)}>Delete</button></td></tr>)}
      </tbody></table> : <div className="empty">{q ? "No conversation matches." : <>You haven&apos;t asked anything yet.<Link className="btn primary" href="/">Ask a question</Link></>}</div>}</div>}
      {del && <Confirm title={del === "all" ? "Delete all conversations?" : "Delete this conversation?"} action="Delete" onClose={() => setDel(null)} onConfirm={async () => { await api(`/conversations${del === "all" ? "" : `/${del.id}`}`, "DELETE"); reload(); }}>
        <p>{del === "all" ? "Every question and answer in your history will be removed." : <>&ldquo;{del.title}&rdquo; will be removed.</>} This can&apos;t be undone.</p></Confirm>}
    </Page>
  );
}
