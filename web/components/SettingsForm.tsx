"use client";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Check, ErrorNote, Field, Loading, useAction, useLoad } from "./ui";

export type Setting = { key: string; label: string; hint?: string; type: "number" | "text" | "area" | "check" | "select"; options?: [string, string][]; min?: number; max?: number; step?: number; scale?: number };

/** One card of settings: loads, edits and saves them together. */
export function SettingsForm({ title, path, fields }: { title: string; path: string; fields: Setting[] }) {
  const { data, error } = useLoad<Record<string, string | number | boolean>>(path);
  const [v, setV] = useState<Record<string, string | number | boolean> | null>(null);
  const [saved, setSaved] = useState(false);
  const act = useAction();
  // eslint-disable-next-line react-hooks/set-state-in-effect -- the loaded values become the editable copy
  useEffect(() => { if (data) setV(data); }, [data]);
  const set = (k: string, x: string | number | boolean) => { setSaved(false); setV({ ...v!, [k]: x }); };
  return (
    <form className="card pad stack narrow" onSubmit={(e) => { e.preventDefault(); void act.run(async () => { setV(await api(path, "PUT", v)); setSaved(true); }); }}>
      <h2>{title}</h2><Loading of={data} error={error} />
      {v && fields.map((f) => f.type === "check" ? <Check key={f.key} label={f.label} hint={f.hint} checked={Boolean(v[f.key])} onChange={(e) => set(f.key, e.target.checked)} /> : (
        <Field key={f.key} label={f.label} hint={f.hint}>
          {f.type === "select" ? <select value={String(v[f.key])} onChange={(e) => set(f.key, e.target.value)}>{f.options!.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
            : f.type === "area" ? <textarea rows={3} maxLength={f.max} value={String(v[f.key])} onChange={(e) => set(f.key, e.target.value)} />
              : f.type === "number" ? <input type="number" required min={f.min} max={f.max} step={f.step ?? 1} value={Number(v[f.key]) / (f.scale ?? 1)} onChange={(e) => set(f.key, Number(e.target.value) * (f.scale ?? 1))} />
                : <input maxLength={f.max} value={String(v[f.key])} onChange={(e) => set(f.key, e.target.value)} />}
        </Field>))}
      <ErrorNote error={act.error} />
      {v && <div className="row"><button className="btn primary" disabled={act.busy}>Save</button>{saved && <span className="st ok" role="status">Saved</span>}</div>}
    </form>
  );
}
