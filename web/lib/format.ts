import { ApiError } from "./api";

export const ROLES: Record<string, string> = { user: "User", power_user: "Power user", admin: "Administrator", data_security: "Data security" };
export const SOURCE_TYPES: Record<string, string> = { local_folder: "Folder on this server", smb: "Windows share (SMB)", nfs: "NFS share", ftp: "FTP or FTPS server" };

export function when(iso: string | null | undefined, now = new Date()): string {
  if (!iso) return "Never";
  const d = new Date(iso);
  const time = d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  const days = Math.round((new Date(now).setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 86_400_000);
  if (days === 0) return `Today, ${time}`;
  if (days === 1) return `Yesterday, ${time}`;
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

export function bytes(n: number): string {
  if (n < 1024) return `${n} B`;
  const i = Math.min(Math.floor(Math.log2(n) / 10), 4);
  const v = n / 1024 ** i;
  return `${v < 10 ? v.toFixed(1) : Math.round(v)} ${["B", "KB", "MB", "GB", "TB"][i]}`;
}

export const count = (n: number, one: string, many = `${one}s`): string => `${n.toLocaleString("en-GB")} ${n === 1 ? one : many}`;

const REASONS: Record<string, string> = {
  required: "is required", taken: "is already in use", out_of_range: "is outside the allowed range", not_a_number: "must be a number",
  folder_not_found: "doesn't exist on the server", outside_allowed_folders: "must be inside the shared documents folder (/data)",
  host_not_found: "can't be found on the network", platform_service: "is one of Findex's own services", length: "must be 12 to 128 characters",
  invalid_cron: "is not a valid schedule", invalid_regex: "is not a valid pattern", too_slow: "could take too long to check; make it simpler",
  matches_empty_text: "matches empty text; make it more specific", incorrect: "is not correct", unmatched_quote: "has an opening quote without a closing one",
  not_enough_memory: "needs more memory than this server has free", not_enough_disk: "needs more disk space than is free",
  must_be_a_gguf_file: "must be a .gguf file", not_gguf: "is not a GGUF model file", too_large: "is too large", too_long: "is too long",
  too_many: "has too many entries", invalid_folder: "is not a valid folder", unknown_field: "is not known", not_allowed: "is not allowed",
};

const sentence = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** What went wrong with each field, in words. */
export function reasons(e: unknown): string[] {
  if (!(e instanceof ApiError)) return [];
  return e.details.filter((d) => d.reason && d.field && d.field !== "action")
    .map((d) => `${sentence(d.field!.split(".").pop()!.replaceAll("_", " "))} ${REASONS[d.reason!] ?? "is not valid"}`);
}

export function sourceStatus(s: { status: string; jobs_open: number; last_scan_at: string | null }): { tone: "ok" | "warn" | "bad" | "off"; text: string } {
  if (s.status === "disabled") return { tone: "off", text: "Paused" };
  if (s.status === "failed") return { tone: "bad", text: "Can't be read" };
  if (s.jobs_open) return { tone: "warn", text: `Indexing, ${count(s.jobs_open, "file")} left` };
  if (!s.last_scan_at) return { tone: "warn", text: "Waiting for first scan" };
  return { tone: "ok", text: "Up to date" };
}

export function confidence(n: number): string {
  return n >= 70 ? "Well supported" : n >= 40 ? "Partly supported" : "Weakly supported";
}

const ACTIONS: Record<string, string> = {
  "auth.login": "Signed in", "auth.mfa_enrolled": "Set up two-step sign-in", "auth.mfa_reset": "Two-step sign-in reset", "auth.password_change": "Changed own password",
  "authz.denied": "Tried something not permitted", "chat.ask": "Asked a question", search: "Searched", "document.view": "Opened a document", "export.create": "Exported an answer",
  "source.create": "Added a data source", "source.update": "Changed a data source", "source.delete": "Deleted a data source", "acl.update": "Changed access",
  "user.create": "Created an account", "user.delete": "Deleted an account", "group.assign": "Changed groups", "role.assign": "Changed a role",
  "approval.approve": "Approved a request", "approval.reject": "Rejected a request", "audit.export": "Exported the audit log", "dsr.access": "Exported a person's data",
  "dsr.deletion": "Erased a person's data", "settings.update": "Changed settings",
};
export const actionLabel = (a: string): string => ACTIONS[a] ?? sentence(a.replace(/[._]/g, " "));
