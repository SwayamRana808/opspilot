from pathlib import Path

from pypdf import PdfReader

from apps.documents.chunking import TextSegment, normalize


class DocumentParseError(ValueError):
    pass


def parse_document(file_path: str, original_filename: str) -> list[TextSegment]:
    suffix = Path(original_filename).suffix.lower()
    if suffix == ".pdf":
        try:
            reader = PdfReader(file_path, strict=False)
            if len(reader.pages) > 250:
                raise DocumentParseError("pdf_page_limit")
            pages = [TextSegment(normalize(page.extract_text() or ""), page_number=index + 1)
                     for index, page in enumerate(reader.pages)]
        except DocumentParseError:
            raise
        except Exception as exc:
            raise DocumentParseError("invalid_pdf") from exc
        if not any(page.text for page in pages):
            raise DocumentParseError("no_extractable_text")
        return [page for page in pages if page.text]

    if suffix not in {".txt", ".md", ".markdown"}:
        raise DocumentParseError("unsupported_file_type")
    try:
        with open(file_path, "r", encoding="utf-8-sig") as source:
            text = source.read()
    except (UnicodeError, OSError) as exc:
        raise DocumentParseError("invalid_text_file") from exc
    if not normalize(text):
        raise DocumentParseError("empty_document")
    section = ""
    segments: list[TextSegment] = []
    if suffix in {".md", ".markdown"}:
        lines: list[str] = []
        for line in text.splitlines():
            if line.startswith("#"):
                if lines:
                    segments.append(TextSegment("\n".join(lines), section=section))
                    lines = []
                section = line.lstrip("# ").strip()[:240]
            lines.append(line)
        if lines:
            segments.append(TextSegment("\n".join(lines), section=section))
    else:
        segments = [TextSegment(text)]
    return [segment for segment in segments if normalize(segment.text)]
