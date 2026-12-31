"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { api } from "@/lib/api";
import { ROLES } from "@/lib/format";
import { moduleForPath } from "@/lib/manual";
import type { Me } from "@/lib/types";
import { ErrorNote, Loading, useLoad } from "./ui";
import { Logo } from "./Logo";

type Item = { href: string; label: string; needs?: string };
export const NAV: { title?: string; items: Item[] }[] = [
  { items: [{ href: "/", label: "Ask", needs: "search" }, { href: "/history", label: "History", needs: "conversation.manage" }] },
  { title: "Administration", items: [
    { href: "/admin/dashboard", label: "Overview", needs: "dashboard.view" }, { href: "/admin/sources", label: "Data sources", needs: "source.manage" },
    { href: "/admin/models", label: "Models", needs: "model.manage" }, { href: "/admin/users", label: "People", needs: "user.manage" },
    { href: "/admin/index-versions", label: "Search index", needs: "index_version.manage" }, { href: "/admin/settings", label: "Settings", needs: "settings.manage" }] },
  { title: "Security", items: [
    { href: "/security/acl", label: "Access", needs: "acl_policy.manage" }, { href: "/security/approvals", label: "Approvals", needs: "acl_policy.manage" },
    { href: "/security/audit", label: "Audit log", needs: "audit.read" }, { href: "/security/sensitive", label: "Sensitive text", needs: "sensitive_pattern.manage" },
    { href: "/security/exclusions", label: "Excluded files", needs: "exclusion.manage" }, { href: "/security/dsr", label: "Personal data", needs: "dsr.process" },
    { href: "/security/retention", label: "Retention", needs: "retention.manage" }] },
];

const MeContext = createContext<Me | null>(null);
export const useMe = (): Me => useContext(MeContext)!;

function useTheme() {
  const [dark, setDark] = useState(false);
  useEffect(() => {
    const t = document.documentElement.dataset.theme;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the browser's preference is only known here
    setDark(t ? t === "dark" : matchMedia("(prefers-color-scheme: dark)").matches);
  }, []);
  const toggle = () => {
    const t = dark ? "light" : "dark";
    document.documentElement.dataset.theme = t;
    document.cookie = `theme=${t}; path=/; max-age=31536000; samesite=strict; secure`;
    setDark(!dark);
  };
  return { dark, toggle };
}

export function Shell({ children }: { children: ReactNode }) {
  const { data: me, error } = useLoad<Me>("/me");
  const path = usePathname();
  const [open, setOpen] = useState(false);
  const { dark, toggle } = useTheme();
  if (!me) return <div className="page">{error ? <ErrorNote error={error} /> : <Loading of={null} error={null} />}</div>;
  const groups = NAV.map((g) => ({ ...g, items: g.items.filter((i) => !i.needs || me.permissions.includes(i.needs)) })).filter((g) => g.items.length);
  const needs = NAV.flatMap((g) => g.items).find((i) => i.href === path)?.needs;
  const help = moduleForPath(path);
  const signOut = async () => { await api("/auth/logout", "POST").catch(() => undefined); window.location.assign("/login"); };
  return (
    <MeContext.Provider value={me}>
      <a className="skip" href="#main">Skip to content</a>
      <div className="app">
        <aside className={`nav${open ? " open" : ""}`}>
          <Link href="/" className="logo"><Logo /></Link>
          <button className="btn menu" aria-expanded={open} onClick={() => setOpen(!open)}>Menu</button>
          <nav aria-label="Main" onClick={(e) => (e.target as HTMLElement).tagName === "A" && setOpen(false)}>
            {groups.map((g, i) => (
              <div key={i} className="stack" style={{ gap: 2 }}>
                {g.title && <h2>{g.title}</h2>}
                {g.items.map((n) => <Link key={n.href} href={n.href} prefetch={false} aria-current={path === n.href ? "page" : undefined}>{n.label}</Link>)}
              </div>
            ))}
          </nav>
          <div className="foot">
            <Link className="btn quiet sm" href={help ? `/help#${help.id}` : "/help"} style={{ justifyContent: "flex-start" }}>Help{help ? `: ${help.title.toLowerCase()}` : ""}</Link>
            <button className="btn quiet sm" style={{ justifyContent: "flex-start" }} onClick={toggle}>{dark ? "Use light theme" : "Use dark theme"}</button>
            <div className="row between small"><Link className="btn quiet sm" href="/account" title="Your account">{me.username}</Link><button className="btn quiet sm" onClick={signOut}>Sign out</button></div>
            <span className="small muted" style={{ paddingLeft: 8 }}>{me.roles.map((r) => ROLES[r] ?? r).join(", ")}</span>
          </div>
        </aside>
        <main id="main">{needs && !me.permissions.includes(needs) ? <div className="page"><h1>You don&apos;t have access to this page</h1><p>Ask an administrator if you need it.</p></div> : children}</main>
      </div>
    </MeContext.Provider>
  );
}
