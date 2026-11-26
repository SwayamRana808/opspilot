from django.urls import path

from apps.documents.views import DocumentDetailView, DocumentListCreateView, DocumentReprocessView, DocumentRetryView, DocumentVersionCreateView

urlpatterns = [
    path("workspaces/<slug:slug>/documents/", DocumentListCreateView.as_view(), name="documents"),
    path("documents/<uuid:document_id>/", DocumentDetailView.as_view(), name="document-detail"),
    path("documents/<uuid:document_id>/versions/", DocumentVersionCreateView.as_view(), name="document-version-create"),
    path("documents/<uuid:document_id>/retry/", DocumentRetryView.as_view(), name="document-retry"),
    path("documents/<uuid:document_id>/reprocess/", DocumentReprocessView.as_view(), name="document-reprocess"),
]
