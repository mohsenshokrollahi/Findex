"use client";
import { useState } from "react";
import { Confirm, ErrorNote, Field, Page, useAction } from "@/components/ui";
import { api, saveBlob } from "@/lib/api";

export default function PersonalDataPage() {
  const [name, setName] = useState("");
  const [ask, setAsk] = useState(false);
  const [note, setNote] = useState("");
  const act = useAction();
  return (
    <Page title="Personal data" intro="Answer a person who asks what Findex keeps about them, or who wants it erased.">
      <form className="card pad stack narrow" onSubmit={(e) => { e.preventDefault(); void act.run(async () => { const d = await api("/security/dsr/access", "POST", { username: name }); saveBlob(new Blob([JSON.stringify(d, null, 2)], { type: "application/json" }), "personal-data.json"); setNote("The file was saved to your computer. It contains personal data, so store and send it securely."); }); }}>
        <Field label="Username"><input required value={name} onChange={(e) => { setName(e.target.value); setNote(""); }} /></Field>
        <p className="muted small">The export holds the account, questions and answers, feedback, saved searches, model use and audit entries.</p>
        {note && <p className="note" role="status">{note}</p>}<ErrorNote error={act.error} />
        <div className="row"><button className="btn primary" disabled={act.busy}>Export data</button><button type="button" className="btn danger" disabled={!name.trim()} onClick={() => setAsk(true)}>Erase data</button></div>
      </form>
      {ask && <Confirm title={`Erase the data of ${name}?`} action="Erase" onClose={() => setAsk(false)} onConfirm={async () => { await api("/security/dsr/deletion", "POST", { username: name }); setNote(`The questions, answers, feedback and saved searches of ${name} were erased.`); }}><p>This removes all their conversations, feedback and saved searches, and can&apos;t be undone. The account and the audit log stay. Backups keep the data until they expire.</p></Confirm>}
    </Page>
  );
}
