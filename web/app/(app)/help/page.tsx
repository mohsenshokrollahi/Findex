"use client";
import { useEffect } from "react";
import { useMe } from "@/components/Shell";
import { Page } from "@/components/ui";
import { MANUAL } from "@/lib/manual";

export default function HelpPage() {
  const me = useMe();
  const mods = MANUAL.filter((m) => !m.needs || me.permissions.includes(m.needs));
  useEffect(() => { document.getElementById(window.location.hash.slice(1))?.scrollIntoView(); }, []);
  return (
    <Page title="Help" intro="How to use the parts of Findex you have access to.">
      <div className="manual">
        <aside><nav aria-label="Help topics" className="stack" style={{ gap: 2 }}>{mods.map((m) => <a key={m.id} href={`#${m.id}`}>{m.title}</a>)}</nav></aside>
        <article>{mods.map((m) => (
          <section key={m.id} id={m.id} className="stack"><h2 style={{ fontSize: 22 }}>{m.title}</h2><p>{m.intro}</p>
            {m.sections.map((s) => <div key={s.h} className="stack" style={{ gap: 6 }}><h3>{s.h}</h3>{s.text && <p>{s.text}</p>}{s.steps && <ol>{s.steps.map((x) => <li key={x}>{x}</li>)}</ol>}{s.list && <ul>{s.list.map((x) => <li key={x}>{x}</li>)}</ul>}</div>)}
          </section>))}</article>
      </div>
    </Page>
  );
}
