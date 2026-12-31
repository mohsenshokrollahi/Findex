export const PASSWORD_MIN = 12;
export const PASSWORD_MAX = 128;

export function passwordProblem(p: string): string | null {
  return p.length >= PASSWORD_MIN && p.length <= PASSWORD_MAX ? null : `Use ${PASSWORD_MIN} to ${PASSWORD_MAX} characters`;
}

/** 20 random characters without look-alikes. */
export function generatePassword(length = 20): string {
  const set = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  let out = "";
  while (out.length < length) {
    for (const b of crypto.getRandomValues(new Uint8Array(length))) if (b < 256 - (256 % set.length) && out.length < length) out += set[b % set.length];
  }
  return out;
}

export const lines = (s: string): string[] => s.split(/[\n,]/).map((x) => x.trim()).filter(Boolean);
/** Patterns may contain commas, so they are split by line only. */
export const rows = (s: string): string[] => s.split("\n").map((x) => x.trim()).filter(Boolean);

/** Only a path inside Findex may follow a sign-in. */
export function safeNext(next: string | null): string {
  if (!next || !/^\/(?![/\\])/.test(next) || /[\\\x00-\x1f]/.test(next) || next.startsWith("/login")) return "/";
  return next;
}
