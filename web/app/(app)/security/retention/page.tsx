"use client";
import { SettingsForm } from "@/components/SettingsForm";
import { Page } from "@/components/ui";

export default function RetentionPage() {
  return (
    <Page title="Retention" intro="How long Findex keeps questions and audit entries. Older ones are removed once a day.">
      <SettingsForm title="Keep data for" path="/security/retention" fields={[
        { key: "conversation_retention_days", label: "Conversations (days since last use)", type: "number", min: 1, max: 3650 },
        { key: "audit_retention_days", label: "Audit log (days)", hint: "Removed month by month", type: "number", min: 1, max: 3650 },
        { key: "record_query_text", label: "Write the text of questions to the audit log", hint: "Off by default. Tell people if you switch this on.", type: "check" }]} />
    </Page>
  );
}
