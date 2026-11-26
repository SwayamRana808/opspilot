import hashlib
import math
import random
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.documents.chunking import fixed_chunks
from apps.documents.models import Chunk, Document, DocumentVersion, IngestionJob
from apps.documents.parsing import DocumentParseError, parse_document
from apps.llm.providers import ProviderError, ProviderNotConfigured, ProviderUnavailable, ensure_embedding_space, get_provider


def _mark_failed(job_id: str, code: str) -> None:
    IngestionJob.objects.filter(id=job_id).update(
        status=IngestionJob.Status.FAILED, error_code=code, completed_at=timezone.now()
    )
    job = IngestionJob.objects.select_related("version").filter(id=job_id).first()
    if job:
        DocumentVersion.objects.filter(id=job.version_id).update(status=DocumentVersion.Status.FAILED, error_code=code)


@shared_task(bind=True, max_retries=3, name="documents.process_document_version")
def process_document_version(self, job_id: str) -> dict[str, object]:
    try:
        with transaction.atomic():
            job = IngestionJob.objects.select_for_update().select_related("version__document").get(id=job_id)
            if job.status == IngestionJob.Status.SUCCEEDED:
                return {"status": "succeeded", "job_id": job_id, "idempotent": True}
            if job.status == IngestionJob.Status.PROCESSING and job.started_at and timezone.now() - job.started_at < timedelta(minutes=10):
                return {"status": "processing", "job_id": job_id, "idempotent": True}
            job.status = IngestionJob.Status.PROCESSING
            job.started_at = timezone.now()
            job.attempts += 1
            job.error_code = ""
            job.save(update_fields=("status", "started_at", "attempts", "error_code"))
            version = job.version
            version.status = DocumentVersion.Status.PROCESSING
            version.error_code = ""
            version.save(update_fields=("status", "error_code"))

        provider = get_provider()
        ensure_embedding_space(provider)
        segments = parse_document(version.file.path, version.original_filename)
        size = settings.DOCUMENT_CHUNK_SIZE
        overlap = settings.DOCUMENT_CHUNK_OVERLAP
        chunk_inputs = fixed_chunks(segments, size, overlap)
        if not chunk_inputs:
            raise DocumentParseError("no_extractable_text")
        embeddings = provider.embed([chunk.text for chunk in chunk_inputs])
        if len(embeddings) != len(chunk_inputs):
            raise ProviderError()
        if any(len(vector) != provider.dimensions or not all(math.isfinite(value) for value in vector) for vector in embeddings):
            raise ProviderError()

        with transaction.atomic():
            document = Document.objects.select_for_update().get(id=version.document_id)
            job = IngestionJob.objects.select_for_update().get(id=job_id)
            if job.status == IngestionJob.Status.SUCCEEDED:
                return {"status": "succeeded", "job_id": job_id, "idempotent": True}
            Chunk.objects.filter(version=version).delete()
            Chunk.objects.bulk_create([
                Chunk(
                    workspace_id=document.workspace_id,
                    version=version,
                    ordinal=index,
                    content=chunk.text,
                    content_sha256=hashlib.sha256(chunk.text.encode("utf-8")).hexdigest(),
                    page_number=chunk.page_number,
                    section=chunk.section,
                    chunking_strategy="fixed-v1",
                    embedding=vector,
                )
                for index, (chunk, vector) in enumerate(zip(chunk_inputs, embeddings, strict=True))
            ])
            version.status = DocumentVersion.Status.READY
            version.embedding_provider = getattr(provider, "embedding_provider", provider.name)
            version.embedding_model = provider.embedding_model
            version.embedding_dimensions = provider.dimensions
            version.chunking_config = {"strategy": "fixed-v1", "size": size, "overlap": overlap}
            version.error_code = ""
            version.indexed_at = timezone.now()
            version.save(update_fields=("status", "embedding_provider", "embedding_model", "embedding_dimensions", "chunking_config", "error_code", "indexed_at"))
            document.active_version = version
            document.save(update_fields=("active_version", "updated_at"))
            job.status = IngestionJob.Status.SUCCEEDED
            job.error_code = ""
            job.completed_at = timezone.now()
            job.save(update_fields=("status", "error_code", "completed_at"))
        return {"status": "succeeded", "job_id": job_id, "chunks": len(chunk_inputs)}
    except DocumentParseError as exc:
        _mark_failed(job_id, str(exc)[:60])
        return {"status": "failed", "job_id": job_id, "error_code": str(exc)}
    except ProviderNotConfigured as exc:
        _mark_failed(job_id, exc.code)
        return {"status": "failed", "job_id": job_id, "error_code": exc.code}
    except ProviderUnavailable as exc:
        if self.request.retries < self.max_retries:
            IngestionJob.objects.filter(id=job_id).update(status=IngestionJob.Status.QUEUED, error_code="provider_unavailable")
            raise self.retry(exc=exc, countdown=(2 ** self.request.retries) + random.uniform(0, 1))
        _mark_failed(job_id, exc.code)
        return {"status": "failed", "job_id": job_id, "error_code": exc.code}
    except ProviderError as exc:
        _mark_failed(job_id, exc.code)
        return {"status": "failed", "job_id": job_id, "error_code": exc.code}
    except Exception:
        _mark_failed(job_id, "ingestion_failed")
        raise
