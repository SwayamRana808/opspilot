from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.documents.models import Document, DocumentVersion, IngestionJob
from apps.documents.serializers import DocumentSerializer, DocumentUploadSerializer, DocumentVersionSerializer
from apps.documents.services import accessible_workspace, create_document_upload, create_document_version, enqueue_retry


def scoped_documents(user):
    return Document.objects.filter(workspace__memberships__user=user).distinct()


def with_version_history(queryset):
    return queryset.prefetch_related(Prefetch(
        "versions",
        queryset=DocumentVersion.objects.select_related("ingestion_job").order_by("-number")[:20],
        to_attr="version_history_rows",
    ))


def scoped_document(user, document_id):
    return get_object_or_404(with_version_history(scoped_documents(user).select_related("workspace", "active_version__ingestion_job")), id=document_id)


class DocumentListCreateView(APIView):
    permission_classes = (IsAuthenticated,)
    parser_classes = (MultiPartParser, FormParser)

    def get(self, request, slug):
        workspace = accessible_workspace(request.user, slug)
        documents = with_version_history(Document.objects.filter(workspace=workspace).select_related("active_version__ingestion_job"))
        return Response(DocumentSerializer(documents, many=True).data)

    def post(self, request, slug):
        workspace = accessible_workspace(request.user, slug)
        serializer = DocumentUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        uploaded = serializer.validated_data["file"]
        from apps.documents.validators import sha256_upload

        version = create_document_upload(
            user=request.user,
            workspace=workspace,
            uploaded=uploaded,
            title=serializer.validated_data.get("title", ""),
            sha256=sha256_upload(uploaded),
        )
        version = DocumentVersion.objects.select_related("ingestion_job").get(pk=version.pk)
        return Response(DocumentVersionSerializer(version).data, status=status.HTTP_202_ACCEPTED)


class DocumentDetailView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, document_id):
        return Response(DocumentSerializer(scoped_document(request.user, document_id)).data)

    def delete(self, request, document_id):
        document = scoped_document(request.user, document_id)
        file_names = list(document.versions.exclude(file="").values_list("file", flat=True))
        storage = DocumentVersion._meta.get_field("file").storage
        with transaction.atomic():
            document.delete()
            transaction.on_commit(lambda: [storage.delete(name) for name in file_names])
        return Response(status=status.HTTP_204_NO_CONTENT)


class DocumentVersionCreateView(APIView):
    permission_classes = (IsAuthenticated,)
    parser_classes = (MultiPartParser, FormParser)

    def post(self, request, document_id):
        document = scoped_document(request.user, document_id)
        serializer = DocumentUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        uploaded = serializer.validated_data["file"]
        from apps.documents.validators import sha256_upload

        version = create_document_version(document=document, uploaded=uploaded, sha256=sha256_upload(uploaded))
        version = DocumentVersion.objects.select_related("ingestion_job").get(pk=version.pk)
        return Response(DocumentVersionSerializer(version).data, status=status.HTTP_202_ACCEPTED)


class DocumentRetryView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, document_id):
        document = scoped_document(request.user, document_id)
        version = document.versions.order_by("-number").first()
        if not version:
            return Response({"detail": "Document has no version."}, status=status.HTTP_409_CONFLICT)
        job = IngestionJob.objects.get(version=version)
        if job.status not in {IngestionJob.Status.FAILED, IngestionJob.Status.QUEUED}:
            return Response({"detail": "Only failed or queued ingestion jobs can be retried."}, status=status.HTTP_409_CONFLICT)
        enqueue_retry(job)
        return Response({"job_id": str(job.id), "status": "queued"}, status=status.HTTP_202_ACCEPTED)


class DocumentReprocessView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, document_id):
        document = scoped_document(request.user, document_id)
        active = document.active_version
        if active is None:
            return Response({"detail": "Document has no active version to reprocess."}, status=status.HTTP_409_CONFLICT)
        active.file.open("rb")
        try:
            contents = active.file.read()
        finally:
            active.file.close()
        clone = ContentFile(contents, name=active.original_filename)
        clone.content_type = active.mime_type
        import hashlib

        version = create_document_version(document=document, uploaded=clone, sha256=hashlib.sha256(contents).hexdigest())
        version = DocumentVersion.objects.select_related("ingestion_job").get(pk=version.pk)
        return Response(DocumentVersionSerializer(version).data, status=status.HTTP_202_ACCEPTED)
