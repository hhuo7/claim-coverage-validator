"""Turn uploaded bytes into text. Checks content, not just the file extension."""

from io import BytesIO
from pathlib import PurePath

from pypdf import PdfReader
from pypdf.errors import PdfReadError

PDF_MAGIC = b"%PDF-"
TEXT_SUFFIXES = {".txt", ".md", ".markdown"}
TEXT_TYPES = {"text/plain", "text/markdown"}


class UnsupportedDocumentError(Exception):
    """The upload is not a PDF, plain text or markdown file."""


class UnreadableDocumentError(Exception):
    """The upload has the right type but no usable text, such as a scanned PDF."""


def detect_type(data: bytes, filename: str | None, content_type: str | None) -> str:
    suffix = PurePath(filename).suffix.lower() if filename else ""
    is_pdf = data.startswith(PDF_MAGIC)
    if suffix == ".pdf" or content_type == "application/pdf":
        if not is_pdf:
            raise UnsupportedDocumentError("The file is named as a PDF but is not one.")
        return "pdf"
    if is_pdf:
        return "pdf"
    if suffix in TEXT_SUFFIXES or (content_type or "").split(";")[0] in TEXT_TYPES or not suffix:
        return "markdown" if suffix in {".md", ".markdown"} else "text"
    raise UnsupportedDocumentError(f"Unsupported file type {suffix or content_type!r}.")


def extract_text(
    data: bytes, filename: str | None = None, content_type: str | None = None
) -> tuple[str, str]:
    """Return (text, source_type)."""
    kind = detect_type(data, filename, content_type)
    if kind == "pdf":
        return _pdf_text(data), kind
    if b"\x00" in data:
        raise UnsupportedDocumentError("The file contains binary data, not text.")
    try:
        return data.decode("utf-8-sig"), kind
    except UnicodeDecodeError as exc:
        raise UnsupportedDocumentError("Text files must be UTF-8.") from exc


def _pdf_text(data: bytes) -> str:
    try:
        reader = PdfReader(BytesIO(data))
        pages = [page.extract_text() or "" for page in reader.pages]
    except PdfReadError as exc:
        raise UnreadableDocumentError(f"The PDF could not be read: {exc}") from exc
    text = "\n\n".join(p.strip() for p in pages if p.strip())
    if not text:
        raise UnreadableDocumentError(
            "The PDF has no text layer. Scanned documents need OCR, which is not supported yet."
        )
    return text
