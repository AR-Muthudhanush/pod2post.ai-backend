from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from typing import List
import subprocess
import uuid
from django.conf import settings
from faster_whisper import WhisperModel


@dataclass
class Segment:
    start: float
    end: float
    text: str


def _extract_audio_to_wav(input_path: Path) -> Path:
    tmp_dir = Path(settings.MEDIA_ROOT) / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    wav_path = tmp_dir / f"{uuid.uuid4().hex}.wav"

    cmd = [
        "ffmpeg", "-y",
        "-i", str(input_path),
        "-vn",
        "-ac", "1",
        "-ar", "16000",
        str(wav_path),
    ]
    subprocess.run(cmd, check=True)

    return wav_path


def transcribe_file(
    input_path: Path,
    model_size: str = "medium",
    language: str | None = None,
) -> List[Segment]:
    wav_path = _extract_audio_to_wav(input_path)

    model = WhisperModel(
        model_size,
        device="cuda",
        compute_type="float16"
    )

    segments, _info = model.transcribe(
        str(wav_path),
        language=language,
        vad_filter=True,
        beam_size=5,
    )

    out: List[Segment] = []
    for s in segments:
        txt = (s.text or "").strip()
        if txt:
            out.append(Segment(float(s.start), float(s.end), txt))

    try:
        wav_path.unlink(missing_ok=True)
    except Exception:
        pass

    return out
