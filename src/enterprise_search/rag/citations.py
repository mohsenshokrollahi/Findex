"""Sentence-level citation markers and validation (R12.4, R12.5). Pure functions.

The model cites with bracketed 1-based indexes into the supplied context: "Revenue grew [1][3]." or "[1, 2]".
"""
import re
from collections.abc import Callable
from dataclasses import dataclass, field

_MARK = re.compile(r"\[(\d{1,6}(?:\s*,\s*\d{1,6})*)\]")
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])|\n+")
NOT_FACTUAL = re.compile(r"^(i (could not|couldn't|cannot|can't|don't)|there is no|no information|the (provided )?context "
                         r"(does not|doesn't)|sorry)", re.I)


@dataclass(frozen=True)
class Statement:
    index: int
    text: str  # with invalid markers removed
    citations: tuple[int, ...]  # valid 1-based context indexes, in order of appearance
    factual: bool
    supported: bool


@dataclass(frozen=True)
class Validated:
    text: str
    statements: list[Statement]
    removed: list[int] = field(default_factory=list)  # citation indexes that referenced no supplied chunk

    @property
    def unsupported(self) -> list[Statement]:
        return [s for s in self.statements if s.factual and not s.supported]

    @property
    def cited_indexes(self) -> list[int]:
        out: list[int] = []
        for s in self.statements:
            for c in s.citations:
                if c not in out:
                    out.append(c)
        return out


def split_statements(answer: str) -> list[str]:
    return [s.strip() for s in _SENT.split(answer) if s and s.strip()]


def is_factual(sentence: str) -> bool:
    body = _MARK.sub("", sentence).strip()
    return len(body.split()) >= 4 and not body.endswith("?") and not NOT_FACTUAL.match(body)


# Code is copied by users and must reach them byte for byte: "[1]" in YAML or "a[0]" in a command is not a citation.
_CODE = re.compile(r"```.*?(?:```|\Z)|`[^`\n]+`", re.S)
_HOLE = re.compile(r"\x00(\d+)\x00")
_SEP = re.compile(f"({_SENT.pattern})")


def _protect(answer: str) -> tuple[str, list[str]]:
    codes: list[str] = []

    def hole(m: re.Match[str]) -> str:
        codes.append(m.group(0))
        return f"\x00{len(codes) - 1}\x00"

    return _CODE.sub(hole, answer.replace("\x00", "")), codes


def validate_citations(answer: str, n_context: int, find: Callable[[str], int | None] | None = None) -> Validated:
    """Keep only markers that reference a supplied chunk (1..n_context). Unsupported factual sentences are flagged.

    `find` may name the passage that a sentence without a marker restates; the marker is then added.
    The answer keeps its layout (line breaks, list indentation, code blocks), so Markdown from the model still renders."""
    removed: list[int] = []
    statements: list[Statement] = []
    protected, codes = _protect(answer)

    def restore(t: str) -> str:
        return _HOLE.sub(lambda m: codes[int(m.group(1))], t)

    rebuilt: list[str] = []
    for k, part in enumerate(_SEP.split(protected)):
        if k % 2 == 1 or not part.strip():  # a separator (space or line breaks), kept as written
            rebuilt.append(part)
            continue
        kept: list[int] = []

        def repl(m: re.Match[str], kept: list[int] = kept) -> str:
            good = []
            for tok in m.group(1).split(","):
                n = int(tok)
                if 1 <= n <= n_context:
                    good.append(n)
                    if n not in kept:
                        kept.append(n)
                else:
                    removed.append(n)
            return f"[{', '.join(map(str, good))}]" if good else ""

        lead = part[: len(part) - len(part.lstrip())]  # list indentation
        cleaned = re.sub(r"[ \t]+([.!?,;])", r"\1", _MARK.sub(repl, part.strip())).strip()
        text_ = restore(cleaned)
        only_code = not _HOLE.sub("", _MARK.sub("", part)).strip()  # a code block is copied text, not a claim
        factual = not only_code and is_factual(restore(part))
        if find and factual and not kept and not text_.startswith(("|", "#")):  # not into tables and headings
            n = find(text_)
            if n is not None and 1 <= n <= n_context:
                kept.append(n)
                body = text_.rstrip(".!:")
                text_ = f"{body} [{n}]{text_[len(body):]}"
        statements.append(Statement(len(statements), text_, tuple(kept), factual, bool(kept)))
        rebuilt.append(lead + text_)
    return Validated(restore("".join(rebuilt)).strip(), statements, removed)
