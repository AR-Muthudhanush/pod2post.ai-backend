# backend/api/views.py

import os
import uuid
import io
from pathlib import Path
from typing import Tuple

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import close_old_connections

from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework import status

from huggingface_hub import InferenceClient
from PIL import Image, ImageDraw, ImageFont

from .models import Episode, Highlight, Clip, BlogDraft
from .serializers import EpisodeSerializer, HighlightSerializer, ClipSerializer

from worker.pipeline import run_processing_real, queue_generate_next_clip
from worker.youtube import download_youtube_video
from worker.transcribe import transcribe_file

from .gemini_blog import gemini_json, gemini_text

# ✅ IMPORTANT:
# Use ONLY sd_local.py for Stable Diffusion loading (no torch/diffusers imports here)
from .sd_local import get_pipe

# ----------------------------
# Existing endpoints
# ----------------------------

@api_view(["POST"])
def create_episode(request):
    title = request.data.get("title", "").strip()
    if not title:
        return Response({"error": "title is required"}, status=status.HTTP_400_BAD_REQUEST)

    ep = Episode.objects.create(title=title)
    return Response(EpisodeSerializer(ep).data, status=status.HTTP_201_CREATED)


@api_view(["GET"])
def get_episode(request, episode_id: int):
    ep = Episode.objects.get(id=episode_id)
    return Response(EpisodeSerializer(ep).data)


@api_view(["POST"])
def upload_episode(request, episode_id: int):
    ep = Episode.objects.get(id=episode_id)

    youtube_url = (request.data.get("youtube_url") or "").strip()
    f = request.FILES.get("file")

    if not youtube_url and not f:
        return Response({"error": "Provide either youtube_url or file"}, status=400)

    if youtube_url:
        ep.youtube_url = youtube_url
        ep.status = "UPLOADED"
        ep.save(update_fields=["youtube_url", "status"])
        return Response({"ok": True, "source": "youtube"})

    ep.upload_file = f
    ep.status = "UPLOADED"
    ep.save(update_fields=["upload_file", "status"])
    return Response({"ok": True, "source": "file"})


@api_view(["POST"])
def start_processing(request, episode_id: int):
    ep = Episode.objects.get(id=episode_id)

    ep.status = "PROCESSING"
    ep.save(update_fields=["status"])

    try:
        run_processing_real(ep.id)
        ep.status = "READY"
        ep.save(update_fields=["status"])
        return Response({"status": "READY"})
    except Exception as e:
        ep.status = "FAILED"
        ep.save(update_fields=["status"])
        return Response({"status": "FAILED", "error": str(e)}, status=500)


@api_view(["GET"])
def list_highlights(request, episode_id: int):
    ep = Episode.objects.get(id=episode_id)
    qs = Highlight.objects.filter(episode=ep).order_by("-score", "start")
    return Response(HighlightSerializer(qs, many=True).data)


@api_view(["POST"])
def select_highlights(request, episode_id: int):
    ep = Episode.objects.get(id=episode_id)
    ids = request.data.get("highlight_ids", [])

    if not isinstance(ids, list):
        return Response({"error": "highlight_ids must be a list"}, status=400)

    Highlight.objects.filter(episode=ep).update(selected=False)
    Highlight.objects.filter(episode=ep, id__in=ids).update(selected=True)

    return Response({"ok": True})


@api_view(["POST"])
def generate_clips(request, episode_id: int):
    ep = Episode.objects.get(id=episode_id)
    try:
        result = queue_generate_next_clip(ep.id, target=3)
        return Response(result)
    except Exception as e:
        return Response({"status": "FAILED", "error": str(e)}, status=500)


@api_view(["GET"])
def list_clips(request, episode_id: int):
    ep = Episode.objects.get(id=episode_id)
    qs = Clip.objects.filter(episode=ep).order_by("start")
    return Response(ClipSerializer(qs, many=True, context={"request": request}).data)


# ============================
# BLOG GENERATOR (Gemini + Transcript + SD background + Text overlay)
# ============================

def _segments_to_text(segs) -> str:
    return " ".join([s.text.strip() for s in segs if getattr(s, "text", "").strip()])


def _save_uploaded_to_media(uploaded_file) -> Path:
    """
    Save uploaded audio to MEDIA/tmp and return filesystem path.
    """
    tmp_dir = Path(settings.MEDIA_ROOT) / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    name = f"{uuid.uuid4().hex}_{uploaded_file.name}"
    out_path = tmp_dir / name

    with open(out_path, "wb") as fp:
        for chunk in uploaded_file.chunks():
            fp.write(chunk)

    return out_path


