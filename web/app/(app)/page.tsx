import { Suspense } from "react";
import { ChatView } from "@/components/ChatView";

export default function AskPage() {
  return <Suspense><ChatView /></Suspense>;
}
