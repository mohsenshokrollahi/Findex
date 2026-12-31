"""Redaction and per-passage access. Pure functions."""
import re
from collections.abc import Iterable, Sequence
from typing import Any

from enterprise_search.common.ports.types import ExtractedText

Rule = tuple[re.Pattern[str], str]
Sensitive = tuple[re.Pattern[str], str]  # pattern, group id


def redact(doc: ExtractedText, rules: Sequence[Rule]) -> ExtractedText:
    """Replace every match and move the page and heading ranges so they still point at the same content."""
    text, segs = doc.text, [dict(s) for s in doc.locations]
    for rx, repl in rules:
        spans = [m.span() for m in rx.finditer(text) if m.end() > m.start()]
        if not spans:
            continue
        out: list[str] = []
        pos = 0
        for a, b in spans:
            out += [text[pos:a], repl]
            pos = b
        out.append(text[pos:])

        def moved(points: list[int], spans: list[tuple[int, int]] = spans, repl: str = repl) -> dict[int, int]:
            res: dict[int, int] = {}
            shift = i = 0
            for p in sorted(set(points)):
                while i < len(spans) and spans[i][1] <= p:
                    shift += len(repl) - (spans[i][1] - spans[i][0])
                    i += 1
                inside = i < len(spans) and spans[i][0] < p
                res[p] = (spans[i][0] if inside else p) + shift
            return res

        at = moved([s[k] for s in segs for k in ("char_start", "char_end")])
        for s in segs:
            s["char_start"], s["char_end"] = at[s["char_start"]], at[s["char_end"]]
        text = "".join(out)
    return ExtractedText(text, segs, doc.metadata)


def passage_groups(text: str, document_groups: Iterable[str], patterns: Sequence[Sensitive]) -> tuple[list[str], bool]:
    """(groups that may find this passage, restricted). A passage that matches patterns of different groups is hidden from
    everyone, because membership in only one of them is not enough."""
    hit = {g for rx, g in patterns if rx.search(text)}
    if not hit:
        return sorted(document_groups), False
    return (sorted(hit) if len(hit) == 1 else []), True


def may_see(user_groups: Iterable[str], document_groups: Iterable[str], passage: tuple[list[str], bool]) -> bool:
    user = set(user_groups)
    return bool(user & set(document_groups)) and bool(user & set(passage[0]))


def compile_all(rows: Iterable[Any]) -> list[tuple[re.Pattern[str], str]]:
    return [(re.compile(r[0]), str(r[1])) for r in rows]
