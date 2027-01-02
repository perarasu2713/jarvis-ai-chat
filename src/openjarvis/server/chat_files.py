# ruff: noqa: E501
"""Files attached to a chat: extract every line, keep it, find what a question needs.

Supported without extra installs:
  * PDF (pdfplumber, already a dependency; PyPDF2/pypdf if present)
  * Word .docx/.docm, PowerPoint .pptx, Excel .xlsx/.xlsm, OpenDocument
    .odt/.ods/.odp, EPUB: read straight from their zipped XML (stdlib)
  * Legacy .doc/.xls/.ppt: best-effort text strings
  * Any text: .txt .md .csv .tsv .json .xml .html .yaml .log, source code, ...
  * .zip archives (and folders uploaded from the browser): every file inside
  * Images (.png .jpg .webp .gif .bmp .tiff): a local Ollama vision model
    describes the picture and transcribes all visible text. Without one, the
    image is kept and the user is told how to add one (``ollama pull ...``).

Answering: small files go to the model whole. Bigger ones are split into
chunks and the chunks that best match the question (BM25 + exact phrase and
number matches) are sent, so even a long PDF answers quickly on a small
local model. Summary-style questions get chunks spread over the whole file.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import html
import html.parser
import io
import json
import logging
import math
import os
import re
import threading
import time
import uuid
import zipfile
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from xml.etree import ElementTree as ET

from openjarvis.server.accounts import cloud_accounts, database_url, keep_blob


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


# a small cloud server sets lower limits (deploy/render/start.sh)
MAX_FILE_BYTES = _env_int("JARVIS_MAX_FILE_MB", 60) * 1024 * 1024
MAX_TEXT_CHARS = 3_000_000  # per file, after extraction
MAX_ZIP_MEMBERS = 400
# a folder uploaded from the page arrives as one zip named "<folder>.jarvisfolder.zip"
FOLDER_SUFFIX = ".jarvisfolder.zip"
FOLDER_TREE = "__folder_tree__.txt"
MAX_FOLDER_MEMBERS = 6000
MAX_FOLDER_TEXT_CHARS = _env_int("JARVIS_MAX_FOLDER_CHARS", 60_000_000)
# text of recently used files kept in memory; the rest is read from disk again
MAX_CACHE_CHARS = _env_int("JARVIS_FILE_CACHE_CHARS", 300_000_000)
# files that explain a project: read first and put in the overview
_KEY_FILES = re.compile(
    r"(?:^|/)(?:readme(?:\.\w+)?|pubspec\.yaml|package\.json|requirements\.txt|pyproject\.toml|setup\.py|"
    r"pom\.xml|build\.gradle(?:\.kts)?|cargo\.toml|go\.mod|composer\.json|gemfile|dockerfile|"
    r"docker-compose\.ya?ml|manage\.py|main\.\w+|app\.\w+|index\.\w+)$",
    re.I,
)

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic"}
TEXT_EXT = {
    ".txt",
    ".md",
    ".markdown",
    ".rst",
    ".csv",
    ".tsv",
    ".json",
    ".jsonl",
    ".xml",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".conf",
    ".log",
    ".env",
    ".sql",
    ".tex",
    ".srt",
    ".vtt",
    ".ics",
    ".vcf",
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".java",
    ".c",
    ".h",
    ".cpp",
    ".hpp",
    ".cs",
    ".go",
    ".rs",
    ".rb",
    ".php",
    ".swift",
    ".kt",
    ".kts",
    ".scala",
    ".dart",
    ".r",
    ".m",
    ".sh",
    ".bat",
    ".ps1",
    ".css",
    ".scss",
    ".less",
    ".vue",
    ".svelte",
    ".lua",
    ".pl",
    ".gradle",
    ".ipynb",
}
HTML_EXT = {".html", ".htm", ".xhtml"}
# Vision models Ollama can run, best first. The first one installed is used.
VISION_MODELS = (
    "qwen2.5vl",
    "qwen3-vl",
    "gemma3",
    "llama3.2-vision",
    "minicpm-v",
    "llava-phi3",
    "llava",
    "granite3.2-vision",
    "moondream",
)


@dataclass
class Chunk:
    text: str
    where: str  # "page 3", "slide 2", "Sheet1", "lines 120-160"


@dataclass
class ChatFile:
    id: str
    name: str
    kind: str
    size: int
    chars: int
    created: float
    chunks: List[Chunk] = field(default_factory=list)
    warning: str = ""
    # images: the vision model's full description (made in the background)
    description: str = ""
    description_by: str = ""  # which vision model wrote it

    def text(self) -> str:
        return "\n\n".join(c.text for c in self.chunks)

    def info(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "size": self.size,
            "chars": self.chars,
            "chunks": len(self.chunks),
            "warning": self.warning,
            "preview": self.text()[:300],
        }


# ── extraction ──────────────────────────────────────────────────────────


def _decode(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", "replace")
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def looks_binary(data: bytes) -> bool:
    sample = data[:4096]
    if not sample:
        return False
    if b"\x00" in sample and sample[:2] not in (b"\xff\xfe", b"\xfe\xff"):
        return True
    bad = sum(1 for b in sample if b < 9 or 13 < b < 32)
    return bad / len(sample) > 0.1


class _HTMLText(html.parser.HTMLParser):
    BLOCK = {
        "p",
        "div",
        "br",
        "li",
        "tr",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "section",
        "article",
        "table",
        "pre",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in ("script", "style", "noscript"):
            self._skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" | ")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript") and self._skip:
            self._skip -= 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_to_text(markup: str) -> str:
    p = _HTMLText()
    try:
        p.feed(markup)
    except Exception:
        return re.sub(r"<[^>]+>", " ", markup)
    text = "".join(p.parts)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n\s*\n+", "\n\n", text).strip()


def _xml_text(
    xml: bytes,
    para_tags: Tuple[str, ...],
    text_tags: Tuple[str, ...],
    tab_tags: Tuple[str, ...] = (),
) -> str:
    """Plain text of an Office XML part: one line per paragraph."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return ""
    lines: List[str] = []

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    def walk(node: Any, buf: List[str]) -> None:
        for child in node:
            name = local(child.tag)
            if name in text_tags and child.text:
                buf.append(child.text)
            elif name in tab_tags:
                buf.append("\t" if name in ("tab", "s") else " | ")
            elif name in ("br", "cr", "line-break"):
                buf.append("\n")
            if name in para_tags:
                inner: List[str] = []
                walk(child, inner)
                line = "".join(inner).strip()
                if line:
                    lines.append(line)
            else:
                walk(child, buf)

    walk(root, [])
    return "\n".join(lines)


def _natural(name: str) -> List[Any]:
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", name)]


def extract_docx(data: bytes) -> List[Chunk]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        parts = ["word/document.xml"] + sorted(
            n
            for n in z.namelist()
            if re.match(r"word/(header|footer|footnotes|endnotes)\d*\.xml$", n)
        )
        out = []
        for part in parts:
            if part in z.namelist():
                text = _xml_text(z.read(part), ("p",), ("t",), ("tab", "tc"))
                if text.strip():
                    out.append(
                        Chunk(
                            text,
                            "document"
                            if part == "word/document.xml"
                            else part.split("/")[-1][:-4],
                        )
                    )
        return out


