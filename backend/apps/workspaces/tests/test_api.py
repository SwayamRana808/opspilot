from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.workspaces.models import Workspace, WorkspaceMembership


User = get_user_model()


class CurrentWorkspacesPermissionTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.member = User.objects.create_user(
            username="member",
            email="member@example.test",
            password="synthetic-test-password",
        )
        self.member_workspace = Workspace.objects.create(name="Member Workspace", slug="member-workspace")
        WorkspaceMembership.objects.create(
            user=self.member,
            workspace=self.member_workspace,
            role=WorkspaceMembership.Role.MEMBER,
        )

        self.other_user = User.objects.create_user(
            username="other",
            email="other@example.test",
            password="synthetic-test-password",
        )
        self.other_workspace = Workspace.objects.create(name="Other Workspace", slug="other-workspace")
        WorkspaceMembership.objects.create(
            user=self.other_user,
            workspace=self.other_workspace,
            role=WorkspaceMembership.Role.OWNER,
        )

    def test_anonymous_user_cannot_list_workspaces(self):
        response = self.client.get("/api/workspaces/")

        self.assertEqual(response.status_code, 403)

    def test_authenticated_user_sees_only_their_memberships(self):
        self.client.force_authenticate(user=self.member)

        response = self.client.get("/api/workspaces/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data,
            [
                {
                    "workspace_id": self.member_workspace.pk,
                    "workspace_name": "Member Workspace",
                    "workspace_slug": "member-workspace",
                    "role": WorkspaceMembership.Role.MEMBER,
                }
            ],
        )
        self.assertNotContains(response, "Other Workspace")

    def test_browser_supplied_workspace_id_does_not_expand_scope(self):
        self.client.force_authenticate(user=self.member)

        response = self.client.get(
            "/api/workspaces/",
            {"workspace_id": self.other_workspace.pk},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["workspace_id"], self.member_workspace.pk)

    def test_superuser_without_membership_does_not_bypass_workspace_scope(self):
        superuser = User.objects.create_superuser(
            username="admin",
            email="admin@example.test",
            password="synthetic-test-password",
        )
        self.client.force_authenticate(user=superuser)

        response = self.client.get("/api/workspaces/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, [])
