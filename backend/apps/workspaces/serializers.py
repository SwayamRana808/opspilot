from rest_framework import serializers

from apps.workspaces.models import WorkspaceMembership


class WorkspaceMembershipSerializer(serializers.ModelSerializer):
    workspace_id = serializers.IntegerField(read_only=True)
    workspace_name = serializers.CharField(source="workspace.name", read_only=True)
    workspace_slug = serializers.CharField(source="workspace.slug", read_only=True)

    class Meta:
        model = WorkspaceMembership
        fields = ("workspace_id", "workspace_name", "workspace_slug", "role")
        read_only_fields = fields
