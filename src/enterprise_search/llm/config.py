"""Model registration and configuration validation (R3.2, R3.3, R3.8, R3.9). Pure functions."""
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

from enterprise_search.settings.validators import FieldError

QUERY_TYPES = ("general_question", "reasoning_analysis", "lightweight_lookup", "summarization", "comparison")
MODEL_TYPES = ("generation", "embedding", "rerank")


@dataclass(frozen=True)
class ModelConfig:
    context_window: int = 8192
    max_output_tokens: int = 1024
    temperature: float = 0.2
    system_prompt_template: str = ""
    allowed_query_types: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["allowed_query_types"] = list(self.allowed_query_types)
        return d

    @staticmethod
    def from_dict(d: Mapping[str, Any]) -> "ModelConfig":
        d = dict(d)
        d["allowed_query_types"] = tuple(d.get("allowed_query_types", ()))
        return ModelConfig(**d)


@dataclass(frozen=True)
class ConfigSnapshot:
    """What one request sees: fixed when the request starts (R3.5)."""

    model_id: str
    version: int
    config: ModelConfig
    enabled: bool = True
    fallback_model_id: str | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)


def _num(v: Any) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool)


def validate_identifier(identifier: Any) -> list[FieldError]:
    if not isinstance(identifier, str) or not 1 <= len(identifier) <= 128:
        return [FieldError("identifier", "length_1_to_128")]
    return []


def validate_model_config(cfg: Mapping[str, Any]) -> list[FieldError]:
    """Every invalid field is reported. Missing keys use the defaults."""
    errs: list[FieldError] = []
    d = {**ModelConfig().as_dict(), **cfg}
    cw, mo, temp = d["context_window"], d["max_output_tokens"], d["temperature"]
    cw_ok = isinstance(cw, int) and not isinstance(cw, bool) and 1 <= cw <= 2_000_000
    if not cw_ok:
        errs.append(FieldError("context_window", "out_of_range"))
    if not (isinstance(mo, int) and not isinstance(mo, bool) and mo >= 1 and (not cw_ok or mo <= cw)):
        errs.append(FieldError("max_output_tokens", "out_of_range"))
    if not (_num(temp) and 0.0 <= temp <= 2.0):
        errs.append(FieldError("temperature", "out_of_range"))
    sp = d["system_prompt_template"]
    if not isinstance(sp, str) or len(sp) > 10_000:
        errs.append(FieldError("system_prompt_template", "too_long"))
    qt = d["allowed_query_types"]
    if not isinstance(qt, list | tuple) or any(q not in QUERY_TYPES for q in qt):
        errs.append(FieldError("allowed_query_types", "unknown_query_type"))
    for k in cfg:
        if k not in ModelConfig.__dataclass_fields__:
            errs.append(FieldError(k, "unknown_field"))
    return errs


def validate_registration(identifier: Any, model_type: Any, cfg: Mapping[str, Any]) -> list[FieldError]:
    errs = validate_identifier(identifier)
    if model_type not in MODEL_TYPES:
        errs.append(FieldError("type", "unknown_type"))
    return errs + validate_model_config(cfg)
