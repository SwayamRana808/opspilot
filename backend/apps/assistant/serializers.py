from rest_framework import serializers


class AskSerializer(serializers.Serializer):
    question = serializers.CharField(min_length=3, max_length=2000, trim_whitespace=True)


class ConversationCreateSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=160, allow_blank=True, required=False)
