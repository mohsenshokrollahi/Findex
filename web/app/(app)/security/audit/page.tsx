"use client";
import { useState } from "react";
import { ErrorNote, Field, Loading, Page, useAction, useLoad } from "@/components/ui";
import { api, download } from "@/lib/api";
import { actionLabel } from "@/lib/format";

type Entry = { id: number; ts_utc: string; username: string | null; action: string; target: string | null; outcome: string; client_ip: string | null; details: Record<string, unknown> };
const KINDS: [string, string][] = [["", "Everything"], ["auth", "Sign-ins"], ["authz.denied", "Refused actions"], ["acl", "Access changes"], ["approval", "Approvals"], ["document.view", "Opened documents"], ["chat", "Questions"], ["export", "Exports"], ["source", "Data sources"], ["model", "Models"], ["user", "Accounts"], ["group", "Groups"], ["dsr", "Personal data"], ["settings", "Settings"]];

export default function AuditPage() {
  const [f, setF] = useState({ action: "", outcome: "", date_from: "", date_to: "" });
  const [older, setOlder] = useState<Entry[]>([]);
  const query = new URLSearchParams(Object.entries(f).filter(([, v]) => v)).toString();
  const { data, error } = useLoad<Entry[]>(`/security/audit?${query}`);
  const act = useAction();
  const all = [...(data ?? []), ...older];
  const change = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => { setOlder([]); setF({ ...f, [k]: e.target.value }); };
  return (
    <Page title="Audit log" intro="Who did what, and when. Entries can't be changed or removed from Findex, and each one is linked to the one before it." actions={<button className="btn" disabled={act.busy} onClick={() => act.run(() => download("/security/audit/export", Object.fromEntries(Object.entries(f).map(([k, v]) => [k, v || null])), "findex-audit.csv"))}>Export CSV</button>}>
      <div className="cols"><Field label="Show"><select value={f.action} onChange={change("action")}>{KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field><Field label="Result"><select value={f.outcome} onChange={change("outcome")}><option value="">Any</option><option value="success">Succeeded</option><option value="failure">Failed</option><option value="denied">Refused</option></select></Field><Field label="From"><input type="date" value={f.date_from} onChange={change("date_from")} /></Field><Field label="Until"><input type="date" value={f.date_to} onChange={change("date_to")} /></Field></div>
      <ErrorNote error={act.error} /><Loading of={data} error={error} />
      {data && <div className="card scroll">{all.length ? <table><thead><tr><th>Time (UTC)</th><th>Person</th><th>Action</th><th>Result</th><th>Address</th><th>Details</th></tr></thead><tbody>
        {all.map((e) => <tr key={e.id}><td className="small" style={{ whiteSpace: "nowrap" }}>{e.ts_utc.slice(0, 19).replace("T", " ")}</td><td>{e.username ?? "System or unknown"}</td><td>{actionLabel(e.action)}</td><td>{e.outcome === "success" ? <span className="st ok">OK</span> : <span className="st bad">{e.outcome === "denied" ? "Refused" : "Failed"}</span>}</td><td className="small">{e.client_ip}</td><td className="small muted" style={{ overflowWrap: "anywhere" }}>{Object.entries(e.details ?? {}).map(([k, v]) => `${k.replaceAll("_", " ")}: ${typeof v === "object" ? JSON.stringify(v) : v}`).join(", ")}</td></tr>)}
      </tbody></table> : <div className="empty">Nothing matches these filters.</div>}</div>}
      {all.length > 0 && all.length % 100 === 0 && <div><button className="btn" disabled={act.busy} onClick={() => act.run(async () => { const more = await api<Entry[]>(`/security/audit?${query}&before_id=${all.at(-1)!.id}`); setOlder([...older, ...more]); })}>Show older entries</button></div>}
    </Page>
  );
}
