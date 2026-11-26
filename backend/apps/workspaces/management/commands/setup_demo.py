import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.workspaces.models import Workspace, WorkspaceMembership


class Command(BaseCommand):
    help = "Create the fictional Northstar Payments workspace and an explicitly configured demo user."

    @transaction.atomic
    def handle(self, *args, **options):
        email = os.environ.get("DEMO_USER_EMAIL", "").strip().lower()
        password = os.environ.get("DEMO_USER_PASSWORD", "")
        if not email or not password:
            raise CommandError("Set DEMO_USER_EMAIL and DEMO_USER_PASSWORD explicitly before running setup_demo.")
        if len(password) < 12:
            raise CommandError("DEMO_USER_PASSWORD must contain at least 12 characters.")

        workspace, _ = Workspace.objects.get_or_create(
            slug="northstar-payments",
            defaults={"name": "Northstar Payments", "is_demo": True},
        )
        user_model = get_user_model()
        user, created = user_model.objects.get_or_create(
            email=email,
            defaults={"username": email, "is_active": True},
        )
        if created:
            user.set_password(password)
            user.save(update_fields=["password"])
        elif not user.check_password(password):
            raise CommandError("A user with this email already exists; refusing to change its password.")
        WorkspaceMembership.objects.get_or_create(
            user=user,
            workspace=workspace,
            defaults={"role": WorkspaceMembership.Role.OWNER},
        )
        self.stdout.write(self.style.SUCCESS(f"Demo workspace is ready; user {'created' if created else 'verified'}: {email}"))