def extract_pptx(data: bytes) -> List[Chunk]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        slides = sorted(
            (n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
            key=_natural,
        )
        out = []
        for part in slides:
            i = int(re.search(r"(\d+)\.xml$", part).group(1))  # the slide's real number
            text = _xml_text(z.read(part), ("p",), ("t",))
            notes = f"ppt/notesSlides/notesSlide{i}.xml"
            if notes in z.namelist():
                note_text = _xml_text(z.read(notes), ("p",), ("t",))
                if note_text.strip():
                    text += "\nSpeaker notes: " + note_text
            out.append(Chunk(text or "(no text on this slide)", f"slide {i}"))
        return out


def extract_xlsx(data: bytes) -> List[Chunk]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        shared: List[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.iter():
                if si.tag.endswith("}si"):
                    shared.append(
                        "".join(t.text or "" for t in si.iter() if t.tag.endswith("}t"))
                    )
        sheet_names: Dict[str, str] = {}
        if "xl/workbook.xml" in names:
            wb = ET.fromstring(z.read("xl/workbook.xml"))
            rels: Dict[str, str] = {}
            if "xl/_rels/workbook.xml.rels" in names:
                for rel in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")):
                    rels[rel.get("Id", "")] = "xl/" + rel.get("Target", "").lstrip(
                        "/"
                    ).replace("xl/", "")
            for sh in wb.iter():
                if sh.tag.endswith("}sheet"):
                    rid = next(
                        (v for k, v in sh.attrib.items() if k.endswith("}id")), ""
                    )
                    if rid in rels:
                        sheet_names[rels[rid]] = sh.get("name", "")
        out = []
        for part in sorted(
            (n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n)),
            key=_natural,
        ):
            root = ET.fromstring(z.read(part))
            rows = []
            for row in root.iter():
                if not row.tag.endswith("}row"):
                    continue
                cells = []
                for c in row:
                    if not c.tag.endswith("}c"):
                        continue
                    kind = c.get("t", "")
                    v = next((x for x in c if x.tag.endswith("}v")), None)
                    inline = "".join(
                        t.text or "" for t in c.iter() if t.tag.endswith("}t")
                    )
                    if (
                        kind == "s"
                        and v is not None
                        and (v.text or "").isdigit()
                        and int(v.text) < len(shared)
                    ):
                        cells.append(shared[int(v.text)])
                    elif kind == "inlineStr":
                        cells.append(inline)
                    else:
                        cells.append(v.text if v is not None and v.text else "")
                while cells and not cells[-1]:
                    cells.pop()
                if cells:
                    rows.append(" | ".join(cells))
            label = sheet_names.get(part) or part.split("/")[-1][:-4]
            if rows:
                out.extend(_split_lines("\n".join(rows), f"sheet {label}", 60))
        return out


def extract_opendocument(data: bytes) -> List[Chunk]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        text = _xml_text(
            z.read("content.xml"),
            ("p", "h", "table-row"),
            ("p", "h", "span", "a"),
            ("tab", "s", "table-cell"),
        )
        if not text:
            root = ET.fromstring(z.read("content.xml"))
            text = "\n".join(t.strip() for t in root.itertext() if t.strip())
        return _split_lines(text, "document")


def extract_epub(data: bytes) -> List[Chunk]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        pages = sorted(
            (
                n
                for n in z.namelist()
                if n.lower().endswith((".xhtml", ".html", ".htm"))
            ),
            key=_natural,
        )
        out = []
        for i, part in enumerate(pages, 1):
            text = html_to_text(_decode(z.read(part)))
            if text.strip():
                out.append(Chunk(text, f"chapter {i}"))
        return out


def extract_pdf(data: bytes) -> Tuple[List[Chunk], str]:
    try:
        import pdfplumber  # type: ignore[import-untyped]

        out = []
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for i, page in enumerate(pdf.pages, 1):
                text = page.extract_text() or ""
                try:
                    for table in page.extract_tables() or []:
                        rows = [
                            " | ".join((c or "").strip() for c in row)
                            for row in table
                            if row
                        ]
                        if rows:
                            text += "\nTable:\n" + "\n".join(rows)
                except Exception:
                    pass
                out.append(Chunk(text.strip(), f"page {i}"))
        warning = ""
        if out and sum(len(c.text) for c in out) < 20 * len(out):
            warning = "This PDF looks scanned (images of text). I read what text it has; scanned pages need OCR."
        return out, warning
    except ImportError:
        pass
    for mod in ("pypdf", "PyPDF2"):
        try:
            reader = __import__(mod).PdfReader(io.BytesIO(data))
            return [
                Chunk((p.extract_text() or "").strip(), f"page {i}")
                for i, p in enumerate(reader.pages, 1)
            ], ""
        except ImportError:
            continue
    raise RuntimeError("No PDF reader is installed. Run: uv pip install pdfplumber")


def unreadable(text: str) -> bool:
    """PDF text that a model can't use: empty, '(cid:12)(cid:7)' font codes, or
    mostly symbols (designed resumes, outlined fonts, scanned pages)."""
    t = re.sub(r"\s+", "", text or "")
    if not t:
        return True
    if text.count("(cid:") * 8 > len(t) * 0.2:
        return True
    letters = sum(ch.isalnum() for ch in t)
    return letters / len(t) < 0.55


def clean_pdf_text(text: str) -> str:
    return re.sub(r"\(cid:\d+\)", "", text or "")


def extract_pdf_pdfium(data: bytes) -> List[Chunk]:
    """Second PDF reader (pypdfium2, installed with pdfplumber)."""
    import pypdfium2 as pdfium  # type: ignore[import-untyped]

    pdf = pdfium.PdfDocument(data)
    out = []
    try:
        for i in range(len(pdf)):
            page = pdf[i]
            text = page.get_textpage().get_text_range() or ""
            out.append(Chunk(text.replace("\r\n", "\n").strip(), f"page {i + 1}"))
    finally:
        pdf.close()
    return out


def render_pdf_pages(data: bytes, max_pages: int = 12) -> List[bytes]:
    """JPEG images of the first pages (for reading them with a vision model)."""
    import pypdfium2 as pdfium  # type: ignore[import-untyped]

    pdf = pdfium.PdfDocument(data)
    images = []
    try:
        for i in range(min(len(pdf), max_pages)):
            pil = pdf[i].render(scale=2).to_pil().convert("RGB")
            pil.thumbnail((1600, 1600))
            buf = io.BytesIO()
            pil.save(buf, "JPEG", quality=85)
            images.append(buf.getvalue())
    finally:
        pdf.close()
    return images


def extract_legacy_office(data: bytes) -> List[Chunk]:
    """.doc/.xls/.ppt (old binary formats): pull out the readable strings."""
    texts = re.findall(rb"(?:[\x20-\x7e]\x00){4,}", data)  # UTF-16LE runs
    words = [t.decode("utf-16-le", "ignore") for t in texts]
    if sum(len(w) for w in words) < 200:
        words = [t.decode("latin-1") for t in re.findall(rb"[\x20-\x7e]{6,}", data)]
    return _split_lines("\n".join(w.strip() for w in words if w.strip()), "document")


def _rtf_to_text(rtf: str) -> str:
    text = re.sub(
        r"\\'([0-9a-f]{2})",
        lambda m: bytes.fromhex(m.group(1)).decode("cp1252", "replace"),
        rtf,
    )
    text = re.sub(r"\\par[d]?\b", "\n", text)
    text = re.sub(r"\{\\\*[^{}]*\}|\\[a-z]+-?\d* ?|[{}]", "", text)
    return text.strip()


def _split_lines(text: str, label: str, lines_per_chunk: int = 40) -> List[Chunk]:
    lines = text.splitlines()
    if len(lines) <= lines_per_chunk:
        return [Chunk(text, label)] if text.strip() else []
    out = []
    for start in range(0, len(lines), lines_per_chunk):
        part = "\n".join(lines[start : start + lines_per_chunk])
        if part.strip():
            out.append(
                Chunk(
                    part,
                    f"{label}, lines {start + 1}-{min(start + lines_per_chunk, len(lines))}",
                )
            )
    return out


def _resplit(chunks: List[Chunk], max_chars: int = 1800) -> List[Chunk]:
    """Pages/slides longer than max_chars become several chunks (same label)."""
    out: List[Chunk] = []
    for c in chunks:
        if len(c.text) <= max_chars:
            out.append(c)
            continue
        paras = re.split(r"(\n\s*\n|\n)", c.text)
        buf = ""
        for p in paras:
            if len(buf) + len(p) > max_chars and buf.strip():
                out.append(Chunk(buf.strip(), c.where))
                buf = ""
            while len(p) > max_chars:
                out.append(Chunk(p[:max_chars], c.where))
                p = p[max_chars:]
            buf += p
        if buf.strip():
            out.append(Chunk(buf.strip(), c.where))
    return out


class Extractor:
    """Turns bytes into chunks. ``describe_image`` is injectable (tests)."""

    def __init__(
        self,
        describe_image: Optional[Callable[[bytes, str], str]] = None,
        vision_available: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.describe_image = describe_image or ollama_describe_image
        self.vision_available = vision_available or (
            lambda: bool(installed_vision_model())
        )

    def extract(
        self, name: str, data: bytes, depth: int = 0
    ) -> Tuple[str, List[Chunk], str]:
        """Returns (kind, chunks, warning)."""
        ext = os.path.splitext(name.lower())[1]
        try:
            if ext == ".pdf" or data[:5] == b"%PDF-":
                return "pdf", *self._pdf(name, data)
            if ext in {".docx", ".docm", ".dotx"}:
                return "word", _resplit(extract_docx(data)), ""
            if ext in {".pptx", ".pptm", ".ppsx"}:
                return "powerpoint", _resplit(extract_pptx(data)), ""
            if ext in {".xlsx", ".xlsm"}:
                return "excel", _resplit(extract_xlsx(data)), ""
            if ext in {".odt", ".ods", ".odp"}:
                return "opendocument", _resplit(extract_opendocument(data)), ""
            if ext == ".epub":
                return "ebook", _resplit(extract_epub(data)), ""
            if ext in {".doc", ".xls", ".ppt"}:
                return (
                    "office (old format)",
                    _resplit(extract_legacy_office(data)),
                    (
                        "Old Office format: I read the text I could find. Saving it as .docx/.xlsx/.pptx gives a perfect copy."
                    ),
                )
            if ext in IMAGE_EXT:
                # top-level images: instant upload, looked at per question;
                # pictures inside a zip have no copy kept, so describe them now
                return "image", *self._image(name, data, lazy=depth == 0)
            if name.lower().endswith(FOLDER_SUFFIX) and depth == 0:
                return "folder", *self._folder(name, data)
            if ext == ".zip" or (data[:4] == b"PK\x03\x04" and ext not in TEXT_EXT):
                return "zip", *self._zip(name, data, depth)
            if ext in HTML_EXT:
                return (
                    "web page",
                    _resplit(_split_lines(html_to_text(_decode(data)), "page")),
                    "",
                )
            if ext == ".rtf":
                return (
                    "rtf",
                    _resplit(_split_lines(_rtf_to_text(_decode(data)), "document")),
                    "",
                )
            if ext == ".ipynb":
                nb = json.loads(_decode(data))
                cells = ["".join(c.get("source", [])) for c in nb.get("cells", [])]
                return (
                    "notebook",
                    _resplit(_split_lines("\n\n".join(cells), "notebook")),
                    "",
                )
            if ext == ".json":
                try:
                    pretty = json.dumps(
                        json.loads(_decode(data)), indent=1, ensure_ascii=False
                    )
                    return "json", _resplit(_split_lines(pretty, "json")), ""
                except ValueError:
                    pass
            if ext in TEXT_EXT or not looks_binary(data):
                return "text", _resplit(_split_lines(_decode(data), "text")), ""
        except zipfile.BadZipFile:
            return (
                "unknown",
                [],
                f"{name} looks damaged (not a valid {ext or 'zip'} file).",
            )
        except Exception as exc:  # one bad file must not fail the whole upload
            return "unknown", [], f"Couldn't read {name}: {exc}"
        return (
            "binary",
            [],
            f"{name} is a binary file ({ext or 'no extension'}) with no readable text.",
        )

    def _pdf(self, name: str, data: bytes) -> Tuple[List[Chunk], str]:
        """Every page's text. Unreadable text (font codes, scanned pages) gets
        a second reader, then the pages are read as images by a vision model."""
        chunks, warning = [], ""
        try:
            chunks, warning = extract_pdf(data)
        except RuntimeError as exc:
            warning = str(exc)
        if unreadable(" ".join(c.text for c in chunks)):
            try:
                second = extract_pdf_pdfium(data)
                if not unreadable(" ".join(c.text for c in second)):
                    return _resplit(second), ""
            except Exception:
                pass
            try:
                pages = render_pdf_pages(data)
                read = []
                for i, img in enumerate(pages, 1):
                    text = self.describe_image(img, f"{name} page {i}")
                    if text:
                        read.append(Chunk(text, f"page {i} (read from the page image)"))
                if read:
                    return _resplit(read), (
                        "This PDF has no usable text layer, so I read its pages as images with the vision model."
                    )
            except Exception:
                pass
            cleaned = [Chunk(clean_pdf_text(c.text), c.where) for c in chunks]
            if not unreadable(" ".join(c.text for c in cleaned)):
                return _resplit(cleaned), ""
            return _resplit([c for c in cleaned if c.text.strip()]), (
                "I couldn't read the text in this PDF: it is scanned or uses special fonts. Install a vision "
                "model so I can read the pages as images: ollama pull qwen2.5vl:3b  (then attach it again)."
            )
        return _resplit(chunks), warning

    def _image(
        self, name: str, data: bytes, lazy: bool = True
    ) -> Tuple[List[Chunk], str]:
        """An uploaded picture. ``lazy``: don't run the (slow) vision model now;
        it looks at the picture when a question is asked about it."""
        meta = ""
        try:
            from PIL import Image

            with Image.open(io.BytesIO(data)) as im:
                meta = f"Image {im.width}x{im.height} pixels, {im.format}."
                if im.format not in ("PNG", "JPEG") or max(im.size) > 1600:
                    im2 = im.convert("RGB")
                    im2.thumbnail((1600, 1600))
                    buf = io.BytesIO()
                    im2.save(buf, "JPEG", quality=88)
                    data = buf.getvalue()
        except Exception:
            pass
        no_eyes = (
            "No vision model is installed in Ollama, so I can't see this image yet. Install one with: "
            "ollama pull qwen2.5vl:3b   (or the smaller: ollama pull moondream)"
        )
        if lazy:
            try:
                ok = self.vision_available()
            except Exception:
                ok = False
            return [
                Chunk(
                    f"{meta} A picture; the vision model looks at it when you ask about it.",
                    "image",
                )
            ], ("" if ok else no_eyes)
        try:
            described = self.describe_image(data, name)
        except Exception as exc:
            described = ""
            warning = f"Couldn't analyse the image: {exc}"
        else:
            warning = ""
        if not described:
            return [
                Chunk(f"{meta} (contents not analysed)", "image")
            ], warning or no_eyes
        return [Chunk(f"{meta}\n{described}".strip(), "image")], ""

    def folder_members(self, data: bytes) -> Tuple[List[Tuple[str, List[Chunk]]], List[str], str, int]:
        """Read one zip of a folder's files: ([(path, chunks)], unread paths,
        the tree text if included, number of members)."""
        files: List[Tuple[str, List[Chunk]]] = []
        unread: List[str] = []
        tree = ""
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            members = [m for m in z.infolist() if not m.is_dir()]
            for m in members[:MAX_FOLDER_MEMBERS]:
                path = m.filename
                if path == FOLDER_TREE:
                    tree = _decode(z.read(m))
                    continue
                if os.path.splitext(path.lower())[1] in IMAGE_EXT:
                    continue  # listed in the tree; not described one by one
                try:
                    _kind, chunks, _w = self.extract(path, z.read(m), 1)
                except Exception:
                    chunks = []
                if chunks:
                    files.append((path, chunks))
                else:
                    unread.append(path)
        return files, unread, tree, len(members)

    def _folder(self, name: str, data: bytes) -> Tuple[List[Chunk], str]:
        """A whole folder in one zip (older pages; new ones send parts)."""
        folder = name[: -len(FOLDER_SUFFIX)] or "folder"
        files, unread, tree, count = self.folder_members(data)
        files, warn = fair_trim(files, MAX_FOLDER_TEXT_CHARS)
        if count > MAX_FOLDER_MEMBERS:
            warn = f"Only the first {MAX_FOLDER_MEMBERS} files of {folder} were read."
        return folder_chunks(folder, files, unread, tree), warn

    def _zip(self, name: str, data: bytes, depth: int) -> Tuple[List[Chunk], str]:
        if depth > 2:
            return [], f"{name}: zip inside zip inside zip; skipped."
        out: List[Chunk] = []
        skipped = 0
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            members = [
                m
                for m in z.infolist()
                if not m.is_dir() and not os.path.basename(m.filename).startswith(".")
            ]
            for m in members[:MAX_ZIP_MEMBERS]:
                if m.file_size > MAX_FILE_BYTES or "__MACOSX" in m.filename:
                    skipped += 1
                    continue
                kind, chunks, _w = self.extract(m.filename, z.read(m), depth + 1)
                for c in chunks:
                    out.append(Chunk(c.text, f"{m.filename}, {c.where}"))
                if not chunks:
                    skipped += 1
            skipped += max(0, len(members) - MAX_ZIP_MEMBERS)
        warn = f"{skipped} file(s) in {name} had no readable text." if skipped else ""
        return out, warn


def fair_trim(
    files: List[Tuple[str, List[Chunk]]], limit: int
) -> Tuple[List[Tuple[str, List[Chunk]]], str]:
    """Too much text for one folder: keep the start of EVERY file (the same
    cap for each) instead of dropping whole files at the end."""
    sizes = [sum(len(c.text) for c in cs) for _p, cs in files]
    if sum(sizes) <= limit:
        return files, ""
    lo, hi = 0, max(sizes)
    while lo < hi:  # the largest per-file cap that fits
        mid = (lo + hi + 1) // 2
        if sum(min(sz, mid) for sz in sizes) <= limit:
            lo = mid
        else:
            hi = mid - 1
    cap = max(lo, 500)
    out: List[Tuple[str, List[Chunk]]] = []
    for (path, cs), sz in zip(files, sizes):
        if sz <= cap:
            out.append((path, cs))
            continue
        kept, used = [], 0
        for c in cs:
            if used >= cap:
                break
            kept.append(c if used + len(c.text) <= cap else Chunk(c.text[: cap - used], c.where))
            used += len(kept[-1].text)
        out.append((path, kept))
    return out, (
        "Very large folder: the start of every file was kept (about "
        f"{cap // 1000:,} thousand characters each for the biggest files)."
    )


def folder_chunks(
    folder: str, files: List[Tuple[str, List[Chunk]]], unread: List[str], tree: str
) -> List[Chunk]:
    """The searchable pieces of a folder: an overview (tree, key files first),
    then every file in pieces labelled with its path."""
    files = sorted(files, key=lambda f: (0 if _KEY_FILES.search(f[0]) else 1, f[0].count("/"), f[0]))
    listed = tree.strip() or "\n".join(p for p, _ in files)
    head = (
        f"FOLDER OVERVIEW: {folder}\n"
        f"Files read: {len(files)}. "
        + (f"Files with no readable text: {len(unread)}. " if unread else "")
        + (
            f"Files left out (marked [skipped] in the tree): {skipped}. "
            if (skipped := sum(1 for ln in tree.splitlines() if "[skipped" in ln))
            else ""
        )
        + "\nFolder tree (files marked [skipped] were left out: build output, caches, binaries, "
        "pictures):\n"
    )
    out: List[Chunk] = []
    tree_lines = listed.splitlines()
    for i in range(0, max(1, len(tree_lines)), 400):
        part = "\n".join(tree_lines[i : i + 400])
        out.append(Chunk((head if i == 0 else f"FOLDER TREE of {folder} (continued):\n") + part, "folder tree"))
    for path, chunks in files:
        for c in chunks:
            where = path if c.where in ("text", "json", "document") else f"{path}, {c.where}"
            out.append(Chunk(f"FILE {path}:\n{c.text}", where))
    return out


# ── images: a local vision model via Ollama ─────────────────────────────


def ollama_host() -> str:
    host = os.environ.get("OLLAMA_HOST", "").strip()
    try:
        from openjarvis.core.config import load_config

        host = (load_config().engine.ollama.host or host).strip()
    except Exception:
        pass
    host = host or "http://localhost:11434"
    return host if host.startswith("http") else "http://" + host


def _http_json(
    url: str, body: Optional[Dict[str, Any]] = None, timeout: float = 10.0
) -> Any:
    import urllib.request

    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"},
        method="POST" if body is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310 - local Ollama
        return json.loads(res.read().decode("utf-8", "replace"))


def installed_vision_model(models: Optional[List[str]] = None) -> str:
    if models is None:
        try:
            models = [
                m.get("name", "")
                for m in _http_json(ollama_host() + "/api/tags").get("models", [])
            ]
        except Exception:
            return ""
    for family in VISION_MODELS:
        for m in models:
            if m.split(":")[0].lower().startswith(family):
                return m
    return ""


IMAGE_PROMPT = (
    "Look at this image carefully and describe everything in it, in clear Markdown.\n"
    "Start with one sentence saying what the image is (photo, selfie, screenshot of an app, document, "
    "chart...). Then use these ## headings, skipping any that don't apply:\n"
    "## People: for each person, position, approximate age range, hair, expression, clothing and "
    "accessories, pose and what they are doing. Don't claim to know who a real person is from their "
    "face; if visible text names them (badge, caption, greeting), say so.\n"
    "## Objects: every object with colour and position (bullet list).\n"
    "## Scene: place, background, lighting, colours, mood.\n"
    "## Text in the image: all visible text, exactly, line by line.\n"
    "## Details: anything else notable (charts and their values, numbers, brands, UI sections).\n"
    "Use **bold** for key items. Be accurate: only describe what is really visible."
)

ASK_IMAGE_PROMPT = (
    "Question about this image: {question}\n\n"
    "Answer from what you SEE in the image, accurately and professionally. Start with a direct one-line "
    "answer. If the question asks for an explanation or details, continue in clear Markdown with ## "
    "headings, **bold** key items and bullet points. If the question is about a person, describe them "
    "fully (appearance, expression, clothing, pose, what they are doing, surroundings); don't claim to "
    "know who a real person is from their face, but do read any visible text that names them. If "
    "something is not visible, say so. Never invent details."
)

# Keep the vision model loaded between questions (a 4 GB GPU otherwise
# reloads it every time, which is most of the wait).
VISION_KEEP_ALIVE = "2m"  # then the GPU is free for the chat model again
# Longest side of the picture the LOCAL vision model gets. Its work grows with
# the pixel count; 1024 keeps screenshot text readable and is ~1.6x faster
# than 1280 on a 4 GB GPU.
LOCAL_VISION_SIDE = 1024


def ollama_ask_image(data: bytes, question: str) -> str:
    """The vision model looks at the image and answers this question."""
    model = installed_vision_model()
    if not model:
        return ""
    reply = _http_json(
        ollama_host() + "/api/generate",
        {
            "model": model,
            "prompt": ASK_IMAGE_PROMPT.format(
                question=question.strip() or "Describe this image."
            ),
            "images": [base64.b64encode(_shrink(data, LOCAL_VISION_SIDE)).decode()],
            "stream": False,
            "keep_alive": VISION_KEEP_ALIVE,
            "options": {"temperature": 0.2, "num_predict": 900},
        },
        timeout=240,
    )
    return (reply.get("response") or "").strip()


def _shrink(data: bytes, longest: int) -> bytes:
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as im:
            if max(im.size) <= longest:
                return data
        return jpeg_copy(data, longest)
    except Exception:
        return data


def cloud_vision_provider(model: str) -> str:
    """'google' when *model* is a Gemini model (they all see images)."""
    try:
        from openjarvis.server.cloud_router import get_provider
    except Exception:
        return ""
    return "google" if model and get_provider(model) == "google" else ""


def gemini_image(model: str, data: bytes, prompt: str, timeout: float = 90.0) -> str:
    """Ask a Gemini model about a picture (uses the key from the Cloud Models
    tab). Raises on any failure so the caller can use the local model."""
    import httpx

    from openjarvis.server.cloud_router import _load_keys

    keys = _load_keys()
    key = keys.get("GEMINI_API_KEY") or keys.get("GOOGLE_API_KEY", "")
    if not key:
        raise RuntimeError("no Gemini key")
    body = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(data).decode()}},
                    {"text": prompt},
                ],
            }
        ],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 4096},
    }
    from openjarvis.server.cloud_router import gemini_base

    url = f"{gemini_base()}/v1beta/models/{model}:generateContent"
    from openjarvis.server.cloud_router import (
        _THINKING_TRIES,
        _thinking_ok,
        _thinking_options,
    )

    options = _thinking_options(model)
    for n, thinking in enumerate(options):
        cfg = dict(body["generationConfig"])
        if thinking:
            cfg["thinkingConfig"] = thinking
        r = httpx.post(url, json={**body, "generationConfig": cfg}, headers={"x-goog-api-key": key}, timeout=timeout)
        if r.status_code == 400 and n < len(options) - 1 and "thinking" in r.text.lower():
            continue  # this model doesn't take that thinking setting
        if r.status_code >= 400:
            raise RuntimeError(f"Gemini {model} returned {r.status_code}: {r.text[:400]}")
        if thinking is not None or n:
            _thinking_ok[model] = _THINKING_TRIES.index(thinking)
        break
    parts = (r.json().get("candidates") or [{}])[0].get("content", {}).get("parts", [])
    text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
    if not text:
        raise RuntimeError("empty Gemini answer")
    return text


