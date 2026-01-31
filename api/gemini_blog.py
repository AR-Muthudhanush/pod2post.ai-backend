import json
import os
from google import genai

MODEL = "gemini-2.5-flash"

def _client() -> genai.Client:
    # SDK reads GEMINI_API_KEY from env automatically in most setups,
    # but passing explicitly is safer & clearer.
    api_key = os.getenv("GEMINI_API_KEY", "")
    if not api_key:
        raise RuntimeError("Missing GEMINI_API_KEY in .env")
    return genai.Client(api_key=api_key)

def gemini_text(prompt: str) -> str:
    client = _client()
    resp = client.models.generate_content(model=MODEL, contents=prompt)
    # keep it simple; SDK returns a text field in typical cases
    return (resp.text or "").strip()

def gemini_json(prompt: str) -> dict:
    """
    Ask Gemini for STRICT JSON and parse it.
    (If model returns extra text, we hard-trim to JSON)
    """
    raw = gemini_text(prompt)

    # Best-effort JSON extraction
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError(f"Gemini did not return JSON. Raw: {raw[:200]}")
    raw_json = raw[start : end + 1]
    return json.loads(raw_json)
