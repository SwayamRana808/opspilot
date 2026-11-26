import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.workspaces.models import Workspace, WorkspaceMembership


class SessionAuthTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="demo-analyst", email="demo@example.test", password="synthetic-test-password"
        )
        self.workspace = Workspace.objects.create(name="Northstar Payments", slug="northstar-payments", is_demo=True)
        WorkspaceMembership.objects.create(user=self.user, workspace=self.workspace, role=WorkspaceMembership.Role.OWNER)

    def test_login_requires_csrf_and_returns_rotated_token(self):
        client = APIClient(enforce_csrf_checks=True)
        denied = client.post(reverse("login"), {"email": self.user.email, "password": "synthetic-test-password"}, format="json")
        self.assertEqual(denied.status_code, 403)
        csrf = client.get(reverse("csrf-token"))
        self.assertEqual(csrf.status_code, 200)
        self.assertIn("csrftoken", csrf.cookies)
        csrf_data = json.loads(csrf.content)
        signed_in = client.post(
            reverse("login"),
            {"email": self.user.email, "password": "synthetic-test-password"},
            format="json",
            HTTP_X_CSRFTOKEN=csrf_data["csrfToken"],
        )
        self.assertEqual(signed_in.status_code, 200, signed_in.content)
        self.assertIn("sessionid", signed_in.cookies)
        self.assertTrue(signed_in.cookies["sessionid"]["httponly"])
        signed_in_data = json.loads(signed_in.content)
        self.assertIn("csrfToken", signed_in_data)
        identity = client.get(reverse("current-user"))
        self.assertEqual(identity.status_code, 200)
        self.assertEqual(json.loads(identity.content)["workspaces"][0]["slug"], self.workspace.slug)
        logged_out = client.post(reverse("logout"), HTTP_X_CSRFTOKEN=signed_in_data["csrfToken"])
        self.assertEqual(logged_out.status_code, 200)
        expired_identity = client.get(reverse("current-user"))
        self.assertEqual(expired_identity.status_code, 403)

    def test_current_user_requires_a_session_and_expired_session_is_rejected(self):
        client = APIClient(enforce_csrf_checks=True)
        anonymous = client.get(reverse("current-user"))
        self.assertEqual(anonymous.status_code, 403)

        csrf_token = json.loads(client.get(reverse("csrf-token")).content)["csrfToken"]
        client.post(
            reverse("login"),
            {"email": self.user.email, "password": "synthetic-test-password"},
            format="json",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        session_key = client.session.session_key
        self.assertIsNotNone(session_key)
        Session.objects.filter(session_key=session_key).delete()

        expired = client.get(reverse("current-user"))
        self.assertEqual(expired.status_code, 403)

    def test_invalid_credentials_have_safe_response(self):
        client = APIClient(enforce_csrf_checks=True)
        token = json.loads(client.get(reverse("csrf-token")).content)["csrfToken"]
        response = client.post(
            reverse("login"), {"email": self.user.email, "password": "wrong"}, format="json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(json.loads(response.content)["detail"], "Email or password is incorrect.")
        self.assertNotIn("sessionid", response.cookies)

    def test_current_user_returns_only_authorized_workspace_memberships(self):
        other_user = get_user_model().objects.create_user(
            username="other-analyst", email="other@example.test", password="synthetic-test-password"
        )
        other_workspace = Workspace.objects.create(name="Other Workspace", slug="other-workspace")
        WorkspaceMembership.objects.create(
            user=other_user, workspace=other_workspace, role=WorkspaceMembership.Role.OWNER
        )

        client = APIClient()
        client.force_authenticate(user=self.user)
        response = client.get(reverse("current-user"))

        self.assertEqual(response.status_code, 200)
        workspaces = json.loads(response.content)["workspaces"]
        self.assertEqual([workspace["slug"] for workspace in workspaces], [self.workspace.slug])
        self.assertNotIn(other_workspace.slug, [workspace["slug"] for workspace in workspaces])


class SessionFlowTests(TestCase):
    """End-to-end session behaviour as the browser sees it through the Next.js proxy.

    Every request uses a real CSRF token and session cookie; nothing is force-authenticated.
    """

    password = "synthetic-test-password"

    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="analyst", email="analyst@example.test", password=self.password)
        self.workspace = Workspace.objects.create(name="Northstar Payments", slug="northstar-payments")
        WorkspaceMembership.objects.create(user=self.user, workspace=self.workspace, role=WorkspaceMembership.Role.MEMBER)
        other = User.objects.create_user(username="outsider", email="outsider@example.test", password=self.password)
        self.other_workspace = Workspace.objects.create(name="Other Workspace", slug="other-workspace")
        WorkspaceMembership.objects.create(user=other, workspace=self.other_workspace, role=WorkspaceMembership.Role.OWNER)
        self.client = APIClient(enforce_csrf_checks=True)

    def csrf(self):
        return json.loads(self.client.get(reverse("csrf-token")).content)["csrfToken"]

    def sign_in(self, **extra):
        response = self.client.post(
            reverse("login"), {"email": self.user.email, "password": self.password}, format="json",
            HTTP_X_CSRFTOKEN=self.csrf(), **extra,
        )
        self.assertEqual(response.status_code, 200, response.content)
        return json.loads(response.content)["csrfToken"]

    def test_csrf_endpoint_sets_a_readable_lax_cookie_and_returns_a_token(self):
        response = self.client.get(reverse("csrf-token"))
        self.assertEqual(response.status_code, 200)
        cookie = response.cookies["csrftoken"]
        self.assertFalse(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")
        self.assertTrue(json.loads(response.content)["csrfToken"])
        # CSRF middleware rejects a token-less POST before the GET-only method check runs.
        self.assertEqual(self.client.post(reverse("csrf-token")).status_code, 403)
        self.assertEqual(self.client.post(reverse("csrf-token"), HTTP_X_CSRFTOKEN=self.csrf()).status_code, 405)

    def test_unauthenticated_requests_are_rejected_without_data(self):
        for url in (reverse("current-user"), "/api/workspaces/", f"/api/workspaces/{self.workspace.slug}/documents/"):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 403)
                self.assertNotIn(self.workspace.slug, response.content.decode())

    def test_login_validates_input_and_rejects_unknown_users_safely(self):
        token = self.csrf()
        missing = self.client.post(reverse("login"), {"email": self.user.email}, format="json", HTTP_X_CSRFTOKEN=token)
        self.assertEqual(missing.status_code, 400)
        malformed = self.client.post(reverse("login"), "not json", content_type="application/json", HTTP_X_CSRFTOKEN=token)
        self.assertEqual(malformed.status_code, 400)
        unknown = self.client.post(
            reverse("login"), {"email": "nobody@example.test", "password": self.password}, format="json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(unknown.status_code, 400)
        self.assertEqual(json.loads(unknown.content)["detail"], "Email or password is incorrect.")
        self.assertNotIn("sessionid", unknown.cookies)
        self.assertEqual(self.client.get(reverse("login")).status_code, 405)

    def test_login_email_is_case_insensitive_and_trimmed(self):
        response = self.client.post(
            reverse("login"), {"email": "  ANALYST@example.test ", "password": self.password}, format="json",
            HTTP_X_CSRFTOKEN=self.csrf(),
        )
        self.assertEqual(response.status_code, 200, response.content)

    # Pinned so the test does not depend on the developer's DJANGO_CSRF_TRUSTED_ORIGINS.
    @override_settings(CSRF_TRUSTED_ORIGINS=["http://localhost:3000"])
    def test_login_accepts_trusted_proxy_origin_and_rejects_foreign_origin(self):
        foreign = self.client.post(
            reverse("login"), {"email": self.user.email, "password": self.password}, format="json",
            HTTP_X_CSRFTOKEN=self.csrf(), HTTP_ORIGIN="http://evil.example",
        )
        self.assertEqual(foreign.status_code, 403)
        self.sign_in(HTTP_ORIGIN="http://localhost:3000")

    def test_session_grants_access_to_member_workspace_only(self):
        token = self.sign_in()
        workspaces = self.client.get("/api/workspaces/")
        self.assertEqual(workspaces.status_code, 200)
        self.assertNotIn(self.other_workspace.slug, workspaces.content.decode())
        for path in ("documents", "conversations", "traces"):
            with self.subTest(own=path):
                self.assertEqual(self.client.get(f"/api/workspaces/{self.workspace.slug}/{path}/").status_code, 200)
        created = self.client.post(
            f"/api/workspaces/{self.workspace.slug}/conversations/", {}, format="json", HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(created.status_code, 201, created.content)

        for path in ("documents", "conversations", "traces"):
            with self.subTest(other=path):
                self.assertEqual(self.client.get(f"/api/workspaces/{self.other_workspace.slug}/{path}/").status_code, 404)
        denied = self.client.post(
            f"/api/workspaces/{self.other_workspace.slug}/conversations/", {}, format="json", HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(denied.status_code, 404)

    def test_authenticated_mutation_still_requires_csrf_token(self):
        self.sign_in()
        response = self.client.post(f"/api/workspaces/{self.workspace.slug}/conversations/", {}, format="json")
        self.assertEqual(response.status_code, 403)

    def test_login_rotates_the_session_key(self):
        self.client.get(reverse("csrf-token"))
        session = self.client.session
        session["pre_login"] = True
        session.save()
        self.client.cookies["sessionid"] = session.session_key
        before = session.session_key
        self.sign_in()
        self.assertNotEqual(self.client.cookies["sessionid"].value, before)

    def test_logout_invalidates_the_session_server_side(self):
        token = self.sign_in()
        replayed_cookie = self.client.cookies["sessionid"].value
        self.assertEqual(self.client.post(reverse("logout"), HTTP_X_CSRFTOKEN=token).status_code, 200)
        replay = APIClient()
        replay.cookies["sessionid"] = replayed_cookie
        self.assertEqual(replay.get(reverse("current-user")).status_code, 403)
        self.assertEqual(replay.get(f"/api/workspaces/{self.workspace.slug}/documents/").status_code, 403)

    def test_logout_requires_csrf_and_an_active_session(self):
        self.sign_in()
        self.assertEqual(self.client.post(reverse("logout")).status_code, 403)
        self.assertEqual(self.client.get(reverse("current-user")).status_code, 200)
        anonymous = APIClient(enforce_csrf_checks=True)
        token = json.loads(anonymous.get(reverse("csrf-token")).content)["csrfToken"]
        self.assertEqual(anonymous.post(reverse("logout"), HTTP_X_CSRFTOKEN=token).status_code, 401)

    def test_session_past_its_expiry_date_is_rejected_and_can_be_renewed(self):
        self.sign_in()
        session_key = self.client.cookies["sessionid"].value
        Session.objects.filter(session_key=session_key).update(expire_date=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.client.get(reverse("current-user")).status_code, 403)
        self.assertEqual(self.client.get(f"/api/workspaces/{self.workspace.slug}/documents/").status_code, 403)
        self.sign_in()
        self.assertEqual(self.client.get(reverse("current-user")).status_code, 200)