def _get_source_text(episode_id: str, url: str, uploaded_file) -> Tuple[str, str]:
    """
    Returns (source_text, topic_hint)
    Priority:
      1) episode highlights
      2) YouTube URL -> download + transcribe
      3) uploaded audio -> transcribe
      4) fallback
    """
    # 1) episode highlights
    if episode_id and episode_id.isdigit():
        try:
            ep = Episode.objects.get(id=int(episode_id))
            qs = Highlight.objects.filter(episode=ep, selected=True).order_by("-score")[:20]
            if not qs:
                qs = Highlight.objects.filter(episode=ep).order_by("-score")[:12]
            text = "\n".join([h.text for h in qs if h.text]).strip()
            if text:
                return text[:12000], (ep.title or "podcast")
        except Exception:
            pass

    # 2) YouTube URL
    if url and ("youtube.com" in url or "youtu.be" in url):
        try:
            vid_path = download_youtube_video(url)  # Path
            segs = transcribe_file(vid_path, model_size=os.getenv("BLOG_WHISPER_MODEL", "small"))
            transcript = _segments_to_text(segs).strip()
            if transcript:
                return transcript[:12000], "YouTube podcast"
        except Exception as e:
            print("YouTube extract/transcribe failed:", str(e))

    # 3) uploaded audio
    if uploaded_file:
        try:
            audio_path = _save_uploaded_to_media(uploaded_file)
            segs = transcribe_file(audio_path, model_size=os.getenv("BLOG_WHISPER_MODEL", "small"))
            transcript = _segments_to_text(segs).strip()
            if transcript:
                return transcript[:12000], (uploaded_file.name or "audio podcast")
        except Exception as e:
            print("Audio transcribe failed:", str(e))

    # 4) fallback
    if url:
        return f"URL provided: {url}", "podcast"
    return "Podcast episode", "podcast"


def _prompt_blog_plan(source_text: str, platform: str, goal: str, tone: str, audience: str, length: str) -> str:
    return f"""
You are a growth content strategist.

TASK:
Generate a VIRAL-READY plan for a {platform} post based on the SOURCE.

STYLE SETTINGS:
- Goal: {goal}
- Tone: {tone}
- Audience: {audience}
- Length: {length}

SOURCE:
\"\"\"{source_text[:6000]}\"\"\"

OUTPUT RULES (STRICT):
Return ONLY valid JSON (no markdown, no extra text).
Schema:

{{
  "titles": [
    {{"id":"t1","text":"...","overlay_text":"...","score":0-100,"reason":"..."}}
  ],
  "hooks": [{{"id":"h1","text":"...","viral_score":0-100,"retention_score":0-100,"seo_score":0-100,"reason":"...","tags":["..."]}}, ... 10 items],
  "sections": [{{"id":"s1","title":"...","summary":"...","viral_score":0-100,"retention_score":0-100,"seo_score":0-100,"reason":"...","tags":["..."]}}, ... 10-12 items]
}}

WRITING RULES:
- Hooks: max 18 words each, punchy, no hashtags.
- Titles: max 70 characters.
- Also return "overlay_text" for each title (same or shorter).
- Sections: distinct, skimmable, no overlap.
- Use details from the SOURCE whenever possible.
"""


def _prompt_blog_draft(platform: str, goal: str, tone: str, audience: str, length: str,
                      title: str, hook: str, sections: list[dict], source_text: str) -> str:
    sections_text = "\n".join([f"- {s['title']}: {s['summary']}" for s in sections])
    return f"""
You are an expert viral + SEO writer.

WRITE a {platform.upper()} piece using the selected plan and the source.

SETTINGS:
- Goal: {goal}
- Tone: {tone}
- Audience: {audience}
- Length: {length}

TITLE (use exactly):
{title}

SELECTED HOOK (opening must align):
{hook}

SELECTED SECTIONS (use as H2 headings in this order):
{sections_text}

SOURCE (grounding):
\"\"\"{source_text[:8000]}\"\"\"

OUTPUT:
Return ONLY markdown.

REQUIREMENTS:
1) Hook section ~200 words, short paras, high recall, based on SOURCE details.
2) H2 headings (##) for each selected section.
3) At least 2 concrete examples mentioned/derived from SOURCE.
4) Add an "Action checklist" (bullets).
5) End with:
   - "## Summary" (3 bullets)
   - "## Hashtags" (8-12 platform-suitable hashtags)

No fluff. Avoid inventing facts. If missing info, write cautiously.
"""


