from __future__ import annotations
from pathlib import Path
from typing import List, Optional
from django.core.files import File
from django.db import close_old_connections
import threading
import traceback

from api.models import Episode, Highlight, Clip
from worker.youtube import download_youtube_video
from worker.transcribe import transcribe_file, Segment as WSeg
from worker.highlight_picker import pick_highlights, Segment as HSeg
from worker.llm_hooks import generate_title_and_hooks
from worker.video import make_vertical_clip_with_captions, Segment as VSeg


# In-memory cache for one run (good enough for MVP dev)
_TRANSCRIPT_CACHE: dict[int, List[WSeg]] = {}


def run_processing_real(episode_id: int) -> None:
    ep = Episode.objects.get(id=episode_id)

    if ep.youtube_url and not ep.upload_file:
        vid_path = download_youtube_video(ep.youtube_url)
        with open(vid_path, "rb") as fp:
            ep.upload_file.save(vid_path.name, File(fp), save=True)

    if not ep.upload_file:
        raise ValueError("No media file found for episode.")

    media_path = Path(ep.upload_file.path)

    # ✅ FAST: transcribe once, store in cache
    w_segments: List[WSeg] = transcribe_file(media_path, model_size="small", language=None)
    _TRANSCRIPT_CACHE[episode_id] = w_segments

    segments = [HSeg(s.start, s.end, s.text) for s in w_segments]
    picks = pick_highlights(segments, top_k=10)

    Highlight.objects.filter(episode=ep).delete()

    # ✅ Groq only for top 3
    for i, p in enumerate(picks):
        if i < 3:
            llm = generate_title_and_hooks(p.text)
        else:
            llm = {"title": "", "hooks": []}

        Highlight.objects.create(
            episode=ep,
            start=p.start,
            end=p.end,
            text=p.text,
            score=p.score,
            selected=True,
            title=(llm.get("title", "") or "")[:255],
            hooks=(llm.get("hooks", []) or [])[:3],
        )


def queue_generate_next_clip(episode_id: int, target: int = 3) -> dict:
    """
    Create PROCESSING clip row immediately and generate video in background thread.
    """
    ep = Episode.objects.get(id=episode_id)
    if not ep.upload_file:
        raise ValueError("No media file to generate clips.")

    selected = list(
        Highlight.objects.filter(episode=ep, selected=True).order_by("-score")[:target]
    )
    if not selected:
        return {"status": "FAILED", "error": "No selected highlights found."}

    existing_pairs = set(Clip.objects.filter(episode=ep).values_list("start", "end"))

    next_h = None
    for h in selected:
        if (h.start, h.end) not in existing_pairs:
            next_h = h
            break

    if not next_h:
        return {"status": "READY", "queued": False}

    clip = Clip.objects.create(
        episode=ep,
        start=next_h.start,
        end=next_h.end,
        hook=((next_h.hooks[0] if next_h.hooks else (next_h.title or "Clip"))[:255]),
        caption=(next_h.text or "")[:220],
        status="PROCESSING",
        error="",
    )

    t = threading.Thread(
        target=_generate_clip_worker,
        args=(episode_id, clip.id),
        daemon=True,
    )
    t.start()

    return {"status": "PROCESSING", "queued": True, "clip_id": clip.id}


def _get_transcript(episode_id: int, media_path: Path) -> List[WSeg]:
    """
    Try cache first; if missing, transcribe once and cache.
    """
    if episode_id in _TRANSCRIPT_CACHE and _TRANSCRIPT_CACHE[episode_id]:
        return _TRANSCRIPT_CACHE[episode_id]

    w_segments: List[WSeg] = transcribe_file(media_path, model_size="small", language=None)
    _TRANSCRIPT_CACHE[episode_id] = w_segments
    return w_segments


def _extend_to_sentence_end(
    w_segments: List[WSeg],
    start: float,
    end: float,
    max_extra: float = 12.0,  # allow extension up to +12s for completeness
) -> float:
    """
    Extend end time until we hit a sentence-ending punctuation or max_extra.
    Works for Hindi/English mixed: . ? ! । 
    """
    PUNCT = (".", "?", "!", "।")
    target_end = end
    limit = end + max_extra

    for seg in w_segments:
        if seg.start < end:
            continue
        if seg.start > limit:
            break
        target_end = seg.end
        txt = (seg.text or "").strip()
        if txt.endswith(PUNCT):
            break

    # keep within limit
    return min(target_end, limit)


def _generate_clip_worker(episode_id: int, clip_id: int) -> None:
    close_old_connections()

    from django.conf import settings
    log_path = Path(settings.MEDIA_ROOT) / "tmp" / f"clip_{clip_id}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        ep = Episode.objects.get(id=episode_id)
        clip = Clip.objects.get(id=clip_id)

        media_path = Path(ep.upload_file.path)

        # ✅ reuse transcript (big speedup)
        w_segments = _get_transcript(episode_id, media_path)
        v_segments = [VSeg(s.start, s.end, s.text) for s in w_segments]

        # ✅ extend clip end to complete sentence
        new_end = _extend_to_sentence_end(w_segments, clip.start, clip.end, max_extra=12.0)
        clip.end = new_end
        clip.save(update_fields=["end"])

        out_path = make_vertical_clip_with_captions(
            input_video=media_path,
            segments=v_segments,
            start=clip.start,
            end=clip.end,
        )

        with open(out_path, "rb") as fp:
            clip.video_file.save(out_path.name, File(fp), save=False)

        clip.status = "READY"
        clip.error = ""
        clip.save(update_fields=["video_file", "status", "error"])

        log_path.write_text("SUCCESS\n", encoding="utf-8")

    except Exception as e:
        tb = traceback.format_exc()
        try:
            clip = Clip.objects.get(id=clip_id)
            clip.status = "FAILED"
            clip.error = str(e)[:2000]
            clip.save(update_fields=["status", "error"])
        except Exception:
            pass

        log_path.write_text(tb, encoding="utf-8")
