from django.db import models
import uuid


class Episode(models.Model):
    STATUS_CHOICES = [
        ("UPLOADED", "UPLOADED"),
        ("PROCESSING", "PROCESSING"),
        ("READY", "READY"),
        ("FAILED", "FAILED"),
    ]

    title = models.CharField(max_length=255)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="UPLOADED")

    youtube_url = models.URLField(blank=True, default="")
    upload_file = models.FileField(upload_to="uploads/", null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.id} - {self.title}"


class Highlight(models.Model):
    episode = models.ForeignKey(Episode, on_delete=models.CASCADE, related_name="highlights")

    start = models.FloatField()
    end = models.FloatField()
    text = models.TextField()
    score = models.FloatField(default=0.0)

    selected = models.BooleanField(default=True)

    title = models.CharField(max_length=255, blank=True, default="")
    hooks = models.JSONField(blank=True, default=list)

    created_at = models.DateTimeField(auto_now_add=True)


class Clip(models.Model):
    STATUS_CHOICES = [
        ("PROCESSING", "PROCESSING"),
        ("READY", "READY"),
        ("FAILED", "FAILED"),
    ]

    episode = models.ForeignKey(Episode, on_delete=models.CASCADE, related_name="clips")

    start = models.FloatField()
    end = models.FloatField()
    hook = models.CharField(max_length=255, blank=True, default="")
    caption = models.TextField(blank=True, default="")

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="PROCESSING")
    error = models.TextField(blank=True, default="")

    video_file = models.FileField(upload_to="outputs/", null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def video_url(self) -> str:
        return self.video_file.url if self.video_file else ""


class BlogDraft(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    episode = models.ForeignKey(
        Episode,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="blog_drafts",
    )

    platform = models.CharField(max_length=20)
    goal = models.CharField(max_length=30)
    tone = models.CharField(max_length=30)
    audience = models.CharField(max_length=30)
    length = models.CharField(max_length=20)

    # Gemini outputs
    suggested_titles = models.JSONField(default=list)
    hooks = models.JSONField(default=list)
    sections = models.JSONField(default=list)

    # User selections
    selected_title_id = models.CharField(max_length=100, blank=True, default="")
    selected_hook_id = models.CharField(max_length=100, blank=True, default="")
    selected_section_ids = models.JSONField(default=list)

    # Draft + images
    blog_draft = models.TextField(blank=True, default="")
    image_options = models.JSONField(default=list)

    # Final
    final_blog = models.TextField(blank=True, default="")
    final_image_url = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
