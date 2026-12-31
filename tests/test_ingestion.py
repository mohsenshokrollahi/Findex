"""Files to searchable passages: extraction, isolation, versions, sync."""
import io
import json
import os
import socket
import subprocess
import tempfile
import threading
import zipfile

import docx
import openpyxl
import pytest
from sqlalchemy import text

from enterprise_search.common.ports.types import ExtractedText, ExtractionError
from enterprise_search.ingestion import sandbox
from enterprise_search.ingestion.admission import MB, archive_problem, read_limited
from enterprise_search.ingestion.extractors import CT, without_pillow

without_pillow()
from pptx import Presentation  # noqa: E402


def office() -> dict[str, bytes]:
    d = docx.Document()
    d.add_heading("Policy", 1)
    d.add_paragraph("Holidays are 25 days.")
    d.add_table(1, 2).cell(0, 0).text = "cell"
    x = openpyxl.Workbook()
    x.active.title = "Rates"
    x.active.append(["city", 120])
    p = Presentation()
    s = p.slides.add_slide(p.slide_layouts[1])
    s.shapes.title.text = "Kickoff"
    out = {}
    for name, obj in (("docx", d), ("xlsx", x), ("pptx", p)):
        b = io.BytesIO()
        obj.save(b)
        out[name] = b.getvalue()
    return out


@pytest.mark.parametrize("kind,expect,meta", [("docx", "Holidays are 25 days.", ("heading_path", "Policy")), ("xlsx", "city\t120", ("sheet", "Rates")),
                                              ("pptx", "Kickoff", ("page", 1))])
def test_office_files(kind, expect, meta):
    r = sandbox.run_extractor(kind, office()[kind], CT[kind])
    assert isinstance(r, ExtractedText) and expect in r.text and r.locations[0][meta[0]] == meta[1]


def test_broken_files_are_reported():
    assert isinstance(sandbox.run_extractor("pdf", b"%PDF-1.4 nonsense", CT["pdf"]), ExtractionError)
    assert isinstance(sandbox.run_extractor("json", b"{", CT["json"]), ExtractionError)


def test_child_gets_no_secrets_and_no_network(monkeypatch):  # review H3
    monkeypatch.setenv("ES_DATABASE_URL", "secret-url")
    seen = {}
    real = subprocess.Popen

    def spy(*a, **k):
        seen.update(k["env"])
        return real(*a, **k)

    monkeypatch.setattr(sandbox.subprocess, "Popen", spy)
    assert sandbox.run_extractor("txt", b"hi", CT["txt"]).text == "hi\n"
    assert seen == {"LANG": "C.UTF-8"}


@pytest.mark.parametrize("raw", [b"", b"\x80\x04K\x01.", b"[]", b'{"text": 5, "locations": []}', b'{"text":"a","locations":[{"char_start":0,"char_end":99}]}',
                                 b'{"text":"a","locations":[{"char_start":true,"char_end":1}]}', b'{"text":"a","locations":"x"}'])
def test_child_output_is_not_trusted(raw):
    assert isinstance(sandbox.parse_result(raw), ExtractionError)


def test_timeout_kills_the_child(monkeypatch):
    r = sandbox.parse_result(sandbox._run_child("txt", b"x", CT["txt"], 0.01, 512))
    assert isinstance(r, ExtractionError) and "timed out" in r.reason


def test_extractor_over_unix_socket():
    with tempfile.TemporaryDirectory(dir="/tmp") as d:
        srv = sandbox.make_server(f"{d}/s")
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            r = sandbox.run_extractor("md", b"# A\ntext", CT["md"], socket_path=f"{d}/s")
            assert r.text == "# A\ntext\n" and r.locations[0]["heading_path"] == "A"
            with socket.socket(socket.AF_UNIX) as s:  # garbage does not stop the server
                s.connect(f"{d}/s")
                s.sendall(b"\xff" * 64)
            assert sandbox.run_extractor("txt", b"ok", CT["txt"], socket_path=f"{d}/s").text == "ok\n"
        finally:
            srv.shutdown()
        with pytest.raises(OSError):
            sandbox.run_extractor("txt", b"x", CT["txt"], socket_path=f"{d}/none")


def test_size_limits():  # review M10
    class Endless(io.RawIOBase):
        n = 0

        def read(self, k=-1):
            self.n += k
            return b"x" * k

    e = Endless()
    assert read_limited(e, 1) is None and e.n <= 2 * MB
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for i in range(12):
            z.writestr(f"{i}", b"\0" * 100 * MB)
    assert archive_problem(b.getvalue()) and archive_problem(b"PK\x03\x04junk") and archive_problem(office()["docx"]) is None


def test_change_and_delete(w, travel):
    assert w.find("ann", "premium economy flights")[0] == "/travel.md"
    w.write("hr/travel.md", "# Travel\nNobody may book anything but trains now.\n")
    (w.data / "hr/leave.md").unlink()
    assert w.sync(travel.src) == {"new": 0, "modified": 1, "deleted": 1, "unchanged": 0}
    texts = [h.text for h in __import__("enterprise_search.common.aio", fromlist=["run_sync"]).run_sync(w.c.search.search(w.ids["ann"], "travel trains")).hits]
    assert len(texts) == 1 and "trains" in texts[0]
    assert w.sync(travel.src)["unchanged"] == 1
    w.write("hr/leave.md", "Leave is back again.")
    w.sync(travel.src)
    assert "/leave.md" in w.find("ann", "leave back")
    stored = [f for _, _, fs in os.walk(w.c.config.object_store_path) for f in fs]
    assert len(stored) == 2  # old versions leave nothing behind


