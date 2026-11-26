from pathlib import Path

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand, CommandError

from apps.documents.models import Document
from apps.documents.services import create_document_upload, create_document_version
from apps.documents.validators import sha256_upload
from apps.workspaces.models import Workspace, WorkspaceMembership


class Command(BaseCommand):
    help = "Queue indexing for the bundled fictional Northstar procedure documents."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", default="northstar-payments")

    def handle(self, *args, **options):
        try:
            workspace = Workspace.objects.get(slug=options["workspace"])
        except Workspace.DoesNotExist as exc:
            raise CommandError("Workspace not found. Create it with setup_demo first.") from exc
        membership = WorkspaceMembership.objects.filter(workspace=workspace, role=WorkspaceMembership.Role.OWNER).select_related("user").first()
        if membership is None:
            raise CommandError("The workspace needs an owner before synthetic documents can be added.")
        source_dir = Path(settings.BASE_DIR) / "synthetic_data" / "documents"
        count = 0
        for path in sorted(source_dir.glob("*.md")):
            content = path.read_bytes()
            upload = SimpleUploadedFile(path.name, content, content_type="text/markdown")
            sha256 = sha256_upload(upload)
            document = Document.objects.filter(workspace=workspace, original_filename=path.name).first()
            if document:
                current = document.versions.order_by("-number").first()
                if current and current.sha256 == sha256:
                    self.stdout.write(f"Skipped unchanged: {path.name}")
                    continue
                create_document_version(document=document, uploaded=upload, sha256=sha256)
            else:
                create_document_upload(
                    user=membership.user,
                    workspace=workspace,
                    uploaded=upload,
                    title=path.stem.replace("-", " ").title(),
                    sha256=sha256,
                )
            count += 1
            self.stdout.write(f"Queued: {path.name}")
        self.stdout.write(self.style.SUCCESS(f"Queued {count} synthetic document(s)."))
