"use client";
import { useState } from "react";
import { Dialog, ErrorNote, Field, GroupPicker, Loading, Page, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import { count } from "@/lib/format";
import type { Group } from "@/lib/types";

type Policy = { scope_type: string; scope_ref: string; label: string; groups: { id: string; name: string }[]; people: number };
const KIND: Record<string, string> = { source: "Whole source", folder: "Folder", document: "One document" };

export default function AccessPage() {
  const { data, error, reload } = useLoad<{ policies: Policy[]; groups: Group[] }>("/security/acl");
  const [edit, setEdit] = useState<Policy | "folder" | null>(null);
  const [note, setNote] = useState("");
  const act = useAction();
  const sources = data?.policies.filter((p) => p.scope_type === "source") ?? [];
  return (
    <Page title="Access" intro="Choose which groups can find and read each source. A rule for a folder replaces the rule of its source." actions={sources.length > 0 && <button className="btn primary" onClick={() => setEdit("folder")}>Add a folder rule</button>}>
      {note && <p className="note" role="status">{note}</p>}
      <p className="note warn">Permissions set on the original folders are not copied. Only the groups listed here have access.</p>
      <Loading of={data} error={error} />
      {data && <div className="card scroll">{data.policies.length ? <table><thead><tr><th>Documents</th><th>Groups with access</th><th className="num">People</th><th><span className="vh">Actions</span></th></tr></thead><tbody>
        {data.policies.map((p) => <tr key={p.scope_type + p.scope_ref}><td><b>{p.label}</b><small>{KIND[p.scope_type]}</small></td><td>{p.groups.length ? p.groups.map((g) => (g.name === "everyone" ? "Everyone" : g.name)).join(", ") : <span className="st warn">Nobody</span>}</td><td className="num">{p.people}</td><td className="act"><button className="btn sm" aria-label={`Change access to ${p.label}`} onClick={() => setEdit(p)}>Change</button></td></tr>)}
      </tbody></table> : <div className="empty">There are no data sources yet. An administrator adds them.</div>}</div>}
      {data && <section className="stack"><h2>Groups</h2><p className="muted">Administrators can&apos;t put people into a restricted group without your approval.</p><ErrorNote error={act.error} /><div className="card scroll"><table><thead><tr><th>Group</th><th className="num">People</th><th>New members</th><th><span className="vh">Actions</span></th></tr></thead><tbody>
        {data.groups.map((g) => <tr key={g.id}><td>{g.name === "everyone" ? "Everyone" : g.name}</td><td className="num">{g.members}</td><td>{g.restricted ? "Restricted, you approve them" : "Open, administrators add them"}</td><td className="act">{g.name !== "everyone" && <button className="btn sm" disabled={act.busy} onClick={() => act.run(async () => { await api(`/security/groups/${g.id}/restricted`, "PUT", { restricted: !g.restricted }); reload(); })}>{g.restricted ? "Make open" : "Make restricted"}</button>}</td></tr>)}
      </tbody></table></div></section>}
      {edit && data && <Edit policy={edit === "folder" ? null : edit} sources={sources} groups={data.groups} onClose={() => setEdit(null)} onSaved={(n) => { setNote(`Saved. It covers ${count(n, "document")}. People who lost access stop finding them now; new access can take a few minutes for large sources.`); setEdit(null); reload(); }} />}
    </Page>
  );
}

function Edit({ policy, sources, groups, onClose, onSaved }: { policy: Policy | null; sources: Policy[]; groups: Group[]; onClose: () => void; onSaved: (n: number) => void }) {
  const [gs, setGs] = useState(policy?.groups.map((g) => g.id) ?? []);
  const [src, setSrc] = useState(sources[0]?.scope_ref ?? "");
  const [folder, setFolder] = useState("");
  const { busy, error, run } = useAction();
  return (
    <Dialog title={policy ? `Access to ${policy.label}` : "Add a folder rule"} onClose={onClose}><form onSubmit={(e) => { e.preventDefault(); void run(async () => onSaved((await api<{ documents: number }>("/security/acl", "PUT", { scope_type: policy?.scope_type ?? "folder", scope_ref: policy?.scope_ref ?? `${src}:${folder}`, group_ids: gs })).documents)); }}>
      {!policy && <><Field label="Source"><select value={src} onChange={(e) => setSrc(e.target.value)}>{sources.map((s) => <option key={s.scope_ref} value={s.scope_ref}>{s.label}</option>)}</select></Field><Field label="Folder inside the source" hint="Such as /payroll/2026"><input required value={folder} onChange={(e) => setFolder(e.target.value)} /></Field></>}
      <GroupPicker legend="Groups with access" groups={groups} value={gs} onChange={setGs} />
      {gs.length === 0 && <p className="note warn">{policy?.scope_type === "source" ? "With no group selected, nobody can search these documents." : "With no group selected, this rule is removed and the rule above it applies again."}</p>}
      <ErrorNote error={error} /><div className="row"><button className="btn primary" disabled={busy}>Save</button><button type="button" className="btn" onClick={onClose}>Cancel</button></div>
    </form></Dialog>
  );
}
