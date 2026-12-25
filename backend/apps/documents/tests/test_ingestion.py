import hashlib
import tempfile
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.documents.models import Chunk, Document, DocumentVersion, IngestionJob
from apps.documents.tasks import process_document_version
from apps.llm.providers import GroundedAnswer, ProviderNotConfigured, ProviderUnavailable
from apps.workspaces.models import Workspace, WorkspaceMembership


class FakeProvider:
    name = "test"
    embedding_model = "synthetic-hash-v1"
    chat_model = "mock-grounded-v1"
    dimensions = 1536

    def __init__(self, vector=None, answer=None, embed_error=None):
        self.vector = vector or [1.0] + [0.0] * 1535
        self.answer_value = answer
        self.embed_error = embed_error
        self.embed_calls = 0

    def embed(self, texts):
        self.embed_calls += 1
        if self.embed_error:
            error, self.embed_error = self.embed_error, None
            raise error
        return [self.vector[:] for _ in texts]

    def answer(self, question, evidence, history=None):
        if self.answer_value:
            return self.answer_value, 0, 0
        return GroundedAnswer(answer="The fictional procedure says to reconcile the batch.", citation_chunk_ids=[evidence[0]["chunk_id"]]), 12, 18


class DocumentTestCase(TestCase):
    def setUp(self):
        self.media = tempfile.TemporaryDirectory()
        self.settings = override_settings(MEDIA_ROOT=self.media.name)
        self.settings.enable()
        self.user = get_user_model().objects.create_user(
            username="doc-analyst", email="doc-analyst@example.test", password="synthetic-password-1"
        )
        self.workspace = Workspace.objects.create(name="Northstar Synthetic", slug="northstar-synthetic")
        WorkspaceMembership.objects.create(user=self.user, workspace=self.workspace, role=WorkspaceMembership.Role.OWNER)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def tearDown(self):
        self.settings.disable()
        self.media.cleanup()

    def make_version(self, *, number=1, name="procedure.md", content=b"# Reconciliation\n\nAnalysts compare totals."):
        document = Document.objects.create(
            workspace=self.workspace,
            title="Settlement procedure",
            original_filename=name,
            uploaded_by=self.user,
        )
        version = DocumentVersion.objects.create(
            document=document,
            number=number,
            original_filename=name,
            sha256=hashlib.sha256(content).hexdigest(),
            size_bytes=len(content),
            mime_type="text/markdown",
        )
        version.file.save(name, SimpleUploadedFile(name, content, content_type="text/markdown"), save=True)
        job = IngestionJob.objects.create(version=version)
        return document, version, job

    def add_chunk(self, version, vector=None, content="Analysts compare totals."):
        return Chunk.objects.create(
            workspace=self.workspace,
            version=version,
            ordinal=0,
            content=content,
            content_sha256=hashlib.sha256(content.encode()).hexdigest(),
            embedding=vector or [1.0] + [0.0] * 1535,
        )