# -------- SD background prompts (NO AI TEXT) --------

def _flux_prompt_variants(topic: str):
    base = (
        f"dark premium blog header background about {topic}, "
        "cinematic lighting, high contrast, professional photography, "
        "modern tech atmosphere, depth of field, soft shadows, "
        "clean composition, empty space for title, 16:9, "
        "NO text, NO letters, NO words, NO logos, NO watermark"
    )

    return [
        ("Minimal",
         f"{base}, dark gradient background, subtle lighting, minimalism"),
        ("Cinematic",
         f"{base}, dramatic rim light, moody, ultra detailed"),
        ("Abstract",
         f"{base}, abstract shapes, smooth geometry, futuristic")
    ]



def _load_font(size: int) -> ImageFont.FreeTypeFont:
    candidates = []
    env_path = os.getenv("BLOG_FONT_PATH", "").strip()
    if env_path:
        candidates.append(env_path)

    candidates += [
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\calibrib.ttf",
        r"C:\Windows\Fonts\calibri.ttf",
    ]

    for p in candidates:
        try:
            if p and os.path.exists(p):
                return ImageFont.truetype(p, size)
        except Exception:
            pass

    return ImageFont.load_default()


def _wrap_lines(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width_px: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    cur = ""

    for w in words:
        test = (cur + " " + w).strip()
        try:
            width = draw.textlength(test, font=font)
        except Exception:
            width = draw.textbbox((0, 0), test, font=font)[2]

        if width <= max_width_px:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w

    if cur:
        lines.append(cur)

    return lines


def _overlay_title_on_image(img: Image.Image, title: str) -> Image.Image:
    if not title.strip():
        return img

    im = img.convert("RGBA")
    draw = ImageDraw.Draw(im)

    base_size = max(36, int(im.width * 0.055))
    font = _load_font(base_size)

    padding_x = int(im.width * 0.07)
    padding_y = int(im.height * 0.12)
    max_width = int(im.width * 0.86)

    lines = _wrap_lines(draw, title.strip(), font, max_width)[:3]

    attempts = 0
    while attempts < 4 and len(lines) > 3:
        base_size = int(base_size * 0.9)
        font = _load_font(base_size)
        lines = _wrap_lines(draw, title.strip(), font, max_width)[:3]
        attempts += 1

    line_height = int(base_size * 1.25)

    for i, line in enumerate(lines):
        x = padding_x
        y = padding_y + i * line_height
        draw.text((x + 2, y + 2), line, font=font, fill=(0, 0, 0, 120))
        draw.text((x, y), line, font=font, fill=(255, 255, 255, 255))

    return im.convert("RGB")


def _flux_generate(request, prompt: str, title_text: str = "") -> str:
    # ✅ Generate image using sd_local.get_pipe() ONLY
    pipe = get_pipe()
    image = pipe(
        prompt,
        negative_prompt="text, letters, words, logo, watermark, blurry, low quality, distorted, noisy, cluttered",
        num_inference_steps=32,
        guidance_scale=7.5,
        width=1024,
        height=576,
    ).images[0]


    if title_text.strip():
        image = _overlay_title_on_image(image, title_text.strip())

    buf = io.BytesIO()
    image.save(buf, format="PNG")
    buf.seek(0)

    name = f"blog_{uuid.uuid4().hex}.png"
    rel = os.path.join("blog_images", name)

    saved = default_storage.save(rel, ContentFile(buf.getvalue()))
    return request.build_absolute_uri(settings.MEDIA_URL + saved)


# -------- APIs --------

@api_view(["POST"])
def blog_plan(request):
    episode_id = (request.data.get("episode_id") or "").strip()
    platform = (request.data.get("platform") or "blog").strip()
    goal = (request.data.get("goal") or "viral").strip()
    tone = (request.data.get("tone") or "simple").strip()
    audience = (request.data.get("audience") or "creators").strip()
    length = (request.data.get("length") or "medium").strip()

    url = (request.data.get("url") or "").strip()
    f = request.FILES.get("file")

    close_old_connections()
    source_text, _topic_hint = _get_source_text(episode_id, url, f)

    try:
        plan = gemini_json(_prompt_blog_plan(source_text, platform, goal, tone, audience, length))
    except Exception as e:
        return Response({"detail": f"Gemini plan failed: {str(e)}"}, status=500)

    titles = plan.get("titles", [])
    hooks = plan.get("hooks", [])
    sections = plan.get("sections", [])

    ep_obj = None
    if episode_id.isdigit():
        try:
            ep_obj = Episode.objects.get(id=int(episode_id))
        except Exception:
            ep_obj = None

    close_old_connections()
    draft = BlogDraft.objects.create(
        episode=ep_obj,
        platform=platform,
        goal=goal,
        tone=tone,
        audience=audience,
        length=length,
        suggested_titles=titles,
        hooks=hooks,
        sections=sections,
    )

    return Response({
        "draft_id": str(draft.id),
        "suggested_titles": titles,
        "hooks": hooks,
        "sections": sections,
    })


@api_view(["POST"])
def blog_draft(request):
    close_old_connections()

    draft_id = request.data.get("draft_id")
    if not draft_id:
        return Response({"detail": "draft_id is required"}, status=400)

    try:
        draft = BlogDraft.objects.get(id=draft_id)
    except BlogDraft.DoesNotExist:
        return Response({"detail": "draft not found"}, status=404)

    title_id = request.data.get("title_id", "")
    hook_id = request.data.get("hook_id", "")
    section_ids = request.data.get("section_ids", [])

    if not hook_id or not isinstance(section_ids, list) or len(section_ids) == 0:
        return Response({"detail": "hook_id and section_ids are required"}, status=400)

    title_obj = next((t for t in draft.suggested_titles if t.get("id") == title_id), None) or {"text": "Untitled"}
    hook_obj = next((h for h in draft.hooks if h.get("id") == hook_id), None)
    if not hook_obj:
        return Response({"detail": "Invalid hook_id"}, status=400)

    section_map = {s.get("id"): s for s in draft.sections}
    chosen_sections = [section_map.get(sid) for sid in section_ids if sid in section_map]
    chosen_sections = [s for s in chosen_sections if s]

    source_text = ""
    if draft.episode_id:
        source_text, _ = _get_source_text(str(draft.episode_id), "", None)
    if not source_text:
        source_text = "Podcast episode"

    try:
        blog_md = gemini_text(
            _prompt_blog_draft(
                platform=draft.platform,
                goal=draft.goal,
                tone=draft.tone,
                audience=draft.audience,
                length=draft.length,
                title=title_obj.get("text", "Untitled"),
                hook=hook_obj.get("text", ""),
                sections=chosen_sections,
                source_text=source_text,
            )
        )
    except Exception as e:
        return Response({"detail": f"Gemini draft failed: {str(e)}"}, status=500)

    image_options = []
    topic_for_image = (title_obj.get("text") or "podcast").strip()
    title_text = (
    title_obj.get("overlay_text")
    or title_obj.get("text")
    or ""
).strip()


    for label, fp in _flux_prompt_variants(topic_for_image):
        try:
            img_url = _flux_generate(request, fp, title_text=title_text)
        except Exception as e:
            print("SD image error:", str(e))
            img_url = ""
        image_options.append({
            "id": str(uuid.uuid4()),
            "label": label,
            "prompt": fp,
            "image_url": img_url,
        })

    close_old_connections()
    draft.selected_title_id = title_id
    draft.selected_hook_id = hook_id
    draft.selected_section_ids = section_ids
    draft.blog_draft = blog_md
    draft.image_options = image_options
    draft.save()

    outline = [{"title": s.get("title", ""), "summary": s.get("summary", "")} for s in chosen_sections]

    return Response({
        "draft_id": str(draft.id),
        "outline": outline,
        "blog_draft": blog_md,
        "image_options": image_options,
    })


@api_view(["POST"])
def blog_finalize(request):
    draft_id = request.data.get("draft_id")
    selected_image_id = request.data.get("selected_image_id")

    if not draft_id or not selected_image_id:
        return Response({"detail": "draft_id and selected_image_id is required"}, status=400)

    try:
        draft = BlogDraft.objects.get(id=draft_id)
    except BlogDraft.DoesNotExist:
        return Response({"detail": "draft not found"}, status=404)

    img = next((x for x in draft.image_options if x.get("id") == selected_image_id), None)
    if not img:
        return Response({"detail": "Invalid selected_image_id"}, status=400)

    draft.final_image_url = img.get("image_url", "")
    draft.final_blog = draft.blog_draft
    draft.save(update_fields=["final_image_url", "final_blog"])

    return Response({
        "draft_id": str(draft.id),
        "final_blog": draft.final_blog,
        "final_image_url": draft.final_image_url,
    })
