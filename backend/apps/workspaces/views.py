from rest_framework.generics import ListAPIView
from rest_framework.permissions import IsAuthenticated

from apps.workspaces.models import WorkspaceMembership
from apps.workspaces.serializers import WorkspaceMembershipSerializer


class CurrentWorkspacesView(ListAPIView):
    """List only workspaces the authenticated user belongs to."""

    permission_classes = (IsAuthenticated,)
    serializer_class = WorkspaceMembershipSerializer

    def get_queryset(self):
        return (
            WorkspaceMembership.objects.filter(user=self.request.user)
            .select_related("workspace")
            .order_by("workspace__name", "workspace_id")
        )