class DocumentUploadAPITests(DocumentTestCase):
    def test_upload_is_workspace_scoped_and_enqueues_one_version(self):
        upload = SimpleUploadedFile("guide.md", b"# Settlement\n\nCompare the batch total.", content_type="text/markdown")
        with patch("apps.documents.services.process_document_version.delay") as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(
                    reverse("documents", kwargs={"slug": self.workspace.slug}),
                    {"file": upload, "title": "Settlement guide"},
                    format="multipart",
                )
        self.assertEqual(response.status_code, 202, response.data)
        version = DocumentVersion.objects.get(pk=response.data["id"])
        self.assertEqual(version.document.workspace, self.workspace)
        self.assertEqual(version.document.title, "Settlement guide")
        self.assertEqual(version.number, 1)
        self.assertTrue(version.file.name.startswith(f"workspaces/{self.workspace.id}/documents/"))
        self.assertEqual(version.ingestion_job.status, IngestionJob.Status.QUEUED)
        enqueue.assert_called_once_with(str(version.ingestion_job.id))

    def test_anonymous_upload_is_denied(self):
        self.client.force_authenticate(user=None)
        response = self.client.post(
            reverse("documents", kwargs={"slug": self.workspace.slug}),
            {"file": SimpleUploadedFile("guide.md", b"safe", content_type="text/markdown")},
            format="multipart",
        )
        self.assertEqual(response.status_code, 403)

    def test_member_cannot_upload_into_another_workspace(self):
        self.client.force_authenticate(user=get_user_model().objects.create_user(
            username="stranger", email="stranger@example.test", password="synthetic-password-2"
        ))
        response = self.client.post(
            reverse("documents", kwargs={"slug": self.workspace.slug}),
            {"file": SimpleUploadedFile("guide.md", b"safe", content_type="text/markdown")},
            format="multipart",
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(Document.objects.count(), 0)

    def test_upload_validates_extension_mime_signature_and_size(self):
        bad_extension = self.client.post(
            reverse("documents", kwargs={"slug": self.workspace.slug}),
            {"file": SimpleUploadedFile("notes.docx", b"not a document", content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
            format="multipart",
        )
        self.assertEqual(bad_extension.status_code, 400)
        bad_mime = self.client.post(
            reverse("documents", kwargs={"slug": self.workspace.slug}),
            {"file": SimpleUploadedFile("notes.txt", b"plain text", content_type="application/pdf")},
            format="multipart",
        )
        self.assertEqual(bad_mime.status_code, 400)
        bad_pdf = self.client.post(
            reverse("documents", kwargs={"slug": self.workspace.slug}),
            {"file": SimpleUploadedFile("notes.pdf", b"not a PDF", content_type="application/pdf")},
            format="multipart",
        )
        self.assertEqual(bad_pdf.status_code, 400)
        with override_settings(DOCUMENT_MAX_UPLOAD_BYTES=4):
            too_big = self.client.post(
                reverse("documents", kwargs={"slug": self.workspace.slug}),
                {"file": SimpleUploadedFile("notes.txt", b"12345", content_type="text/plain")},
                format="multipart",
            )
        self.assertEqual(too_big.status_code, 400)

    def test_versions_increment_without_replacing_active_version(self):
        document, first, _ = self.make_version()
        document.active_version = first
        document.save(update_fields=("active_version",))
        upload = SimpleUploadedFile("procedure-v2.md", b"# Updated\n\nNew procedure.", content_type="text/markdown")
        with patch("apps.documents.services.process_document_version.delay"):
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(reverse("document-version-create", kwargs={"document_id": document.id}), {"file": upload}, format="multipart")
        self.assertEqual(response.status_code, 202, response.data)
        document.refresh_from_db()
        self.assertEqual(response.data["number"], 2)
        self.assertEqual(document.active_version_id, first.id)
        detail = self.client.get(reverse("document-detail", kwargs={"document_id": document.id}))
        self.assertEqual([row["number"] for row in detail.data["version_history"]], [2, 1])
        self.assertEqual(detail.data["active_version"]["id"], str(first.id))

    def test_delete_removes_document_from_list_and_deletes_stored_file(self):
        document, version, _ = self.make_version()
        stored_name = version.file.name
        storage = version.file.storage
        self.assertTrue(storage.exists(stored_name))
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.delete(reverse("document-detail", kwargs={"document_id": document.id}))
        self.assertEqual(response.status_code, 204)
        self.assertFalse(storage.exists(stored_name))
        self.assertFalse(Document.objects.filter(id=document.id).exists())

    def test_retry_is_refused_while_a_worker_is_processing(self):
        document, _, job = self.make_version()
        IngestionJob.objects.filter(id=job.id).update(
            status=IngestionJob.Status.PROCESSING, started_at=timezone.now() - timedelta(minutes=9))
        with patch("apps.documents.services.process_document_version.delay") as delay:
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(reverse("document-retry", kwargs={"document_id": document.id}))
        self.assertEqual(response.status_code, 409)
        delay.assert_not_called()
        detail = self.client.get(reverse("document-detail", kwargs={"document_id": document.id}))
        self.assertFalse(detail.data["latest_version"]["can_retry"])

    def test_job_stalled_by_a_killed_worker_can_be_retried(self):
        document, version, job = self.make_version()
        IngestionJob.objects.filter(id=job.id).update(
            status=IngestionJob.Status.PROCESSING, started_at=timezone.now() - timedelta(minutes=10), attempts=1)
        detail = self.client.get(reverse("document-detail", kwargs={"document_id": document.id}))
        self.assertTrue(detail.data["latest_version"]["can_retry"])
        with patch("apps.documents.services.process_document_version.delay") as delay:
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(reverse("document-retry", kwargs={"document_id": document.id}))
        self.assertEqual(response.status_code, 202, response.data)
        delay.assert_called_once_with(str(job.id))
        with patch("apps.documents.tasks.get_provider", return_value=FakeProvider()):
            result = process_document_version.run(str(job.id))
        self.assertEqual(result["status"], "succeeded")
        document.refresh_from_db()
        self.assertEqual(document.active_version_id, version.id)


class IngestionTaskTests(DocumentTestCase):
    def test_database_constraints_reject_invalid_document_and_job_status(self):
        document, version, job = self.make_version()
        with self.assertRaises(IntegrityError), transaction.atomic():
            DocumentVersion.objects.filter(pk=version.pk).update(status="unknown")
        with self.assertRaises(IntegrityError), transaction.atomic():
            IngestionJob.objects.filter(pk=job.pk).update(status="unknown")
        with self.assertRaises(IntegrityError), transaction.atomic():
            DocumentVersion.objects.create(
                document=document, number=1, original_filename="duplicate.md", sha256="0" * 64,
                size_bytes=1, mime_type="text/markdown",
            )

    def test_chunk_schema_rejects_duplicate_ordinals_and_wrong_vector_dimensions(self):
        _, version, _ = self.make_version()
        self.add_chunk(version)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.add_chunk(version, content="Duplicate ordinal.")
        with self.assertRaises(DatabaseError), transaction.atomic():
            Chunk.objects.create(
                workspace=self.workspace, version=version, ordinal=1,
                content="Bad vector dimension.", content_sha256="0" * 64, embedding=[1.0, 0.0],
            )

    def test_task_indexes_and_activates_then_second_delivery_is_idempotent(self):
        document, version, job = self.make_version()
        provider = FakeProvider()
        with patch("apps.documents.tasks.get_provider", return_value=provider):
            first = process_document_version.run(str(job.id))
            second = process_document_version.run(str(job.id))
        self.assertEqual(first["status"], "succeeded")
        self.assertEqual(first["chunks"], 1)
        self.assertTrue(second["idempotent"])
        document.refresh_from_db(); version.refresh_from_db(); job.refresh_from_db()
        self.assertEqual(document.active_version_id, version.id)
        self.assertEqual(version.status, DocumentVersion.Status.READY)
        self.assertEqual(job.status, IngestionJob.Status.SUCCEEDED)
        self.assertEqual(job.attempts, 1)
        self.assertEqual(Chunk.objects.filter(version=version).count(), 1)
        self.assertEqual(provider.embed_calls, 1)

    def test_version_failure_preserves_old_active_index(self):
        document, previous, _ = self.make_version()
        previous.status = DocumentVersion.Status.READY
        previous.embedding_provider = "test"
        previous.embedding_model = "synthetic-hash-v1"
        previous.embedding_dimensions = 1536
        previous.save()
        document.active_version = previous
        document.save(update_fields=("active_version",))
        old_chunk = self.add_chunk(previous)
        content = b"# Updated\n\nNew procedure."
        new_version = DocumentVersion.objects.create(
            document=document, number=2, original_filename="updated.md",
            sha256=hashlib.sha256(content).hexdigest(), size_bytes=len(content), mime_type="text/markdown",
        )
        new_version.file.save("updated.md", SimpleUploadedFile("updated.md", content, content_type="text/markdown"), save=True)
        job = IngestionJob.objects.create(version=new_version)
        with patch("apps.documents.tasks.get_provider", side_effect=ProviderNotConfigured()):
            result = process_document_version.run(str(job.id))
        self.assertEqual(result["status"], "failed")
        document.refresh_from_db()
        self.assertEqual(document.active_version_id, previous.id)
        self.assertTrue(Chunk.objects.filter(pk=old_chunk.pk).exists())
        self.assertEqual(DocumentVersion.objects.get(pk=new_version.pk).status, DocumentVersion.Status.FAILED)

    def test_transient_provider_failure_is_retried_and_then_indexes(self):
        _, _, job = self.make_version()
        provider = FakeProvider(embed_error=ProviderUnavailable())
        with patch("apps.documents.tasks.get_provider", return_value=provider):
            with self.assertRaises(ProviderUnavailable):
                process_document_version.run(str(job.id))
            job.refresh_from_db()
            self.assertEqual(job.status, IngestionJob.Status.QUEUED)
            result = process_document_version.run(str(job.id))
        self.assertEqual(result["status"], "succeeded")
        job.refresh_from_db()
        self.assertEqual(job.attempts, 2)

    def test_parse_failure_is_terminal_and_does_not_activate(self):
        document, version, job = self.make_version(name="bad.md", content=b"\xff\xfe")
        with patch("apps.documents.tasks.get_provider", return_value=FakeProvider()):
            result = process_document_version.run(str(job.id))
        self.assertEqual(result["status"], "failed")
        document.refresh_from_db()
        self.assertIsNone(document.active_version_id)
