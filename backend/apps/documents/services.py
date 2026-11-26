from pathlib import PurePath

from django.db import transaction
from django.db.models import Max
from django.utils.text import get_valid_filename
from rest_framework.exceptions import NotFound

from apps.documents.models import Document, DocumentVersion, IngestionJob
from apps.documents.tasks import process_document_version
from apps.workspaces.models import Workspace


def enqueue_job(job_id: str) -> None:
    try:
        process_document_version.delay(job_id)
    except Exception:
        IngestionJob.objects.filter(id=job_id, status=IngestionJob.Status.QUEUED).update(error_code="queue_unavailable")


def accessible_workspace(user, slug: str) -> Workspace:
    try:
        return Workspace.objects.get(slug=slug, memberships__user=user)
    except Workspace.DoesNotExist as exc:
        raise NotFound("Workspace not found.") from exc


def create_document_upload(*, user, workspace: Workspace, uploaded, title: str, sha256: str) -> DocumentVersion:
    original_filename = get_valid_filename(PurePath(uploaded.name).name)[:255]
    version = None
    try:
        with transaction.atomic():
            document = Document.objects.create(
                workspace=workspace,
                title=(title.strip() or PurePath(original_filename).stem)[:240],
                original_filename=original_filename,
                uploaded_by=user,
            )
            version = DocumentVersion.objects.create(
                document=document,
                number=1,
                original_filename=original_filename,
                sha256=sha256,
                size_bytes=uploaded.size,
                mime_type=(uploaded.content_type or "application/octet-stream")[:100],
            )
            version.file.save(original_filename, uploaded, save=True)
            job = IngestionJob.objects.create(version=version)
            transaction.on_commit(lambda: enqueue_job(str(job.id)))
    except Exception:
        if version and version.file.name:
            version.file.delete(save=False)
        raise
    return version


def create_document_version(*, document: Document, uploaded, sha256: str) -> DocumentVersion:
    version = None
    try:
        with transaction.atomic():
            document = Document.objects.select_for_update().get(id=document.id)
            number = (document.versions.aggregate(number=Max("number"))["number"] or 0) + 1
            original_filename = get_valid_filename(PurePath(uploaded.name).name)[:255]
            version = DocumentVersion.objects.create(
                document=document,
                number=number,
                original_filename=original_filename,
                sha256=sha256,
                size_bytes=uploaded.size,
                mime_type=(uploaded.content_type or "application/octet-stream")[:100],
            )
            version.file.save(original_filename, uploaded, save=True)
            job = IngestionJob.objects.create(version=version)
            transaction.on_commit(lambda: enqueue_job(str(job.id)))
    except Exception:
        if version and version.file.name:
            version.file.delete(save=False)
        raise
    return version


def enqueue_retry(job: IngestionJob) -> None:
    with transaction.atomic():
        job.status = IngestionJob.Status.QUEUED
        job.error_code = ""
        job.completed_at = None
        job.save(update_fields=("status", "error_code", "completed_at"))
        job.version.status = DocumentVersion.Status.PENDING
        job.version.error_code = ""
        job.version.save(update_fields=("status", "error_code"))
        transaction.on_commit(lambda: enqueue_job(str(job.id)))
