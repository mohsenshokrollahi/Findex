"""Pure logic, mostly property tests."""
import math
import time
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from enterprise_search.api.exports import conversation_pdf, safe_cell, to_csv
from enterprise_search.api.ratelimit import InMemoryWindows, RateLimiter, rate_limit_decision
from enterprise_search.auth.lockout import LoginState, on_failure
from enterprise_search.auth.passwords import matching_counter, totp
from enterprise_search.authz.acl import can_view, effective_acl
from enterprise_search.authz.policy_service import mask_pattern, validate_regex
from enterprise_search.authz.roles import ALL_ACTIONS, decide, validate_role_assignment
from enterprise_search.common.errors import AppError, Conflict, ErrorCode, RateLimited, ValidationFailed, to_body
from enterprise_search.common.logging import scrub
from enterprise_search.common.netguard import check_model_endpoint, check_source_host
from enterprise_search.common.ports.types import ExtractedText, Scored, SourceObject
from enterprise_search.common.secret import Secret
from enterprise_search.connectors.filters import matches_any, wanted
from enterprise_search.connectors.ftp import parse_list_line
from enterprise_search.ingestion.chunking import ChunkConfig, chunk_document, count_tokens
from enterprise_search.ingestion.policies import compile_all, may_see, passage_groups, redact
from enterprise_search.llm.uploads import chat_format, fits_memory
from enterprise_search.rag.attribution import find_source
from enterprise_search.rag.citations import validate_citations
from enterprise_search.rag.confidence import confidence_score
from enterprise_search.rag.context import ContextChunk, assemble_context
from enterprise_search.rag.prompt import Turn
from enterprise_search.rag.service import trim_history
from enterprise_search.rag.tidy import tidy_answer
from enterprise_search.search.fusion import rrf_merge, snippet
from enterprise_search.search.query import filters_from_dict, parse_query
from enterprise_search.settings.validators import validate_cron, validate_schedule
from enterprise_search.sync.planner import IndexedDoc, plan_sync
from enterprise_search.sync.schedule import cron_matches, is_due

words = st.text(alphabet="abc .\n!?é漢", max_size=600)
T0 = datetime(2026, 5, 1, 12, tzinfo=UTC)


@given(words, st.integers(100, 200), st.integers(0, 50))
def test_chunks_cover_all_text(text: str, target: int, overlap: int) -> None:
    text = text * 3
    chunks = chunk_document(ExtractedText(text), ChunkConfig(target, overlap))
    covered = set()
    for ch in chunks:
        assert text[ch.char_start:ch.char_end] == ch.text and count_tokens(ch.text) <= target
        covered.update(range(ch.char_start, ch.char_end))
    assert all(i in covered for i, x in enumerate(text) if not x.isspace())


def test_chunks_stay_inside_segments() -> None:
    doc = ExtractedText("one two\nthree four\n", [{"char_start": 0, "char_end": 8, "page": 1}, {"char_start": 8, "char_end": 19, "page": 2}])
    assert [c.page for c in chunk_document(doc)] == [1, 2]


ids = st.lists(st.sampled_from("abcdefgh"), unique=True)


@given(ids, ids)
def test_fusion_is_deterministic_and_complete(a: list[str], b: list[str]) -> None:
    la, lb = [Scored(x, 1) for x in a], [Scored(x, 1) for x in b]
    m = rrf_merge([la, lb])
    assert m == rrf_merge([la, lb]) and {s.chunk_id for s in m} == set(a) | set(b)
    assert all(x.score >= y.score for x, y in zip(m, m[1:], strict=False))


@given(st.lists(st.floats(0, 200), max_size=80), st.integers(1, 20))
def test_rate_limit(stamps: list[float], limit: int) -> None:
    d = rate_limit_decision(stamps, limit, 200.0)
    assert d.allowed == (sum(140 < t <= 200 for t in stamps) < limit)
    if not d.allowed:
        assert rate_limit_decision(stamps, limit, 200.0 + d.retry_after_seconds).allowed


def test_rejected_requests_are_not_counted() -> None:
    now = [0.0]
    rl = RateLimiter(InMemoryWindows(), 2, clock=lambda: now[0])
    rl.check("u", [])
    rl.check("u", [])
    for _ in range(5):
        with pytest.raises(RateLimited):
            rl.check("u", [])
    now[0] = 61
    rl.check("u", [])


