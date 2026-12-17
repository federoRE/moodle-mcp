"""Read course files remotely: text extraction, pagination and PDF page rendering.

Every format becomes a list of *units*: PDF pages, PPTX slides, or the whole
document for DOCX, plain text and source code. ``paginate`` turns the selected
units into responses of at most ``MAX_CHARS`` characters with an explicit
``next_offset`` to continue from.
"""

from __future__ import annotations

import io
import json
import threading
import zipfile
from pathlib import Path

from typing_extensions import TypedDict

from . import cache, downloads

MAX_CHARS = 100_000
# Guard against decompression bombs: DOCX and PPTX are zip archives.
MAX_EXTRACTED_CHARS = 20_000_000
RENDER_LONG_SIDE = 1568
MAX_IMAGE_BYTES = 4_000_000
MAX_PAGE_LIST = 10_000

# PDFium is not thread-safe, and MCP runs sync tools on worker threads.
_PDFIUM_LOCK = threading.Lock()

PDF, PPTX, DOCX, TEXT, NOTEBOOK = "pdf", "pptx", "docx", "text", "ipynb"
UNIT_LABELS = {PDF: "Page", PPTX: "Slide"}

class FilePage(TypedDict):
    filename: str
    format: str
    total_pages: int
    pages: str
    offset: int
    next_offset: int | None
    returned_chars: int
    total_chars: int
    pages_in_response: str
    complete: bool
    continuation: str
    text: str


# ---------------------------------------------------------------------------
# Format detection
# ---------------------------------------------------------------------------


def _zip_names(path: Path) -> set[str]:
    try:
        with zipfile.ZipFile(path) as archive:
            return {name.split("/", 1)[0] for name in archive.namelist()}
    except (zipfile.BadZipFile, OSError):
        return set()


def _looks_like_text(head: bytes) -> bool:
    if not head:
        return True
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return True  # UTF-16 with BOM
    if b"\x00" in head:
        return False
    try:
        head.decode("utf-8")
        return True
    except UnicodeDecodeError as exc:
        # A multi-byte character may be cut at the end of the sample.
        return exc.start >= len(head) - 3


def detect_format(path: Path, filename: str, mimetype: str = "") -> str:
    """Return pdf, pptx, docx, ipynb or text; raise ValueError if unsupported."""
    suffix = Path(filename).suffix.lower()
    with path.open("rb") as handle:
        head = handle.read(8192)
    if head.startswith(b"%PDF-"):
        return PDF
    if head.startswith(b"PK"):
        roots = _zip_names(path)
        if "ppt" in roots:
            return PPTX
        if "word" in roots:
            return DOCX
    if suffix == ".ipynb" and _looks_like_text(head):
        return NOTEBOOK
    # Any extension: source code comes in too many flavours to list, and binary
    # formats (images, archives, executables) contain NUL bytes early on.
    if _looks_like_text(head):
        return TEXT
    hint = {".doc": "DOCX", ".ppt": "PPTX", ".xls": None, ".xlsx": None}.get(suffix, "")
    raise ValueError(
        f"Unsupported file type {suffix or mimetype or 'unknown'}: read_course_file supports "
        "PDF, PPTX, DOCX, plain text and source code"
        + (f" (legacy format: ask for a {hint} or PDF version)" if hint else "")
    )


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


class _Budget:
    """Stop extraction once a document produces an unreasonable amount of text."""

    def __init__(self, limit: int = MAX_EXTRACTED_CHARS):
        self.left = limit

    def take(self, text: str) -> str:
        if len(text) > self.left:
            raise ValueError("Document contains too much text to extract "
                             f"(more than {MAX_EXTRACTED_CHARS:,} characters)")
        self.left -= len(text)
        return text


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    lines = [line.rstrip() for line in text.split("\n")]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def extract_pdf(path: Path) -> list[str]:
    import pypdfium2 as pdfium

    budget = _Budget()
    units = []
    with _PDFIUM_LOCK:
        try:
            pdf = pdfium.PdfDocument(str(path))
        except pdfium.PdfiumError as exc:
            raise ValueError(f"Cannot open PDF (damaged or password protected): {exc}") from None
        try:
            for index in range(len(pdf)):
                page = pdf[index]
                try:
                    textpage = page.get_textpage()
                    try:
                        units.append(budget.take(_clean(textpage.get_text_bounded())))
                    finally:
                        textpage.close()
                finally:
                    page.close()
        finally:
            pdf.close()
    return units


