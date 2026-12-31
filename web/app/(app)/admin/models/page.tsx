"use client";
import { useRef, useState } from "react";
import { Confirm, Dialog, ErrorNote, Field, Loading, Page, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import { bytes } from "@/lib/format";
import type { Model, Upload } from "@/lib/types";
import { uploadModel } from "@/lib/upload";

type Limits = { max_bytes: number; chunk_bytes: number; fits_bytes: number };
const KIND: Record<string, string> = { generation: "Writes answers", embedding: "Finds matching text", rerank: "Sorts results" };
const STATE: Record<string, string> = { uploading: "Upload not finished", verifying: "Checking the file", importing: "Loading the model", ready: "Ready", failed: "Failed", cancelled: "Cancelled" };

export default function ModelsPage() {
  const models = useLoad<Model[]>("/admin/models", 10_000);
  const uploads = useLoad<Upload[]>("/admin/model-uploads", 5000);
  const [adding, setAdding] = useState(false);
  const [edit, setEdit] = useState<Model | null>(null);
  const [del, setDel] = useState<Model | null>(null);
  const act = useAction();
  const reload = () => { models.reload(); uploads.reload(); };
  const open = uploads.data?.filter((u) => u.state !== "ready" && u.state !== "cancelled") ?? [];
  const writers = models.data?.filter((m) => m.type === "generation") ?? [];
  return (
    <Page title="Models" intro="The language models that run on this server. Nothing is sent to an outside service." actions={<button className="btn primary" onClick={() => setAdding(true)}>Upload a model</button>}>
      <Loading of={models.data} error={models.error} /><ErrorNote error={act.error} />
      {models.data && writers.length === 0 && <div className="note warn"><b>Answers need a model.</b> Upload a GGUF file, for example an instruction-tuned model of 1 to 3 billion parameters for a server without a graphics card.</div>}
      {models.data && <div className="card scroll"><table><thead><tr><th>Model</th><th>Job</th><th>Status</th><th><span className="vh">Actions</span></th></tr></thead><tbody>
        {models.data.map((m) => <tr key={m.id}><td><b>{m.name}</b><small>{m.identifier}</small></td><td>{KIND[m.type]}</td><td>{!m.enabled ? <span className="st off">Switched off</span> : m.health_state === "unhealthy" ? <span className="st bad">Not answering</span> : <span className="st ok">Ready</span>}</td>
          <td className="act">{m.type === "generation" && <><button className="btn sm" onClick={() => setEdit(m)}>Edit</button> <button className="btn sm" disabled={act.busy} onClick={() => act.run(async () => { await api(`/admin/models/${m.id}/${m.enabled ? "disable" : "enable"}`, "POST"); reload(); })}>{m.enabled ? "Switch off" : "Switch on"}</button> <button className="btn sm danger" onClick={() => setDel(m)}>Delete</button></>}</td></tr>)}
      </tbody></table></div>}
      {open.length > 0 && <section className="stack"><h2>Uploads</h2><div className="card scroll"><table><thead><tr><th>File</th><th>Status</th><th><span className="vh">Actions</span></th></tr></thead><tbody>
        {open.map((u) => <tr key={u.id}><td>{u.display_name}<small>{u.filename}, {bytes(u.size_bytes)}</small></td><td>{STATE[u.state] ?? u.state}{u.state === "uploading" && `, ${Math.floor((u.received_bytes / u.size_bytes) * 100)}%`}{u.error && <small className="bad">{u.error}</small>}</td><td className="act">{u.state === "uploading" && <button className="btn sm" disabled={act.busy} onClick={() => act.run(async () => { await api(`/admin/model-uploads/${u.id}`, "DELETE"); reload(); })}>Cancel</button>}</td></tr>)}
      </tbody></table></div></section>}
      {adding && <UploadForm unfinished={open.filter((u) => u.state === "uploading")} onClose={() => { setAdding(false); reload(); }} />}
      {edit && <EditModel m={edit} others={writers.filter((x) => x.id !== edit.id)} onClose={() => { setEdit(null); reload(); }} />}
      {del && <Confirm title={`Delete ${del.name}?`} action="Delete model" onClose={() => setDel(null)} onConfirm={async () => { await api(`/admin/models/${del.id}`, "DELETE"); reload(); }}><p>The model file is removed from the server. Earlier answers stay in people&apos;s history.</p></Confirm>}
    </Page>
  );
}

function UploadForm({ unfinished, onClose }: { unfinished: Upload[]; onClose: () => void }) {
  const limits = useLoad<Limits>("/admin/model-uploads/limits").data;
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [licence, setLicence] = useState("");
  const [done, setDone] = useState<number | null>(null);
  const [finished, setFinished] = useState(false);
  const abort = useRef<AbortController | null>(null);
  const { busy, error, run } = useAction();
  const resume = file ? unfinished.find((u) => u.filename === file.name && u.size_bytes === file.size) : undefined;
  const heavy = file && limits && limits.fits_bytes && file.size > limits.fits_bytes;
  const start = () => run(async () => {
    abort.current = new AbortController();
    setDone(resume?.received_bytes ?? 0);
    await uploadModel(file!, { display_name: name, licence }, { chunk: Math.min(limits?.chunk_bytes ?? 8 << 20, 16 << 20), signal: abort.current.signal, onProgress: setDone, resume });
    setFinished(true);
  });
  const close = () => { abort.current?.abort(); onClose(); };
  return (
    <Dialog title="Upload a model" onClose={close}>
      {finished ? <><p className="note">The file arrived. Findex is checking and loading it, which takes a few minutes. It appears in the list when it&apos;s ready.</p><div className="row"><button className="btn primary" onClick={onClose}>Done</button></div></> : (
        <form onSubmit={(e) => { e.preventDefault(); void start(); }}>
          <Field label="Model file" hint={limits ? `A .gguf file of up to ${bytes(limits.max_bytes)}. This server has memory for about ${bytes(limits.fits_bytes)}.` : "A .gguf file"}><input type="file" accept=".gguf" required disabled={busy} onChange={(e) => { const f = e.target.files?.[0] ?? null; setFile(f); if (f && !name) setName(f.name.replace(/\.gguf$/i, "").slice(0, 128)); }} /></Field>
          {heavy && <p className="note warn">This file is probably too large for the memory this server has free now.</p>}
          {resume && <p className="note">Part of this file is already here. The upload continues from {bytes(resume.received_bytes)}.</p>}
          <Field label="Name people see"><input required maxLength={128} disabled={busy || !!resume} value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Licence" hint="As stated where you downloaded it, such as Apache-2.0"><input required={!resume} maxLength={128} disabled={busy || !!resume} value={licence} onChange={(e) => setLicence(e.target.value)} /></Field>
          {busy && done !== null && file && <div role="status"><progress max={file.size} value={done} aria-label="Upload progress" /><span className="small muted">{bytes(done)} of {bytes(file.size)}. Keep this page open.</span></div>}
          <ErrorNote error={error} />
          <div className="row"><button className="btn primary" disabled={busy || !file}>{resume ? "Continue upload" : "Upload"}</button><button type="button" className="btn" onClick={close}>{busy ? "Stop" : "Cancel"}</button></div>
        </form>)}
    </Dialog>
  );
}

function EditModel({ m, others, onClose }: { m: Model; others: Model[]; onClose: () => void }) {
  const [f, setF] = useState({ name: m.name, temperature: m.config.temperature, context_window: m.config.context_window, max_output_tokens: m.config.max_output_tokens, fallback: m.fallback_model_id ?? "", parallel: m.concurrency_limit });
  const { busy, error, run } = useAction();
  const num = (k: "temperature" | "context_window" | "max_output_tokens" | "parallel") => ({ type: "number", value: f[k], onChange: (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: Number(e.target.value) }) });
  return (
    <Dialog title={`Edit ${m.name}`} onClose={onClose}><form onSubmit={async (e) => { e.preventDefault(); if (await run(() => api(`/admin/models/${m.id}`, "PUT", { display_name: f.name, config: { temperature: f.temperature, context_window: f.context_window, max_output_tokens: f.max_output_tokens }, fallback_model_id: f.fallback || null, concurrency_limit: f.parallel }))) onClose(); }}>
      <Field label="Name people see"><input required maxLength={128} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
      <Field label="If it doesn't answer, use"><select value={f.fallback} onChange={(e) => setF({ ...f, fallback: e.target.value })}><option value="">No other model</option>{others.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>
      <div className="cols"><Field label="Creativity" hint="0 keeps closest to the documents"><input step={0.1} min={0} max={2} {...num("temperature")} /></Field><Field label="Answers at the same time"><input min={1} max={1000} {...num("parallel")} /></Field></div>
      <div className="cols"><Field label="Context (tokens)" hint="Larger reads more, but needs more memory"><input min={512} {...num("context_window")} /></Field><Field label="Longest answer (tokens)"><input min={16} {...num("max_output_tokens")} /></Field></div>
      <ErrorNote error={error} /><div className="row"><button className="btn primary" disabled={busy}>Save</button><button type="button" className="btn" onClick={onClose}>Cancel</button></div>
    </form></Dialog>
  );
}
