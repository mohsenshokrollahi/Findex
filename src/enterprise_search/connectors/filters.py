"""Which files of a source are indexed: include and exclude patterns plus an extension allowlist (R7.8, R7.9)."""
import re
from collections.abc import Iterable, Sequence
from functools import lru_cache


@lru_cache(maxsize=2048)
def _compile(pattern: str) -> re.Pattern[str]:
    """`*` stays inside one folder, `**` crosses folders, `?` is one character, `{a,b}` is a choice, `[ab]` a set."""
    out, i, depth = [], 0, 0
    while i < len(pattern):
        ch = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
            continue
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        if ch == "[" and (end := pattern.find("]", i + 2)) > 0:
            body = pattern[i + 1:end]
            neg = body[0] in "!^"
            out.append("[" + ("^" if neg else "") + re.sub(r"([\\\[\]^])", r"\\\1", body[1:] if neg else body) + "]")
            i = end + 1
            continue
        if ch == "{":
            depth += 1
            out.append("(?:")
        elif ch == "}" and depth:
            depth -= 1
            out.append(")")
        elif ch == "," and depth:
            out.append("|")
        else:
            out.append("[^/]*" if ch == "*" else "[^/]" if ch == "?" else re.escape(ch))
        i += 1
    try:
        return re.compile("".join(out) + ")" * depth, re.I | re.S)
    except re.error:
        return re.compile(re.escape(pattern), re.I)


def matches_any(path: str, patterns: Iterable[str]) -> bool:
    """A pattern without '/' matches the file name; one with '/' matches the whole path from the source's top."""
    rel = path.lstrip("/")
    name = rel.rsplit("/", 1)[-1]
    return any(_compile(p.lstrip("/")).fullmatch(rel if "/" in p else name) for p in patterns)


def wanted(path: str, include: Sequence[str], exclude: Sequence[str], extensions: Sequence[str]) -> bool:
    name = path.rsplit("/", 1)[-1]
    if extensions:
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext not in {e.lower().lstrip(".") for e in extensions}:
            return False
    if exclude and matches_any(path, exclude):
        return False
    return not include or matches_any(path, include)
