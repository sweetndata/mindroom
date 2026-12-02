"""감정 -> 영상 프롬프트. 이미지별 prompt(catalog) 가 있으면 우선 사용."""
from __future__ import annotations

from ..catalog import ImageItem

MOTION_BY_EMOTION = {
    "joy": "petals and light particles burst upward, warm sunlight flares, gentle upward camera rise",
    "excited": "energetic swirling color ribbons, fast shimmering light, dynamic slow push-in",
    "tense": "deep crimson and violet light pulses, dramatic shadows shifting, slow tense dolly",
    "melancholy": "soft rain of light, drifting mist in deep blue, slow lateral camera drift",
    "dreamy": "floating iridescent bubbles and haze, pastel neon glow, weightless slow orbit",
    "calm": "still water ripples, slow breathing light, almost static camera, tranquil",
    "serene": "warm golden haze, soft fabric gently swaying, slow gentle zoom out",
    "romantic": "rose-tinted glow, floating petals, soft bokeh sparkles, slow intimate push-in",
    "neutral": "subtle ambient light movement, slow gentle parallax",
}


def build_prompt(item: ImageItem, emotion: str, style: str, intensity: float = 0.5) -> str:
    motion = item.prompt.strip() or MOTION_BY_EMOTION.get(emotion, MOTION_BY_EMOTION["neutral"])
    pace = "slow, smooth" if intensity < 0.5 else "fluid, expressive"
    return f"{motion}. {pace} motion. {style}. Seamless loop, no cuts."
