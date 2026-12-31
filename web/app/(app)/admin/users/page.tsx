"use client";
import { useState } from "react";
import { useMe } from "@/components/Shell";
import { Confirm, Dialog, ErrorNote, Field, GroupPicker, Loading, Page, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import { ROLES } from "@/lib/format";
import type { Group, User } from "@/lib/types";
import { generatePassword, passwordProblem } from "@/lib/validation";

const waiting = (p: string[]) => `Waiting for data security to approve: ${p.map((x) => ROLES[x] ?? x).join(", ")}.`;

export default function PeoplePage() {
  const users = useLoad<User[]>("/admin/users");
  const groups = useLoad<Group[]>("/admin/acl-groups");
  const [edit, setEdit] = useState<User | "new" | null>(null);
  const [reset, setReset] = useState<User | null>(null);
  const [del, setDel] = useState<User | null>(null);
  const [note, setNote] = useState("");
  const [q, setQ] = useState("");
  const me = useMe();
  const done = (m: string) => { setNote(m); setEdit(null); setReset(null); users.reload(); groups.reload(); };
  const rows = users.data?.filter((u) => u.username.toLowerCase().includes(q.toLowerCase()));
  return (
    <Page title="People" intro="Accounts, roles and groups. Groups decide which documents someone can find." actions={<><input className="pick" type="search" aria-label="Find a person" placeholder="Find a person" value={q} onChange={(e) => setQ(e.target.value)} /><button className="btn primary" onClick={() => setEdit("new")}>New account</button></>}>
      {note && <p className="note" role="status">{note}</p>}
      <Loading of={users.data} error={users.error} />
      {rows && <div className="card scroll"><table><thead><tr><th>Person</th><th>Role</th><th>Groups</th><th><span className="vh">Actions</span></th></tr></thead><tbody>
        {rows.map((u) => { const sec = u.roles.includes("data_security"); return <tr key={u.id}><td><b>{u.username}</b>{u.locked && <small className="bad">Locked after wrong passwords</small>}{u.pending.length > 0 && <small>Waiting for approval: {u.pending.map((p) => (p.kind === "password_reset" ? "new password" : ROLES[p.name ?? ""] ?? p.name)).join(", ")}</small>}</td><td>{u.roles.map((r) => ROLES[r]).join(", ")}</td><td>{u.groups.map((g) => (g.name === "everyone" ? "Everyone" : g.name)).join(", ")}</td>
          <td className="act"><button className="btn sm" onClick={() => setEdit(u)}>Edit</button> <button className="btn sm" disabled={sec} title={sec ? "Data security officers change their own password" : undefined} onClick={() => setReset(u)}>Password</button> <button className="btn sm danger" disabled={sec || u.id === me.id} onClick={() => setDel(u)}>Delete</button></td></tr>; })}
      </tbody></table></div>}
      {edit && groups.data && <AccountForm user={edit === "new" ? null : edit} groups={groups.data} onGroups={groups.reload} onClose={() => setEdit(null)} onDone={done} />}
      {reset && <ResetForm user={reset} onClose={() => setReset(null)} onDone={done} />}
      {del && <Confirm title={`Delete ${del.username}?`} action="Delete account" onClose={() => setDel(null)} onConfirm={async () => { await api(`/admin/users/${del.id}`, "DELETE"); done(`${del.username} was deleted.`); }}><p>They are signed out at once, and their conversations are removed. Audit log entries stay.</p></Confirm>}
    </Page>
  );
}

function PasswordField({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return <Field label="Password" hint="12 to 128 characters. Give it to the person privately and ask them to change it."><span className="row" style={{ flexWrap: "nowrap" }}><input required autoComplete="off" spellCheck={false} value={value} onChange={(e) => onChange(e.target.value)} /><button type="button" className="btn" onClick={() => onChange(generatePassword())}>Generate</button></span></Field>;
}

function AccountForm({ user, groups, onGroups, onClose, onDone }: { user: User | null; groups: Group[]; onGroups: () => void; onClose: () => void; onDone: (m: string) => void }) {
  const [name, setName] = useState(user?.username ?? "");
  const [pw, setPw] = useState("");
  const [role, setRole] = useState(user?.roles[0] ?? "user");
  const [gs, setGs] = useState(user?.groups.map((g) => g.id) ?? groups.filter((g) => g.name === "everyone").map((g) => g.id));
  const [fresh, setFresh] = useState("");
  const { busy, error, run } = useAction();
  const sec = user?.roles.includes("data_security");
  const save = () => run(async () => {
    let pending: string[] = [];
    if (user) {
      if (role !== user.roles[0]) pending = (await api<{ pending: string[] }>(`/admin/users/${user.id}/roles`, "PUT", { role })).pending;
      pending = [...pending, ...(await api<{ pending: string[] }>(`/admin/users/${user.id}/groups`, "PUT", { group_ids: gs })).pending];
    } else pending = (await api<{ pending: string[] }>("/admin/users", "POST", { username: name, password: pw, role, group_ids: gs })).pending;
    onDone(`${user ? "Saved" : `${name} was created`}. ${pending.length ? waiting(pending) : ""}`);
  });
  const addGroup = () => run(async () => { const g = await api<Group>("/admin/acl-groups", "POST", { name: fresh }); setFresh(""); setGs([...gs, g.id]); onGroups(); });
  return (
    <Dialog title={user ? `Edit ${user.username}` : "New account"} onClose={onClose}><form onSubmit={(e) => { e.preventDefault(); void save(); }}>
      {!user && <><Field label="Username"><input required maxLength={255} autoComplete="off" autoCapitalize="none" value={name} onChange={(e) => setName(e.target.value)} /></Field><PasswordField value={pw} onChange={setPw} /></>}
      <Field label="Role" hint={role === "data_security" ? "Another data security officer has to approve this role" : role === "admin" ? "Manages sources, models and accounts. Can't change who sees which documents." : "Can ask questions and read documents shared with their groups"}><select value={role} disabled={sec} onChange={(e) => setRole(e.target.value)}>{Object.entries(ROLES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
      <GroupPicker legend="Groups" groups={groups} value={gs} onChange={setGs} />
      <div className="row"><input className="pick grow" aria-label="New group name" placeholder="New group" maxLength={255} value={fresh} onChange={(e) => setFresh(e.target.value)} /><button type="button" className="btn" disabled={!fresh.trim() || busy} onClick={addGroup}>Create group</button></div>
      <ErrorNote error={error} /><div className="row"><button className="btn primary" disabled={busy || (!user && !!passwordProblem(pw))}>{user ? "Save" : "Create account"}</button><button type="button" className="btn" onClick={onClose}>Cancel</button></div>
    </form></Dialog>
  );
}

function ResetForm({ user, onClose, onDone }: { user: User; onClose: () => void; onDone: (m: string) => void }) {
  const [pw, setPw] = useState("");
  const { busy, error, run } = useAction();
  return (
    <Dialog title={`New password for ${user.username}`} onClose={onClose}><form onSubmit={(e) => { e.preventDefault(); void run(async () => { const r = await api<{ pending: boolean }>(`/admin/users/${user.id}/password`, "POST", { password: pw }); onDone(r.pending ? `${user.username} belongs to a restricted group, so data security has to approve the new password first.` : `${user.username} has a new password and was signed out everywhere.`); }); }}>
      <PasswordField value={pw} onChange={setPw} /><ErrorNote error={error} />
      <div className="row"><button className="btn primary" disabled={busy || !!passwordProblem(pw)}>Set password</button><button type="button" className="btn" onClick={onClose}>Cancel</button></div>
    </form></Dialog>
  );
}
