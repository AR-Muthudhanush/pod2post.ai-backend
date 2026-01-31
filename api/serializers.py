from rest_framework import serializers
from .models import Episode, Highlight, Clip


class EpisodeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Episode
        fields = ["id", "title", "status", "created_at"]


class HighlightSerializer(serializers.ModelSerializer):
    class Meta:
        model = Highlight
        fields = ["id", "start", "end", "text", "score", "selected", "title", "hooks"]


class ClipSerializer(serializers.ModelSerializer):
    video_url = serializers.SerializerMethodField()

    class Meta:
        model = Clip
        fields = ["id", "start", "end", "hook", "caption", "status", "error", "video_url"]

    def get_video_url(self, obj: Clip) -> str:
        request = self.context.get("request")
        if obj.video_file and hasattr(obj.video_file, "url"):
            # ✅ absolute URL so React loads from Django host:8000
            return request.build_absolute_uri(obj.video_file.url) if request else obj.video_file.url
        return ""
