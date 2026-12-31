"""Settings sections exposed under /admin/settings/{section} (R27). Keys are stored as `<section>.<name>`."""
from enterprise_search.settings.validators import Spec

SECTIONS: dict[str, dict[str, Spec]] = {
    "search": {
        "rerank_top_n": Spec("int", lo=1, hi=200),
        "relevance_threshold": Spec("float", lo=-100, hi=100),
        "rerank_timeout_seconds": Spec("float", lo=0.1, hi=30),
    },
    "limits": {
        "rate_limit_per_minute": Spec("int", lo=1, hi=10_000),
        "session_ttl_seconds": Spec("int", lo=300, hi=86_400),
    },
    "generation": {
        "default_model_id": Spec("str"),
        "generation_timeout_seconds": Spec("int", lo=5, hi=600),
    },
    "security": {
        "record_query_text": Spec("bool"),
        "conversation_retention_days": Spec("int", lo=1, hi=3650),
        "audit_retention_days": Spec("int", lo=1, hi=3650),
    },
    "branding": {
        "company_name": Spec("str", max_len=80),
        "login_title": Spec("str", max_len=120),
        "login_message": Spec("str", max_len=1000),
        "login_notice": Spec("str", max_len=500),
        "support_contact": Spec("str", max_len=200),
    },
}

# Shown on the sign-in page to anyone, signed in or not: never put secrets here. Empty means "not shown".
BRANDING_KEYS = ("company_name", "login_title", "login_message", "login_notice", "support_contact")

FLAT_SCHEMA: dict[str, Spec] = {f"{sec}.{k}": v for sec, d in SECTIONS.items() for k, v in d.items()}
