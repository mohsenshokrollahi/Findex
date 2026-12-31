"""CSV and PDF files. CSV cells cannot start a spreadsheet formula; the PDF writer is a small one of our own."""
import csv
import io
import textwrap
from collections.abc import Iterable, Sequence
from typing import Any


def safe_cell(v: object) -> str:
    s = "" if v is None else str(v)
    return "'" + s if s.lstrip(" ")[:1] in ("=", "+", "-", "@", "\t", "\r", "\n", "|", "%") and s else s


def to_csv(header: Sequence[str], rows: Iterable[Sequence[object]]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, quoting=csv.QUOTE_ALL)
    w.writerow(header)
    w.writerows([safe_cell(c) for c in r] for r in rows)
    return ("\ufeff" + buf.getvalue()).encode()


def conversation_csv(messages: Sequence[dict[str, Any]]) -> bytes:
    return to_csv(["Time", "Who", "Text", "Confidence", "Sources"], (
        [m["created_at"], "You" if m["role"] == "user" else m["model"] or "Findex", m["content"], m["confidence"],
         "; ".join(f"[{c['n']}] {c['title']}" for c in m["citations"])] for m in messages))


def _esc(s: str) -> bytes:
    return s.encode("cp1252", "replace").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def conversation_pdf(title: str, messages: Sequence[dict[str, Any]]) -> bytes:
    lines: list[tuple[str, bool]] = [(t, True) for t in textwrap.wrap(title or "Conversation", 70)] + [("", False)]
    for m in messages:
        lines.append(("Question" if m["role"] == "user" else f"Answer ({m['model'] or 'Findex'})", True))
        for para in str(m["content"]).split("\n"):
            lines += [(x, False) for x in (textwrap.wrap(para, 95, drop_whitespace=False) or [""])]
        if m["confidence"] is not None and m["citations"]:
            lines.append((f"Confidence (estimate): {m['confidence']} of 100", False))
        for c in m["citations"]:
            lines += [(x, False) for x in textwrap.wrap(f"[{c['n']}] {c['title']}  {c['path']}", 95)]
        lines.append(("", False))
    pages = [lines[i:i + 52] for i in range(0, len(lines), 52)] or [[]]
    objs: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>",
                         b"<< /Type /Pages /Count %d /Kids [%s] >>" % (len(pages), b" ".join(b"%d 0 R" % (5 + 2 * i) for i in range(len(pages)))),
                         b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
                         b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"]
    for i, pg in enumerate(pages):
        body = b"BT 50 790 Td 14 TL\n" + b"".join(b"/%s 10 Tf (%s) Tj T*\n" % (b"F2" if bold else b"F1", _esc(t)) for t, bold in pg) + b"ET"
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
                    b"/Contents %d 0 R >>" % (6 + 2 * i))
        objs.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(body), body))
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, o)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)
