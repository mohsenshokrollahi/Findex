"use client";
import { useState } from "react";
import { Check, Confirm, Dialog, ErrorNote, Field, Loading, Page, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import { SOURCE_TYPES, sourceStatus, when } from "@/lib/format";
import type { Source } from "@/lib/types";
import { lines, rows as patternRows } from "@/lib/validation";

const EVERY = [[300, "Every 5 minutes"], [900, "Every 15 minutes"], [3600, "Every hour"], [21600, "Every 6 hours"], [86400, "Every day"]] as const;

export default function SourcesPage() {
  const { data, error, reload } = useLoad<Source[]>("/admin/sources", 5000);
  const [edit, setEdit] = useState<Source | "new" | null>(null);
  const [manage, setManage] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const open = data?.find((s) => s.id === manage);
  return (
    <Page title="Data sources" intro="The folders and servers Findex reads documents from. It never changes the originals." actions={<button className="btn primary" onClick={() => setEdit("new")}>Add source</button>}>
      {note && <p className="note" role="status">{note}</p>}
      <Loading of={data} error={error} />
      {data && <div className="card scroll">{data.length ? <table><thead><tr><th>Source</th><th>Status</th><th>Who can search it</th><th className="num">Documents</th><th>Last scan</th><th><span className="vh">Actions</span></th></tr></thead><tbody>
        {data.map((s) => { const st = sourceStatus(s); return <tr key={s.id}><td><b>{s.name}</b><small>{SOURCE_TYPES[s.type]}</small></td><td><span className={`st ${st.tone}`}>{st.text}</span></td>
          <td>{s.shared_with.length ? s.shared_with.map((g) => (g === "everyone" ? "Everyone" : g)).join(", ") : <span className="st warn">Nobody yet</span>}</td>
          <td className="num">{s.documents_indexed.toLocaleString("en-GB")}</td><td className="muted">{when(s.last_scan_at)}</td><td className="act"><button className="btn sm" aria-label={`Manage ${s.name}`} onClick={() => setManage(s.id)}>Manage</button></td></tr>; })}
      </tbody></table> : <div className="empty"><h2>No data sources yet</h2><p>Add a folder on this server, or a share on your network.</p></div>}</div>}
      {edit && <SourceForm source={edit === "new" ? null : edit} onClose={() => setEdit(null)} onSaved={(m) => { setNote(m); setEdit(null); reload(); }} />}
      {open && !edit && <Manage s={open} onClose={() => setManage(null)} onEdit={() => { setEdit(open); setManage(null); }} onChange={reload} />}
    </Page>
  );
}

function Manage({ s, onClose, onEdit, onChange }: { s: Source; onClose: () => void; onEdit: () => void; onChange: () => void }) {
  const act = useAction();
  const [msg, setMsg] = useState("");
  const [del, setDel] = useState(false);
  const go = (fn: () => Promise<string>) => act.run(async () => { setMsg(""); setMsg(await fn()); onChange(); });
  const p = `/admin/sources/${s.id}`;
  if (del) return <Confirm title={`Delete ${s.name}?`} action="Delete source" onClose={() => setDel(false)} onConfirm={async () => { await api(p, "DELETE"); onChange(); onClose(); }}><p>Its documents disappear from search and answers at once. The original files are not touched.</p></Confirm>;
  const st = sourceStatus(s);
  return (
    <Dialog title={s.name} onClose={onClose}>
      <p><span className={`st ${st.tone}`}>{st.text}</span></p>
      {s.last_error && <p className="note bad">{s.last_error}</p>}
      <dl className="cols small"><div><dt className="muted">Location</dt><dd style={{ margin: 0 }}>{[s.config.host, s.config.share, s.config.path].filter(Boolean).join(" / ")}</dd></div><div><dt className="muted">Files found</dt><dd style={{ margin: 0 }}>{s.documents}</dd></div><div><dt className="muted">Last scan</dt><dd style={{ margin: 0 }}>{when(s.last_scan_at)}</dd></div></dl>
      {msg && <p className="note" role="status">{msg}</p>}
      <ErrorNote error={act.error} />
      <div className="row">
        <button className="btn primary" disabled={act.busy || s.status === "disabled"} onClick={() => go(async () => { await api(`${p}/sync`, "POST"); return "The scan has started. New and changed files appear as they are indexed."; })}>Scan now</button>
        <button className="btn" onClick={onEdit}>Edit</button>
        <button className="btn" disabled={act.busy} onClick={() => go(async () => { const r = await api<{ ok: boolean; detail: string | null }>(`${p}/test`, "POST"); return r.ok ? "Findex can connect and sign in." : `Findex can't connect: ${r.detail}`; })}>Test connection</button>
        <button className="btn" disabled={act.busy} onClick={() => go(async () => { const r = await api<{ list_ok: boolean; read_ok: boolean; list_error: string | null; read_error: string | null }>(`${p}/validate`, "POST"); return r.list_ok && r.read_ok ? "Findex can list and read the files." : `There is a problem: ${r.list_error ?? r.read_error}`; })}>Check permissions</button>
        <button className="btn" disabled={act.busy} onClick={() => go(async () => { const r = await api<{ documents: number; repaired: number; removed: number }>(`${p}/consistency-check`, "POST"); return r.repaired + r.removed ? `${r.repaired} documents are being indexed again and ${r.removed} leftovers were removed.` : `All ${r.documents} documents match the search index.`; })}>Check index</button>
        <button className="btn" disabled={act.busy} onClick={() => go(async () => { const on = s.status === "disabled"; await api(`${p}/${on ? "enable" : "disable"}`, "POST"); return on ? "Scanning continues." : "Scanning is paused. Documents already indexed stay searchable."; })}>{s.status === "disabled" ? "Resume" : "Pause"}</button>
        <button className="btn danger" onClick={() => setDel(true)}>Delete</button>
      </div>
      <div className="row"><button className="btn quiet" onClick={onClose}>Close</button></div>
    </Dialog>
  );
}

export function SourceForm({ source, onClose, onSaved }: { source: Source | null; onClose: () => void; onSaved: (m: string) => void }) {
  const c = source?.config ?? {};
  const interval = source && typeof source.scan_schedule === "object" ? source.scan_schedule?.interval_seconds : undefined;
  const [type, setType] = useState(source?.type ?? "local_folder");
  const [f, setF] = useState({
    name: source?.name ?? "", path: String(c.path ?? (source ? "" : "/data")), host: String(c.host ?? ""), share: String(c.share ?? ""), port: String(c.port ?? ""), username: String(c.username ?? ""), password: "", tls: Boolean(c.tls ?? true),
    every: source ? String(interval ?? "custom") : "900", cron: typeof source?.scan_schedule === "string" ? source.scan_schedule : "0 2 * * *",
    include: source?.include_patterns.join("\n") ?? "", exclude: source?.exclude_patterns.join("\n") ?? "", ext: source?.extension_allowlist.join(", ") ?? "", max: String(source?.max_file_mb ?? 100), watch: source?.event_enabled ?? false,
  });
  const { busy, error, run } = useAction();
  const text = (k: keyof typeof f) => ({ value: String(f[k]), onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setF({ ...f, [k]: e.target.value }) });
  const server = type === "smb" || type === "ftp";
  const save = () => run(async () => {
    const config: Record<string, unknown> = server ? { host: f.host.trim(), path: f.path.trim(), username: f.username.trim(), ...(f.port ? { port: Number(f.port) } : {}), ...(type === "smb" ? { share: f.share.trim() } : { tls: f.tls }) } : { path: f.path.trim() };
    const every = Number(f.every);
    const options = { scan_schedule: f.every === "custom" ? f.cron.trim() : { interval_seconds: every }, include_patterns: patternRows(f.include), exclude_patterns: patternRows(f.exclude), extension_allowlist: lines(f.ext), max_file_mb: Number(f.max), ...(type === "local_folder" ? { event_enabled: f.watch } : {}) };
    const body = { name: f.name, config, password: f.password || null, options };
    if (source) {
      const r = await api<{ sharing_removed: boolean }>(`/admin/sources/${source.id}`, "PUT", body);
      onSaved(r.sharing_removed ? "Saved. The location changed, so nobody can search this source until data security shares it again." : "Saved.");
    } else {
      await api("/admin/sources", "POST", { ...body, type });
      onSaved("Added, and the first scan has started. Nobody can search it until data security gives a group access.");
    }
  });
  return (
    <Dialog title={source ? `Edit ${source.name}` : "Add a data source"} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <Field label="Name"><input required maxLength={255} placeholder="Engineering handbook" {...text("name")} /></Field>
        {!source && <Field label="Where are the files?"><select value={type} onChange={(e) => { setType(e.target.value); setF({ ...f, path: ["smb", "ftp"].includes(e.target.value) ? "" : "/data" }); }}>{Object.entries(SOURCE_TYPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>}
        {server && <div className="cols"><Field label="Server"><input required placeholder="files.example.internal" {...text("host")} /></Field>{type === "smb" ? <Field label="Share"><input required placeholder="Documents" {...text("share")} /></Field> : <Field label="Port" hint="Usually 21"><input inputMode="numeric" pattern="[0-9]*" {...text("port")} /></Field>}</div>}
        <Field label={server ? "Folder" : "Folder path"} hint={server ? "Leave empty for everything" : type === "nfs" ? "Mount the export below the documents folder on the server first" : "The documents folder on the server appears here as /data"}><input required={!server} {...text("path")} /></Field>
        {server && <><div className="cols"><Field label="Username"><input autoComplete="off" {...text("username")} /></Field><Field label="Password" hint={source?.password ? "Leave empty to keep the saved one" : "Stored encrypted"}><input type="password" autoComplete="new-password" {...text("password")} /></Field></div>
          {type === "ftp" && <Check label="Use encryption (FTPS)" hint="Without it, the password and files travel in the clear" checked={f.tls} onChange={(e) => setF({ ...f, tls: e.target.checked })} />}</>}
        <Field label="Look for changes"><select value={f.every} onChange={(e) => setF({ ...f, every: e.target.value })}>{EVERY.map(([v, l]) => <option key={v} value={v}>{l}</option>)}{interval && !EVERY.some(([v]) => v === interval) && <option value={interval}>Every {interval} seconds</option>}<option value="custom">Custom schedule</option></select></Field>
        {f.every === "custom" && <Field label="Schedule" hint="Five cron fields in UTC. 0 2 * * * means every night at 02:00."><input required {...text("cron")} /></Field>}
        <details><summary>More options</summary><div className="stack">
          <Field label="Only these files" hint="One pattern per line, such as policies/** or *.pdf. Empty means all."><textarea rows={2} {...text("include")} /></Field>
          <Field label="Skip these files" hint="One pattern per line, such as drafts/**"><textarea rows={2} {...text("exclude")} /></Field>
          <div className="cols"><Field label="File types" hint="Such as pdf, docx. Empty means all supported types."><input {...text("ext")} /></Field><Field label="Largest file (MB)"><input type="number" min={1} max={500} {...text("max")} /></Field></div>
          {type === "local_folder" && <Check label="Also react to changes at once" hint="Works for folders on the server's own disk" checked={f.watch} onChange={(e) => setF({ ...f, watch: e.target.checked })} />}
        </div></details>
        <ErrorNote error={error} />
        <div className="row"><button className="btn primary" disabled={busy}>{source ? "Save" : "Add source"}</button><button type="button" className="btn" onClick={onClose}>Cancel</button></div>
      </form>
    </Dialog>
  );
}
