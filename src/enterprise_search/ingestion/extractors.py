"""Format extractors and dispatch (R8.1, R31.1, R31.3). Each returns text plus location segments.

A segment is {"char_start", "char_end", "kind": "text"|"table", "page"?, "sheet"?, "heading_path"?} and the
segments of one document tile its text.
"""
import csv
import io
import json
import mimetypes
import re
import sys
import types
from collections.abc import Sequence
from typing import Any

from enterprise_search.common.ports.registry import Registry
from enterprise_search.common.ports.types import ExtractedText, ExtractionError

CT = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "txt": "text/plain", "csv": "text/csv", "md": "text/markdown", "json": "application/json",
}
EXT_TO_CT = {"pdf": CT["pdf"], "docx": CT["docx"], "xlsx": CT["xlsx"], "pptx": CT["pptx"], "txt": CT["txt"],
             "log": CT["txt"], "csv": CT["csv"], "md": CT["md"], "markdown": CT["md"], "json": CT["json"]}


class Builder:
    """Accumulates text and the segments that tile it."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.segments: list[dict[str, Any]] = []
        self.pos = 0

    def add(self, text: str, kind: str = "text", **meta: Any) -> None:
        if not text:
            return
        text = text + "\n"
        self.segments.append({"char_start": self.pos, "char_end": self.pos + len(text), "kind": kind,
                              **{k: v for k, v in meta.items() if v not in (None, "", [])}})
        self.parts.append(text)
        self.pos += len(text)

    def result(self, **metadata: Any) -> ExtractedText:
        return ExtractedText("".join(self.parts), self.segments, metadata)


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16"):
        try:
            return data.decode(enc)
        except UnicodeError:
            continue
    return data.decode("latin-1")


class TextExtractor:
    content_types = (CT["txt"],)

    def extract(self, data: bytes, content_type: str) -> ExtractedText | ExtractionError:
        b = Builder()
        b.add(_decode(data).replace("\r\n", "\n").rstrip("\n"))
        return b.result()


_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


class MarkdownExtractor:
    content_types = (CT["md"],)

    def extract(self, data: bytes, content_type: str) -> ExtractedText | ExtractionError:
        b = Builder()
        path: list[str] = []
        buf: list[str] = []

        def flush() -> None:
            body = "\n".join(buf).strip("\n")
            if body:
                b.add(body, heading_path=" > ".join(h for h in path))
            buf.clear()

        in_code = False
        for line in _decode(data).replace("\r\n", "\n").split("\n"):
            if line.startswith("```"):
                in_code = not in_code
            m = None if in_code else _HEADING.match(line)
            if m:
                flush()
                level = len(m.group(1))
                del path[level - 1:]
                path.append(m.group(2))
                buf.append(line)
            else:
                buf.append(line)
        flush()
        return b.result()


class CsvExtractor:
    content_types = (CT["csv"],)

    def extract(self, data: bytes, content_type: str) -> ExtractedText | ExtractionError:
        text = _decode(data)
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.reader(io.StringIO(text), dialect))
        b = Builder()
        b.add("\n".join("\t".join(r) for r in rows), kind="table")
        return b.result(rows=len(rows))


class JsonExtractor:
    content_types = (CT["json"],)

    def extract(self, data: bytes, content_type: str) -> ExtractedText | ExtractionError:
        try:
            obj = json.loads(_decode(data))
        except json.JSONDecodeError as e:
            return ExtractionError(f"invalid JSON: {e.msg} at line {e.lineno}")
        b = Builder()
        b.add(json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True))
        return b.result()


class PdfExtractor:
    content_types = (CT["pdf"],)

    def extract(self, data: bytes, content_type: str) -> ExtractedText | ExtractionError:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError

        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                return ExtractionError("PDF is encrypted")
            b = Builder()
            for i, page in enumerate(reader.pages, start=1):
                b.add((page.extract_text() or "").strip(), page=i)
            if not b.parts:
                return ExtractionError("no extractable text (scanned PDF; OCR is not enabled)")
            return b.result(pages=len(reader.pages))
        except PdfReadError as e:
            return ExtractionError(f"unreadable PDF: {e}")


class DocxExtractor:
    content_types = (CT["docx"],)

    def extract(self, data: bytes, content_type: str) -> ExtractedText | ExtractionError:
        import docx
        from docx.document import Document as _Doc
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        try:
            d: _Doc = docx.Document(io.BytesIO(data))
        except Exception as e:
            return ExtractionError(f"unreadable DOCX: {type(e).__name__}")
        b = Builder()
        path: list[str] = []
        buf: list[str] = []

        def flush() -> None:
            body = "\n".join(buf).strip("\n")
            if body:
                b.add(body, heading_path=" > ".join(path))
            buf.clear()

        for el in d.element.body.iterchildren():
            tag = el.tag.rsplit("}", 1)[-1]
            if tag == "p":
                p = Paragraph(el, d)
                style = (p.style.name if p.style is not None else "") or ""
                m = re.match(r"Heading (\d)", style)
                if m:
                    flush()
                    level = int(m.group(1))
                    del path[level - 1:]
                    path.append(p.text.strip())
                buf.append(p.text)
            elif tag == "tbl":
                flush()
                t = Table(el, d)
                b.add("\n".join("\t".join(c.text.strip() for c in row.cells) for row in t.rows), kind="table",
                      heading_path=" > ".join(path))
        flush()
        return b.result()


class XlsxExtractor:
    content_types = (CT["xlsx"],)

    def extract(self, data: bytes, content_type: str) -> ExtractedText | ExtractionError:
        import openpyxl

        try:
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as e:
            return ExtractionError(f"unreadable XLSX: {type(e).__name__}")
        b = Builder()
        for ws in wb.worksheets:
            rows = ["\t".join("" if c is None else str(c) for c in row) for row in ws.iter_rows(values_only=True)]
            rows = [r for r in rows if r.strip()]
            b.add("\n".join(rows), kind="table", sheet=ws.title)
        wb.close()
        return b.result()


def without_pillow() -> None:
    """python-pptx imports Pillow only to measure pictures, which Findex never does. Pillow is not installed (see
    pyproject.toml), so its many image decoders can't be attacked through a document. Empty modules satisfy the import."""
    if "PIL" not in sys.modules:
        pil = types.ModuleType("PIL")
        for name in ("Image", "ImageFont"):
            setattr(pil, name, types.ModuleType(f"PIL.{name}"))
        sys.modules["PIL"] = pil


