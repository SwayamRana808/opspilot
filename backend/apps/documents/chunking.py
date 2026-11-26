import re
from dataclasses import dataclass

@dataclass(frozen=True)
class TextSegment:
    text: str
    page_number: int | None = None
    section: str = ""


@dataclass(frozen=True)
class ChunkInput:
    text: str
    page_number: int | None
    section: str


def normalize(text: str) -> str:
    text = text.replace("\x00", " ").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\t\f\v ]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def fixed_chunks(segments: list[TextSegment], size: int, overlap: int) -> list[ChunkInput]:
    if size < 100 or overlap < 0 or overlap >= size:
        raise ValueError("Chunk size must be >= 100 and overlap must be between 0 and size.")
    chunks: list[ChunkInput] = []
    stride = size - overlap
    for segment in segments:
        text = normalize(segment.text)
        for start in range(0, len(text), stride):
            part = text[start : start + size].strip()
            if part:
                chunks.append(ChunkInput(part, segment.page_number, segment.section))
            if start + size >= len(text):
                break
    return chunks


def structure_aware_chunks(segments: list[TextSegment], size: int) -> list[ChunkInput]:
    """Pack paragraph/heading blocks without splitting a block where possible."""
    if size < 100:
        raise ValueError("Chunk size must be >= 100.")
    result: list[ChunkInput] = []
    current: list[str] = []
    current_size = 0
    section = ""
    page: int | None = None

    def flush() -> None:
        nonlocal current, current_size
        text = "\n\n".join(current).strip()
        if text:
            result.append(ChunkInput(text, page, section))
        current, current_size = [], 0

    for segment in segments:
        if current and segment.section and segment.section != section:
            flush()
        if segment.section:
            section = segment.section
        for block in filter(None, (normalize(part) for part in segment.text.split("\n\n"))):
            if block.startswith("#"):
                section = block.lstrip("# ")[:240]
            if len(block) > size:
                flush()
                result.extend(fixed_chunks([TextSegment(block, segment.page_number, section)], size, 0))
                continue
            if current and current_size + len(block) + 2 > size:
                flush()
            if not current:
                page = segment.page_number
            current.append(block)
            current_size += len(block) + 2
    flush()
    return result
