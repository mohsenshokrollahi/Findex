"use client";
import { ErrorNote, Loading, Page, useAction, useLoad } from "@/components/ui";
import { api } from "@/lib/api";
import { ROLES, when } from "@/lib/format";

type Request = { id: string; kind: string; role: string | null; group_name: string | null; username: string; requested_by: string | null; created_at: string };
export const describe = (r: Request) => r.kind === "group" ? `Join the group ${r.group_name}` : r.kind === "role" ? `Get the role ${ROLES[r.role ?? ""] ?? r.role}` : "Get a new password, set by the administrator";

export default function ApprovalsPage() {
  const { data, error, reload } = useLoad<Request[]>("/security/approvals", 15_000);
  const act = useAction();
  const decide = (id: string, what: string) => act.run(async () => { await api(`/security/approvals/${id}/${what}`, "POST"); reload(); });
  return (
    <Page title="Approvals" intro="Administrators ask here before someone gets into a restricted group. Check with the person or their manager if a request surprises you.">
      <ErrorNote error={act.error} /><Loading of={data} error={error} />
      {data && <div className="card scroll">{data.length ? <table><thead><tr><th>Person</th><th>Request</th><th>Asked by</th><th>When</th><th><span className="vh">Actions</span></th></tr></thead><tbody>
        {data.map((r) => <tr key={r.id}><td><b>{r.username}</b></td><td>{describe(r)}</td><td>{r.requested_by ?? "Deleted account"}</td><td className="muted">{when(r.created_at)}</td><td className="act"><button className="btn sm primary" disabled={act.busy} aria-label={`Approve ${r.username}: ${describe(r)}`} onClick={() => decide(r.id, "approve")}>Approve</button> <button className="btn sm" disabled={act.busy} aria-label={`Reject ${r.username}: ${describe(r)}`} onClick={() => decide(r.id, "reject")}>Reject</button></td></tr>)}
      </tbody></table> : <div className="empty">Nothing is waiting for you.</div>}</div>}
    </Page>
  );
}
