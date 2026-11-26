import json

from django.contrib.auth import authenticate, login, logout
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated


@require_GET
@ensure_csrf_cookie
def csrf_token(request):
    return JsonResponse({"csrfToken": get_token(request)})


@require_POST
@csrf_protect
def sign_in(request):
    try:
        payload = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"detail": "Invalid request."}, status=400)
    email = payload.get("email", "") if isinstance(payload, dict) else ""
    password = payload.get("password", "") if isinstance(payload, dict) else ""
    if not isinstance(email, str) or not isinstance(password, str) or not email.strip() or not password:
        return JsonResponse({"detail": "Email and password are required."}, status=400)
    user = authenticate(request, email=email.strip().lower(), password=password)
    if user is None:
        return JsonResponse({"detail": "Email or password is incorrect."}, status=400)
    login(request, user)
    return JsonResponse({"id": user.pk, "email": user.email, "firstName": user.first_name, "csrfToken": get_token(request)})


@require_POST
@csrf_protect
def sign_out(request):
    if not request.user.is_authenticated:
        return JsonResponse({"detail": "Authentication required."}, status=401)
    logout(request)
    return JsonResponse({"status": "ok"})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def current_user(request):
    workspaces = [
        {"id": membership.workspace_id, "name": membership.workspace.name, "slug": membership.workspace.slug, "role": membership.role}
        for membership in request.user.workspace_memberships.select_related("workspace").order_by("workspace__name")
    ]
    return JsonResponse({"id": request.user.pk, "email": request.user.email, "workspaces": workspaces})
