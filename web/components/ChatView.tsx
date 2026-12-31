"use client";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, apiFetch, ApiError, download } from "@/lib/api";
import { confidence, when } from "@/lib/format";
import { readEvents } from "@/lib/sse";
import type { Citation, Message, Result } from "@/lib/types";
import { Markdown } from "./Markdown";
import { PreviewDialog } from "./PreviewDialog";
import { ErrorNote, useAction, useLoad } from "./ui";

type ModelOption = { id: string; name: string; healthy: boolean; default: boolean };
const STARTERS = ["What is our policy on working from home?", "How do I request annual leave?", "Who approves travel expenses?"];

export function ChatView() {
  const wanted = useSearchParams().get("c");
  const [cid, setCid] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [results, setResults] = useState<Result[]>([]);
  const [draft, setDraft] = useState("");
  const [model, setModel] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [picked, setPicked] = useState<{ m: number; n: number } | null>(null);
  const [open, setOpen] = useState<{ doc: string; chunk?: string } | null>(null);
  const abort = useRef<AbortController | null>(null);
  const shown = useRef<string | null>(null);
  const end = useRef<HTMLDivElement>(null);
  const models = useLoad<ModelOption[]>("/models").data;

  const reset = useCallback(() => {
    abort.current?.abort();
    shown.current = null;
    setCid(null); setMessages([]); setResults([]); setError(null); setNotice(""); setPicked(null); setDraft("");
  }, []);

  useEffect(() => {
    if (wanted === shown.current) return;
    if (!wanted) { reset(); return; } // eslint-disable-line react-hooks/set-state-in-effect -- the address decides which conversation is shown
    shown.current = wanted;
    api<{ messages: Message[] }>(`/conversations/${wanted}`).then((c) => { setCid(wanted); setMessages(c.messages); setResults([]); }, setError);
  }, [wanted, reset]);
  useEffect(() => () => abort.current?.abort(), []);

  const last = messages.length - 1;
  const patch = (m: Partial<Message>) => setMessages((ms) => ms.map((x, i) => (i === ms.length - 1 ? { ...x, ...m } : x)));

  async function ask(question: string) {
    const q = question.trim();
    if (!q || busy) return;
    setBusy(true); setError(null); setNotice(""); setPicked(null); setResults([]);
    setMessages((ms) => [...ms, { role: "user", content: q, citations: [], confidence: null }, { role: "assistant", content: "", citations: [], confidence: null }]);
    setDraft("");
    setTimeout(() => end.current?.scrollIntoView?.({ block: "end" }), 0);
    const ctl = new AbortController();
    abort.current = ctl;
    let text = "";
    try {
      let id = cid;
      if (!id) {
        id = (await api<{ id: string }>("/conversations", "POST", {})).id;
        setCid(id);
        shown.current = id;
        window.history.replaceState(null, "", `/?c=${id}`);
      }
      const r = await apiFetch(`/conversations/${id}/messages`, { method: "POST", signal: ctl.signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question: q, model_id: model || null }) });
      let finished = false;
      for await (const { event, data } of readEvents(r.body!)) {
        if (event === "results") setResults(data.results as Result[]);
        else if (event === "notice") setNotice(String(data.notice));
        else if (event === "token") { text += data.text; patch({ content: text }); }
        else if (event === "done") {
          finished = true;
          patch({ id: String(data.message_id), content: String(data.text), citations: data.citations as Citation[], confidence: data.confidence as number, model: data.model as string | null, unsupported: data.unsupported as string[] });
        } else if (event === "error") {
          const e = (data as { error: { code: string; message: string; trace_id: string } }).error;
          throw new ApiError(503, e.code, e.message, e.trace_id);
        }
      }
      if (!finished) throw new ApiError(0, "OFFLINE", "The connection was lost before the answer was complete.");
    } catch (e) {
      if (ctl.signal.aborted) patch({ incomplete: true });
      else {
        setError(e);
        if (!text) { setMessages((ms) => ms.slice(0, -2)); setDraft(q); } else patch({ incomplete: true });
      }
    } finally {
      setBusy(false);
    }
  }

  const evidence = messages[picked?.m ?? last]?.role === "assistant" ? messages[picked?.m ?? last].citations : [];
  const cited = new Set(evidence.map((c) => c.document_id));
  const others = results.filter((r) => !cited.has(r.document_id));
  const pick = (m: number, n: number) => {
    setPicked({ m, n });
    setTimeout(() => document.getElementById(`source-${n}`)?.scrollIntoView?.({ block: "nearest" }), 0);
  };
  const noModel = models?.length === 0;

  return (
    <div className="ask">
      <section className="talk" aria-label="Conversation">
        <div className="top">
          <h1>{messages[0]?.content ?? "New question"}</h1>
          <div className="row" style={{ flexWrap: "nowrap" }}>
            {models && models.length > 1 && <select className="pick" aria-label="Answer model" value={model} onChange={(e) => setModel(e.target.value)}>
              <option value="">Usual model</option>{models.map((m) => <option key={m.id} value={m.id}>{m.name}{m.healthy ? "" : " (not answering)"}</option>)}
            </select>}
            {messages.length > 0 && <button className="btn" onClick={() => { reset(); window.history.replaceState(null, "", "/"); }}>New question</button>}
          </div>
        </div>
        <div className="thread"><div>
          {messages.length === 0 && <div className="stack"><h2 style={{ fontSize: 26 }}>What would you like to know?</h2><p className="muted">Findex searches the documents you have access to, answers in plain language, and shows where each part came from.</p>
            <div className="starters">{STARTERS.map((s) => <button key={s} className="btn" onClick={() => ask(s)} disabled={noModel}>{s}</button>)}</div></div>}
          {messages.map((m, i) => m.role === "user" ? <h2 key={i} className="question">{m.content}</h2> : (
            <article key={i} className="answer" aria-label="Answer" aria-busy={busy && i === last}>
              {m.content ? <Markdown text={m.content} cites={m.citations.map((c) => c.n)} active={(picked?.m ?? last) === i ? picked?.n : null} onCite={(n) => pick(i, n)} />
                : busy && i === last && <p className="muted" role="status">{results.length ? "Reading the matching documents" : "Searching your documents"}<span className="dots" /></p>}
              {(!busy || i !== last) && <Footer m={m} cid={cid} />}
            </article>
          ))}
          {notice && <p className="note warn" role="status">{notice}</p>}
          <ErrorNote error={error} />
          {noModel && <p className="note warn">No answer model is ready yet. An administrator can upload one on the Models page.</p>}
          <div ref={end} />
        </div></div>
        <div className="compose">
          <form className="card" onSubmit={(e) => { e.preventDefault(); void ask(draft); }}>
            <label className="vh" htmlFor="q">Your question</label>
            <textarea id="q" rows={2} maxLength={16000} placeholder={messages.length ? "Ask a follow-up question" : "Ask about your documents"} value={draft} onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void ask(draft); } }} />
            <div className="row between"><span className="small muted">Shift and Enter for a new line</span>
              {busy ? <button type="button" className="btn" onClick={() => abort.current?.abort()}>Stop</button> : <button className="btn primary" disabled={!draft.trim() || noModel}>Ask</button>}</div>
          </form>
          <p className="small muted">Answers are written by a language model and can be wrong. Check the sources before you act on them.</p>
        </div>
      </section>
      <aside className="evidence" aria-label="Sources"><div className="stack">
        {evidence.length > 0 && <><h2>Sources for this answer</h2>{evidence.map((c) => (
          <div key={c.n} id={`source-${c.n}`} className={`doc${picked?.n === c.n ? " on" : ""}`}>
            <div className="row" style={{ flexWrap: "nowrap", alignItems: "flex-start" }}><span className="cite" style={{ display: "grid", placeItems: "center", margin: 0 }}>{c.n}</span><h3>{c.title}</h3></div>
            <span className="small muted">{[c.location || c.path, c.source, c.modified_at && `changed ${when(c.modified_at)}`].filter(Boolean).join(", ")}</span>
            {c.snippet && <p className="small">{c.snippet}</p>}
            <button className="btn quiet sm" onClick={() => setOpen({ doc: c.document_id, chunk: c.chunk_id })}>Open passage</button>
          </div>))}</>}
        {others.length > 0 && <><h2>{evidence.length ? "Also matching" : "Matching documents"}</h2>{others.map((r) => (
          <div key={r.document_id} className="doc"><h3>{r.title}</h3><span className="small muted">{r.location || r.path}, {r.source}</span><p className="small">{r.snippet}</p>
            <button className="btn quiet sm" onClick={() => setOpen({ doc: r.document_id, chunk: r.chunk_id })}>Open passage</button></div>))}</>}
        {evidence.length === 0 && others.length === 0 && <><h2>Sources</h2><p className="muted">The passages behind each answer appear here, so you can check them.</p></>}
      </div></aside>
      {open && <PreviewDialog documentId={open.doc} chunkId={open.chunk} onClose={() => setOpen(null)} />}
    </div>
  );
}

