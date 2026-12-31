"use client";
import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { api, ApiError } from "@/lib/api";
import { reasons } from "@/lib/format";

/** Loads JSON and keeps the last good value while it reloads. */
export function useLoad<T>(path: string | null, refreshMs = 0) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  useEffect(() => {
    if (!path) return;
    let live = true;
    const run = () => api<T>(path).then((d) => live && (setData(d), setError(null)), (e) => live && setError(e));
    run();
    const timer = refreshMs ? setInterval(() => !document.hidden && run(), refreshMs) : undefined;
    return () => { live = false; clearInterval(timer); };
  }, [path, tick, refreshMs]);
  return { data, error, reload };
}

/** Runs one action at a time and keeps its error for display. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run = useCallback(async (fn: () => Promise<unknown>): Promise<boolean> => {
    setBusy(true);
    setError(null);
    try { await fn(); return true; } catch (e) { setError(e); return false; } finally { setBusy(false); }
  }, []);
  return { busy, error, run, clear: useCallback(() => setError(null), []) };
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  const why = reasons(error);
  return (
    <div className="note bad" role="alert">
      {error instanceof Error ? error.message : "Something went wrong"}
      {why.length > 0 && <ul>{why.map((w) => <li key={w}>{w}</li>)}</ul>}
      {error instanceof ApiError && error.status >= 500 && error.traceId && <div className="small">Reference for support: {error.traceId}</div>}
    </div>
  );
}

export function Page({ title, intro, actions, children }: { title: string; intro?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <div className="page">
      <header><div><h1>{title}</h1>{intro && <p>{intro}</p>}</div>{actions && <div className="row">{actions}</div>}</header>
      {children}
    </div>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return <label className="field">{label}{children}{hint && <small>{hint}</small>}</label>;
}

export function Check({ label, hint, ...p }: { label: string; hint?: ReactNode } & React.InputHTMLAttributes<HTMLInputElement>) {
  return <label className="check"><input type="checkbox" {...p} /><span>{label}{hint && <small>{hint}</small>}</span></label>;
}

export function Dialog({ title, onClose, wide, children }: { title: string; onClose: () => void; wide?: boolean; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const d = ref.current!;
    if (!d.open) d.showModal();
    return () => d.close();
  }, []);
  return (
    <dialog ref={ref} aria-labelledby={id} className={wide ? "wide" : undefined} onCancel={(e) => { e.preventDefault(); onClose(); }}>
      <div><h2 id={id}>{title}</h2>{children}</div>
    </dialog>
  );
}

export function Confirm({ title, children, action, onConfirm, onClose }: { title: string; children: ReactNode; action: string; onConfirm: () => Promise<unknown>; onClose: () => void }) {
  const { busy, error, run } = useAction();
  return (
    <Dialog title={title} onClose={onClose}>
      <div className="stack">{children}</div>
      <ErrorNote error={error} />
      <div className="row"><button className="btn danger" disabled={busy} onClick={async () => { if (await run(onConfirm)) onClose(); }}>{action}</button><button className="btn" onClick={onClose}>Cancel</button></div>
    </Dialog>
  );
}

export function GroupPicker({ groups, value, onChange, legend }: { groups: { id: string; name: string; restricted?: boolean }[]; value: string[]; onChange: (v: string[]) => void; legend: string }) {
  return (
    <fieldset><legend>{legend}</legend>
      {groups.length === 0 && <span className="muted">There are no groups yet.</span>}
      {groups.map((g) => <Check key={g.id} label={g.name === "everyone" ? "Everyone with an account" : g.name} hint={g.restricted ? "Restricted: data security approves new members" : undefined}
        checked={value.includes(g.id)} onChange={(e) => onChange(e.target.checked ? [...value, g.id] : value.filter((x) => x !== g.id))} />)}
    </fieldset>
  );
}

export function Loading({ of, error }: { of: unknown; error: unknown }) {
  if (error) return <ErrorNote error={error} />;
  return of === null ? <p className="muted" role="status">Loading<span className="dots" /></p> : null;
}
