import hashlib
import tempfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from apps.assistant.models import AssistantTrace, Conversation, Message
from apps.documents.models import Chunk, Document, DocumentVersion
from apps.llm.providers import GroundedAnswer
from apps.retrieval.services import answer_question, retrieve
from apps.workspaces.models import Workspace, WorkspaceMembership


class FakeProvider:
    name = "test"
    embedding_model = "synthetic-hash-v1"
    chat_model = "mock-grounded-v1"
    dimensions = 1536

    def __init__(self, vector=None, citation_mode="first"):
        self.vector = vector or ([1.0] + [0.0] * 1535)
        self.citation_mode = citation_mode
        self.answer_calls = 0

    def embed(self, texts):
        return [self.vector[:] for _ in texts]

    def answer(self, question, evidence, history=None):
        self.answer_calls += 1
        if self.citation_mode == "invalid":
            citation_ids = ["not-a-retrieved-chunk"]
        elif self.citation_mode == "none":
            citation_ids = []
        else:
            citation_ids = [evidence[0]["chunk_id"]]
        return GroundedAnswer(answer="Fictional procedure answer.", citation_chunk_ids=citation_ids, abstain=False), 7, 9


class DocQATestCase(TestCase):
    def setUp(self):
        self.media = tempfile.TemporaryDirectory()
        self.settings = override_settings(MEDIA_ROOT=self.media.name, RAG_MAX_COSINE_DISTANCE=0.45)
        self.settings.enable()
        user_model = get_user_model()
        self.user = user_model.objects.create_user(username="analyst", email="analyst@example.test", password="synthetic-password-3")
        self.workspace = Workspace.objects.create(name="Workspace A", slug="workspace-a")
        WorkspaceMembership.objects.create(user=self.user, workspace=self.workspace, role=WorkspaceMembership.Role.MEMBER)
        self.other_user = user_model.objects.create_user(username="other", email="other@example.test", password="synthetic-password-4")
        self.other_workspace = Workspace.objects.create(name="Workspace B", slug="workspace-b")
        WorkspaceMembership.objects.create(user=self.other_user, workspace=self.other_workspace, role=WorkspaceMembership.Role.OWNER)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def tearDown(self):
        self.settings.disable()
        self.media.cleanup()

    def make_indexed_document(self, workspace=None, *, content="Settlement reports must be reconciled.", vector=None):
        workspace = workspace or self.workspace
        document = Document.objects.create(workspace=workspace, title="Reconciliation", original_filename="reconciliation.md", uploaded_by=self.user)
        data = content.encode()
        version = DocumentVersion.objects.create(
            document=document, number=1, original_filename="reconciliation.md", sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data), mime_type="text/markdown", status=DocumentVersion.Status.READY,
            embedding_provider="test", embedding_model="synthetic-hash-v1", embedding_dimensions=1536,
        )
        version.file.save("reconciliation.md", SimpleUploadedFile("reconciliation.md", data, content_type="text/markdown"), save=True)
        document.active_version = version
        document.save(update_fields=("active_version",))
        chunk = Chunk.objects.create(
            workspace=workspace, version=version, ordinal=0, content=content,
            content_sha256=hashlib.sha256(data).hexdigest(), page_number=2, section="Reconciliation",
            embedding=vector or [1.0] + [0.0] * 1535,
        )
        return document, version, chunk

    def test_retrieval_filters_by_workspace_and_active_version(self):
        document, old_version, old_chunk = self.make_indexed_document()
        new_content = "Updated active version statement.".encode()
        new_version = DocumentVersion.objects.create(
            document=document, number=2, original_filename="reconciliation-v2.md", sha256=hashlib.sha256(new_content).hexdigest(),
            size_bytes=len(new_content), mime_type="text/markdown", status=DocumentVersion.Status.READY,
            embedding_provider="test", embedding_model="synthetic-hash-v1", embedding_dimensions=1536,
        )
        new_version.file.save("reconciliation-v2.md", SimpleUploadedFile("reconciliation-v2.md", new_content), save=True)
        active_chunk = Chunk.objects.create(
            workspace=self.workspace, version=new_version, ordinal=0, content=new_content.decode(),
            content_sha256=hashlib.sha256(new_content).hexdigest(), embedding=[1.0] + [0.0] * 1535,
        )
        document.active_version = new_version
        document.save(update_fields=("active_version",))
        _, _, foreign_chunk = self.make_indexed_document(self.other_workspace, content="Foreign workspace evidence.")
        results, _ = retrieve(workspace_id=self.workspace.id, query_vector=[1.0] + [0.0] * 1535)
        result_ids = {item.chunk.id for item in results}
        self.assertIn(active_chunk.id, result_ids)
        self.assertNotIn(old_chunk.id, result_ids)
        self.assertNotIn(foreign_chunk.id, result_ids)

    def test_retrieval_puts_the_closest_chunk_first(self):
        chunks = [self.make_indexed_document()[2] for _ in range(2)]
        far, near = sorted(chunks, key=lambda chunk: chunk.id)
        far.embedding = [0.6, 0.8] + [0.0] * 1534
        far.save()
        results, _ = retrieve(workspace_id=self.workspace.id, query_vector=[1.0] + [0.0] * 1535)
        self.assertEqual([item.chunk.id for item in results], [near.id, far.id])

    def test_citations_are_exactly_limited_to_retrieved_evidence(self):
        _, _, chunk = self.make_indexed_document()
        provider = FakeProvider(citation_mode="invalid")
        result = answer_question(workspace_id=self.workspace.id, question="What is the procedure?", provider=provider)
        self.assertTrue(result.abstained)
        self.assertEqual(result.citations, [])
        self.assertEqual(provider.answer_calls, 1)
        provider = FakeProvider()
        result = answer_question(workspace_id=self.workspace.id, question="What is the procedure?", provider=provider)
        self.assertFalse(result.abstained)
        self.assertEqual([citation["chunk_id"] for citation in result.citations], [str(chunk.id)])
        self.assertEqual(result.citations[0]["document_id"], str(chunk.version.document_id))
        self.assertEqual(result.citations[0]["page"], "2")
        self.assertIn("Settlement reports", result.citations[0]["excerpt"])

    def test_low_evidence_abstains_without_generation(self):
        self.make_indexed_document()
        provider = FakeProvider(vector=[-1.0] + [0.0] * 1535)
        result = answer_question(workspace_id=self.workspace.id, question="Unrelated question", provider=provider)
        self.assertTrue(result.abstained)
        self.assertEqual(result.citations, [])
        self.assertEqual(provider.answer_calls, 0)

    def test_conversation_api_saves_history_and_trace_with_workspace_scope(self):
        self.make_indexed_document()
        conversation = Conversation.objects.create(user=self.user, workspace=self.workspace)
        with patch("apps.assistant.views.get_provider", return_value=FakeProvider()):
            response = self.client.post(
                reverse("conversation-ask", kwargs={"conversation_id": conversation.id}),
                {"question": "How are settlement reports handled?"}, format="json",
            )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["assistant_message"]["citations"][0]["filename"], "reconciliation.md")
        self.assertEqual(Message.objects.filter(conversation=conversation).count(), 2)
        self.assertEqual(AssistantTrace.objects.filter(conversation=conversation).count(), 1)
        detail = self.client.get(reverse("conversation-detail", kwargs={"conversation_id": conversation.id}))
        self.assertEqual(len(detail.data["messages"]), 2)
        self.client.force_authenticate(self.other_user)
        cross_workspace = self.client.get(reverse("conversation-detail", kwargs={"conversation_id": conversation.id}))
        self.assertEqual(cross_workspace.status_code, 404)

    def ask(self, conversation, question):
        with patch("apps.assistant.views.get_provider", return_value=FakeProvider()):
            response = self.client.post(
                reverse("conversation-ask", kwargs={"conversation_id": conversation.id}), {"question": question}, format="json",
            )
        self.assertEqual(response.status_code, 200, response.data)

    def list_conversations(self):
        response = self.client.get(reverse("conversations", kwargs={"slug": self.workspace.slug}))
        self.assertEqual(response.status_code, 200)
        return response.data

    def test_new_question_moves_its_conversation_to_the_top_of_the_list(self):
        self.make_indexed_document()
        older = Conversation.objects.create(user=self.user, workspace=self.workspace, title="Older")
        newer = Conversation.objects.create(user=self.user, workspace=self.workspace, title="Newer")
        self.assertEqual([row["id"] for row in self.list_conversations()], [str(newer.id), str(older.id)])
        self.ask(older, "How are settlement reports handled?")
        self.assertEqual([row["id"] for row in self.list_conversations()], [str(older.id), str(newer.id)])
        older.refresh_from_db()
        self.assertEqual(older.title, "Older")

    def test_conversation_list_shows_last_message_without_a_query_per_conversation(self):
        for number in range(3):
            conversation = Conversation.objects.create(user=self.user, workspace=self.workspace, title=f"Chat {number}")
            Message.objects.create(conversation=conversation, role=Message.Role.USER, content=f"Question {number}")
            Message.objects.create(conversation=conversation, role=Message.Role.ASSISTANT, content=f"Answer {number}")
        Conversation.objects.create(user=self.user, workspace=self.workspace, title="Empty")
        with CaptureQueriesContext(connection) as few:
            rows = self.list_conversations()
        self.assertEqual(
            {row["title"]: row["last_message"] for row in rows},
            {"Chat 0": "Answer 0", "Chat 1": "Answer 1", "Chat 2": "Answer 2", "Empty": ""},
        )
        for number in range(5):
            Conversation.objects.create(user=self.user, workspace=self.workspace, title=f"More {number}")
        with CaptureQueriesContext(connection) as many:
            self.list_conversations()
        self.assertEqual(len(many), len(few))

    def test_long_first_question_is_shortened_with_dots_in_the_title(self):
        self.make_indexed_document()
        for length in (157, 158, 160, 161, 2000):
            with self.subTest(length=length):
                conversation = Conversation.objects.create(user=self.user, workspace=self.workspace)
                question = "q" * length
                self.ask(conversation, question)
                conversation.refresh_from_db()
                self.assertEqual(conversation.title, question if length <= 160 else "q" * 157 + "...")

    def test_unauthenticated_user_cannot_open_document_chat(self):
        conversation = Conversation.objects.create(user=self.user, workspace=self.workspace)
        self.client.force_authenticate(None)
        response = self.client.get(reverse("conversation-detail", kwargs={"conversation_id": conversation.id}))
        self.assertEqual(response.status_code, 403)
