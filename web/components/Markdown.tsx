"use client";
import { Fragment, useMemo, useState, type ReactNode } from "react";
import { parse, type Inline } from "@/lib/markdown";

function Code({ v }: { v: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="code"><pre><code>{v}</code></pre>
      <button type="button" className="btn sm" onClick={async () => { await navigator.clipboard.writeText(v); setCopied(true); setTimeout(() => setCopied(false), 2000); }}>{copied ? "Copied" : "Copy"}</button>
    </div>
  );
}

export function Markdown({ text, cites = [], active, onCite }: { text: string; cites?: number[]; active?: number | null; onCite?: (n: number) => void }) {
  const blocks = useMemo(() => parse(text), [text]);
  const show = (xs: Inline[]): ReactNode => xs.map((x, i) => {
    if (x.t === "code") return <code key={i}>{x.v}</code>;
    if (x.t === "bold") return <strong key={i}>{x.v}</strong>;
    if (x.t === "italic") return <em key={i}>{x.v}</em>;
    if (x.t === "link") return <a key={i} href={x.href} target="_blank" rel="noopener noreferrer nofollow">{x.v}{x.v.includes(x.host) ? "" : ` (${x.host})`}</a>;
    if (x.t === "cite") {
      return cites.includes(x.n) ? <button key={i} type="button" className="cite" aria-label={`Show source ${x.n}`} aria-pressed={active === x.n} onClick={() => onCite?.(x.n)}>{x.n}</button>
        : <Fragment key={i}>{`[${x.n}]`}</Fragment>;
    }
    return <Fragment key={i}>{x.v}</Fragment>;
  });
  return (
    <div className="md">
      {blocks.map((b, i) => {
        if (b.t === "code") return <Code key={i} v={b.v} />;
        if (b.t === "h") return <h3 key={i}>{show(b.c)}</h3>;
        if (b.t === "list") {
          const items = b.items.map((x, j) => <li key={j}>{show(x)}</li>);
          return b.ordered ? <ol key={i} start={b.start}>{items}</ol> : <ul key={i}>{items}</ul>;
        }
        return <p key={i}>{show(b.c)}</p>;
      })}
    </div>
  );
}