def _small_jpeg(data: bytes, max_bytes: int = 170_000) -> bytes:
    """NVIDIA's hosted vision models take inline pictures under ~180 KB."""
    try:
        from PIL import Image

        side = 1280
        while side >= 512:
            with Image.open(io.BytesIO(data)) as im:
                im = im.convert("RGB")
                im.thumbnail((side, side))
                for quality in (85, 75, 65, 55):
                    buf = io.BytesIO()
                    im.save(buf, "JPEG", quality=quality)
                    if buf.tell() <= max_bytes:
                        return buf.getvalue()
            side = int(side * 0.75)
    except Exception:
        pass
    return data


def nim_image(model: str, data: bytes, prompt: str, timeout: float = 90.0) -> str:
    """Ask an NVIDIA-hosted vision model (key: NIM_API_KEY) about a picture."""
    import httpx

    from openjarvis.server.fallback import nim_api_key

    key = nim_api_key()
    if not key:
        raise RuntimeError("no NVIDIA key (NIM_API_KEY)")
    img = base64.b64encode(_small_jpeg(data)).decode()
    body = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img}"}},
                ],
            }
        ],
        "max_tokens": 1500,
        "temperature": 0.2,
        "stream": False,
    }
    host = os.environ.get("NIM_HOST", "https://integrate.api.nvidia.com").rstrip("/")
    headers = {"Authorization": f"Bearer {key}"}
    # answer directly (reasoning models otherwise think first, slowly)
    r = httpx.post(f"{host}/v1/chat/completions", json={**body, "chat_template_kwargs": {"enable_thinking": False}}, headers=headers, timeout=timeout)
    if r.status_code == 400:
        r = httpx.post(f"{host}/v1/chat/completions", json=body, headers=headers, timeout=timeout)
    if r.status_code >= 400:
        raise RuntimeError(f"NVIDIA {model} returned {r.status_code}: {r.text[:300]}")
    msg = (r.json().get("choices") or [{}])[0].get("message", {})
    text = (msg.get("content") or "").strip()
    if not text:
        raise RuntimeError("empty NVIDIA answer")
    return text