@pytest.mark.parametrize("fail_at", ["upsert", "set_payload", "embed"])
def test_failure_at_any_step_never_mixes_versions(w, travel, monkeypatch, fail_at):
    w.write("hr/travel.md", "# Travel\nCompletely different premium economy text.\n")
    target = w.c.llm if fail_at == "embed" else w.c.store

    async def boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(target, fail_at, boom)
    w.c.sync.scan(travel.src)
    assert w.work() == {"queued": 1}
    monkeypatch.undo()
    from enterprise_search.common.aio import run_sync

    hits = run_sync(w.c.search.search(w.ids["ann"], "premium economy")).hits
    assert any("longer than six hours" in h.text for h in hits) and not any("different" in h.text for h in hits)
    with w.c.db.transaction() as c:
        c.execute(text("UPDATE ingestion_job SET available_at = now()"))
    assert w.work() == {"succeeded": 1}
    assert any("different" in h.text for h in run_sync(w.c.search.search(w.ids["ann"], "premium economy")).hits)


def test_unreadable_source_deletes_nothing(w, travel):
    (w.data / "hr").rename(w.data / "gone")
    with pytest.raises(Exception, match="not found"):
        w.c.sync.scan(travel.src)
    s = w.c.connectors.get(travel.src)
    assert s["status"] == "failed" and "not found" in s["last_error"] and w.find("ann", "premium economy")


def test_skipped_files_have_a_reason(w):
    w.write("hr/a.exe", b"MZ....")
    w.write("hr/empty.txt", b"  ")
    w.write("hr/bad.pdf", b"%PDF-1.4 x")
    w.sync(w.source())
    d = w.docs()
    assert d["/a.exe"].status == "skipped" and "unsupported" in d["/a.exe"].status_reason
    assert d["/empty.txt"].status == "skipped" and d["/bad.pdf"].status == "failed"


def test_redaction_never_reaches_index_or_store(w, travel):
    w.write("hr/ids.txt", "Card 4111-1111 belongs to finance.")
    w.sync(travel.src)
    w.c.policies.add_redaction(w.ids["sec"], r"\d{4}-\d{4}")
    w.work()
    blob = "".join(open(os.path.join(r, f)).read() for r, _, fs in os.walk(w.c.config.object_store_path) for f in fs)
    assert "4111" not in blob and "[REDACTED]" in blob
    assert not any("4111" in r.text for r in w.c.store._c(w.c.versions.active().collection).values())


def test_exclusions_remove_and_restore(w, travel):
    w.c.policies.set_exclusions(w.ids["sec"], ["travel.*"])
    assert "/travel.md" not in w.find("ann", "premium economy")  # even before a worker runs
    w.work()
    assert w.docs()["/travel.md"].status == "excluded"
    w.c.policies.set_exclusions(w.ids["sec"], [])
    w.work()
    assert "/travel.md" in w.find("ann", "premium economy")


def test_new_index_version(w, travel):
    from enterprise_search.common.aio import run_sync
    from enterprise_search.common.errors import Conflict

    old = w.c.versions.active()
    iv = run_sync(w.c.versions.create(w.ids["admin"], old.model_id, 64))
    with pytest.raises(Conflict):
        run_sync(w.c.versions.activate(w.ids["admin"], iv))
    w.work()
    run_sync(w.c.versions.activate(w.ids["admin"], iv))
    assert w.c.versions.active().id == iv and w.find("ann", "premium economy")
    w.write("hr/new.md", "A brand new zebra policy")
    w.sync(travel.src)
    run_sync(w.c.versions.rollback(w.ids["admin"], old.id))
    w.work()
    assert "/new.md" in w.find("ann", "zebra")
    with w.c.db.transaction() as c:
        c.execute(text("UPDATE index_version SET retain_until = now() - interval '1 day' WHERE state='retired'"))
    assert run_sync(w.c.versions.expire()) == 1


def test_expired_lease_is_requeued(w, travel):
    with w.c.db.transaction() as c:
        j = w.c.ledger.enqueue(c, "acl_update", travel.src)
    assert w.c.ledger.lease("a", j) and w.c.ledger.lease("b", j) is None
    with w.c.db.transaction() as c:
        c.execute(text("UPDATE ingestion_job SET lease_expires_at = now() - interval '1 s' WHERE id = CAST(:j AS uuid)"), {"j": j})
    assert w.c.ledger.reap() == [j] and not w.c.ledger.complete(j, "a")


def test_file_events(w, travel):
    w.write("hr/fresh.md", "Fresh pineapple guidance")
    assert w.c.sync.handle_event(travel.src, "/fresh.md") == "ingest"
    w.work()
    assert w.find("ann", "pineapple") and w.c.sync.handle_event(travel.src, "/fresh.md") == "none"
    (w.data / "hr/fresh.md").unlink()
    assert w.c.sync.handle_event(travel.src, "/fresh.md") == "delete"
    assert json.dumps(w.find("ann", "pineapple")).find("fresh") < 0
