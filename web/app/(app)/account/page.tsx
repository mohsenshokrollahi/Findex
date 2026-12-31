"use client";
import { useState } from "react";
import { useMe } from "@/components/Shell";
import { ErrorNote, Field, Page, useAction } from "@/components/ui";
import { api } from "@/lib/api";
import { ROLES } from "@/lib/format";
import { passwordProblem } from "@/lib/validation";

export default function AccountPage() {
  const me = useMe();
  const [cur, setCur] = useState("");
  const [pw, setPw] = useState("");
  const [again, setAgain] = useState("");
  const { busy, error, run } = useAction();
  const problem = pw && passwordProblem(pw) ? passwordProblem(pw) : again && again !== pw ? "The two new passwords are different" : null;
  return (
    <Page title="Your account" intro={`${me.username}, ${me.roles.map((r) => ROLES[r]).join(", ")}. Groups: ${me.groups.join(", ") || "none"}.`}>
      <form className="card pad stack narrow" onSubmit={(e) => { e.preventDefault(); void run(async () => { await api("/me/password", "POST", { current_password: cur, new_password: pw }); window.location.assign("/login?changed=1"); }); }}>
        <h2>Change your password</h2>
        <Field label="Current password"><input type="password" autoComplete="current-password" required value={cur} onChange={(e) => setCur(e.target.value)} /></Field>
        <Field label="New password" hint="12 to 128 characters. A few unrelated words work well."><input type="password" autoComplete="new-password" required value={pw} onChange={(e) => setPw(e.target.value)} /></Field>
        <Field label="New password again"><input type="password" autoComplete="new-password" required value={again} onChange={(e) => setAgain(e.target.value)} /></Field>
        {problem && <p className="bad small" role="status">{problem}</p>}
        <ErrorNote error={error} />
        <div className="row"><button className="btn primary" disabled={busy || !cur || !pw || pw !== again || !!problem}>Change password</button><span className="small muted">You&apos;ll be signed out everywhere.</span></div>
      </form>
    </Page>
  );
}
