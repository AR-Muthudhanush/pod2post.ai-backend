from __future__ import annotations

from dataclasses import dataclass
from typing import List, Dict, Tuple
import re

import numpy as np
from sentence_transformers import SentenceTransformer


# ----------------------------
# Data structures
# ----------------------------

@dataclass
class Segment:
    start: float
    end: float
    text: str


@dataclass
class HighlightPick:
    start: float
    end: float
    text: str
    score: float


# ----------------------------
# Hook heuristic scoring words
# ----------------------------

HOOK_WORDS = [
    "truth", "reality", "secret", "mistake", "lesson",
    "why", "how", "never", "always", "most people",
    "shocking", "crazy", "important", "warning"
]

HIN_WORDS = [
    "sach", "galti", "seekh", "kyon", "kaise",
    "dekho", "yaar", "bhai", "crore", "lakh", "paise",
    "zaroori", "dhyaan", "suno"
]


def _score_text(t: str) -> float:
    """
    Cheap scoring heuristic to create a candidate pool.
    """
    s = (t or "").lower().strip()
    if not s:
        return 0.0

    score = 0.0

    # English hook words
    for w in HOOK_WORDS:
        if w in s:
            score += 1.0

    # Hindi hook words (word boundary match)
    for w in HIN_WORDS:
        if re.search(rf"\b{re.escape(w)}\b", s):
            score += 0.6

    # numbers add curiosity
    if re.search(r"\b\d+(\.\d+)?\b", s):
        score += 0.7

    # questions are hooks
    score += 0.3 * s.count("?")

    # emphasize punchy exclamations
    score += 0.2 * s.count("!")

    return score


# ----------------------------
# ✅ Embed model cache
# ----------------------------

_EMBED_MODELS: Dict[str, SentenceTransformer] = {}


def _get_embed_model(name: str) -> SentenceTransformer:
    """
    Cache SentenceTransformer so we don't reload the model every run.
    """
    if name not in _EMBED_MODELS:
        _EMBED_MODELS[name] = SentenceTransformer(name)
    return _EMBED_MODELS[name]


# ----------------------------
# ✅ Duration scoring (short clip friendly)
# ----------------------------

def _duration_bonus(duration: float) -> float:
    """
    Prefer 20–45 sec clips.
    - Best around ~35 sec.
    - Penalize too short / too long.
    """
    if duration <= 0:
        return -10.0

    # Hard penalties
    if duration < 15:
        return -2.5
    if duration > 70:
        return -2.0

    # Soft range preference
    target = 35.0
    # gaussian-like penalty for distance from target
    dist = abs(duration - target)

    # reward inside good band
    bonus = 1.4 - (dist / 25.0)  # dist=0 => +1.4, dist=25 => +0.4
    bonus = max(-0.8, bonus)

    # extra penalty outside main sweet spot
    if duration < 20:
        bonus -= 0.7
    if duration > 55:
        bonus -= 0.7

    return bonus


# ----------------------------
# ✅ Sentence ending extension inside picker
# ----------------------------

_SENT_END = (".", "?", "!", "।")


def _extend_to_sentence_end(
    segments: List[Segment],
    start: float,
    end: float,
    max_extra: float = 12.0,
) -> Tuple[float, str]:
    """
    Extend end time until we hit a sentence-ending punctuation or max_extra.
    Also returns updated joined text for the extended region.
    """
    limit = end + max_extra
    new_end = end

    parts: List[str] = []
    started = False

    for seg in segments:
        if seg.end < start:
            continue
        if seg.start > limit:
            break

        # Start collecting text when we are in or beyond original window
        if seg.start >= start:
            started = True

        if started:
            parts.append(seg.text)

        # only extend beyond original end
        if seg.start < end:
            continue

        new_end = seg.end
        txt = (seg.text or "").strip()
        if txt.endswith(_SENT_END):
            break

    # clamp
    new_end = min(new_end, limit)
    joined = " ".join(parts).strip()
    return new_end, joined


# ----------------------------
# Main highlight picker
# ----------------------------

def pick_highlights(
    segments: List[Segment],
    chunk_sec: int = 35,
    overlap_sec: int = 5,
    top_k: int = 10,
    sim_threshold: float = 0.86,
    embed_model: str = "sentence-transformers/all-MiniLM-L6-v2",
    extend_sentence: bool = True,
    extend_max_extra: float = 12.0,
) -> List[HighlightPick]:
    """
    1) Chunk transcript into rolling time windows
    2) Score each chunk (hooks + duration preference)
    3) Take top candidates
    4) Embed candidates and remove duplicates (greedy similarity threshold)
    5) Extend end to sentence boundary (optional)
    6) Return top_k highlights
    """
    if not segments:
        return []

    segments = sorted(segments, key=lambda x: x.start)
    start_t = float(segments[0].start)
    end_t = float(segments[-1].end)

    step = max(1, chunk_sec - overlap_sec)

    # ----- 1) Build rolling chunks -----
    chunks: List[Tuple[float, float, str]] = []
    t = start_t

    while t < end_t:
        ws, we = t, t + chunk_sec

        txts = []
        s_min, e_max = None, None

        for seg in segments:
            if seg.end < ws:
                continue
            if seg.start > we:
                break

            txts.append(seg.text)
            s_min = seg.start if s_min is None else min(s_min, seg.start)
            e_max = seg.end if e_max is None else max(e_max, seg.end)

        if txts and s_min is not None and e_max is not None:
            joined = " ".join(txts).strip()
            if len(joined) > 120:
                chunks.append((float(s_min), float(e_max), joined))

        t += step

    if not chunks:
        return []

    # ----- 2) Score + take candidate pool -----
    scored = []
    for s, e, text in chunks:
        base = _score_text(text)

        duration = float(e - s)
        dur_bonus = _duration_bonus(duration)

        # final score
        sc = base + dur_bonus
        scored.append((s, e, text, sc))

    scored.sort(key=lambda x: x[3], reverse=True)
    candidates = scored[: min(50, len(scored))]

    if not candidates:
        return []

    # ----- 3) Embeddings + greedy dedupe -----
    model = _get_embed_model(embed_model)
    texts = [c[2] for c in candidates]

    emb = model.encode(
        texts,
        normalize_embeddings=True,
        batch_size=32,
        show_progress_bar=False,
    )
    emb = np.asarray(emb, dtype=np.float32)

    picks: List[HighlightPick] = []
    selected_idx: List[int] = []

    for i, (s, e, text, sc) in enumerate(candidates):
        if not selected_idx:
            picks.append(HighlightPick(s, e, text, sc))
            selected_idx.append(i)
        else:
            sims = emb[i] @ emb[selected_idx].T
            if float(np.max(sims)) < sim_threshold:
                picks.append(HighlightPick(s, e, text, sc))
                selected_idx.append(i)

        if len(picks) >= top_k:
            break

    # ----- 4) Optional: extend end to sentence boundary -----
    if extend_sentence:
        improved: List[HighlightPick] = []
        for p in picks:
            new_end, new_text = _extend_to_sentence_end(
                segments=segments,
                start=p.start,
                end=p.end,
                max_extra=extend_max_extra,
            )

            # Avoid extremely long extension
            if new_end - p.start > 70:
                improved.append(p)
            else:
                improved.append(
                    HighlightPick(
                        start=p.start,
                        end=new_end,
                        text=new_text if new_text else p.text,
                        score=p.score,
                    )
                )
        picks = improved

    return picks
