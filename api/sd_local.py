# backend/api/sd_local.py
# Clean Stable Diffusion local loader (Torch 2.2.0+cu121)
# No DLL hacks needed now.



from __future__ import annotations

import os
from pathlib import Path

from .dll_where import probe
probe()


import torch
from diffusers import StableDiffusionPipeline

# ----------------------------
# Config
# ----------------------------
HF_MODEL_ROOT = Path(
    r"C:\Users\Shivadharshini\.cache\huggingface\hub\models--runwayml--stable-diffusion-v1-5"
)

DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
DTYPE = torch.float16 if DEVICE == "cuda" else torch.float32

_PIPE: StableDiffusionPipeline | None = None


# ----------------------------
# Helpers
# ----------------------------
def clamp_prompt_words(text: str, max_words: int = 35) -> str:
    """Simple clamp to avoid CLIP 77-token warnings."""
    return " ".join((text or "").split()[:max_words]).strip()


def _resolve_sd_snapshot_path() -> str:
    """
    HF cache layout:
      models--runwayml--stable-diffusion-v1-5/
        snapshots/<hash>/model_index.json

    Returns the latest snapshot folder containing model_index.json.
    """
    if (HF_MODEL_ROOT / "model_index.json").exists():
        return str(HF_MODEL_ROOT)

    snap_dir = HF_MODEL_ROOT / "snapshots"
    if not snap_dir.exists():
        raise FileNotFoundError(f"Stable Diffusion cache not found: {snap_dir}")

    candidates = [
        p for p in snap_dir.iterdir()
        if p.is_dir() and (p / "model_index.json").exists()
    ]
    if not candidates:
        raise FileNotFoundError(f"No snapshot with model_index.json under: {snap_dir}")

    latest = max(candidates, key=lambda x: x.stat().st_mtime)
    return str(latest)


# ----------------------------
# Public API
# ----------------------------
def get_pipe() -> StableDiffusionPipeline:
    """
    Lazily load and cache the pipeline.
    Tip: run Django with `--noreload` while testing GPU pipelines.
    """
    global _PIPE
    if _PIPE is not None:
        return _PIPE

    # Optional: avoid initializing the pipeline in Django autoreloader parent process
    # (prevents duplicate GPU init / memory spikes on Windows)
    if os.environ.get("RUN_MAIN") == "false":
        # In some setups RUN_MAIN exists; safest is just to continue,
        # but you can early-return/raise if you want.
        pass

    sd_path = _resolve_sd_snapshot_path()
    print("🔄 Loading Stable Diffusion from:", sd_path)

    pipe = StableDiffusionPipeline.from_pretrained(
        sd_path,
        torch_dtype=DTYPE,
        local_files_only=True,
        safety_checker=None,  # keep if you want; enable for public-facing apps
    )

    pipe = pipe.to(DEVICE)

    # Memory/perf tweaks (safe defaults)
    pipe.enable_attention_slicing()
    pipe.vae.enable_slicing()

    _PIPE = pipe
    print("✅ Stable Diffusion loaded on", DEVICE)
    return _PIPE
