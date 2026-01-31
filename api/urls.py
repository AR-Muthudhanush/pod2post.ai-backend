from django.urls import path
from .views import (
    create_episode,
    get_episode,
    upload_episode,
    start_processing,
    list_highlights,
    select_highlights,
    generate_clips,
    list_clips,
    blog_plan,
    blog_draft,
    blog_finalize,
)

urlpatterns = [
    path("episodes/", create_episode, name="create_episode"),
    path("episodes/<int:episode_id>/", get_episode, name="get_episode"),

    path("episodes/<int:episode_id>/upload/", upload_episode, name="upload_episode"),
    path("episodes/<int:episode_id>/process/", start_processing, name="start_processing"),

    path("episodes/<int:episode_id>/highlights/", list_highlights, name="list_highlights"),
    path("episodes/<int:episode_id>/highlights/select/", select_highlights, name="select_highlights"),

    path("episodes/<int:episode_id>/clips/generate/", generate_clips, name="generate_clips"),
    path("episodes/<int:episode_id>/clips/", list_clips, name="list_clips"),

    # Blog generator
    path("blog/plan", blog_plan),
    path("blog/draft", blog_draft),
    path("blog/finalize", blog_finalize),
]