def _pptx_shape_lines(shape) -> list[str]:
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    try:
        shape_type = shape.shape_type
    except NotImplementedError:
        shape_type = None
    if shape_type == MSO_SHAPE_TYPE.GROUP:
        return [line for child in shape.shapes for line in _pptx_shape_lines(child)]
    lines = []
    if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
        text = shape.text_frame.text.strip()
        if text:
            lines.append(text)
    if getattr(shape, "has_table", False) and shape.has_table:
        for row in shape.table.rows:
            lines.append(" | ".join(cell.text.strip() for cell in row.cells))
    return lines


def extract_pptx(path: Path) -> list[str]:
    from pptx import Presentation

    budget = _Budget()
    units = []
    for slide in Presentation(str(path)).slides:
        title_shape = slide.shapes.title
        title = title_shape.text_frame.text.strip() if title_shape is not None else ""
        lines = [f"# {title}"] if title else []
        for shape in slide.shapes:
            if title_shape is not None and shape.shape_id == title_shape.shape_id:
                continue
            lines.extend(_pptx_shape_lines(shape))
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame
            if notes is not None and notes.text.strip():
                lines.append("Speaker notes: " + notes.text.strip())
        units.append(budget.take(_clean("\n".join(lines))))
    return units


def extract_docx(path: Path) -> list[str]:
    from docx import Document
    from docx.table import Table

    budget = _Budget()
    lines = []
    for block in Document(str(path)).iter_inner_content():
        if isinstance(block, Table):
            for row in block.rows:
                cells, seen = [], set()
                for cell in row.cells:
                    if id(cell._tc) in seen:  # merged cells repeat
                        continue
                    seen.add(id(cell._tc))
                    cells.append(cell.text.strip())
                lines.append(budget.take(" | ".join(cells)))
            lines.append("")
            continue
        text = block.text.strip()
        style = (block.style.name if block.style is not None else "") or ""
        if text and style.startswith("Heading "):
            level = style.removeprefix("Heading ").strip()
            text = "#" * (int(level) if level.isdigit() else 1) + " " + text
        elif text and style == "Title":
            text = "# " + text
        lines.append(budget.take(text))
    return [_clean("\n".join(lines))]


def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def extract_text(path: Path) -> list[str]:
    if path.stat().st_size > MAX_EXTRACTED_CHARS * 4:
        raise ValueError("Text file is too large to extract")
    return [_Budget().take(_decode(path.read_bytes()).replace("\r\n", "\n").replace("\x00", ""))]


def extract_notebook(path: Path) -> list[str]:
    """Jupyter notebook: cell sources only (outputs can hold megabytes of base64)."""
    try:
        cells = json.loads(_decode(path.read_bytes())).get("cells", [])
    except (ValueError, AttributeError):
        return extract_text(path)
    parts = []
    for cell in cells:
        source = cell.get("source", "")
        source = "".join(source) if isinstance(source, list) else str(source)
        parts.append(f"# %% [{cell.get('cell_type', 'code')}]\n{source.rstrip()}")
    return [_Budget().take("\n\n".join(parts))]


EXTRACTORS = {PDF: extract_pdf, PPTX: extract_pptx, DOCX: extract_docx,
              TEXT: extract_text, NOTEBOOK: extract_notebook}


