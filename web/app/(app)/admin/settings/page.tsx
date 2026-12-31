"use client";
import { SettingsForm } from "@/components/SettingsForm";
import { Page, useLoad } from "@/components/ui";
import type { Model } from "@/lib/types";

export default function SettingsPage() {
  const models = useLoad<Model[]>("/admin/models").data ?? [];
  const rerank = models.some((m) => m.type === "rerank" && m.enabled);
  return (
    <Page title="Settings" intro="Changes apply within a few seconds. Data security manages how long data is kept, on the Retention page.">
      <SettingsForm title="Answers" path="/admin/settings/generation" fields={[
        { key: "default_model_id", label: "Usual answer model", hint: "Used when someone doesn't choose one", type: "select", options: [["", "The first one that is ready"], ...models.filter((m) => m.type === "generation" && m.enabled).map((m): [string, string] => [m.id, m.name])] },
        { key: "generation_timeout_seconds", label: "Longest time for one answer (seconds)", hint: "A server without a graphics card may need several minutes", type: "number", min: 5, max: 600 }]} />
      <SettingsForm title="Sign-in page" path="/admin/settings/branding" fields={[
        { key: "company_name", label: "Organisation name", type: "text", max: 80 }, { key: "login_title", label: "Heading", type: "text", max: 120 }, { key: "login_message", label: "Message", type: "area", max: 1000 },
        { key: "login_notice", label: "Notice", hint: "Such as planned maintenance. Anyone who can open the page can read this, so keep secrets out of it.", type: "text", max: 500 }, { key: "support_contact", label: "Who to ask for help", type: "text", max: 200 }]} />
      <SettingsForm title="Limits" path="/admin/settings/limits" fields={[
        { key: "rate_limit_per_minute", label: "Requests per person per minute", type: "number", min: 1, max: 10000 }, { key: "session_ttl_seconds", label: "Hours until people sign in again", type: "number", min: 0.25, max: 24, step: 0.25, scale: 3600 }]} />
      {rerank && <SettingsForm title="Search" path="/admin/settings/search" fields={[
        { key: "rerank_top_n", label: "Passages to sort again", type: "number", min: 1, max: 200 }, { key: "relevance_threshold", label: "Lowest useful score", type: "number", min: -100, max: 100, step: 0.01 }, { key: "rerank_timeout_seconds", label: "Longest wait for sorting (seconds)", type: "number", min: 0.1, max: 30, step: 0.1 }]} />}
    </Page>
  );
}
