from django.urls import path

from apps.assistant.views import ConversationDetailView, ConversationListCreateView, AskView, WorkspaceTraceListView

urlpatterns = [
    path("workspaces/<slug:slug>/conversations/", ConversationListCreateView.as_view(), name="conversations"),
    path("workspaces/<slug:slug>/traces/", WorkspaceTraceListView.as_view(), name="workspace-traces"),
    path("conversations/<uuid:conversation_id>/", ConversationDetailView.as_view(), name="conversation-detail"),
    path("conversations/<uuid:conversation_id>/ask/", AskView.as_view(), name="conversation-ask"),
]
