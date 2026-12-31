"use client";
import { useEffect, useState } from "react";
import { ErrorNote, Field, Loading, Page, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import { count } from "@/lib/format";
import type { Group } from "@/lib/types";

type Pattern = { regex: string; group_id: string };
type Redaction = { id: string; pattern: string; replacement: string };

export default function SensitivePage() {
  return (
    <Page title="Sensitive text" intro="Protect parts of documents by what they say. Patterns are regular expressions, such as \d{3}-\d{2}-\d{4} for a number like 123-45-6789.">
      <Restricted /><Redactions />
    </Page>
  );
}

function Restricted() {
  const { data, error } = useLoad<Pattern[]>("/security/sensitive-patterns");
  const groups = useLoad<{ groups: Group[] }>("/security/acl").data?.groups ?? [];
  const [rows, setRows] = useState<Pattern[] | null>(null);
  const [note, setNote] = useState("");
  const act = useAction();
  // eslint-disable-next-line react-hooks/set-state-in-effect -- the loaded values become the editable copy
  useEffect(() => { if (data) setRows(data.map(({ regex, group_id }) => ({ regex, group_id }))); }, [data]);
  const set = (i: number, p: Partial<Pattern>) => setRows(rows!.map((r, j) => (j === i ? { ...r, ...p } : r)));
  return (
    <form className="card pad stack" onSubmit={(e) => { e.preventDefault(); void act.run(async () => { const r = await api<{ documents: number }>("/security/sensitive-patterns", "PUT", { patterns: rows }); setNote(`Saved. ${count(r.documents, "document")} will be checked again.`); }); }}>
      <div><h2>Show only to one group</h2><p className="muted">Passages that match stay hidden from everyone outside the group, even if they can read the rest of the document.</p></div>
      <Loading of={rows} error={error} />
      {rows?.map((r, i) => <div key={i} className="row"><input className="pick grow" aria-label={`Pattern ${i + 1}`} required maxLength={500} placeholder="salary|bonus" value={r.regex} onChange={(e) => set(i, { regex: e.target.value })} /><select className="pick" aria-label={`Group for pattern ${i + 1}`} required value={r.group_id} onChange={(e) => set(i, { group_id: e.target.value })}><option value="">Choose a group</option>{groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select><button type="button" className="btn" onClick={() => setRows(rows.filter((_, j) => j !== i))}>Remove</button></div>)}
      {rows && <div className="row"><button type="button" className="btn" onClick={() => setRows([...rows, { regex: "", group_id: "" }])}>Add pattern</button><button className="btn primary" disabled={act.busy}>Save</button></div>}
      {note && <p className="note" role="status">{note}</p>}<ErrorNote error={act.error} />
    </form>
  );
}

function Redactions() {
  const { data, error, reload } = useLoad<Redaction[]>("/security/redactions");
  const [pattern, setPattern] = useState("");
  const [rep, setRep] = useState("[REDACTED]");
  const act = useAction();
  return (
    <form className="card pad stack" onSubmit={(e) => { e.preventDefault(); void act.run(async () => { await api("/security/redactions", "POST", { pattern, replacement: rep }); setPattern(""); reload(); }); }}>
      <div><h2>Remove for everyone</h2><p className="muted">Text that matches is replaced before it is stored, so it can&apos;t be found or shown by anyone. The original files don&apos;t change. All documents are read again after a change.</p></div>
      <Loading of={data} error={error} />
      {data?.map((r) => <div key={r.id} className="row between"><span><code>{r.pattern}</code> becomes {r.replacement}</span><button type="button" className="btn sm" disabled={act.busy} onClick={() => act.run(async () => { await api(`/security/redactions/${r.id}`, "DELETE"); reload(); })}>Remove rule</button></div>)}
      <div className="cols"><Field label="Pattern"><input required maxLength={500} value={pattern} onChange={(e) => setPattern(e.target.value)} /></Field><Field label="Replace with"><input required maxLength={100} value={rep} onChange={(e) => setRep(e.target.value)} /></Field></div>
      <ErrorNote error={act.error} /><div><button className="btn primary" disabled={act.busy}>Add rule</button></div>
    </form>
  );
}
