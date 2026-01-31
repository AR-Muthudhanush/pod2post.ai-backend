from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import subprocess
import uuid
from typing import List
from django.conf import settings


@dataclass
class Segment:
    start: float
    end: float
    text: str


PUNCT = (".", "?", "!", "।")


def _wrap_text(s: str, max_chars: int = 38) -> str:
    words = s.split()
    if not words:
        return s
    lines = []
    cur = ""
    for w in words:
        if len(cur) + len(w) + 1 <= max_chars:
            cur = (cur + " " + w).strip()
        else:
            lines.append(cur)
            cur = w
            if len(lines) == 2:
                break
    if cur and len(lines) < 2:
        lines.append(cur)
    return "\n".join(lines).strip()


def _merge_into_captions(
    segments: List[Segment],
    clip_start: float,
    clip_end: float,
    max_chars: int = 80,
    max_dur: float = 2.8,
    min_dur: float = 0.9,
) -> List[Segment]:
    out: List[Segment] = []

    cur_text = ""
    cur_s = None
    cur_e = None

    def flush():
        nonlocal cur_text, cur_s, cur_e
        if cur_s is None or cur_e is None:
            cur_text = ""
            cur_s = cur_e = None
            return
        txt = " ".join(cur_text.split()).strip()
        if txt:
            out.append(Segment(cur_s, cur_e, txt))
        cur_text = ""
        cur_s = cur_e = None

    for seg in segments:
        if seg.end < clip_start or seg.start > clip_end:
            continue
        s = max(seg.start, clip_start)
        e = min(seg.end, clip_end)
        txt = (seg.text or "").strip()
        if not txt:
            continue

        if cur_s is None:
            cur_s, cur_e, cur_text = s, e, txt
        else:
            cur_e = e
            cur_text = (cur_text + " " + txt).strip()

        dur = (cur_e - cur_s) if (cur_s is not None and cur_e is not None) else 0
        end_punct = cur_text.endswith(PUNCT)
        too_long = len(cur_text) >= max_chars
        too_long_time = dur >= max_dur

        if end_punct or too_long or too_long_time:
            if dur < min_dur:
                cur_e = min(clip_end, cur_s + min_dur)
            flush()

    flush()
    return out


def _ts(x: float) -> str:
    ms = int((x - int(x)) * 1000)
    s = int(x)
    hh = s // 3600
    mm = (s % 3600) // 60
    ss = s % 60
    return f"{hh:02d}:{mm:02d}:{ss:02d},{ms:03d}"


def _escape_ffmpeg_subtitles_path(p: Path) -> str:
    s = str(p).replace("\\", "/")
    s = s.replace(":", r"\:")
    s = s.replace("'", r"\'")
    return s


def _write_srt(segments: List[Segment], srt_path: Path, clip_start: float) -> None:
    lines = []
    idx = 1
    for seg in segments:
        s = max(0.0, seg.start - clip_start)
        e = max(0.0, seg.end - clip_start)
        if e - s < 0.15:
            continue
        lines.append(str(idx))
        lines.append(f"{_ts(s)} --> {_ts(e)}")
        lines.append(_wrap_text(seg.text, max_chars=38))
        lines.append("")
        idx += 1
    srt_path.write_text("\n".join(lines), encoding="utf-8")


def make_vertical_clip_with_captions(
    input_video: Path,
    segments: List[Segment],
    start: float,
    end: float,
) -> Path:
    outputs_dir = Path(settings.MEDIA_ROOT) / "outputs"
    tmp_dir = Path(settings.MEDIA_ROOT) / "tmp"
    outputs_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    out_path = outputs_dir / f"{uuid.uuid4().hex}.mp4"

    duration = max(1.0, end - start)

    captions = _merge_into_captions(segments, start, end)
    srt_path = tmp_dir / f"{uuid.uuid4().hex}.srt"
    _write_srt(captions, srt_path, clip_start=start)

    srt_escaped = _escape_ffmpeg_subtitles_path(srt_path)

    # ✅ Smaller but still good quality
    # 720x1280 output (much smaller file)
    vf_base = "scale=-2:1280,crop=720:1280"

    # ✅ Professional captions styling
    force_style = "FontSize=46,Outline=3,Shadow=1,Alignment=2,MarginV=70"

    vf = f"{vf_base},subtitles=filename='{srt_escaped}':force_style='{force_style}'"

    cmd = [
        "ffmpeg", "-y",
        "-i", str(input_video),
        "-ss", str(start),
        "-t", str(duration),
        "-fflags", "+genpts",
        "-avoid_negative_ts", "make_zero",
        "-vf", vf,
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "28",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "96k",
        "-movflags", "+faststart",
        str(out_path),
    ]

    subprocess.run(cmd, check=True)

    try:
        srt_path.unlink(missing_ok=True)
    except Exception:
        pass

    return out_path
