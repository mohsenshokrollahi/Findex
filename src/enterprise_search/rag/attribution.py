"""Finds the source of a sentence that the model wrote without a citation. Pure functions.

Small models often answer correctly from the context but leave out the [n]. A source is added only when the sentence clearly
restates one place in one passage: every number is there, a negation is matched by a negation, and nearly all of its
meaningful words are there. Anything less certain stays marked as having no source.
"""
import re
from collections.abc import Sequence

MIN_WORDS = 4
MIN_SHARE = 0.85
_WORD = re.compile(r"\d+(?:[.,]\d+)*|[^\W\d_]+")
_NEGATION = re.compile(r"\b(?:not|no|never|without|cannot|none|neither|nor|unless|except)\b|n['’]t\b", re.I)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_COMMON = frozenset("the and for are was were has have had with that this these those from they their them you your its his her our "
                    "will would can could may must shall should been being than then into onto also when where which who whom what "
                    "is it in on at to of by as be or an if do does did so we he she i a".split())


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _COMMON}


def _windows(passage: str) -> list[str]:
    s = [x.strip() for x in _SENTENCE.split(passage) if x.strip()]
    return s + [f"{a} {b}" for a, b in zip(s, s[1:], strict=False)]


def find_source(sentence: str, passages: Sequence[str]) -> int | None:
    """The 1-based number of the passage that the sentence restates, or None."""
    words = _words(sentence)
    numbers = {w for w in words if w[0].isdigit()}
    if len(words) < MIN_WORDS:
        return None
    negated = bool(_NEGATION.search(sentence))
    best, best_share = None, MIN_SHARE
    for n, passage in enumerate(passages, 1):
        for window in _windows(passage):
            have = _words(window)
            if not numbers <= have or bool(_NEGATION.search(window)) != negated:
                continue
            share = len(words & have) / len(words)
            if share > best_share or (best is None and share >= best_share):
                best, best_share = n, share
    return best
