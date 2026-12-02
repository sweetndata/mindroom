"""실제 이미지/LED 없이 개발하기 위한 데모 자산 + LED 현장 테스트 패턴."""
from __future__ import annotations

import colorsys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .emotion import EMOTIONS

# 감정별 대표 색상 (HSV hue 0-1)
_HUES = {"joy": 0.12, "excited": 0.02, "tense": 0.93, "melancholy": 0.62, "dreamy": 0.78,
         "calm": 0.52, "serene": 0.08, "romantic": 0.95}


def make_demo_images(out_dir: Path, per_emotion: int = 6, size=(1080, 1920), seed: int = 0) -> int:
    rng = np.random.default_rng(seed)
    w, h = size
    yy, xx = np.mgrid[0:h, 0:w] / max(w, h)
    n = 0
    for emo in EMOTIONS:
        d = out_dir / emo
        d.mkdir(parents=True, exist_ok=True)
        for i in range(per_emotion):
            hue = (_HUES[emo] + rng.uniform(-0.05, 0.05)) % 1
            cx, cy = rng.uniform(0.2, 0.8), rng.uniform(0.3, 1.2)
            r = np.sqrt((xx - cx * w / max(w, h)) ** 2 + (yy - cy * h / max(w, h) * 0.6) ** 2)
            glow = np.clip(1.2 - r * 1.8, 0, 1) ** 1.5
            rgb = np.zeros((h, w, 3))
            c1 = np.array(colorsys.hsv_to_rgb(hue, 1.0, 1.0))
            c2 = np.array(colorsys.hsv_to_rgb((hue + 0.15) % 1, 0.9, 0.35))
            rgb = glow[..., None] * c1 + (1 - glow[..., None]) * c2 * (1 - yy[..., None] * 0.5)
            img = Image.fromarray((np.clip(rgb, 0, 1) * 255).astype(np.uint8))
            draw = ImageDraw.Draw(img)
            for _ in range(40):  # 빛 입자
                x, y, s = rng.uniform(0, w), rng.uniform(0, h), rng.uniform(3, 18)
                cc = tuple(int(v * 255) for v in colorsys.hsv_to_rgb((hue + rng.uniform(-0.1, 0.1)) % 1, 0.5, 1))
                draw.ellipse([x - s, y - s, x + s, y + s], fill=cc)
            img.save(d / f"{emo}_{i:02d}.jpg", quality=92)
            n += 1
    return n


def make_led_test_patterns(out_dir: Path, canvas=(640, 1024)) -> list[Path]:
    """현장 LED 에서 확인할 패턴: 컬러바, 채도 램프, 그레이 램프, 모듈 그리드."""
    w, h = canvas
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []

    bars = Image.new("RGB", canvas)
    cols = [(255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0), (255, 0, 255), (255, 0, 0), (0, 0, 255), (0, 0, 0)]
    dr = ImageDraw.Draw(bars)
    for i, c in enumerate(cols):
        dr.rectangle([0, i * h // 8, w, (i + 1) * h // 8], fill=c)
    paths.append(out_dir / "01_colorbars.png")
    bars.save(paths[-1])

    # 세로: hue 0->1, 가로: 채도 0->1 (LED 에서 고채도 영역이 뭉개지는지 확인)
    hue = np.linspace(0, 1, h, endpoint=False)[:, None]
    s = np.linspace(0, 1, w)[None, :]
    hh, ss = np.broadcast_arrays(hue, s)
    sat = np.stack(np.vectorize(colorsys.hsv_to_rgb)(hh, ss, np.ones_like(hh)), -1)
    paths.append(out_dir / "02_hue_saturation.png")
    Image.fromarray((sat * 255).astype(np.uint8)).save(paths[-1])

    gray = np.repeat(np.linspace(0, 255, w)[None, :], h, 0).astype(np.uint8)
    paths.append(out_dir / "03_gray_ramp.png")
    Image.fromarray(gray).convert("RGB").save(paths[-1])

    grid = Image.new("RGB", canvas, (10, 10, 10))
    dr = ImageDraw.Draw(grid)
    for x in range(0, w + 1, 128):
        dr.line([min(x, w - 1), 0, min(x, w - 1), h], fill=(255, 0, 0))
    for y in range(0, h + 1, 64):
        dr.line([0, min(y, h - 1), w, min(y, h - 1)], fill=(0, 255, 0))
    dr.text((10, 10), f"{w}x{h}  module 128x64", fill=(255, 255, 255))
    paths.append(out_dir / "04_module_grid.png")
    grid.save(paths[-1])
    return paths
