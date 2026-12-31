"use client";
import { useState } from "react";
import { Confirm, ErrorNote, Loading, Page, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import { when } from "@/lib/format";
import type { Model } from "@/lib/types";

type Version = { id: string; model: string; dimension: number; state: string; coverage_pct: number; activated_at: string | null; retain_until: string | null };
const STATE: Record<string, [string, string]> = { active: ["ok", "In use"], pending: ["warn", "Being built"], ready: ["ok", "Ready to use"], retired: ["off", "Kept for going back"], failed: ["bad", "Failed"] };

export default function IndexPage() {
  const { data, error, reload } = useLoad<Version[]>("/admin/index-versions", 5000);
  const models = useLoad<Model[]>("/admin/models").data?.filter((m) => m.type === "embedding" && m.enabled) ?? [];
  const [ask, setAsk] = useState<{ v: Version; back: boolean } | null>(null);
  const act = useAction();
  const building = data?.some((v) => v.state === "pending");
  return (
    <Page title="Search index" intro="Rebuild the index to repair it or to use another matching model. People keep searching the current one until you switch." actions={models.map((m) => <button key={m.id} className="btn primary" disabled={act.busy || building} onClick={() => act.run(async () => { await api("/admin/index-versions", "POST", { model_id: m.id }); reload(); })}>Build a new index{models.length > 1 ? ` with ${m.name}` : ""}</button>)}>
      <ErrorNote error={act.error} /><Loading of={data} error={error} />
      {data && <div className="card scroll"><table><thead><tr><th>Matching model</th><th>Status</th><th>Documents covered</th><th>Used since</th><th><span className="vh">Actions</span></th></tr></thead><tbody>
        {data.map((v) => { const [tone, text] = STATE[v.state] ?? ["off", v.state]; return <tr key={v.id}><td>{v.model}<small>{v.dimension} dimensions</small></td><td><span className={`st ${tone}`}>{text}</span>{v.retain_until && <small>Until {when(v.retain_until)}</small>}</td><td><progress max={100} value={v.coverage_pct} aria-label="Coverage" /><small>{Math.floor(v.coverage_pct)}%</small></td><td className="muted">{v.activated_at ? when(v.activated_at) : "Not used yet"}</td>
          <td className="act">{(v.state === "pending" || v.state === "ready") && <button className="btn sm" disabled={v.coverage_pct < 100} onClick={() => setAsk({ v, back: false })}>Use this index</button>}{v.state === "retired" && <button className="btn sm" onClick={() => setAsk({ v, back: true })}>Go back to this</button>}</td></tr>; })}
      </tbody></table></div>}
      {ask && <Confirm title={ask.back ? "Go back to this index?" : "Switch to this index?"} action={ask.back ? "Go back" : "Switch"} onClose={() => setAsk(null)} onConfirm={async () => { await api(`/admin/index-versions/${ask.v.id}/${ask.back ? "rollback" : "activate"}`, "POST"); reload(); }}><p>{ask.back ? "Files that changed since then are indexed again, which can take a while." : "Searches use the new index at once. The current one is kept for a while, so you can go back."}</p></Confirm>}
    </Page>
  );
}