def extract_units(path: Path, fmt: str) -> list[str]:
    try:
        return EXTRACTORS[fmt](path)
    except ValueError:
        raise
    except Exception as exc:  # Malformed Office files raise many exception types.
        raise ValueError(f"Cannot extract text from this {fmt.upper()} file: "
                         f"{type(exc).__name__}") from None


# ---------------------------------------------------------------------------
# Pagination
# ---------------------------------------------------------------------------


def parse_pages(spec: str | None, total: int) -> list[int]:
    """Parse "3", "2-5", "1,4,7-9" or "5-" into sorted 1-based page numbers."""
    if total < 1:
        return []
    if spec is None or not str(spec).strip() or str(spec).strip().lower() == "all":
        return list(range(1, total + 1))
    pages: set[int] = set()
    for part in str(spec).replace(" ", "").split(","):
        if not part:
            continue
        try:
            if "-" in part:
                first, last = part.split("-", 1)
                start = int(first) if first else 1
                end = int(last) if last else total
            else:
                start = end = int(part)
        except ValueError:
            raise ValueError(f"Invalid pages {spec!r}; use e.g. \"3\", \"2-5\" or \"1,4,7-9\"") from None
        if start < 1 or end < start:
            raise ValueError(f"Invalid page range {part!r}")
        if start > total:
            raise ValueError(f"Page {start} does not exist: the file has {total} page(s)")
        pages.update(range(start, min(end, total) + 1))
        if len(pages) > MAX_PAGE_LIST:
            break
    return sorted(pages)


def format_pages(pages: list[int]) -> str:
    """Compact form of sorted page numbers: [1,2,3,5] -> "1-3,5"."""
    ranges, start, prev = [], None, None
    for page in pages:
        if start is None:
            start = prev = page
        elif page == prev + 1:
            prev = page
        else:
            ranges.append(f"{start}-{prev}" if start != prev else str(start))
            start = prev = page
    if start is not None:
        ranges.append(f"{start}-{prev}" if start != prev else str(start))
    return ",".join(ranges)


def _empty_unit_note(fmt: str) -> str:
    if fmt == PDF:
        return ("[No extractable text on this page: it may be a scan, a figure or a formula. "
                "Use view_course_page to see it.]")
    if fmt == PPTX:
        return "[No text on this slide: it may contain only images or diagrams.]"
    return "[No text]"


def paginate(units: list[str], fmt: str, filename: str, pages: str | None = None,
             offset: int = 0, max_chars: int = MAX_CHARS) -> FilePage:
    """Select units and return at most ``max_chars`` characters from ``offset``."""
    if offset < 0:
        raise ValueError("offset must be >= 0")
    selected = parse_pages(pages, len(units))
    label = UNIT_LABELS.get(fmt)
    sections, starts = [], []
    position = 0
    for number in selected:
        body = units[number - 1] or _empty_unit_note(fmt)
        section = (f"--- {label} {number}/{len(units)} ---\n{body}\n\n" if label else body)
        starts.append(position)
        sections.append(section)
        position += len(section)
    full = "".join(sections)
    total = len(full)
    if offset > total:
        raise ValueError(f"offset {offset} is beyond the end of the text ({total} characters)")

    end = offset + max_chars
    if end >= total:
        cut = total
    else:
        floor = offset + max_chars // 2
        boundaries = [s for s in starts if floor < s <= end]
        if boundaries:
            cut = boundaries[-1]
        else:
            newline = full.rfind("\n", floor, end)
            cut = newline + 1 if newline != -1 else end
    text = full[offset:cut]

    included = [number for number, start, section in zip(selected, starts, sections)
                if start < cut and start + len(section) > offset] if text else []
    pages_spec = format_pages(selected)
    complete = cut >= total
    if complete:
        continuation = "End of the selected text."
    else:
        continuation = (f"Text continues: call read_course_file again with the same file, "
                        f"pages=\"{pages_spec}\" and offset={cut}.")
    return {
        "filename": filename,
        "format": fmt,
        "total_pages": len(units),
        "pages": pages_spec,
        "offset": offset,
        "next_offset": None if complete else cut,
        "returned_chars": len(text),
        "total_chars": total,
        "pages_in_response": format_pages(included),
        "complete": complete,
        "continuation": continuation,
        "text": text,
    }


