from __future__ import annotations
from pathlib import Path
import uuid
import yt_dlp
from django.conf import settings


def download_youtube_video(youtube_url: str) -> Path:
    uploads_dir = Path(settings.MEDIA_ROOT) / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)

    out_id = uuid.uuid4().hex
    outtmpl = str(uploads_dir / f"{out_id}.%(ext)s")

    # Download best video+audio and merge to mp4 (needs ffmpeg)
    ydl_opts = {
        "format": "bv*+ba/best",
        "outtmpl": outtmpl,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "merge_output_format": "mp4",
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(youtube_url, download=True)

    # After merge, ext should be mp4
    final = uploads_dir / f"{out_id}.mp4"
    if final.exists():
        return final

    # fallback
    ext = info.get("ext", "mp4")
    return uploads_dir / f"{out_id}.{ext}"