def test_lockout_after_five_failures_in_fifteen_minutes() -> None:
    s, locked = LoginState(), False
    for i in range(5):
        s, locked = on_failure(s, T0 + timedelta(minutes=i))
        assert locked == (i == 4)
    assert s.is_locked(T0 + timedelta(minutes=18)) and not s.is_locked(T0 + timedelta(minutes=20))
    s = LoginState()
    for i in range(10):
        s, locked = on_failure(s, T0 + timedelta(minutes=i * 16))
        assert not locked


def test_totp_rfc_vector_and_single_use() -> None:
    key = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    assert totp(key, 59, digits=8) == "94287082"
    step = matching_counter(key, totp(key, 1000), None, 1000)
    assert step == 33 and matching_counter(key, totp(key, 1000), step, 1000) is None
    assert matching_counter(key, "é" * 6, None, 1000) is None


@given(st.text(max_size=400), st.integers(0, 6))
def test_citations_only_reference_given_passages(answer: str, n: int) -> None:
    v = validate_citations(answer + " Something was said here [1][9].", n)
    assert all(1 <= i <= n for i in v.cited_indexes)


def test_code_is_not_a_citation_and_unsupported_is_flagged() -> None:
    v = validate_citations("Run it like this [1]:\n```bash\necho a[7]\n```\nThe moon is made of cheese.", 1)
    assert "a[7]" in v.text and [s.text for s in v.unsupported] == ["The moon is made of cheese."]


def test_hostile_model_output_is_cheap() -> None:  # review L2, L3
    t = time.perf_counter()
    for s in ("[1]" * 16000, " " * 30000 + "x", "[" + "9" * 5000 + "]", "ls " + "[1] " * 8000, "[1] from " + "a" * 30000):
        validate_citations(tidy_answer(s), 3)
    assert time.perf_counter() - t < 3


def test_tidy_puts_commands_in_a_block() -> None:
    assert tidy_answer("kubectl get pods [2]") == "```bash\nkubectl get pods\n```\nSource: [2]"


@given(st.lists(st.floats(0, 1), min_size=1, max_size=5), st.integers(1, 9))
def test_confidence_grows_with_support(scores: list[float], total: int) -> None:
    vals = [confidence_score(scores, k, total) for k in range(total + 1)]
    assert vals == sorted(vals) and 0 <= vals[0] and vals[-1] <= 100
    assert confidence_score([], 1, 1) == 0


def test_context_respects_budget_and_drops_duplicates() -> None:
    a = [ContextChunk(str(i), f"d{i}", "word " * 50 + str(i % 2) * 3, 1 / (i + 1)) for i in range(4)]
    got = assemble_context(a, 120)
    assert sum(count_tokens(x.text) for x in got) <= 120 and len(got) < 4


def test_history_never_crowds_out_passages() -> None:
    turns = [Turn("user", "w " * 100)] * 8 + [Turn("assistant", "short")]
    assert [t.content for t in trim_history(turns, 50)] == ["short"]


gs = st.frozensets(st.sampled_from("ABCD"))


@given(gs, gs, gs, gs)
def test_most_specific_policy_wins(src: frozenset[str], folder: frozenset[str], doc: frozenset[str], user: frozenset[str]) -> None:
    acl = effective_acl(src, {"/a": folder}, doc, "/a/b/x.txt")
    assert acl == (doc or folder or src)
    assert can_view(user, acl) == bool(user & acl)


@given(gs, gs, st.booleans())
def test_restricted_passage_needs_both_groups(user: frozenset[str], doc: frozenset[str], secret: bool) -> None:
    pats = compile_all([("sal[a]ry", "D")])
    seen = may_see(user, doc, passage_groups("the salary" if secret else "hello", doc, pats))
    assert seen == (bool(user & doc) and (not secret or "D" in user))


def test_redaction_moves_locations() -> None:
    doc = ExtractedText("id 123-45 ok\nnext\n", [{"char_start": 0, "char_end": 13, "page": 1}, {"char_start": 13, "char_end": 18, "page": 2}])
    r = redact(doc, compile_all([(r"\d{3}-\d{2}", "[X]")]))
    assert r.text == "id [X] ok\nnext\n" and r.text[r.locations[1]["char_start"]:] == "next\n"


