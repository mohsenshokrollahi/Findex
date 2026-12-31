"use client";
import { useState } from "react";
import { ErrorNote, Field, Page, useAction } from "@/components/ui";
import { api } from "@/lib/api";
import { rows } from "@/lib/validation";

type Result = { overall: { recall_at_10: number; mrr: number }; queries: { query: string; recall_at_10: number; mrr: number }[] };

export default function EvaluationPage() {
  const [name, setName] = useState("");
  const [text, setText] = useState("");
  const [res, setRes] = useState<Result | null>(null);
  const { busy, error, run } = useAction();
  return (
    <Page title="Search quality" intro="Measure how well search finds documents you know are right. It uses your own access rights.">
      <form className="card pad stack" onSubmit={(e) => { e.preventDefault(); void run(async () => {
        const queries = rows(text).map((l) => { const [query, ids = ""] = l.split("|"); return { query: query.trim(), relevant_document_ids: ids.split(",").map((x) => x.trim()).filter(Boolean) }; });
        const { id } = await api<{ id: string }>("/admin/evaluations", "POST", { name, queries });
        setRes(await api<Result>(`/admin/evaluations/${id}`));
      }); }}>
        <Field label="Name of this set"><input required maxLength={255} value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="Questions" hint="One per line: the question, a vertical bar, then document IDs separated by commas"><textarea required rows={6} value={text} onChange={(e) => setText(e.target.value)} /></Field>
        <ErrorNote error={error} /><div><button className="btn primary" disabled={busy}>Measure</button></div>
      </form>
      {res && <div className="card scroll"><table><thead><tr><th>Question</th><th className="num">Found in first 10</th><th className="num">Rank score</th></tr></thead><tbody>
        <tr><td><b>All questions</b></td><td className="num"><b>{Math.round(res.overall.recall_at_10 * 100)}%</b></td><td className="num"><b>{res.overall.mrr.toFixed(2)}</b></td></tr>
        {res.queries.map((q, i) => <tr key={i}><td>{q.query}</td><td className="num">{Math.round(q.recall_at_10 * 100)}%</td><td className="num">{q.mrr.toFixed(2)}</td></tr>)}</tbody></table></div>}
    </Page>
  );
}
