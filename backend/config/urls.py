from django.contrib import admin
from django.db import connections
from django.db.utils import OperationalError
from django.http import JsonResponse
from django.urls import path
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny

from apps.workspaces.views import CurrentWorkspacesView
from django.urls import include


@api_view(["GET"])
@permission_classes([AllowAny])
def live(_request):
    return JsonResponse({"status": "ok"})


@api_view(["GET"])
@permission_classes([AllowAny])
def ready(_request):
    try:
        connections["default"].ensure_connection()
    except OperationalError:
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ok", "database": "ok"})


urlpatterns = [
    path("admin/", admin.site.urls),
    path("healthz", live, name="healthz"),
    path("readyz", ready, name="readyz"),
    path("api/workspaces/", CurrentWorkspacesView.as_view(), name="current-workspaces"),
    path("api/auth/", include("apps.accounts.urls")),
    path("api/", include("apps.documents.urls")),
    path("api/", include("apps.assistant.urls")),
]
