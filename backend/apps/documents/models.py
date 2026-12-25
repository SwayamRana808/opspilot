import uuid
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone
from pgvector.django import VectorField

from apps.workspaces.models import Workspace


def document_upload_path(instance: "DocumentVersion", filename: str) -> str:
    suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else "bin"
    return f"workspaces/{instance.document.workspace_id}/documents/{instance.id}.{suffix}"


class Document(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="documents")
    title = models.CharField(max_length=240)
    original_filename = models.CharField(max_length=255)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="uploaded_documents")
    active_version = models.ForeignKey(
        "DocumentVersion", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="active_for_documents",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-updated_at", "id")

    def __str__(self) -> str:
        return self.title


class DocumentVersion(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        READY = "ready", "Ready"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="versions")
    number = models.PositiveIntegerField()
    original_filename = models.CharField(max_length=255)
    file = models.FileField(upload_to=document_upload_path, max_length=500)
    sha256 = models.CharField(max_length=64)
    size_bytes = models.PositiveIntegerField()
    mime_type = models.CharField(max_length=100)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    embedding_provider = models.CharField(max_length=40, blank=True)
    embedding_model = models.CharField(max_length=120, blank=True)
    embedding_dimensions = models.PositiveSmallIntegerField(null=True, blank=True)
    chunking_config = models.JSONField(default=dict)
    error_code = models.CharField(max_length=60, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    indexed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("document", "number"), name="unique_document_version_number"),
            models.CheckConstraint(condition=models.Q(number__gte=1), name="document_version_number_positive"),
            models.CheckConstraint(condition=models.Q(size_bytes__gt=0), name="document_version_size_positive"),
            models.CheckConstraint(
                condition=models.Q(status__in=("pending", "processing", "ready", "failed")),
                name="document_version_valid_status",
            ),
        ]
        ordering = ("document_id", "number")


class IngestionJob(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        PROCESSING = "processing", "Processing"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.OneToOneField(DocumentVersion, on_delete=models.CASCADE, related_name="ingestion_job")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    attempts = models.PositiveSmallIntegerField(default=0)
    error_code = models.CharField(max_length=60, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=models.Q(status__in=("queued", "processing", "succeeded", "failed")),
            name="ingestion_job_valid_status",
        )]

    @property
    def can_retry(self) -> bool:
        if self.status in {self.Status.FAILED, self.Status.QUEUED}:
            return True
        # A killed worker leaves its job in "processing". Tasks are limited to 5 minutes, so after
        # 10 minutes (the same limit as in process_document_version) nobody is working on it.
        return self.status == self.Status.PROCESSING and (
            self.started_at is None or timezone.now() - self.started_at >= timedelta(minutes=10)
        )


class Chunk(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="document_chunks")
    version = models.ForeignKey(DocumentVersion, on_delete=models.CASCADE, related_name="chunks")
    ordinal = models.PositiveIntegerField()
    content = models.TextField()
    content_sha256 = models.CharField(max_length=64)
    page_number = models.PositiveIntegerField(null=True, blank=True)
    section = models.CharField(max_length=240, blank=True)
    chunking_strategy = models.CharField(max_length=40, default="fixed-v1")
    embedding = VectorField(dimensions=1536)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("version", "ordinal"), name="unique_version_chunk_ordinal"),
            models.CheckConstraint(condition=models.Q(ordinal__gte=0), name="chunk_ordinal_nonnegative"),
            models.CheckConstraint(condition=~models.Q(content=""), name="chunk_content_not_empty"),
        ]
        indexes = [models.Index(fields=("workspace", "version"), name="chunk_workspace_version_idx")]

