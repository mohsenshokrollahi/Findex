import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { ChatView } from "@/components/ChatView";
import { LoginForm } from "@/components/LoginForm";
import { Shell } from "@/components/Shell";
import SourcesPage from "@/app/(app)/admin/sources/page";
import PeoplePage from "@/app/(app)/admin/users/page";
import AccessPage from "@/app/(app)/security/acl/page";
import ApprovalsPage from "@/app/(app)/security/approvals/page";
import RetentionPage from "@/app/(app)/security/retention/page";
import { fail, mockApi, stream } from "./helpers";

let search = "";
let path = "/";
jest.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(search), usePathname: () => path }));
beforeEach(() => { search = ""; path = "/"; });

const cite = { n: 1, chunk_id: "k", document_id: "d", title: "travel.md", path: "/travel.md", location: "Travel", snippet: "premium economy", source: "Handbook" };
const result = { ...cite, matches: 1, modified_at: null };
const chat = (ev: [string, unknown][]) => ({ "GET /models": [{ id: "m", name: "Small", healthy: true, default: true }], "POST /conversations": { id: "c1" }, "POST /conversations/c1/messages": () => stream(ev) });
const type = (el: HTMLElement, value: string) => fireEvent.change(el, { target: { value } });

test("asking shows the answer, its source and the passage", async () => {
  const calls = mockApi({
    ...chat([["results", { results: [result, { ...result, document_id: "e", title: "other.md" }] }], ["token", { text: "Yes " }], ["done", { message_id: "a1", text: "Yes, you may [1].", citations: [cite], confidence: 81, model: "Small", unsupported: [] }]]),
    "GET /documents/d/preview": { title: "travel.md", path: "/travel.md", source: "Handbook", modified_at: null, text: "Staff may book premium economy.", highlight: { start: 15, end: 30 }, truncated: false },
    "POST /messages/a1/feedback": { status: "saved" },
  });
  render(<ChatView />);
  type(screen.getByLabelText("Your question"), "May I?");
  fireEvent.keyDown(screen.getByLabelText("Your question"), { key: "Enter" });
  fireEvent.click(await screen.findByRole("button", { name: "Show source 1" }));
  expect(document.getElementById("source-1")).toHaveClass("on");
  expect(screen.getByText(/Well supported/)).toBeInTheDocument();
  expect(screen.getByText("other.md")).toBeInTheDocument();
  fireEvent.click(within(document.getElementById("source-1")!).getByRole("button", { name: "Open passage" }));
  expect((await screen.findByText("premium economy", { selector: "mark" }))).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Helpful" }));
  expect(await screen.findByRole("button", { name: "Marked helpful" })).toBeInTheDocument();
  expect(calls.find((c) => c.path === "/conversations/c1/messages")!.body).toEqual({ question: "May I?", model_id: null });
});
test("a failed answer keeps the question in the box", async () => {
  mockApi(chat([["error", { error: { code: "NO_MODEL_AVAILABLE", message: "No model is available", trace_id: "t9", details: [] } }]]));
  render(<ChatView />);
  type(screen.getByLabelText("Your question"), "Why?");
  fireEvent.click(screen.getByRole("button", { name: "Ask" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("No model is availableReference for support: t9");
  expect(screen.getByLabelText("Your question")).toHaveValue("Why?");
});
test("a cut connection is not shown as a finished answer", async () => {
  mockApi(chat([["token", { text: "Half an" }]]));
  render(<ChatView />);
  type(screen.getByLabelText("Your question"), "Why?");
  fireEvent.click(screen.getByRole("button", { name: "Ask" }));
  expect(await screen.findByText("This answer was stopped before it was complete.")).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("connection was lost");
});
test("an earlier conversation opens, and hidden answers have no actions", async () => {
  search = "c=c7";
  mockApi({ "GET /models": [], "GET /conversations/c7": { messages: [{ role: "user", content: "Old question", citations: [], confidence: null }, { id: "x", role: "assistant", content: "Hidden.", withheld: true, citations: [], confidence: 50 }] } });
  render(<ChatView />);
  expect(await screen.findByText("Hidden.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "PDF" })).toBeNull();
  expect(screen.getByText(/No answer model is ready/)).toBeInTheDocument();
});

test("sign-in asks for a code when it is needed", async () => {
  const calls = mockApi({ "GET /branding": { login_title: "Welcome" }, "POST /auth/local": (c: { body: { code: string | null } }) => c.body.code ? fail(401, "UNAUTHENTICATED", "That code is not correct", [{ field: "code", reason: "invalid" }]) : fail(401, "UNAUTHENTICATED", "Enter the code", [{ field: "code", reason: "required" }]) });
  render(<LoginForm />);
  expect(await screen.findByText("Welcome")).toBeInTheDocument();
  type(screen.getByLabelText("Username"), "admin");
  type(screen.getByLabelText("Password"), "secret password");
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  type(await screen.findByLabelText("6-digit code"), "123456");
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("That code is not correct");
  expect(calls.at(-1)!.body).toEqual({ username: "admin", password: "secret password", code: "123456" });
});
test("first sign-in of an administrator sets up the second step", async () => {
  mockApi({ "GET /branding": {}, "POST /auth/local": { status: "mfa_setup", setup_token: "tok", secret: "ABC", otpauth_uri: "otpauth://totp/x?secret=ABC" }, "POST /auth/mfa/setup": fail(401, "UNAUTHENTICATED", "That code is not correct") });
  render(<LoginForm />);
  type(screen.getByLabelText("Username"), "admin");
  type(screen.getByLabelText("Password"), "x");
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("img", { name: /QR code/ })).toBeInTheDocument();
  type(screen.getByLabelText("6-digit code"), "000000");
  fireEvent.click(screen.getByRole("button", { name: "Finish and sign in" }));
  expect(await screen.findByRole("alert")).toBeInTheDocument();
});

const me = (permissions: string[], roles = ["user"]) => ({ id: "me", username: "ann", roles, groups: [], permissions });
test("the menu shows only what the role allows", async () => {
  mockApi({ "GET /me": me(["search", "conversation.manage", "audit.read"]) });
  render(<Shell><p>content</p></Shell>);
  const nav = await screen.findByRole("navigation", { name: "Main" });
  expect(within(nav).getAllByRole("link").map((a) => a.textContent)).toEqual(["Ask", "History", "Audit log"]);
});
test("a page without permission is replaced by an explanation", async () => {
  path = "/admin/users";
  mockApi({ "GET /me": me(["search"]) });
  render(<Shell><p>content</p></Shell>);
  expect(await screen.findByText("You don't have access to this page")).toBeInTheDocument();
  expect(screen.queryByText("content")).toBeNull();
});

const source = { id: "s", name: "HR", type: "local_folder", config: { path: "/data/hr" }, password: null, status: "enabled", scan_schedule: { interval_seconds: 900 }, include_patterns: [], exclude_patterns: [], extension_allowlist: [], max_file_mb: 100, event_enabled: false, last_scan_at: null, last_error: null, documents: 0, documents_indexed: 0, jobs_open: 0, shared_with: [] };
test("adding a source says that nobody can search it yet", async () => {
  const calls = mockApi({ "GET /admin/sources": [source], "POST /admin/sources": source });
  render(<SourcesPage />);
  expect(await screen.findByText("Nobody yet")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Add source" }));
  const d = screen.getByRole("dialog");
  type(within(d).getByLabelText("Name"), "Files");
  type(within(d).getByLabelText(/Where are the files/), "smb");
  type(within(d).getByLabelText("Server"), "nas.lan");
  type(within(d).getByLabelText("Share"), "docs");
  type(within(d).getByLabelText(/^Password/), "pw");
  fireEvent.click(within(d).getByRole("button", { name: "Add source" }));
  expect(await screen.findByText(/Nobody can search it until data security/)).toBeInTheDocument();
  expect(calls.find((c) => c.method === "POST")!.body).toMatchObject({ type: "smb", password: "pw", config: { host: "nas.lan", share: "docs" }, options: { scan_schedule: { interval_seconds: 900 } } });
});
test("a restricted group waits for approval", async () => {
  path = "/admin/users";
  const groups = [{ id: "g0", name: "everyone", restricted: false, members: 1 }, { id: "g1", name: "Payroll", restricted: true, members: 0 }];
  const calls = mockApi({ "GET /me": me(["user.manage"], ["admin"]), "GET /admin/users": [], "GET /admin/acl-groups": groups, "POST /admin/users": { id: "u", pending: ["Payroll"] } });
  render(<Shell><PeoplePage /></Shell>);
  await waitFor(() => expect(calls.some((c) => c.path === "/admin/acl-groups")).toBe(true));
  fireEvent.click(await screen.findByRole("button", { name: "New account" }));
  type(await screen.findByLabelText("Username"), "cleo");
  fireEvent.click(screen.getByRole("button", { name: "Generate" }));
  fireEvent.click(screen.getByLabelText(/Payroll/));
  fireEvent.click(screen.getByRole("button", { name: "Create account" }));
  expect(await screen.findByText(/Waiting for data security to approve: Payroll/)).toBeInTheDocument();
  expect(calls.at(-1)).toBeDefined();
  expect(calls.find((c) => c.method === "POST")!.body).toMatchObject({ username: "cleo", role: "user", group_ids: ["g0", "g1"] });
});
test("sharing a source", async () => {
  const calls = mockApi({ "GET /security/acl": { policies: [{ scope_type: "source", scope_ref: "s", label: "HR", groups: [], people: 0 }], groups: [{ id: "g1", name: "Staff", restricted: true, members: 3 }] }, "PUT /security/acl": { documents: 4 } });
  render(<AccessPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Change access to HR" }));
  expect(screen.getByText(/nobody can search these documents/)).toBeInTheDocument();
  fireEvent.click(screen.getByLabelText(/Staff/));
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText(/covers 4 documents/)).toBeInTheDocument();
  expect(calls.find((c) => c.method === "PUT")!.body).toEqual({ scope_type: "source", scope_ref: "s", group_ids: ["g1"] });
});
test("approving a request", async () => {
  const calls = mockApi({ "GET /security/approvals": [{ id: "r", kind: "group", role: null, group_name: "Payroll", username: "cleo", requested_by: "admin", created_at: "2026-01-01T00:00:00Z" }], "POST /security/approvals/r/approve": undefined });
  render(<ApprovalsPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Approve cleo: Join the group Payroll" }));
  await waitFor(() => expect(calls.some((c) => c.path === "/security/approvals/r/approve")).toBe(true));
});
test("settings are saved together and errors name the field", async () => {
  mockApi({ "GET /security/retention": { conversation_retention_days: 365, audit_retention_days: 365, record_query_text: false }, "PUT /security/retention": fail(400, "VALIDATION_ERROR", "Some settings are not valid", [{ field: "audit_retention_days", reason: "out_of_range" }]) });
  render(<RetentionPage />);
  type(await screen.findByLabelText(/Audit log/), "900");
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Audit retention days is outside the allowed range");
});