@pytest.mark.parametrize("rx", ["(a+)+$", "(a|a)*b", r"(\w+\s?)*x", ".*.*.*=", r"(x)\1", "", "(", "a*", "x" * 501])
def test_slow_or_broken_patterns_are_refused(rx: str) -> None:
    with pytest.raises(ValidationFailed):
        validate_regex(rx)


@pytest.mark.parametrize("rx", [r"\d{3}-\d{2}-\d{4}", r"\b\d{16}\b", "(?i)confidential", r"[A-Z]{2}\d+", "salary|bonus"])
def test_useful_patterns_are_accepted(rx: str) -> None:
    assert validate_regex(rx) == rx and rx not in mask_pattern(rx)


def test_roles() -> None:
    assert not any(decide(r, a).allow for r in (None, [], ["root"]) for a in ALL_ACTIONS)
    with pytest.raises(Conflict):
        validate_role_assignment(["admin"], ["data_security"])


def test_unknown_errors_do_not_leak() -> None:
    status, body = to_body(RuntimeError("password=hunter2"))
    assert status == 500 and "hunter2" not in str(body)
    assert all(to_body(AppError("x", code=c))[1]["error"]["code"] == c for c in ErrorCode)


@given(st.text(min_size=4, max_size=40))
def test_secrets_stay_hidden(v: str) -> None:
    s = Secret(v)
    assert str(s) == repr(s) == f"{s}" == "***REDACTED***" and s.reveal() == v
    assert v in "***REDACTED***" or v not in scrub(f"token={v};")


@pytest.mark.parametrize("v", ["=1+1", "+x", "-x", "@x", "\tx", "  =cmd()"])
def test_csv_cells_cannot_be_formulas(v: str) -> None:  # review M8
    assert safe_cell(v).startswith("'") and b'"\'' in to_csv(["a"], [[v]])


def test_pdf_is_readable() -> None:
    import io

    from pypdf import PdfReader

    m = {"role": "assistant", "content": "Line (one) \\ é\n" * 120, "model": "m", "confidence": 5, "citations": [{"n": 1, "title": "t", "path": "/t"}]}
    r = PdfReader(io.BytesIO(conversation_pdf("Title", [m])))
    assert len(r.pages) == 3 and "Line (one)" in r.pages[0].extract_text()


@pytest.mark.parametrize("ip,ok", [("127.0.0.1", False), ("169.254.169.254", False), ("::1", False), ("::ffff:127.0.0.1", False),
                                   ("0.0.0.0", False), ("10.9.9.9", False), ("192.168.1.20", True)])
def test_source_hosts(ip: str, ok: bool) -> None:  # review M6
    def check() -> None:
        check_source_host("files", platform_hosts=["postgres"], resolver=lambda h: ["10.9.9.9"] if h == "postgres" else [ip])

    if ok:
        check()
    else:
        with pytest.raises(ValidationFailed):
            check()
    with pytest.raises(ValidationFailed):
        check_source_host("Postgres", platform_hosts=["postgres"], resolver=lambda h: ["10.1.1.1"])
    check_source_host("nas", allow=["10.0.0.0/8"], resolver=lambda h: ["10.1.1.1"])
    with pytest.raises(ValidationFailed):
        check_source_host("nas", allow=["10.0.0.0/8"], resolver=lambda h: ["10.1.1.1", "8.8.8.8"])


@pytest.mark.parametrize("url", ["http://evil.com", "file:///etc/passwd", "http://ollama@evil.com", "http://u:p@ollama", "http://ollama:x", ""])
def test_model_hosts(url: str) -> None:
    check_model_endpoint("http://ollama:11434", {"ollama"})
    with pytest.raises(ValidationFailed):
        check_model_endpoint(url, {"ollama"})


def test_path_patterns() -> None:
    assert matches_any("/a/b/x.tmp", ["*.tmp"]) and matches_any("/a/b/x.md", ["a/**"]) and matches_any("/x/draft/y", ["**/draft/*"])
    assert not matches_any("/a/b/x.md", ["a/*"]) and matches_any("/x.{y", ["x.[{]y"]) and matches_any("/a.doc", ["*.{pdf,doc}"])
    assert wanted("/a.PDF", [], [], ["pdf"]) and not wanted("/a.exe", [], [], ["pdf"])


