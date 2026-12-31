export function Logo({ name = "Findex" }: { name?: string }) {
  return (
    <span className="logo">
      <svg viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="8" fill="var(--brand)" /><rect x="7" y="8" width="18" height="5" rx="2.5" fill="var(--mark)" /><rect x="7" y="18" width="12" height="5" rx="2.5" fill="var(--brand-ink)" /></svg>
      {name}
    </span>
  );
}
