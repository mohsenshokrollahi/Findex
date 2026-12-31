"""Confidence_Score: an estimate from retrieval relevance and the share of supported statements (R12.8)."""
import math
from collections.abc import Sequence


def normalize_scores(scores: Sequence[float]) -> list[float]:
    """Reranker scores are model specific. Values already in [0, 1] are kept, others pass through a logistic."""
    if all(0.0 <= s <= 1.0 for s in scores):
        return [float(s) for s in scores]
    return [1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, s)))) for s in scores]


def confidence_score(cited_scores: Sequence[float], supported: int, total: int) -> int:
    """0 to 100 as an integer. 0 without citations. Non-decreasing in the supported proportion."""
    if not cited_scores or supported <= 0 or total <= 0:
        return 0
    relevance = sum(normalize_scores(cited_scores)) / len(cited_scores)
    proportion = min(1.0, supported / total)
    return max(0, min(100, round(100 * relevance * (0.3 + 0.7 * proportion))))
