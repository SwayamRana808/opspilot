from django.urls import path

from apps.accounts.views import csrf_token, current_user, sign_in, sign_out

urlpatterns = [
    path("csrf/", csrf_token, name="csrf-token"),
    path("login/", sign_in, name="login"),
    path("logout/", sign_out, name="logout"),
    path("me/", current_user, name="current-user"),
]