function Footer({ m, cid }: { m: Message; cid: string | null }) {
  const [rating, setRating] = useState(m.rating ?? 0);
  const { error, run, busy } = useAction();
  if (m.withheld) return null;
  const rate = (r: number) => run(async () => { await api(`/messages/${m.id}/feedback`, "POST", { rating: r }); setRating(r); });
  const save = (format: string) => run(() => download("/exports", { conversation_id: cid, message_id: m.id, format }, `findex-answer.${format}`));
  return (
    <div className="stack">
      {m.incomplete && <p className="note warn">This answer was stopped before it was complete.</p>}
      {m.unsupported && m.unsupported.length > 0 && <details><summary>{m.unsupported.length === 1 ? "1 sentence has" : `${m.unsupported.length} sentences have`} no source</summary><div className="note warn"><ul>{m.unsupported.map((s, i) => <li key={i}>{s}</li>)}</ul></div></details>}
      <div className="row between small">
        <span className="muted" title="An estimate from how well the sources match and how much of the answer they cover">{m.confidence !== null && m.citations.length > 0 && <>{confidence(m.confidence)} ({m.confidence} of 100, estimate)</>}{m.model && `${m.citations.length ? ", " : ""}${m.model}`}</span>
        {m.id && <span className="row" style={{ gap: 2 }}>
          <button className="btn quiet sm" aria-pressed={rating === 1} disabled={busy} onClick={() => rate(1)}>{rating === 1 ? "Marked helpful" : "Helpful"}</button>
          <button className="btn quiet sm" aria-pressed={rating === -1} disabled={busy} onClick={() => rate(-1)}>{rating === -1 ? "Marked not helpful" : "Not helpful"}</button>
          <button className="btn quiet sm" disabled={busy} onClick={() => save("pdf")}>PDF</button><button className="btn quiet sm" disabled={busy} onClick={() => save("csv")}>CSV</button></span>}
      </div>
      <ErrorNote error={error} />
    </div>
  );
}
