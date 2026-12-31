export type Me = { id: string; username: string; roles: string[]; groups: string[]; permissions: string[] };
export type Citation = { n: number; chunk_id: string; document_id: string; title: string; path: string; location?: string; snippet?: string; source?: string; modified_at?: string | null };
export type Result = { chunk_id: string; document_id: string; title: string; path: string; location: string; snippet: string; source: string; matches: number; modified_at: string | null };
export type Message = {
  id?: string; role: "user" | "assistant"; content: string; citations: Citation[]; confidence: number | null; model?: string | null;
  withheld?: boolean; incomplete?: boolean; rating?: number | null; unsupported?: string[];
};
export type Conversation = { id: string; title: string | null; created_at: string; last_used: string };
export type Group = { id: string; name: string; restricted: boolean; members: number };
export type Source = {
  id: string; name: string; type: string; config: Record<string, string | number | boolean>; password: string | null; status: string;
  scan_schedule: { interval_seconds: number } | string | null; include_patterns: string[]; exclude_patterns: string[]; extension_allowlist: string[];
  max_file_mb: number; event_enabled: boolean; last_scan_at: string | null; last_error: string | null; documents: number; documents_indexed: number;
  jobs_open: number; shared_with: string[];
};
export type Model = {
  id: string; name: string; provider: string; endpoint: string; identifier: string; type: string; enabled: boolean; health_state: string;
  config: { context_window: number; max_output_tokens: number; temperature: number }; fallback_model_id: string | null; concurrency_limit: number;
};
export type Upload = { id: string; display_name: string; filename: string; size_bytes: number; received_bytes: number; state: string; error: string | null };
export type User = {
  id: string; username: string; created_at: string; locked: boolean; mfa: boolean; roles: string[]; groups: { id: string; name: string }[];
  pending: { kind: string; name: string | null }[];
};