def describe_page(page: FilePage) -> str:
    """Short header for a read_course_file response."""
    unit = {PDF: "page", PPTX: "slide"}.get(page["format"], "part")
    end = page["offset"] + page["returned_chars"]
    lines = [
        f"{page['filename']}: {page['format'].upper()}, {page['total_pages']} "
        f"{unit}{'s' if page['total_pages'] != 1 else ''}. Selected {unit}s: {page['pages']}.",
        f"This response: characters {page['offset']:,}-{end:,} of {page['total_chars']:,}"
        + (f", {unit}s {page['pages_in_response']}." if page["pages_in_response"] and
           page["format"] in UNIT_LABELS else "."),
        page["continuation"],
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def render_pdf_page(path: Path, page: int, long_side: int = RENDER_LONG_SIDE) -> tuple[bytes, str, int]:
    """Render a 1-based PDF page. Returns (image bytes, format, total pages)."""
    import pypdfium2 as pdfium

    with _PDFIUM_LOCK:
        try:
            pdf = pdfium.PdfDocument(str(path))
        except pdfium.PdfiumError as exc:
            raise ValueError(f"Cannot open PDF (damaged or password protected): {exc}") from None
        try:
            total = len(pdf)
            if not 1 <= page <= total:
                raise ValueError(f"Page {page} does not exist: the PDF has {total} page(s)")
            pdf_page = pdf[page - 1]
            try:
                width, height = pdf_page.get_size()
                scale = min(long_side / max(width, height, 1), 8.0)
                image = pdf_page.render(scale=scale).to_pil()
            finally:
                pdf_page.close()
        finally:
            pdf.close()

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    if buffer.tell() <= MAX_IMAGE_BYTES:
        return buffer.getvalue(), "png", total
    # Photos and dense scans compress far better as JPEG.
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=85)
    return buffer.getvalue(), "jpeg", total


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

_TEXT_CACHE = "text.json"


def read_course_file(courseid: int, moduleid: int, filename: str | None = None,
                     filepath: str | None = None, pages: str | None = None,
                     offset: int = 0) -> FilePage:
    metadata, fileurl = downloads.resolve_file(courseid, moduleid, filename, filepath)
    key = cache.cache_key(metadata, fileurl)
    stored = cache.read_derived(key, _TEXT_CACHE)
    if stored is not None:
        payload = json.loads(stored)
        fmt, units = payload["format"], payload["units"]
    else:
        cached = cache.get_file(metadata, fileurl)
        fmt = detect_format(cached.path, metadata["filename"], metadata.get("mimetype", ""))
        units = extract_units(cached.path, fmt)
        cache.write_derived(key, _TEXT_CACHE, json.dumps(
            {"format": fmt, "units": units}, ensure_ascii=False).encode("utf-8"))
    return paginate(units, fmt, metadata["filename"], pages, offset)


def view_course_page(courseid: int, moduleid: int, filename: str | None = None,
                     filepath: str | None = None, page: int = 1) -> tuple[bytes, str, int, str]:
    """Return (image bytes, image format, total pages, file name) for a PDF page."""
    metadata, fileurl = downloads.resolve_file(courseid, moduleid, filename, filepath)
    cached = cache.get_file(metadata, fileurl)
    if detect_format(cached.path, metadata["filename"], metadata.get("mimetype", "")) != PDF:
        raise ValueError("view_course_page renders PDF files only; use read_course_file for this file")
    image, image_format, total = render_pdf_page(cached.path, page)
    return image, image_format, total, metadata["filename"]
