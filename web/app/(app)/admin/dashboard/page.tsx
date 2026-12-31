"use client";
import Link from "next/link";
import { useState } from "react";
import { ErrorNote, Loading, Page, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import { count, sourceStatus, when } from "@/lib/format";
import type { Source } from "@/lib/types";

type Dash = {
  sources: Source[]; documents: Record<string, number>; jobs: Record<string, number>; feedback: Record<string, number>;
  failed_jobs: { id: string; kind: string; error_reason: string | null; updated_at: string; source: string; path: string | null }[];
  problem_documents: { path: string; status: string; status_reason: string | null; source: string }[];
  models: { id: string; name: string; type: string; enabled: boolean; health: string }[];
};
type Row = { tokens: number; answers: number; estimated: boolean };
type Usage = { per_day: (Row & { day: string })[]; per_user: (Row & { username: string })[]; per_model: (Row & { model: string })[] };

export default function OverviewPage() {
  const { data, error, reload } = useLoad<Dash>("/admin/dashboard", 15_000);
  const [days, setDays] = useState(30);
  const usage = useLoad<Usage>(`/admin/usage?days=${days}`).data;
  const act = useAction();
  const sum = (o: Record<string, number>, ...k: string[]) => k.reduce((n, x) => n + (o[x] ?? 0), 0);
  const down = data?.models.filter((m) => m.enabled && m.health === "unhealthy") ?? [];
  const sad = data?.sources.filter((s) => s.status === "failed") ?? [];
  return (
    <Page title="Overview" intro="How Findex is doing right now. This page updates itself.">
      <Loading of={data} error={error} />
      {data && <>
        {data.sources.length === 0 && <div className="card empty"><h2>Add your first documents</h2><p>Point Findex at a folder or file share. Data security then decides who can search it.</p><Link className="btn primary" href="/admin/sources">Add a data source</Link></div>}
        {down.map((m) => <p key={m.id} className="note bad"><b>{m.name} isn&apos;t answering.</b> {m.type === "embedding" ? "Search and indexing wait until it is back." : "Questions go to its fallback model, if it has one."}</p>)}
        {sad.map((s) => <p key={s.id} className="note bad"><b>{s.name} can&apos;t be read:</b> {s.last_error}. Documents already indexed still work. <Link href="/admin/sources">Open data sources</Link></p>)}
        <div className="card facts">
          <div><b>{sum(data.documents, "indexed").toLocaleString("en-GB")}</b><span className="muted">documents ready</span></div>
          <div><b>{sum(data.jobs, "queued", "running").toLocaleString("en-GB")}</b><span className="muted">files in the queue</span></div>
          <div><b>{sum(data.documents, "failed", "quarantined", "skipped").toLocaleString("en-GB")}</b><span className="muted">files not indexed</span></div>
          <div><b>{sum(data.feedback, "helpful")} / {sum(data.feedback, "helpful", "not_helpful")}</b><span className="muted">answers rated helpful</span></div>
        </div>
        <section className="stack"><h2>Data sources</h2><div className="card scroll"><table><thead><tr><th>Source</th><th>Status</th><th className="num">Documents</th><th>Last scan</th></tr></thead><tbody>
          {data.sources.map((s) => { const st = sourceStatus(s); return <tr key={s.id}><td>{s.name}</td><td><span className={`st ${st.tone}`}>{st.text}</span></td><td className="num">{s.documents_indexed.toLocaleString("en-GB")}</td><td className="muted">{when(s.last_scan_at)}</td></tr>; })}
        </tbody></table></div></section>
        {data.failed_jobs.length > 0 && <section className="stack"><h2>Work that failed</h2><ErrorNote error={act.error} /><div className="card scroll"><table><thead><tr><th>File</th><th>Reason</th><th>When</th><th><span className="vh">Actions</span></th></tr></thead><tbody>
          {data.failed_jobs.map((j) => <tr key={j.id}><td>{j.path ?? j.kind}<small>{j.source}</small></td><td>{j.error_reason}</td><td className="muted">{when(j.updated_at)}</td><td className="act"><button className="btn sm" disabled={act.busy} onClick={() => act.run(async () => { await api(`/admin/jobs/${j.id}/retry`, "POST"); reload(); })}>Try again</button></td></tr>)}
        </tbody></table></div></section>}
        {data.problem_documents.length > 0 && <details className="card pad"><summary>{count(data.problem_documents.length, "file")} that couldn&apos;t be indexed</summary><div className="scroll"><table><thead><tr><th>File</th><th>Reason</th></tr></thead><tbody>{data.problem_documents.map((d, i) => <tr key={i}><td>{d.path}<small>{d.source}</small></td><td>{d.status_reason ?? d.status}</td></tr>)}</tbody></table></div></details>}
        {usage && <section className="stack"><div className="row between"><h2>Use of the answer models</h2><select className="pick" aria-label="Period" value={days} onChange={(e) => setDays(Number(e.target.value))}><option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option></select></div>
          <div className="cols" style={{ gridTemplateColumns: "repeat(auto-fit,minmax(280px,1fr))" }}>
            <Bars title="By day" rows={usage.per_day.map((r) => ({ ...r, label: when(`${r.day}T12:00:00`).split(",")[0] }))} /><Bars title="By person" rows={usage.per_user.map((r) => ({ ...r, label: r.username }))} /><Bars title="By model" rows={usage.per_model.map((r) => ({ ...r, label: r.model }))} /></div>
          <p className="small muted">A token is roughly three quarters of a word, counting both the passages read and the answer written. Some counts are estimates.</p></section>}
      </>}
    </Page>
  );
}

function Bars({ title, rows }: { title: string; rows: (Row & { label: string })[] }) {
  const max = Math.max(1, ...rows.map((r) => r.tokens));
  return (
    <div className="card pad stack"><h3>{title}</h3>{rows.length === 0 && <p className="muted">Nothing yet.</p>}
      {rows.map((r) => <div key={r.label} className="small"><div className="row between"><span>{r.label}</span><span className="muted">{count(r.answers, "answer")}, {r.tokens.toLocaleString("en-GB")} tokens</span></div><progress max={max} value={r.tokens} aria-hidden="true" /></div>)}
    </div>
  );
}