def test_ftp_listing_lines() -> None:
    now = datetime(2026, 2, 1, tzinfo=UTC)
    assert parse_list_line("-rw-r--r-- 1 u g 12 Dec 30 10:00 my file.txt", now) == ("my file.txt", False, 12, datetime(2025, 12, 30, 10, tzinfo=UTC))
    assert parse_list_line("01-02-26  03:04PM       <DIR>          Docs", now) == ("Docs", True, 0, datetime(2026, 1, 2, 15, 4, tzinfo=UTC))
    assert parse_list_line("lrwxrwxrwx 1 u g 5 Jan 1 10:00 l -> /etc", now) is None and parse_list_line("total 5", now) is None


def test_schedules() -> None:
    assert validate_cron("*/5 8-18 * * 1-5") is None and validate_cron("61 * * * *") and validate_schedule({"interval_seconds": 5})
    assert cron_matches("0 0 * * 7", datetime(2026, 5, 3, tzinfo=UTC))
    assert is_due({"interval_seconds": 60}, T0, T0 + timedelta(seconds=60)) and not is_due(None, None, T0)
    t = time.perf_counter()
    assert not is_due("0 0 31 2 *", T0 - timedelta(days=900), T0)  # review L4
    assert time.perf_counter() - t < 0.5


@given(st.dictionaries(st.sampled_from("abcdef"), st.integers(0, 3)), st.dictionaries(st.sampled_from("abcdef"), st.integers(0, 3)))
def test_plan_covers_every_difference(src: dict[str, int], idx: dict[str, int]) -> None:
    p = plan_sync([SourceObject(k, k, v, T0) for k, v in src.items()], {k: IndexedDoc(k, T0, v) for k, v in idx.items()})
    assert set(p.new) == set(src) - set(idx) and set(p.deleted) == set(idx) - set(src)
    assert set(p.modified) == {k for k in src.keys() & idx.keys() if src[k] != idx[k]}


def test_queries_and_filters() -> None:
    assert parse_query('find "exact words" now').phrases == ("exact words",)
    for bad in ("", " ", 'a "b', "x" * 1001, 5):
        with pytest.raises(ValidationFailed):
            parse_query(bad)
    f = filters_from_dict({"modified_to": "2026-01-31"}).to_store_filter()
    assert f["modified_to"].startswith("2026-02-01")
    assert len(snippet("x " * 500 + "needle" + " y" * 500, ["needle"])) == 300


def test_model_file_checks() -> None:
    assert chat_format(b"....tokenizer.chat_template...<|im_start|>")[1][1] == "<|im_end|>" and chat_format(b"nothing") == (None, [])
    assert fits_memory(10**9, 2 * 10**9) and not fits_memory(10**9, 10**9)
    assert math.isclose(1, 1)


settings.register_profile("default", deadline=None, max_examples=60)
settings.load_profile("default")


PASSAGES = ["Laptops are replaced every four years.",
            "Expense claims must be filed within 30 days after the trip. Contractors may not claim travel meals from the company."]


@pytest.mark.parametrize(("sentence", "source"), [
    ("Expense claims must be filed within 30 days after the trip.", 2),
    ("Expense claims must be filed within 60 days after the trip.", None),  # another number
    ("Contractors may claim travel meals from the company.", None),  # the opposite
    ("Contractors may not claim travel meals from the company.", 2),
    ("Expense claims are checked by the finance director every Friday.", None),
    ("Within 30 days.", None),
])
def test_source_is_added_only_for_a_clear_restatement(sentence: str, source: int | None) -> None:
    assert find_source(sentence, PASSAGES) == source
    v = validate_citations(sentence, 2, lambda s: find_source(s, PASSAGES))
    assert v.cited_indexes == ([source] if source else [])
    if source:
        assert v.text.endswith(f" [{source}].")


def test_added_sources_leave_code_tables_and_given_markers_alone() -> None:
    answer = "```\nExpense claims must be filed within 30 days after the trip\n```\n| Expense claims must be filed within 30 days after the trip |\nLaptops are replaced every four years [2]."
    assert validate_citations(answer, 2, lambda s: find_source(s, PASSAGES)).text == answer
