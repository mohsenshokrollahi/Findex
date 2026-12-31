"use client";
import qrcode from "qrcode-generator";
import { useSearchParams } from "next/navigation";
import { useMemo, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { safeNext } from "@/lib/validation";
import { Logo } from "./Logo";
import { ErrorNote, Field, useAction, useLoad } from "./ui";

type Branding = { company_name: string; login_title: string; login_message: string; login_notice: string; support_contact: string };
type Setup = { setup_token: string; secret: string; otpauth_uri: string };

export function QrCode({ text }: { text: string }) {
  const { n, d } = useMemo(() => {
    const q = qrcode(0, "M");
    q.addData(text);
    q.make();
    const size = q.getModuleCount();
    let path = "";
    for (let r = 0; r < size; r++) for (let c = 0; c < size; c++) if (q.isDark(r, c)) path += `M${c} ${r}h1v1h-1z`;
    return { n: size, d: path };
  }, [text]);
  return <svg className="qr" viewBox={`0 0 ${n} ${n}`} role="img" aria-label="QR code for your authenticator app" shapeRendering="crispEdges"><path d={d} fill="#000" /></svg>;
}

export function LoginForm() {
  const params = useSearchParams();
  const brand = useLoad<Branding>("/branding").data;
  const [user, setUser] = useState("");
  const [pw, setPw] = useState("");
  const [code, setCode] = useState("");
  const [askCode, setAskCode] = useState(false);
  const [setup, setSetup] = useState<Setup | null>(null);
  const { busy, error, run, clear } = useAction();
  const enter = () => window.location.assign(safeNext(params.get("next")));

  const submit = () => run(async () => {
    if (setup) { await api("/auth/mfa/setup", "POST", { setup_token: setup.setup_token, code: code.trim() }); enter(); return; }
    try {
      const r = await api<{ status: string } & Setup>("/auth/local", "POST", { username: user, password: pw, code: code.trim() || null });
      if (r.status === "mfa_setup") { setSetup(r); setCode(""); } else enter();
    } catch (e) {
      if (e instanceof ApiError && e.details[0]?.field === "code" && e.details[0].reason === "required") setAskCode(true);
      else { setCode(""); throw e; }
    }
  });
  const codeField = <Field label="6-digit code"><input inputMode="numeric" autoComplete="one-time-code" pattern="[0-9 ]{6,7}" maxLength={7} required autoFocus value={code} onChange={(e) => setCode(e.target.value)} /></Field>;

  return (
    <main className="login">
      <section><form onSubmit={(e) => { e.preventDefault(); void submit(); }}>
        <Logo name={brand?.company_name ? `Findex for ${brand.company_name}` : "Findex"} />
        {setup ? <>
          <div><h1>Set up two-step sign-in</h1><p className="muted">Your role can see or change sensitive things, so it needs a second step.</p></div>
          <p>1. Scan this with an authenticator app, such as Microsoft Authenticator or Google Authenticator.</p>
          <QrCode text={setup.otpauth_uri} />
          <details><summary>Can&apos;t scan it?</summary><p>Type this key into the app: <span className="key">{setup.secret}</span></p></details>
          <p>2. Enter the code the app shows.</p>{codeField}
        </> : askCode ? <>
          <div><h1>Enter your code</h1><p className="muted">Open your authenticator app and type the current code for Findex.</p></div>{codeField}
        </> : <>
          <div><h1>{brand?.login_title || "Sign in"}</h1><p className="muted">{brand?.login_message || "Use the account your administrator gave you."}</p></div>
          {params.get("changed") && <p className="note">Your password was changed. Sign in with the new one.</p>}
          {brand?.login_notice && <p className="note warn">{brand.login_notice}</p>}
          <Field label="Username"><input autoComplete="username" autoCapitalize="none" required autoFocus value={user} onChange={(e) => setUser(e.target.value)} /></Field>
          <Field label="Password"><input type="password" autoComplete="current-password" required value={pw} onChange={(e) => setPw(e.target.value)} /></Field>
        </>}
        <ErrorNote error={error} />
        <button className="btn primary" disabled={busy}>{setup ? "Finish and sign in" : "Sign in"}</button>
        {(setup || askCode) && <button type="button" className="btn quiet" onClick={() => { setSetup(null); setAskCode(false); setCode(""); setPw(""); clear(); }}>Start again</button>}
        {brand?.support_contact && <p className="small muted">Need help? {brand.support_contact}</p>}
      </form></section>
      <section className="story"><div><p>Ask in your own words. Get an answer, and <mark>see exactly where it came from.</mark></p><span className="muted">Your documents and questions stay on your organisation&apos;s own server.</span></div></section>
    </main>
  );
}
