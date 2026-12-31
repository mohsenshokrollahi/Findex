/** A small Markdown reader for model answers. It returns data, never HTML, so an answer cannot inject anything. */
export type Inline =
  | { t: "text" | "code" | "bold" | "italic"; v: string }
  | { t: "link"; v: string; href: string; host: string }
  | { t: "cite"; n: number };
export type Block =
  | { t: "p"; c: Inline[] }
  | { t: "h"; level: number; c: Inline[] }
  | { t: "list"; ordered: boolean; start: number; items: Inline[][] }
  | { t: "code"; lang: string; v: string };

const INLINE = /`([^`\n]+)`|\*\*([^*\n]+)\*\*|(?<![\w*])\*([^*\s][^*\n]*)\*(?!\w)|\[(\d{1,3})\]|\[([^\]\n]{1,300})\]\(([^()\s]{1,2000})\)/g;

export function inline(s: string): Inline[] {
  const out: Inline[] = [];
  let at = 0;
  for (const m of s.matchAll(INLINE)) {
    if (m.index > at) out.push({ t: "text", v: s.slice(at, m.index) });
    at = m.index + m[0].length;
    if (m[1] !== undefined) out.push({ t: "code", v: m[1] });
    else if (m[2] !== undefined) out.push({ t: "bold", v: m[2] });
    else if (m[3] !== undefined) out.push({ t: "italic", v: m[3] });
    else if (m[4] !== undefined) out.push({ t: "cite", n: Number(m[4]) });
    else {
      const url = safeUrl(m[6]);
      out.push(url ? { t: "link", v: m[5], href: url.href, host: url.host } : { t: "text", v: m[5] });
    }
  }
  if (at < s.length) out.push({ t: "text", v: s.slice(at) });
  return out;
}

export function safeUrl(raw: string): URL | null {
  try {
    const u = new URL(raw);
    return (u.protocol === "https:" || u.protocol === "http:") && !u.username && !u.password ? u : null;
  } catch {
    return null;
  }
}

export function parse(src: string): Block[] {
  const out: Block[] = [];
  const ls = src.replace(/\r/g, "").split("\n");
  let para: string[] = [];
  const flush = () => {
    if (para.length) out.push({ t: "p", c: inline(para.join("\n")) });
    para = [];
  };
  for (let i = 0; i < ls.length; i++) {
    const l = ls[i];
    const fence = l.match(/^\s*```\s*([\w+-]*)/);
    if (fence) {
      flush();
      const body: string[] = [];
      while (++i < ls.length && !/^\s*```/.test(ls[i])) body.push(ls[i]);
      out.push({ t: "code", lang: fence[1], v: body.join("\n") });
      continue;
    }
    const h = l.match(/^(#{1,6})\s+(.+)$/);
    const li = l.match(/^\s*(?:[-*•]|(\d{1,3})[.)])\s+(.+)$/);
    if (h) {
      flush();
      out.push({ t: "h", level: h[1].length, c: inline(h[2]) });
    } else if (li) {
      flush();
      const ordered = li[1] !== undefined;
      const last = out.at(-1);
      if (last?.t === "list" && last.ordered === ordered) last.items.push(inline(li[2]));
      else out.push({ t: "list", ordered, start: ordered ? Number(li[1]) : 1, items: [inline(li[2])] });
    } else if (!l.trim()) flush();
    else para.push(l);
  }
  flush();
  return out;
}
