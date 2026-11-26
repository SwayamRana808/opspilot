import codecs
import hashlib

from django.conf import settings
from rest_framework import serializers


def validate_uploaded_document(uploaded) -> None:
    name = uploaded.name or ""
    extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if extension not in {"pdf", "txt", "md", "markdown"}:
        raise serializers.ValidationError("Upload a PDF, TXT, or Markdown document.")
    if uploaded.size <= 0 or uploaded.size > settings.DOCUMENT_MAX_UPLOAD_BYTES:
        raise serializers.ValidationError("File must be non-empty and at most 10 MiB.")
    mime = (uploaded.content_type or "").lower().split(";", 1)[0].strip()
    allowed = {
        "pdf": {"application/pdf", "application/octet-stream"},
        "txt": {"text/plain", "application/octet-stream"},
        "md": {"text/markdown", "text/x-markdown", "text/plain", "application/octet-stream"},
        "markdown": {"text/markdown", "text/x-markdown", "text/plain", "application/octet-stream"},
    }
    if mime not in allowed[extension]:
        raise serializers.ValidationError("The file content type does not match its extension.")
    uploaded.seek(0)
    initial = uploaded.read(16)
    uploaded.seek(0)
    if extension == "pdf":
        if not initial.startswith(b"%PDF-"):
            raise serializers.ValidationError("The file does not contain a valid PDF header.")
        return
    try:
        decoder = codecs.getincrementaldecoder("utf-8-sig")()
        for block in uploaded.chunks():
            decoder.decode(block)
        decoder.decode(b"", final=True)
    except UnicodeDecodeError as exc:
        raise serializers.ValidationError("Text documents must use UTF-8 encoding.") from exc
    finally:
        uploaded.seek(0)


def sha256_upload(uploaded) -> str:
    digest = hashlib.sha256()
    for block in uploaded.chunks():
        digest.update(block)
    uploaded.seek(0)
    return digest.hexdigest()