class PptxExtractor:
    content_types = (CT["pptx"],)

    def extract(self, data: bytes, content_type: str) -> ExtractedText | ExtractionError:
        without_pillow()
        from pptx import Presentation

        try:
            prs = Presentation(io.BytesIO(data))
        except Exception as e:
            return ExtractionError(f"unreadable PPTX: {type(e).__name__}")
        b = Builder()
        for i, slide in enumerate(prs.slides, start=1):
            title = slide.shapes.title.text.strip() if slide.shapes.title is not None and slide.shapes.title.has_text_frame else ""
            texts = [s.text_frame.text for s in slide.shapes if s.has_text_frame and s.text_frame.text.strip()]
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
                texts.append(slide.notes_slide.notes_text_frame.text)
            b.add("\n".join(texts).strip(), page=i, heading_path=title)
        return b.result()


ALL_EXTRACTORS: dict[str, type] = {
    "txt": TextExtractor, "md": MarkdownExtractor, "csv": CsvExtractor, "json": JsonExtractor,
    "pdf": PdfExtractor, "docx": DocxExtractor, "xlsx": XlsxExtractor, "pptx": PptxExtractor,
}


def register_default_extractors(reg: Registry) -> None:
    for name, cls in ALL_EXTRACTORS.items():
        reg.register("extractor", name, cls, replace=True)


class ExtractorDispatcher:
    """Routes a document to the extractor that supports its content type (Property 26)."""

    def __init__(self, reg: Registry) -> None:
        self._by_ct: dict[str, Any] = {}
        self._name_by_ct: dict[str, str] = {}
        for name in reg.names("extractor"):
            ex = reg.create("extractor", name)
            for ct in ex.content_types:
                self._by_ct[ct] = ex
                self._name_by_ct[ct] = name

    def name_for(self, content_type: str) -> str | None:
        return self._name_by_ct.get(content_type)

    def supports(self, content_type: str) -> bool:
        return content_type in self._by_ct

    def for_type(self, content_type: str) -> Any | None:
        return self._by_ct.get(content_type)


# --- content-type detection ----------------------------------------------------------------------
_ZIP = b"PK\x03\x04"


def sniff_content_type(file_name: str, head: bytes) -> str:
    """Magic bytes first, then the extension. Returns 'application/octet-stream' when unknown."""
    ext = file_name.rsplit(".", 1)[-1].lower() if "." in file_name else ""
    if head.startswith(b"%PDF-"):
        return CT["pdf"]
    if head.startswith(_ZIP):
        if ext in ("docx", "xlsx", "pptx"):
            return CT[ext]
        return "application/zip"
    if head.startswith((b"MZ", b"\x7fELF", b"\xca\xfe\xba\xbe")):
        return "application/x-executable"
    if ext in EXT_TO_CT:
        return EXT_TO_CT[ext]
    guessed = mimetypes.guess_type(file_name)[0]
    return guessed or "application/octet-stream"


def supported_types() -> Sequence[str]:
    return tuple(CT.values())
