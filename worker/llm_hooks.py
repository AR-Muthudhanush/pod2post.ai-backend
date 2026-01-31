from __future__ import annotations
import os
import json
from dotenv import load_dotenv
from groq import Groq

load_dotenv()

# Initialize client
client = Groq(
    api_key=os.getenv("GROQ_API_KEY")
)

MODEL = "llama-3.1-8b-instant"


def generate_title_and_hooks(text: str) -> dict:
    """
    Uses Groq LLaMA 3.1 8B to generate:
    - title (short, catchy)
    - 3 Hinglish hook lines
    """

    prompt = f"""
You are a growth editor for Indian podcasts.

The input is a transcript snippet (Hindi + English mixed).
Your task is to generate scroll-stopping content.

Rules:
- Hinglish is allowed
- Keep it punchy
- No emojis spam
- Do NOT add explanations

Return ONLY valid JSON in this exact format:
{{
  "title": "short catchy title (max 8 words)",
  "hooks": [
    "hook line 1",
    "hook line 2",
    "hook line 3"
  ]
}}

Transcript snippet:
\"\"\"{text}\"\"\"
"""

    try:
        res = client.chat.completions.create(
            model=MODEL,
            messages=[
                {"role": "system", "content": "You write viral hooks for Indian social media."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.7,
            max_tokens=300,
        )

        content = res.choices[0].message.content.strip()

        # Try parsing JSON
        if content.startswith("{"):
            return json.loads(content)

    except Exception as e:
        print("Groq LLM error:", e)

    # 🔁 Safe fallback (never break pipeline)
    return {
        "title": "Clip-worthy moment",
        "hooks": [
            "Most people miss this point",
            "Ye mindset sab kuch change karta hai",
            "Nobody talks about this honestly",
        ],
    }
