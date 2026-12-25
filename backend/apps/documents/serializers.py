from rest_framework import serializers

from apps.documents.models import Document, DocumentVersion


class DocumentUploadSerializer(serializers.Serializer):
    file = serializers.FileField()
    title = serializers.CharField(max_length=240, required=False, allow_blank=True)

    def validate_file(self, uploaded):
        from apps.documents.validators import validate_uploaded_document

        validate_uploaded_document(uploaded)
        return uploaded


class DocumentVersionSerializer(serializers.ModelSerializer):
    job_status = serializers.CharField(source="ingestion_job.status", read_only=True)
    error_code = serializers.CharField(source="ingestion_job.error_code", read_only=True)
    can_retry = serializers.BooleanField(source="ingestion_job.can_retry", read_only=True)

    class Meta:
        model = DocumentVersion
        fields = ("id", "number", "original_filename", "size_bytes", "mime_type", "status", "job_status", "error_code", "can_retry", "created_at", "indexed_at")


class DocumentSerializer(serializers.ModelSerializer):
    active_version = DocumentVersionSerializer(read_only=True)
    latest_version = serializers.SerializerMethodField()
    version_history = serializers.SerializerMethodField()

    class Meta:
        model = Document
        fields = ("id", "title", "original_filename", "active_version", "latest_version", "version_history", "created_at", "updated_at")

    def get_latest_version(self, document):
        versions = getattr(document, "version_history_rows", None)
        if versions is None:
            version = document.versions.select_related("ingestion_job").order_by("-number").first()
        else:
            version = versions[0] if versions else None
        return DocumentVersionSerializer(version).data if version else None

    def get_version_history(self, document):
        versions = getattr(document, "version_history_rows", None)
        if versions is None:
            versions = document.versions.select_related("ingestion_job").order_by("-number")[:20]
        return DocumentVersionSerializer(versions, many=True).data
