import uuid

from django.conf import settings
from django.db.models import OuterRef, Subquery
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.assistant.models import AssistantTrace, Conversation, Message
from apps.assistant.serializers import AskSerializer, ConversationCreateSerializer
from apps.documents.services import accessible_workspace
from apps.llm.providers import ProviderError, get_provider
from apps.retrieval.services import answer_question


def scoped_conversations(user):
    return Conversation.objects.filter(user=user, workspace__memberships__user=user).distinct()


def message_payload(message):
    return {
        "id": str(message.id),
        "role": message.role,
        "content": message.content,
        "abstained": message.abstained,
        "citations": message.citations,
        "created_at": message.created_at.isoformat(),
    }


class ConversationListCreateView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, slug):
        workspace = accessible_workspace(request.user, slug)
        newest_message = Message.objects.filter(conversation=OuterRef("pk")).order_by("-created_at").values("content")[:1]
        rows = scoped_conversations(request.user).filter(workspace=workspace).annotate(last_message=Subquery(newest_message))
        return Response([
            {"id": str(row.id), "title": row.title, "created_at": row.created_at.isoformat(), "updated_at": row.updated_at.isoformat(),
             "last_message": row.last_message or ""}
            for row in rows[:100]
        ])

    def post(self, request, slug):
        workspace = accessible_workspace(request.user, slug)
        serializer = ConversationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        conversation = Conversation.objects.create(
            workspace=workspace,
            user=request.user,
            title=serializer.validated_data.get("title", "")[:160],
        )
        return Response({"id": str(conversation.id), "title": conversation.title, "messages": []}, status=status.HTTP_201_CREATED)


class ConversationDetailView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, conversation_id):
        conversation = get_object_or_404(scoped_conversations(request.user), id=conversation_id)
        return Response({
            "id": str(conversation.id), "title": conversation.title, "workspace": conversation.workspace.slug,
            "messages": [message_payload(message) for message in conversation.messages.all()],
        })


class WorkspaceTraceListView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, slug):
        workspace = accessible_workspace(request.user, slug)
        traces = AssistantTrace.objects.filter(conversation__workspace=workspace).order_by("-created_at")[:100]
        return Response([
            {
                "request_id": str(trace.request_id),
                "created_at": trace.created_at.isoformat(),
                "provider": trace.provider,
                "embedding_model": trace.embedding_model,
                "chat_model": trace.chat_model,
                "prompt_version": trace.prompt_version,
                "status": "failed" if trace.error_code else "succeeded",
                "error_code": trace.error_code,
                "retrieved_chunk_ids": trace.retrieved_chunk_ids,
                "distances": trace.distances,
                "retrieval_ms": trace.retrieval_ms,
                "generation_ms": trace.generation_ms,
                "input_tokens": trace.input_tokens,
                "output_tokens": trace.output_tokens,
            }
            for trace in traces
        ])


class AskView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, conversation_id):
        conversation = get_object_or_404(scoped_conversations(request.user).select_related("workspace"), id=conversation_id)
        serializer = AskSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        question = serializer.validated_data["question"]
        user_message = Message.objects.create(conversation=conversation, role=Message.Role.USER, content=question)
        if not conversation.title:
            conversation.title = question if len(question) <= 160 else question[:157] + "..."
        # Every question updates updated_at, so the list shows this conversation first.
        conversation.save(update_fields=("title", "updated_at"))
        provider = None
        request_id = uuid.uuid4()
        try:
            provider = get_provider()
            history = [
                {"role": message.role, "content": message.content}
                for message in conversation.messages.exclude(id=user_message.id).order_by("-created_at")[:8][::-1]
            ]
            result = answer_question(workspace_id=conversation.workspace_id, question=question, provider=provider, history=history)
            assistant_message = Message.objects.create(
                conversation=conversation,
                role=Message.Role.ASSISTANT,
                content=result.answer,
                abstained=result.abstained,
                citations=result.citations,
            )
            AssistantTrace.objects.create(
                conversation=conversation,
                request_id=request_id,
                provider=f"{settings.LLM_PROVIDER}+{settings.EMBEDDING_PROVIDER}",
                embedding_model=provider.embedding_model,
                chat_model=provider.chat_model,
                retrieved_chunk_ids=[str(item.chunk.id) for item in result.retrieved],
                distances=[round(item.distance, 8) for item in result.retrieved],
                retrieval_ms=result.retrieval_ms,
                generation_ms=result.generation_ms,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
            )
            return Response({"request_id": str(request_id), "user_message": message_payload(user_message), "assistant_message": message_payload(assistant_message)})
        except ProviderError as exc:
            AssistantTrace.objects.create(
                conversation=conversation,
                request_id=request_id,
                provider=f"{settings.LLM_PROVIDER}+{settings.EMBEDDING_PROVIDER}",
                embedding_model=(settings.GEMINI_EMBEDDING_MODEL if settings.EMBEDDING_PROVIDER == "gemini" else settings.OPENAI_EMBEDDING_MODEL),
                chat_model=(settings.GEMINI_GENERATION_MODEL if settings.LLM_PROVIDER == "gemini" else settings.OPENAI_CHAT_MODEL),
                error_code=exc.code,
            )
            provider_status = status.HTTP_503_SERVICE_UNAVAILABLE if exc.code in {"provider_not_configured", "provider_unavailable"} else status.HTTP_502_BAD_GATEWAY
            return Response({"code": exc.code, "detail": "The assistant provider could not complete this request."}, status=provider_status)