# "the local vision model" in a vision chain
LOCAL_VISION = "local"


def vision_models(private: bool = False) -> List[str]:
    """Vision models to try for a picture, best first. Private mode: only the
    local one (the picture never leaves this computer)."""
    out: List[str] = []
    if not private:
        try:
            from openjarvis.server import fallback as fb
            from openjarvis.server.cloud_router import _load_keys

            keys = _load_keys()
            gemini = bool(keys.get("GEMINI_API_KEY") or keys.get("GOOGLE_API_KEY"))
            nim = fb._nim_models_cached()
            later: List[str] = []
            for m in fb.vision_chain():
                if m == fb.LOCAL or fb.is_local_name(m):
                    continue
                if (m.startswith("gemini-") and gemini) or (m in nim):
                    # failed recently: try it last, don't drop it
                    (later if fb.COOLDOWN.active(m) else out).append(m)
            out += later
        except Exception as exc:
            log.warning("Couldn't check cloud vision models: %s", exc)
    out.append(LOCAL_VISION)
    return out


def jpeg_copy(data: bytes, longest: int = 1280) -> bytes:
    """A small JPEG of an image (kept so later questions can look at it again)."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        im = im.convert("RGB")
        im.thumbnail((longest, longest))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
        return buf.getvalue()


def ollama_describe_image(data: bytes, name: str) -> str:
    model = installed_vision_model()
    if not model:
        return ""
    reply = _http_json(
        ollama_host() + "/api/generate",
        {
            "model": model,
            "prompt": IMAGE_PROMPT,
            "images": [base64.b64encode(_shrink(data, LOCAL_VISION_SIDE)).decode()],
            "stream": False,
            "keep_alive": VISION_KEEP_ALIVE,
            "options": {"temperature": 0.1, "num_predict": 1100},
        },
        timeout=240,
    )
    text = (reply.get("response") or "").strip()
    return text


log = logging.getLogger("openjarvis.server.chat_files")

# ── storage ─────────────────────────────────────────────────────────────


class FileStore:
    def __init__(
        self,
        root: Path,
        extractor: Optional[Extractor] = None,
        ask_image: Optional[Callable[[bytes, str], str]] = None,
        background: bool = True,
        cloud_image: Optional[Callable[[str, bytes, str], str]] = None,
        nim_image: Optional[Callable[[str, bytes, str], str]] = None,
        vision_models: Optional[Callable[[bool], List[str]]] = None,
    ) -> None:
        self.root = Path(root)
        self.extractor = extractor or Extractor()
        self.ask_image = ask_image or ollama_ask_image
        self.background = background
        self.cloud_image = cloud_image or gemini_image
        self.nim_image = nim_image or globals()["nim_image"]
        self.vision_models = vision_models or globals()["vision_models"]
        self._describing: Dict[str, threading.Event] = {}
        self._cache: Dict[str, ChatFile] = {}
        self._lock = threading.Lock()

    def add(self, name: str, data: bytes, describe: bool = True, private: bool = False) -> ChatFile:
        if len(data) > MAX_FILE_BYTES:
            raise ValueError(
                f"{name} is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB."
            )
        kind, chunks, warning = self.extractor.extract(name, data)
        limit = MAX_FOLDER_TEXT_CHARS if kind == "folder" else MAX_TEXT_CHARS
        if kind == "folder":
            name = name[: -len(FOLDER_SUFFIX)] or name
        total, kept = 0, []
        for c in chunks:
            if total >= limit:
                warning = (
                    warning + " " if warning else ""
                ) + f"Very large: only the first {limit // 1_000_000} million characters were kept."
                break
            kept.append(c)
            total += len(c.text)
        f = ChatFile(
            uuid.uuid4().hex[:16],
            name,
            kind,
            len(data),
            total,
            time.time(),
            kept,
            warning,
        )
        if not kept and not warning:
            f.warning = f"I couldn't find any text in {name}."
        self.root.mkdir(parents=True, exist_ok=True)
        has_picture = False
        cloud_vision = False
        if kind == "image" and not private:
            cloud_vision = any(m != LOCAL_VISION for m in self.vision_models(False))
            if cloud_vision and "vision model" in (f.warning or ""):
                f.warning = ""  # a cloud vision model can look at it
        if kind == "image":
            try:
                small = jpeg_copy(data)
                (self.root / f"{f.id}.jpg").write_bytes(small)
                has_picture = True
                keep_blob(f"upload-image:{f.id}", small)
            except Exception:
                pass  # unreadable image: questions use the description only
        with self._lock:
            self._cache[f.id] = f
        self._save(f)
        # Describe right away only with a cloud vision model. The local one
        # would fight the local chat model for the small GPU (both slow down
        # many times over); it looks when a question is asked instead.
        if has_picture and describe and cloud_vision and not private:
            self._start_describe(f, private)
        return f

    # ── folders sent in parts ───────────────────────────────────────────
    def _staging(self, folder_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{16}", folder_id or ""):
            raise ValueError("Unknown folder upload.")
        return self.root / "_folders" / folder_id

    def folder_start(self, name: str) -> str:
        folder_id = uuid.uuid4().hex[:16]
        d = self._staging(folder_id)
        d.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[\\/]+", " ", name or "folder").strip()[:120] or "folder"
        (d / "meta.json").write_text(json.dumps({"name": name, "created": time.time()}), encoding="utf-8")
        return folder_id

    def folder_part(self, folder_id: str, data: bytes) -> Dict[str, int]:
        d = self._staging(folder_id)
        if not (d / "meta.json").exists():
            raise ValueError("This folder upload has expired. Please upload the folder again.")
        if len(data) > MAX_FILE_BYTES:
            raise ValueError("This part of the folder is too large.")
        files, unread, _tree, _n = self.extractor.folder_members(data)
        n = len(list(d.glob("part_*.json")))
        payload = {
            "files": [[path, [asdict(c) for c in chunks]] for path, chunks in files],
            "unread": unread,
        }
        (d / f"part_{n:05d}.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return {"files": len(files), "unread": len(unread)}

    def add_folder(
        self, name: str, files: List[Tuple[str, List[Chunk]]], unread: List[str], tree: str, size: int = 0
    ) -> "ChatFile":
        """Save a folder that was read some other way (e.g. from this computer's disk)."""
        self.root.mkdir(parents=True, exist_ok=True)
        files, warning = fair_trim(files, MAX_FOLDER_TEXT_CHARS)
        kept = folder_chunks(name, files, unread, tree)
        if not files:
            warning = f"I couldn't find any readable text in {name}."
        f = ChatFile(uuid.uuid4().hex[:16], name, "folder", size, sum(len(c.text) for c in kept), time.time(), kept, warning)
        with self._lock:
            self._cache[f.id] = f
        self._save(f)
        return f

    def folder_finish(self, folder_id: str, tree: str = "", private: bool = False) -> "ChatFile":
        import shutil

        d = self._staging(folder_id)
        meta_path = d / "meta.json"
        if not meta_path.exists():
            raise ValueError("This folder upload has expired. Please upload the folder again.")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        files: List[Tuple[str, List[Chunk]]] = []
        unread: List[str] = []
        size = 0
        for part in sorted(d.glob("part_*.json")):
            size += part.stat().st_size
            raw = json.loads(part.read_text(encoding="utf-8"))
            files += [(p, [Chunk(**c) for c in cs]) for p, cs in raw["files"]]
            unread += raw["unread"]
        files, warning = fair_trim(files, MAX_FOLDER_TEXT_CHARS)
        kept = folder_chunks(meta["name"], files, unread, tree)
        total = sum(len(c.text) for c in kept)
        if not files:
            warning = f"I couldn't find any readable text in {meta['name']}."
        f = ChatFile(uuid.uuid4().hex[:16], meta["name"], "folder", size, total, time.time(), kept, warning)
        with self._lock:
            self._cache[f.id] = f
        self._save(f)
        shutil.rmtree(d, ignore_errors=True)
        return f

    def get(self, file_id: str) -> Optional[ChatFile]:
        if not re.fullmatch(r"[0-9a-f]{16}", file_id or ""):
            return None
        with self._lock:
            if file_id in self._cache:
                return self._cache[file_id]
        path = self.root / f"{file_id}.json"
        if not path.exists() and not self._restore(file_id):
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["chunks"] = [Chunk(**c) for c in raw.get("chunks", [])]
        f = ChatFile(**raw)
        with self._lock:
            self._cache[file_id] = f
            self._trim_cache(keep=file_id)
        return f

    def _trim_cache(self, keep: str) -> None:
        """Forget the oldest files' text when memory use grows (call locked)."""
        total = sum(f.chars for f in self._cache.values())
        for fid in list(self._cache):
            if total <= MAX_CACHE_CHARS:
                break
            if fid != keep and fid not in self._describing:
                total -= self._cache.pop(fid).chars

    def _restore(self, file_id: str) -> bool:
        """Bring an upload back from the database after a cloud restart."""
        acc = cloud_accounts()
        if acc is None:
            return False
        try:
            got = acc.get_blob(f"upload:{file_id}")
            picture = acc.get_blob(f"upload-image:{file_id}") if got else None
        except Exception:
            return False
        if not got:
            return False
        self.root.mkdir(parents=True, exist_ok=True)
        if picture:
            (self.root / f"{file_id}.jpg").write_bytes(picture[0])
        (self.root / f"{file_id}.json").write_bytes(gzip.decompress(got[0]))
        return True

    def _save(self, f: "ChatFile") -> None:
        raw = json.dumps(asdict(f), ensure_ascii=False).encode("utf-8")
        (self.root / f"{f.id}.json").write_bytes(raw)
        if database_url():
            keep_blob(f"upload:{f.id}", gzip.compress(raw, 5))
        with self._lock:
            self._trim_cache(keep=f.id)

    def _vision_call(self, model: str, img: bytes, prompt: str, local: Callable[[], str]) -> str:
        if model == LOCAL_VISION:
            return local()
        if model.startswith("gemini-"):
            return self.cloud_image(model, img, prompt)
        return self.nim_image(model, img, prompt)

    def _start_describe(self, f: "ChatFile", private: bool = False) -> None:
        """Right after upload, the vision model starts looking at the picture
        in the background (the upload itself returns at once)."""
        done = threading.Event()
        self._describing[f.id] = done

        def work() -> None:
            try:
                img = self.image(f.id)
                text = ""
                if img:
                    from openjarvis.server.fallback import Outcome, first_working_sync

                    made = Outcome()
                    text = first_working_sync(
                        self.vision_models(private),
                        lambda m: self._vision_call(m, img, IMAGE_PROMPT, lambda: self.extractor.describe_image(img, f.name)),
                        outcome=made,
                    )
                if text:
                    with self._lock:
                        cur = self._cache.get(f.id, f)
                        meta = cur.chunks[0].text.split(" A picture;")[0] if cur.chunks else ""
                        cur.description = text
                        cur.description_by = made.model if made.model != LOCAL_VISION else ""
                        cur.chunks = [Chunk(f"{meta}\n{text}".strip(), "image")]
                        cur.chars = len(cur.chunks[0].text)
                    self._save(cur)
            except Exception:
                pass  # questions fall back to asking the vision model directly
            finally:
                done.set()

        if self.background:
            threading.Thread(target=work, daemon=True, name=f"describe-{f.id}").start()
        else:
            work()

    def description(self, file_id: str, wait: float = 180.0) -> str:
        """The background description (waits for it if it's still being made)."""
        ev = self._describing.get(file_id)
        if ev is not None:
            ev.wait(wait)
        f = self.get(file_id)
        return f.description if f is not None else ""

    def image(self, file_id: str) -> Optional[bytes]:
        f = self.get(file_id)
        path = self.root / f"{file_id}.jpg"
        return path.read_bytes() if f is not None and path.exists() else None

    def look(
        self,
        files: List["ChatFile"],
        question: str,
        limit: int = 3,
        cloud_model: str = "",
        private: bool = False,
    ) -> List["ChatFile"]:
        """For image files, a vision model looks at the image and answers this
        question (best available first: Gemini, NVIDIA, then the local one;
        Private mode: local only). The answer joins that file's text."""
        from openjarvis.server.fallback import Outcome, first_working_sync

        out: List[ChatFile] = []
        looked = 0
        order = self.vision_models(private)
        if cloud_model and not private and cloud_vision_provider(cloud_model):
            order = [cloud_model] + [m for m in order if m != cloud_model]
        prompt = ASK_IMAGE_PROMPT.format(question=(question or "").strip() or "Describe this image.")
        for f in files:
            img = self.image(f.id) if f.kind == "image" else None
            if img is None or looked >= limit:
                out.append(f)
                continue
            looked += 1
            general = bool(_GENERAL_IMAGE_Q.search(question or ""))
            outcome = Outcome()
            seen = ""
            # general questions: the description made at upload (waits for it
            # a little if it's still being made)
            if general:
                seen = self.description(f.id, wait=45 if order[0] != LOCAL_VISION else 180)
                if seen:
                    outcome.model = (self.get(f.id) or f).description_by or "description made at upload"
            reused = bool(seen)
            if not seen:
                seen = first_working_sync(
                    order,
                    lambda m: self._vision_call(m, img, prompt, lambda: self.ask_image(img, question)),
                    outcome=outcome,
                )
            if seen:
                by = outcome.model
                if by == LOCAL_VISION:
                    by = installed_vision_model() or "local vision model"
                extra = Chunk(seen, f"what the vision model sees, answering this question (by {by})")
            elif outcome.failures and any(m != LOCAL_VISION for m, _ in outcome.failures):
                tried = "; ".join(f"{m}: {r}" for m, r in outcome.failures)
                extra = Chunk(f"(No vision model could look at this image right now. {tried}.)", "note")
            else:
                extra = Chunk(
                    "(No vision model is installed, so nobody looked at this image. Tell the user to run: "
                    "ollama pull qwen2.5vl:3b   and then attach the image again.)",
                    "note",
                )
            rest = [] if reused else f.chunks  # the description is already in them
            out.append(replace(f, chunks=[extra, *rest], chars=len(extra.text) + sum(len(c.text) for c in rest)))
        return out

    def delete(self, file_id: str) -> bool:
        f = self.get(file_id)
        if f is None:
            return False
        with self._lock:
            self._cache.pop(file_id, None)
        for suffix in (".json", ".jpg"):
            try:
                (self.root / f"{file_id}{suffix}").unlink()
            except OSError:
                pass
        acc = cloud_accounts()
        if acc is not None:
            acc.delete_blob(f"upload:{file_id}")
            acc.delete_blob(f"upload-image:{file_id}")
        return True


# ── retrieval ───────────────────────────────────────────────────────────

_STOP = set(
    "a an the and or but if of to in on at by for with from as is are was were be been being this that these those "
    "it its i you he she they we me my your our their what which who whom whose when where why how do does did "
    "can could should would will shall may might must about into over under than then there here so not no yes "
    "please tell give show explain file document pdf page".split()
)
_SUMMARY = re.compile(
    r"\b(?:summar\w*|overview|outline|main (?:points|ideas|topics)|key points|what(?:'s| is) (?:this|the) "
    r"(?:file|document|pdf|doc|text|book|paper)(?: about)?|tl;?dr|gist|describe (?:this|the) (?:file|document)|whole|entire|all of)\b",
    re.I,
)


def _tokens(text: str) -> List[str]:
    return [
        w
        for w in re.findall(r"[a-z0-9]+", text.lower())
        if len(w) > 1 and w not in _STOP
    ]


_TOKEN_CACHE: "Dict[Tuple[str, int], List[List[str]]]" = {}
_TOKEN_CACHE_LOCK = threading.Lock()


def _file_tokens(f: ChatFile) -> List[List[str]]:
    """Words of each piece of a file, remembered for the next question (big
    folders are searched many times; reading them once is enough)."""
    key = (f.id, len(f.chunks))
    with _TOKEN_CACHE_LOCK:
        hit = _TOKEN_CACHE.get(key)
    if hit is not None:
        return hit
    toks = [_tokens(c.text) for c in f.chunks]
    if f.chars > 200_000:
        with _TOKEN_CACHE_LOCK:
            while len(_TOKEN_CACHE) >= 6:
                _TOKEN_CACHE.pop(next(iter(_TOKEN_CACHE)))
            _TOKEN_CACHE[key] = toks
    return toks


def build_context(
    files: List[ChatFile], question: str, budget_chars: int = 14000
) -> Dict[str, Any]:
    """The text to give the model for ``question`` (whole files when they fit)."""
    files = [f for f in files if f is not None]
    if not files:
        return {"context": "", "full": True, "used": 0, "total": 0}
    total_chars = sum(f.chars for f in files)
    all_chunks = [
        (fi, ci, f, c) for fi, f in enumerate(files) for ci, c in enumerate(f.chunks)
    ]
    if total_chars <= budget_chars:
        picked = all_chunks
        full = True
    else:
        full = False
        q_tokens = _tokens(question)
        phrases = [p.lower() for p in re.findall(r'"([^"]{3,})"', question)]
        numbers = re.findall(r"\b\d[\d.,/-]*\b", question)
        summary = bool(_SUMMARY.search(question)) or not q_tokens
        named_files = {
            m.lower()
            for m in re.findall(r"[\w\-]+\.[A-Za-z0-9]{1,6}\b|[\w]+_[\w_]+", question)
            if not re.fullmatch(r"\d+\.\d+", m)
        }
        # BM25 over chunks
        docs = [d for f in files for d in _file_tokens(f)]
        n = len(docs)
        avg = sum(len(d) for d in docs) / max(1, n)
        df: Dict[str, int] = {}
        for d in docs:
            for t in set(d):
                df[t] = df.get(t, 0) + 1
        scores = []
        for i, d in enumerate(docs):
            tf: Dict[str, int] = {}
            for t in d:
                tf[t] = tf.get(t, 0) + 1
            s = 0.0
            for t in q_tokens:
                if t in tf:
                    idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                    s += (
                        idf
                        * tf[t]
                        * 2.5
                        / (tf[t] + 1.5 * (0.25 + 0.75 * len(d) / max(1.0, avg)))
                    )
            low = all_chunks[i][3].text.lower()
            s += sum(5.0 for p in phrases if p in low)
            s += sum(1.5 for num in numbers if num in low)
            # names of the files / pages the user mentions ("on page 4", "in report.pdf")
            where = all_chunks[i][3].where.lower()
            s += sum(
                3.0
                for m in re.findall(
                    r"\b(?:page|slide|sheet|chapter) (\d+)\b", question.lower()
                )
                if re.search(rf"\b{m}\b", where)
            )
            # a file named in the question ("explain main.dart", "home_screen")
            s += sum(8.0 for fname in named_files if fname in where)
            scores.append(s)
        order: List[int] = sorted(range(n), key=lambda i: -scores[i])
        chosen: List[int] = []
        used = 0
        # always the start of each file (title, abstract, headings)
        starts = [
            next(i for i, (fi, ci, *_r) in enumerate(all_chunks) if fi == k)
            for k in range(len(files))
            if files[k].chunks
        ]
        if summary:
            # spread over every file so a summary covers the whole document
            want = max(1, budget_chars // 1500)
            step = max(1, n // want)
            order = starts + list(range(0, n, step)) + order
        else:
            order = (
                starts[:1] + [i for i in order if scores[i] > 0] + starts[1:] + order
            )
        for i in order:
            if i in chosen:
                continue
            size = len(all_chunks[i][3].text) + 60
            if used + size > budget_chars and chosen:
                continue
            chosen.append(i)
            used += size
            if used >= budget_chars:
                break
        picked = [all_chunks[i] for i in sorted(chosen)]
    parts: List[str] = []
    current = None
    for fi, _ci, f, c in picked:
        if current != fi:
            parts.append(f"\n===== FILE: {f.name} ({f.kind}) =====")
            current = fi
        parts.append(f"[{c.where}]\n{c.text}")
    return {
        "context": "\n".join(parts).strip(),
        "full": full,
        "used": len(picked),
        "total": len(all_chunks),
    }


_IMAGE_WORDS = re.compile(
    r"\b(?:image|images|photo|photos|picture|pictures|pic|pics|screenshot|selfie|snap|"
    r"in (?:the|this) (?:image|photo|picture|pic))\b",
    re.I,
)
_LOOK_FOLLOWUP = re.compile(
    # words that point back at the picture ("what is he wearing?", "is it a
    # real flower?"), not general nouns like "object" in "object oriented"
    r"\b(?:he|she|his|her|him|hers|they|them|their|it|its|this|that|these|those|wearing|wears|holding|"
    r"background|face|hair|eyes|smil\w*|on the (?:left|right)|behind (?:him|her|them|it))\b",
    re.I,
)
_FILE_WORDS = re.compile(
    # words that point at an attached file. Not "code", "table", "notes",
    # "report", "page" alone: everyday questions use them ("explain this
    # code", "make a table"), and that made old PDFs answer new questions.
    r"\b(?:file|files|document|documents|doc|docs|pdf|pdfs|resume|cv|slide|slides|spreadsheet|"
    r"attached|attachment|attachments|uploaded|presentation|ppt|pptx|excel|xlsx|docx|zip|folder|folders|"
    r"project|repo|repository|codebase|source code|directory)\b"
    r"|\bpage\s*\d+|\b(?:above|previous|earlier|last)\s+(?:file|pdf|doc|document|upload|attachment)",
    re.I,
)


# "what is in the image?", "describe the photo", "explain about the above
# image": answered from the description made right after upload (instant).
_GENERAL_IMAGE_Q = re.compile(
    r"^\W*(?:(?:can|could) you |please |pls |now |ok(?:ay)?,? )*(?:"
    r"what(?:'s| is| are)? (?:in|on|inside) (?:the|this|that|my|above)? ?(?:image|photo|picture|pic|screenshot)s?"
    r"|what (?:do|can) you see"
    r"|(?:explain|tell me|describe|show)(?: me| to me)?(?: clearly| briefly| simply| in detail| fully)? "
    r"what(?:'s| is| are)? (?:in|on|inside|shown in) (?:the |this |that |my |above |the above )*(?:image|photo|picture|pic|screenshot)s?"
    r"|(?:give me |can you give me )?an? (?:clear |quick |short |full |detailed )?(?:overview|summary|description) of (?:the |this |that |my |above |the above )*(?:image|photo|picture|pic|screenshot)"
    r"|(?:describe|explain|analy[sz]e|summari[sz]e|tell me about|explain (?:me )?about|explain me) "
    r"(?:to me )?(?:the |this |that |my |above |the above )*(?:image|photo|picture|pic|screenshot)s?(?: in detail| clearly| fully)?"
    r"|(?:image|photo|picture) (?:description|details)"
    r")\W*$",
    re.I,
)


_MANY_IMAGES = re.compile(
    r"\b(?:images|photos|pictures|pics|screenshots|both|all|each|every|compare|comparison|differen\w*)\b",
    re.I,
)
# "the first image", "the second one", "the previous screenshot": one picture,
# counted in upload order
_ORDINAL = re.compile(
    r"\b(?P<word>first|1st|second|2nd|third|3rd|last|latest|newest|recent|previous|earlier|older|before)\b"
    r"(?=[^.?!]{0,40}\b(?:image|photo|picture|pic|screenshot|one|upload\w*|gave|sent|shared)\b)"
    r"|\b(?:image|photo|picture|pic|screenshot)\s+(?:number\s+)?(?P<num>[1-9])\b",
    re.I,
)
_ORDINAL_INDEX = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2}


_PERSON_Q = re.compile(r"\b(?:he|she|his|her|him|they|them|person|people|man|woman|boy|girl|guy|lady|face|wearing)\b", re.I)
_PERSON_SEEN = re.compile(r"\b(?:man|woman|person|people|boy|girl|child|men|women|lady|guy|someone)\b", re.I)


_GENERIC_NAMES = {"image", "images", "photo", "photos", "picture", "pic", "screenshot", "img", "file", "pasted", "pasted-image", "untitled", "download", "scan", "document"}


def _names_file(name: str, q: str) -> bool:
    """Does the question name this file? "IMAGE.png" is not named by the
    word "image" (that made old pictures win over the new one)."""
    low = name.lower()
    if low in q:
        return True
    stem = low.rsplit(".", 1)[0]
    if len(stem) < 4 or stem in _GENERIC_NAMES:
        return False
    return re.search(rf"(?<![\w-]){re.escape(stem)}(?![\w-])", q) is not None


def _description_words(f: "ChatFile") -> set:
    text = f.description or (f.chunks[0].text if f.chunks else "")
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def latest_images_only(
    files: List["ChatFile"],
    question: str,
    image_bytes: Callable[[str], Optional[bytes]],
    new_ids: Optional[List[str]] = None,
) -> List["ChatFile"]:
    """Drop repeated copies of the same picture, and when a chat has several
    pictures, look only at the newest one unless the question is about more
    ("both", "all images", "compare", a file name...)."""
    images = [f for f in files if f.kind == "image"]
    if len(images) < 2:
        return files
    seen, unique = set(), []
    for f in sorted(images, key=lambda f: f.created, reverse=True):
        digest = hashlib.sha1(image_bytes(f.id) or f.id.encode()).hexdigest()
        if digest not in seen:
            seen.add(digest)
            unique.append(f)
    q = (question or "").lower()
    # "what is he wearing?": the newest picture that has a person in it
    if _PERSON_Q.search(q):
        with_person = [f for f in unique if _PERSON_SEEN.search(f.description or "")]
        unique = with_person + [f for f in unique if f not in with_person]
    # the picture attached with this question is the one asked about
    just_sent = [f for f in unique if f.id in set(new_ids or [])]
    if just_sent and not _MANY_IMAGES.search(q):
        unique = just_sent + [f for f in unique if f not in just_sent]
    named = [f for f in unique if _names_file(f.name, q)]
    ordinal = _ORDINAL.search(q)
    # "the screenshot of NEXUS AI": the picture whose content matches
    specific = [t for t in set(_tokens(q)) if len(t) >= 3 and t not in _COMMON_WORDS and not _IMAGE_WORDS.search(t)]
    scores = {f.id: sum(t in _description_words(f) for t in specific) for f in unique}
    best = max(scores.values()) if scores else 0
    by_content = [f for f in unique if best > 0 and scores[f.id] == best]
    if named:
        keep = named
    elif ordinal:
        in_order = sorted(unique, key=lambda f: f.created)  # oldest first
        word = (ordinal.group("word") or "").lower()
        if ordinal.group("num"):
            idx = int(ordinal.group("num")) - 1
        elif word in _ORDINAL_INDEX:
            idx = _ORDINAL_INDEX[word]
        elif word in ("previous", "earlier", "older", "before"):
            idx = len(in_order) - 2
        else:  # last / latest / newest / recent
            idx = len(in_order) - 1
        keep = [in_order[max(0, min(idx, len(in_order) - 1))]]
    elif len(by_content) == 1:
        keep = by_content
    elif len(unique) > 1 and _MANY_IMAGES.search(q):
        keep = unique
    else:
        keep = unique[:1]
    ids = {f.id for f in keep}
    return [f for f in files if f.kind != "image" or f.id in ids]


# Words that clearly mean a document (not just "above" or "attached",
# which also point at pictures).
_DOC_WORDS = re.compile(
    r"\b(?:file|files|document|documents|doc|docs|pdf|pdfs|resume|cv|slide|slides|spreadsheet|"
    r"presentation|ppt|pptx|excel|xlsx|docx|zip|folder|folders|project|repo|repository|codebase|directory)\b",
    re.I,
)
# General questions ("explain linked list", "what is recursion"): only
# about a file if they share at least two words that are specific to it.
_GENERAL_OPENER = re.compile(
    r"^\W*(?:(?:can|could|would) you |please |pls |now |ok(?:ay)?,? |so,? |hey,? )*"
    r"(?:explain|what is|what are|what's|whats|define|how (?:do|does|to|can|is|are)|why|write|teach|"
    r"give me (?:a |an |the )?(?:code|program|example|java|python)|solve|compare|difference)\b",
    re.I,
)
# "what is X / define X / explain what X is": a general knowledge question
_CONCEPT_QUESTION = re.compile(
    r"^\W*(?:(?:hi|hlo|hello|hey|ok(?:ay)?|so|now|please|pls)\W+)*(?:(?:can|could|would) you (?:please )?)?"
    r"(?:(?:tell|teach) me (?:about |what )|what (?:is|are|was|were)\b|what's|whats|define|meaning of|"
    r"difference between|explain (?:(?:to )?me )?(?:about |what |the (?:concept|meaning|difference) )|"
    r"explain \w+(?: \w+)? (?:in|of) (?:java|python|c\+\+|c|networking|dbms|os))",
    re.I,
)
_POINTS_HERE = re.compile(r"\b(?:here|this|these|in it|in the (?:code|folder|project|file|files))\b", re.I)
# General words: sharing them with a file doesn't make a question about it.
_COMMON_WORDS = set(
    """about above after again also answer applications application basic basics before below best
    between build building clear clearly code coding computer concept concepts could define definition
    describe detail detailed detailedly details difference does each easy elaborate example examples
    explain explanation features first give good have help into java javascript language languages learn
    learning make marks means mean meaning model models more most much need object objects oriented
    please pillars program programming programs project projects python question questions short simple
    simply some step steps still system systems tell than that their them then there these they thing
    things this those types using what when where which while will with work working works would write
    your""".split()
)


_WORD_SETS: Dict[str, set] = {}


def _word_set(f: "ChatFile") -> set:
    """All whole words in a file (cached per file)."""
    key = f"{f.id}:{f.chars}"
    if key not in _WORD_SETS:
        if len(_WORD_SETS) > 200:
            _WORD_SETS.clear()
        _WORD_SETS[key] = set(re.findall(r"[a-z0-9]+", f.text().lower()))
    return _WORD_SETS[key]


# "all the files", "both", "compare them": every attached file
_ALL_FILES = re.compile(
    r"\b(?:all|every|each|both|compare|comparing|comparison|together|across)\b.{0,40}\b(?:files?|folders?|documents?|"
    r"docs|pdfs?|projects?|attachments?|uploads?|them|these|those)\b|\b(?:both|all) of (?:them|these)\b",
    re.I,
)
_KIND_WORDS = [
    (re.compile(r"\b(?:folder|folders|project|repo|repository|codebase|directory)\b", re.I), {"folder", "zip", "*from-folder"}),
    (re.compile(r"\b(?:pdfs?)\b", re.I), {"pdf"}),
    (re.compile(r"\b(?:slides?|presentation|ppt|pptx)\b", re.I), {"powerpoint"}),
    (re.compile(r"\b(?:excel|spreadsheet|sheet|xlsx|csv)\b", re.I), {"excel", "text"}),
    (re.compile(r"\b(?:word|docx)\b", re.I), {"word"}),
]


# words in file names that don't identify a file on their own
_NAME_NOISE = {
    "folder", "folders", "file", "files", "project", "projects", "main", "index", "template", "src",
    "app", "code", "data", "test", "tests", "new", "old", "final", "copy", "master", "document",
    "image", "screenshot", "untitled", "about", "explain", "summary", "what", "this", "that",
}


def _of_asked_kind(files: List[ChatFile], question: str) -> List[ChatFile]:
    """'the folder' means a folder, 'the pdf' a PDF (when there is one)."""
    for pattern, kinds in _KIND_WORDS:
        if pattern.search(question):
            match = [
                f for f in files
                if f.kind in kinds
                or ("*from-folder" in kinds and ("/" in f.name or _in_file_group(f, files)))
            ]
            if match:
                return match
    return files


def _in_file_group(f: ChatFile, files: List[ChatFile]) -> bool:
    """Three or more files sent together: people call that 'the folder' too."""
    if f.kind in ("image", "folder", "zip"):
        return False
    together = [
        g for g in files
        if g.kind not in ("image", "folder", "zip") and abs(g.created - f.created) <= 60
    ]
    return len(together) >= 3


def _latest_batch(files: List[ChatFile]) -> List[ChatFile]:
    """The files uploaded together most recently (within a minute of the newest)."""
    if not files:
        return []
    newest = max(f.created for f in files)
    return [f for f in files if f.created >= newest - 60]


def _names_folder_file(f: ChatFile, question: str) -> bool:
    """'explain main.dart' / 'what does home_screen do' with a folder attached."""
    names = {m.lower() for m in re.findall(r"[\w\-]+\.[A-Za-z0-9]{1,6}\b|\w+_\w+", question)}
    if not names:
        return False
    wheres = {c.where.lower().split(",")[0] for c in f.chunks}
    return any(n in w for n in names for w in wheres)


def pick_files(
    files: List[ChatFile],
    question: str,
    *,
    force: bool = False,
    followup: bool = False,
    new_ids: Optional[List[str]] = None,
    last_ids: Optional[List[str]] = None,
) -> Tuple[List[ChatFile], bool]:
    """Which attached files this question is about, and whether the vision model
    should look at the images.

    new_ids: files attached together with this very question (always used).
    force (older pages, no new_ids): every file is used. followup: the previous
    question used the files ("what is he wearing?" after "who is in the
    image?"). Otherwise a file is used only when the question points at it.
    """
    if force and new_ids is None:
        return files, any(f.kind == "image" for f in files)
    new = set(new_ids or [])
    q = question or ""
    from openjarvis.server.chat_memory import asks_about_past

    # "what did I ask at the start of this chat?" is about the chat, not a file
    if not new and asks_about_past(q) and not (_FILE_WORDS.search(q) or _DOC_WORDS.search(q) or _IMAGE_WORDS.search(q)) and not any(
        _names_file(f.name, q.lower()) for f in files
    ):
        return [], False
    words = len(q.split())
    short_followup = followup and words <= 12
    explicit_image = bool(_IMAGE_WORDS.search(q))
    images_new = any(f.kind == "image" and f.id in new for f in files)
    look = any(f.kind == "image" for f in files) and (
        explicit_image or images_new or (short_followup and bool(_LOOK_FOLLOWUP.search(q)))
    )
    q_tokens = {t for t in _tokens(q) if len(t) >= 4}
    q_words = set(_tokens(q))
    everything = bool(_ALL_FILES.search(q))
    # why each file would be used: "new" (sent with this question), "named"
    # (the question names it), "specific" (shares words only it has),
    # "generic" (only "the file / this folder / explain it")
    why: Dict[str, str] = {}
    name_score: Dict[str, int] = {}
    images: List[ChatFile] = []
    for f in files:
        if f.id in new:
            why[f.id] = "new"
            continue
        if f.kind == "image":
            if look:
                images.append(f)
            continue
        name_words = set(_tokens(re.sub(r"[_\-.]", " ", f.name))) - _COMMON_WORDS - _NAME_NOISE
        squashed = re.sub(r"[^a-z0-9]", "", f.name.lower())
        score = len(name_words & q_words) + sum(
            1
            for t in q_words - _COMMON_WORDS - _NAME_NOISE - name_words
            if len(t) >= 5 and t in squashed
        )
        if f.kind == "folder" and _names_folder_file(f, q):
            score += 10
        if score:
            why[f.id] = "named"
            name_score[f.id] = score
            continue
        if look:
            # a question about a picture: documents only if named
            if _DOC_WORDS.search(q):
                why[f.id] = "generic"
            continue
        words_in_file = _word_set(f)  # whole words ("linked" is not in "LinkedIn")
        specific = [t for t in q_tokens if t not in _COMMON_WORDS]
        specific_hits = [t for t in specific if t in words_in_file]
        needed = 2 if _GENERAL_OPENER.search(q) else max(1, (len(specific) + 1) // 2)
        # a folder or very large file contains almost every word, so sharing
        # words with it means little: "what are the protocols in the network
        # layer" is a general question even if some code mentions "network".
        # Such files count only when the chat is already about them and the
        # question isn't a general "what is / explain" question.
        big = f.kind in ("folder", "zip") or len(words_in_file) > 3000
        if big and (
            f.id not in set(last_ids or [])
            or (_CONCEPT_QUESTION.search(q) and not _POINTS_HERE.search(q))
        ):
            specific = []
        if specific and len(specific_hits) >= needed:
            # words specific to this file ("drowsiness", "total"), not
            # general ones ("java", "programming") that any question may use
            why[f.id] = "specific"
        elif _FILE_WORDS.search(q) or (short_followup and _LOOK_FOLLOWUP.search(q)):
            why[f.id] = "generic"

    # several files match the name: only the best matches count as named
    if name_score:
        best = max(name_score.values())
        for fid, sc in name_score.items():
            if sc < best:
                del why[fid]
    docs = [f for f in files if f.id in why]
    if everything:
        picked = docs
    elif new:
        # files sent with this question: those, plus any the question names
        picked = [f for f in docs if why[f.id] in ("new", "named")]
    elif any(why[f.id] in ("named", "specific") for f in docs):
        picked = [f for f in docs if why[f.id] in ("named", "specific")]
    else:
        generic = [f for f in docs if why[f.id] == "generic"]
        last = [f for f in generic if f.id in set(last_ids or [])]
        asked = _of_asked_kind(generic, q)
        if last and (asked is generic or any(f in asked for f in last)):
            # a follow-up ("just summarise the folder"): what we were just talking about
            picked = last
        else:
            # otherwise the most recent upload it can mean
            picked = _latest_batch(asked)
    picked = picked + [f for f in images if f not in picked]
    return picked, look


SYSTEM_TEMPLATE = (
    "The user attached files. If the question is about them, answer from the file text below and "
    "say which file and page/slide/sheet the answer comes from; quote exact lines when asked; if "
    "the answer is not in the files, say so plainly and do not invent it. If the question is not "
    "about these files, ignore them completely: answer fully from your own knowledge as if no files were attached, and never say that the files do not contain the answer. When the user asks for a summary, overview "
    "or explanation of a file, write it yourself from the file text: a short overview first, then the "
    "key points under clear headings (never reply that the file has no summary). For an image, the text below was written "
    "by a vision model that looked at the picture: use it to describe and explain what is in the "
    "image, in detail. For a folder (a project or a set of files), use the FOLDER OVERVIEW tree to "
    "explain its structure and purpose, name the exact file paths you take answers from, and when "
    "explaining code, walk through it file by file. Answer from the files below for THIS question: "
    "earlier replies in this chat may be about other files, so never reuse what they said about a "
    "different file or folder. Explain in your own words; quote only short relevant lines, never paste "
    "whole files, and never copy the bracketed labels such as [text, lines 41-80] or [skipped: binary]. When "
    "asked what a folder contains or what was left out, give the exact counts from the FOLDER OVERVIEW "
    "and count the files in the tree yourself; group similar files (for example \"18 compiled .class "
    "files\") instead of listing them one by one, and never state a smaller number than the tree shows.{partial}\n\n{context}"
)


def system_message(ctx: Dict[str, Any]) -> str:
    partial = (
        f" (These are the {ctx['used']} most relevant of {ctx['total']} parts of the files; if something "
        "seems missing, say which part you would need.)"
        if not ctx["full"]
        else ""
    )
    return SYSTEM_TEMPLATE.format(partial=partial, context=ctx["context"])
