"use client";
import { useEffect, useState } from "react";
import { ErrorNote, Field, Loading, Page, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import { count } from "@/lib/format";
import { rows } from "@/lib/validation";

export default function ExclusionsPage() {
  const { data, error } = useLoad<{ patterns: string[] }>("/security/exclusions");
  const [text, setText] = useState("");
  const [note, setNote] = useState("");
  const act = useAction();
  // eslint-disable-next-line react-hooks/set-state-in-effect -- the loaded values become the editable copy
  useEffect(() => { if (data) setText(data.patterns.join("\n")); }, [data]);
  return (
    <Page title="Excluded files" intro="Files that Findex must never index, in any source.">
      <Loading of={data} error={error} />
      {data && <form className="card pad stack narrow" onSubmit={(e) => { e.preventDefault(); void act.run(async () => { const r = await api<{ documents: number }>("/security/exclusions", "PUT", { patterns: rows(text) }); setNote(`Saved. ${count(r.documents, "document")} changed. Excluded files left search at once.`); }); }}>
        <Field label="Patterns" hint="One per line. Examples: *.key, **/private/**, hr/disciplinary/**"><textarea rows={8} spellCheck={false} value={text} onChange={(e) => setText(e.target.value)} /></Field>
        {note && <p className="note" role="status">{note}</p>}<ErrorNote error={act.error} /><div><button className="btn primary" disabled={act.busy}>Save</button></div>
      </form>}
    </Page>
  );
}
