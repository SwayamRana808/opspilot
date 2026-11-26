from django.contrib.auth import authenticate, get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from apps.workspaces.models import Workspace, WorkspaceMembership


User = get_user_model()


class UserModelTests(TestCase):
    def test_email_is_the_login_identifier_and_password_is_hashed(self):
        user = User.objects.create_user(
            username="analyst-one",
            email="analyst@example.test",
            password="synthetic-test-password",
        )

        self.assertEqual(User.USERNAME_FIELD, "email")
        self.assertTrue(user.check_password("synthetic-test-password"))
        self.assertNotEqual(user.password, "synthetic-test-password")
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertEqual(authenticate(email="analyst@example.test", password="synthetic-test-password"), user)

    def test_email_must_be_unique_in_the_database(self):
        User.objects.create_user(
            username="analyst-one",
            email="analyst@example.test",
            password="synthetic-test-password",
        )

        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create_user(
                username="analyst-two",
                email="analyst@example.test",
                password="another-synthetic-password",
            )

    def test_invalid_email_fails_model_validation(self):
        user = User(username="analyst", email="not-an-email")

        with self.assertRaises(ValidationError):
            user.full_clean()


class WorkspaceMembershipModelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="member",
            email="member@example.test",
            password="synthetic-test-password",
        )
        self.workspace = Workspace.objects.create(name="Northstar Payments", slug="northstar-payments")
        self.membership = WorkspaceMembership.objects.create(
            user=self.user,
            workspace=self.workspace,
            role=WorkspaceMembership.Role.OWNER,
        )

    def test_membership_relationships_are_available_from_both_sides(self):
        self.assertEqual(self.user.workspace_memberships.get(), self.membership)
        self.assertEqual(self.workspace.memberships.get(), self.membership)
        self.assertEqual(self.membership.user, self.user)
        self.assertEqual(self.membership.workspace, self.workspace)

    def test_duplicate_user_workspace_membership_is_rejected_by_database(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            WorkspaceMembership.objects.create(user=self.user, workspace=self.workspace)

    def test_invalid_membership_role_fails_model_validation(self):
        membership = WorkspaceMembership(user=self.user, workspace=self.workspace, role="admin")

        with self.assertRaises(ValidationError):
            membership.full_clean()

    def test_invalid_membership_role_is_rejected_by_database_constraint(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            WorkspaceMembership.objects.filter(pk=self.membership.pk).update(role="admin")

    def test_workspace_name_and_slug_are_validated(self):
        invalid_workspace = Workspace(name="", slug="not a valid slug")

        with self.assertRaises(ValidationError) as error:
            invalid_workspace.full_clean()

        self.assertIn("name", error.exception.message_dict)
        self.assertIn("slug", error.exception.message_dict)

    def test_workspace_name_and_slug_are_unique_in_the_database(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Workspace.objects.create(name="Northstar Payments", slug="another-slug")

        with self.assertRaises(IntegrityError), transaction.atomic():
            Workspace.objects.create(name="Another Workspace", slug="northstar-payments")

    def test_deleting_user_or_workspace_cascades_to_membership(self):
        self.user.delete()
        self.assertFalse(WorkspaceMembership.objects.filter(pk=self.membership.pk).exists())

        other_user = User.objects.create_user(
            username="member-two",
            email="member-two@example.test",
            password="synthetic-test-password",
        )
        membership = WorkspaceMembership.objects.create(user=other_user, workspace=self.workspace)
        self.workspace.delete()
        self.assertFalse(WorkspaceMembership.objects.filter(pk=membership.pk).exists())
