import time
from dataclasses import dataclass

from django.conf import settings
from django.db.models import F
from pgvector.django import CosineDistance

from apps.documents.models import Chunk
from apps.llm.providers import GroundedAnswer, Provider, ensure_embedding_space


@dataclass(frozen=True)
class RetrievedChunk:
    chunk: Chunk
    distance: float


@dataclass(frozen=True)
class AnswerResult:
    answer: str
    abstained: bool
    citations: list[dict]
    retrieved: list[RetrievedChunk]
    retrieval_ms: int
    generation_ms: int
    input_tokens: int | None
    output_tokens: int | None


def retrieve(*, workspace_id: int, query_vector: list[float], top_k: int | None = None) -> tuple[list[RetrievedChunk], int]:
    started = time.perf_counter()
    limit = min(max(top_k or settings.RAG_TOP_K, 1), 10)
    rows = (
        Chunk.objects.filter(
            workspace_id=workspace_id,
            version__status="ready",
            version__document__active_version_id=F("version_id"),
        )
        .select_related("version__document")
        .annotate(distance=CosineDistance("embedding", query_vector))
        .order_by("distance", "id")[:limit]
    )
    retrieved = [RetrievedChunk(chunk=row, distance=float(row.distance)) for row in rows]
    return retrieved, int((time.perf_counter() - started) * 1000)


def answer_question(*, workspace_id: int, question: str, provider: Provider, history: list[dict[str, str]] | None = None) -> AnswerResult:
    ensure_embedding_space(provider)
    query_vector = provider.embed_query(question) if hasattr(provider, "embed_query") else provider.embed([question])[0]
    retrieved, retrieval_ms = retrieve(workspace_id=workspace_id, query_vector=query_vector)
    supported = [item for item in retrieved if item.distance <= settings.RAG_MAX_COSINE_DISTANCE]
    if not supported:
        return AnswerResult(
            "I couldn’t find enough evidence in this workspace’s active documents to answer that question.",
            True, [], retrieved, retrieval_ms, 0, None, None,
        )
    evidence = [
        {
            "chunk_id": str(item.chunk.id),
            "document_id": str(item.chunk.version.document_id),
            "document": item.chunk.version.document.title,
            "filename": item.chunk.version.original_filename,
            "page": str(item.chunk.page_number or ""),
            "section": item.chunk.section,
            "excerpt": item.chunk.content,
        }
        for item in supported
    ]
    started = time.perf_counter()
    generated, input_tokens, output_tokens = provider.answer(question, evidence, history)
    generation_ms = int((time.perf_counter() - started) * 1000)
    allowed = {item["chunk_id"] for item in evidence}
    cited = list(dict.fromkeys(value for value in generated.citation_chunk_ids if value in allowed))
    abstained = generated.abstain or not cited
    if abstained:
        return AnswerResult(
            "I couldn’t find enough supported evidence to provide a reliable answer.",
            True, [], retrieved, retrieval_ms, generation_ms, input_tokens, output_tokens,
        )
    citation_map = {item["chunk_id"]: item for item in evidence}
    citations = [
        {
            "chunk_id": chunk_id,
            "document_id": citation_map[chunk_id]["document_id"],
            "title": citation_map[chunk_id]["document"],
            "filename": citation_map[chunk_id]["filename"],
            "page": citation_map[chunk_id]["page"] or None,
            "section": citation_map[chunk_id]["section"] or None,
            "excerpt": citation_map[chunk_id]["excerpt"],
        }
        for chunk_id in cited
    ]
    return AnswerResult(generated.answer, False, citations, retrieved, retrieval_ms, generation_ms, input_tokens, output_tokens)
