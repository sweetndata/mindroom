"""임시(데모) 자산 생성 — 네트워크 없이 Pillow 로 그리고 ffmpeg 로 굽는다.

- <images_dir>/<product_id>/<quadrant>/demo_XX.jpg        세계관 색 + 분면 톤 그라데이션 + 큰 글자 (1080×1920)
- <media.root>/ad.mp4        "BRAND AD (임시)" + 초 카운터 (demo.ad_s 초)
- <media.root>/intro.mp4     문이 열리고 빛 속으로 들어간 뒤 검정으로 끝남 (demo.intro_s 초)
- <media.root>/loading.mp4   끊김 없이 반복되는 로딩 루프 (demo.loading_s 초)
- <media.root>/fallback/<product_id>/fb_XX.mp4   예비 영상 (Ken Burns, demo.fallback_s 초)
영상은 640×1024 H.264 yuv420p, 소리 없음. 크기·길이·fps 는 전부 cfg 의 mindroom.demo 로 덮어쓸 수 있다
(fps, video_size, image_size, fallback_s 는 default.yaml 에 없으면 기본값).
이미 있는 파일은 건너뛴다(force=True 면 다시 만든다).
"""
from __future__ import annotations

import logging
import math
import os
import random
import shutil
import subprocess
import uuid
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from luvfume.config import resolve_path
from luvfume.video.ffmpeg import ffmpeg_exe
from luvfume.video.mock import kenburns

from .assets import QUADRANTS, load_library
from .printing import font, hex_rgb, mix, tracked
from .settings import media_path, media_root, mr

log = logging.getLogger(__name__)

WHITE = (255, 255, 255)


def _even(v: int) -> int:
    return max(2, int(v) // 2 * 2)


def _opts(cfg: dict) -> dict:
    d = mr(cfg).get("demo") or {}
    vw, vh = d.get("video_size", [640, 1024])
    iw, ih = d.get("image_size", [1080, 1920])
    return {
        "ad_s": float(d.get("ad_s", 60)), "intro_s": float(d.get("intro_s", 45)), "loading_s": float(d.get("loading_s", 6)),
        "fallback_s": float(d.get("fallback_s", 8)), "fallback_per_world": int(d.get("fallback_per_world", 2)),
        "images_per_cell": int(d.get("images_per_cell", 4)), "fps": int(d.get("fps", 12)),
        "video_size": (_even(vw), _even(vh)), "image_size": (int(iw), int(ih)),
        "font": (mr(cfg).get("printer") or {}).get("font") or "",
    }


# ---------------------------------------------------------------- 그림 도우미
def _gradient(w: int, h: int, top, bottom, angle_shift: float = 0.0) -> np.ndarray:
    """위→아래 그라데이션(약간 비스듬히). float32 (h, w, 3)."""
    y = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    x = np.linspace(-0.5, 0.5, w, dtype=np.float32)[None, :]
    t = np.clip(y + angle_shift * x, 0, 1)[..., None]
    return np.asarray(top, np.float32) * (1 - t) + np.asarray(bottom, np.float32) * t


def _glow(w: int, h: int, cx: float, cy: float, radius: float) -> np.ndarray:
    """중심 (cx, cy) 픽셀, 반지름 radius 의 부드러운 빛 (h, w, 1) 0~1."""
    ys = (np.arange(h, dtype=np.float32)[:, None] - cy) / radius
    xs = (np.arange(w, dtype=np.float32)[None, :] - cx) / radius
    return np.exp(-(xs * xs + ys * ys))[..., None]


def _to_img(arr: np.ndarray) -> Image.Image:
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")


LOW = 4   # 부드러운 면(그라데이션·빛·흐림)은 1/4 해상도로 계산해 키운다 (속도)


def _soft_bg(w: int, h: int, top, bottom, angle_shift: float = 0.0, glows=()) -> Image.Image:
    """그라데이션 + 빛 번짐. glows = [(cx_frac, cy_frac, r_frac_of_w, rgb_add)]."""
    sw, sh = max(2, w // LOW), max(2, h // LOW)
    arr = _gradient(sw, sh, top, bottom, angle_shift)
    for cx, cy, r, add in glows:
        arr = arr + _glow(sw, sh, cx * sw, cy * sh, r * sw) * np.asarray(add, np.float32)
    return _to_img(arr).resize((w, h), Image.BILINEAR)


def _soft_mask(mask: Image.Image, blur: float) -> Image.Image:
    """L 마스크를 작게 줄여 흐린 뒤 다시 키운다 (큰 반경 흐림을 싸게)."""
    small = mask.resize((max(2, mask.width // LOW), max(2, mask.height // LOW)), Image.BOX)
    return small.filter(ImageFilter.GaussianBlur(max(0.5, blur / LOW))).resize(mask.size, Image.BILINEAR)


def _scene_image(size, pc, qc, seed: int, title: str, big: str, small: str, tag: str, fpath: str) -> Image.Image:
    """세계관 색(위) → 분면 색(아래) + 빛 번짐·보케 + 큰 글자(흐린 그림자)."""
    w, h = size
    rng = random.Random(seed)
    img = _soft_bg(w, h, mix(pc, (20, 16, 28), 0.1), mix(qc, (20, 16, 28), 0.25), rng.uniform(-0.4, 0.4),
                   [(rng.uniform(0.2, 0.8), rng.uniform(0.15, 0.45), 0.55, (90, 90, 90))])
    bokeh = Image.new("L", img.size, 0)
    bd = ImageDraw.Draw(bokeh)
    for _ in range(14):
        r = rng.uniform(0.03, 0.12) * w
        x, y = rng.uniform(0, w), rng.uniform(0, h)
        bd.ellipse((x - r, y - r, x + r, y + r), fill=rng.randint(18, 46))
    img.paste(Image.new("RGB", img.size, WHITE), (0, 0), _soft_mask(bokeh, w * 0.01))
    s = w / 1080
    texts = [((w / 2, h * 0.40), title, font(int(96 * s), 800, fpath)),
             ((w / 2, h * 0.52), big, font(int(200 * s), 800, fpath)),
             ((w / 2, h * 0.64), small, font(int(72 * s), 500, fpath))]
    shadow = Image.new("L", img.size, 0)
    sd = ImageDraw.Draw(shadow)
    for xy, text, fnt in texts:
        sd.text(xy, text, font=fnt, fill=160, anchor="mm")
    img.paste(Image.new("RGB", img.size, (0, 0, 0)), (0, 0), _soft_mask(shadow, 16 * s))
    d = ImageDraw.Draw(img)
    tracked(d, (w / 2, h * 0.08), tag, font(int(30 * s), 700, fpath), WHITE, tracking=8 * s)
    for xy, text, fnt in texts:
        d.text(xy, text, font=fnt, fill=WHITE, anchor="mm")
    return img


# ---------------------------------------------------------------- 영상 인코딩
def _encode_frames(frames, dest: Path, size: tuple[int, int], fps: int) -> None:
    """RGB 프레임(PIL)을 ffmpeg 표준입력으로 넘겨 H.264 로 굽는다. 다 구운 뒤에만 dest 로 옮긴다."""
    w, h = size
    part = dest.with_name(dest.name + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
           "-movflags", "+faststart", "-an", "-f", "mp4", str(part)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for fr in frames:
            proc.stdin.write(fr.convert("RGB").tobytes())
        proc.stdin.close()
    except (BrokenPipeError, OSError):
        pass
    err = proc.stderr.read().decode("utf-8", "replace")
    if proc.wait() != 0:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg 인코딩 실패: {dest.name}\n{err[-1500:]}")
    os.replace(part, dest)


def _ad_frames(T: float, size, fps: int, fpath: str):
    w, h = size
    s = w / 640
    n = max(1, round(T * fps))
    top, bottom = (196, 52, 104), (64, 36, 140)
    f_title, f_sub = font(int(64 * s), 800, fpath), font(int(28 * s), 500, fpath)
    f_count, f_small = font(int(220 * s), 800, fpath), font(int(26 * s), 500, fpath)
    bx0, bx1, by, bh = w * 0.12, w * 0.88, h * 0.80, 5 * s
    # 변하지 않는 글자·막대 테두리는 한 번만 그린다 (속도)
    static = Image.new("L", (w, h), 0)
    sd = ImageDraw.Draw(static)
    tracked(sd, (w / 2, h * 0.12), "BRAND AD", f_title, 255, tracking=10 * s)
    sd.text((w / 2, h * 0.21), "광고 자리 (임시)", font=f_sub, fill=255, anchor="mm")
    sd.text((w / 2, h * 0.64), f"초  /  {T:g}초", font=f_sub, fill=255, anchor="mm")
    sd.rounded_rectangle((bx0, by - bh, bx1, by + bh), radius=bh, outline=255, width=max(1, int(2 * s)))
    sd.text((w / 2, h * 0.92), "실제 광고 영상으로 교체하세요", font=f_small, fill=255, anchor="mm")
    white = Image.new("RGB", (w, h), WHITE)
    digits: dict[int, Image.Image] = {}
    for i in range(n):
        t = i / fps
        ph = 0.5 + 0.5 * math.sin(2 * math.pi * t / 6.0)
        img = _soft_bg(w, h, mix(top, bottom, 0.3 * ph), mix(bottom, top, 0.2 * ph), 0.6,
                       [(0.3 + 0.4 * ph, 0.3, 0.6, (60, 60, 60))])
        sec = int(t)
        if sec not in digits:
            m = static.copy()
            ImageDraw.Draw(m).text((w / 2, h * 0.50), str(sec), font=f_count, fill=255, anchor="mm")
            digits = {sec: m}
        img.paste(white, (0, 0), digits[sec])
        ImageDraw.Draw(img).rounded_rectangle((bx0, by - bh, bx0 + (bx1 - bx0) * min(1.0, (i + 1) / n), by + bh), radius=bh, fill=WHITE)
        yield img


def _smooth(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def _intro_frames(T: float, size, fps: int, fpath: str):
    """어두운 방 → 문틈 빛 → 문이 열림 → 빛 속으로 다가감 → 검정."""
    w, h = size
    s = w / 640
    n = max(1, round(T * fps))
    room_top, room_bottom = (14, 12, 24), (30, 24, 40)
    light = (255, 236, 205)
    white = Image.new("RGB", (w, h), light)
    black = Image.new("RGB", (w, h), (0, 0, 0))
    f_tag = font(int(22 * s), 600, fpath)
    for i in range(n):
        u = i / max(n - 1, 1)
        fade = _smooth(u / 0.08) * (1 - _smooth((u - 0.86) / 0.14) * 0.97)
        opening = _smooth((u - 0.2) / 0.4)
        zoom = 1 + 3.2 * _smooth((u - 0.55) / 0.33) ** 1.5
        cx, cy = w / 2, h * 0.56
        dw, dh = w * 0.40 * zoom, h * 0.56 * zoom
        dx0, dy0, dx1, dy1 = cx - dw / 2, cy - dh / 2, cx + dw / 2, cy + dh / 2
        # 문 너머의 빛 + 바닥으로 번지는 빛
        bright = 0.15 + 0.85 * opening
        glow = tuple(c * 0.55 * bright for c in light)
        img = _soft_bg(w, h, room_top, room_bottom, 0.0, [(cx / w, dy1 / h, dw * (0.8 + 1.2 * opening) / w, glow)])
        d = ImageDraw.Draw(img)
        inner = mix((255, 236, 205), (255, 250, 240), opening)
        d.rectangle((dx0, dy0, dx1, dy1), fill=inner)
        # 문짝 두 개: 경첩(바깥) 쪽으로 접히며 원근으로 좁아진다
        half = dw / 2
        leaf_w = half * (1 - opening * 0.92)
        skew = dh * 0.06 * opening
        wood, edge = (58, 40, 52), (92, 66, 80)
        d.polygon([(dx0, dy0), (dx0 + leaf_w, dy0 + skew), (dx0 + leaf_w, dy1 - skew), (dx0, dy1)], fill=wood, outline=edge)
        d.polygon([(dx1, dy0), (dx1 - leaf_w, dy0 + skew), (dx1 - leaf_w, dy1 - skew), (dx1, dy1)], fill=wood, outline=edge)
        if opening < 0.05:   # 닫힌 문 틈으로 새는 빛
            d.line((cx, dy0 + 4, cx, dy1 - 4), fill=(255, 226, 180), width=max(1, int(3 * s)))
        kr = 7 * s * zoom
        for kx in (dx0 + leaf_w - 18 * s * zoom * (1 - opening), dx1 - leaf_w + 18 * s * zoom * (1 - opening)):
            d.ellipse((kx - kr, cy - kr, kx + kr, cy + kr), fill=(200, 170, 120))
        d.rectangle((dx0 - 10 * s * zoom, dy0 - 10 * s * zoom, dx1 + 10 * s * zoom, dy1), outline=(120, 96, 110), width=max(2, int(6 * s * zoom)))
        # 빛 속으로 들어가면서 화면이 하얗게 → 마지막에 검정
        wash = _smooth((u - 0.62) / 0.22) * 0.9
        if wash > 0:
            img = Image.blend(img, white, wash)
        if fade < 1:
            img = Image.blend(black, img, fade)
        if u < 0.5:
            ImageDraw.Draw(img).text((w / 2, h * 0.95), "INTRO (임시)", font=f_tag, fill=tuple(int(170 * fade) for _ in range(3)), anchor="mm")
        yield img


def _loading_frames(T: float, size, fps: int, fpath: str):
    """점 12개가 도는 루프. 정수 바퀴를 돌아 처음과 끝이 이어진다."""
    w, h = size
    s = w / 640
    n = max(1, round(T * fps))
    turns = max(1, round(T / 1.5))
    bg = _soft_bg(w, h, (24, 20, 34), (44, 30, 58), 0.0, [(0.5, 0.45, 0.5, (30, 30, 30))])
    f_msg, f_tag = font(int(32 * s), 600, fpath), font(int(22 * s), 600, fpath)
    for i in range(n):
        ang = 2 * math.pi * turns * i / n
        img = bg.copy()
        d = ImageDraw.Draw(img)
        cx, cy, R = w / 2, h * 0.45, 70 * s
        for k in range(12):
            a = ang + 2 * math.pi * k / 12
            lvl = 0.25 + 0.75 * (k / 11)
            r = (5 + 5 * lvl) * s
            x, y = cx + R * math.cos(a), cy + R * math.sin(a)
            d.ellipse((x - r, y - r, x + r, y + r), fill=tuple(int(255 * lvl) for _ in range(3)))
        d.text((w / 2, h * 0.62), "영상을 준비하고 있어요", font=f_msg, fill=WHITE, anchor="mm")
        d.text((w / 2, h * 0.95), "LOADING (임시)", font=f_tag, fill=(150, 140, 160), anchor="mm")
        yield img


# ---------------------------------------------------------------- 진입점
def make_demo_assets(cfg: dict, force: bool = False) -> dict:
    """임시 자산을 만든다. 반환: {"images", "videos", "skipped", "seconds"}."""
    t0 = time.monotonic()
    o = _opts(cfg)
    lib = load_library(cfg)
    fpath = o["font"]
    made_img = made_vid = skipped = 0

    images_dir = resolve_path(mr(cfg)["assets"]["images_dir"])
    for pi, (pid, p) in enumerate(lib.products.items()):
        pc = hex_rgb(p.color)
        for qi, q in enumerate(QUADRANTS):
            ql = lib.quadrant_labels.get(q) or {}
            qc = hex_rgb(ql.get("color") or "#888888")
            for k in range(1, o["images_per_cell"] + 1):
                dest = images_dir / pid / q / f"demo_{k:02d}.jpg"
                if dest.exists() and not force:
                    skipped += 1
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                img = _scene_image(o["image_size"], pc, qc, seed=pi * 1000 + qi * 100 + k, title=p.world,
                                   big=str(ql.get("label_ko") or q), small=f"#{k:02d}", tag="DEMO · 임시 이미지", fpath=fpath)
                img.save(dest, "JPEG", quality=90)
                made_img += 1

    root = media_root(cfg)
    root.mkdir(parents=True, exist_ok=True)
    size, fps = o["video_size"], o["fps"]
    jobs = [("ad_video", _ad_frames, o["ad_s"]), ("intro_video", _intro_frames, o["intro_s"]),
            ("loading_video", _loading_frames, o["loading_s"])]
    for key, gen, secs in jobs:
        dest = media_path(cfg, key)
        if dest is None:
            continue
        if dest.exists() and not force:
            skipped += 1
            continue
        _encode_frames(gen(secs, size, fps, fpath), dest, size, fps)
        made_vid += 1

    fb_root = media_path(cfg, "fallback_dir")
    if fb_root is not None and o["fallback_per_world"] > 0:
        # tempfile.mkdtemp 는 쓰지 않는다: 네트워크 공유에서는 mkdtemp 가 만든 폴더(0o700)에 접근이 거부된다
        # (루트의 pytest-cache-files-* 잔재와 같은 원인). 평범한 폴더를 만들고 끝나면 지운다.
        tmpd = root / f".demo_tmp_{uuid.uuid4().hex[:8]}"
        tmpd.mkdir(parents=True, exist_ok=True)
        try:
            for pi, (pid, p) in enumerate(lib.products.items()):
                for k in range(1, o["fallback_per_world"] + 1):
                    dest = fb_root / pid / f"fb_{k:02d}.mp4"
                    if dest.exists() and not force:
                        skipped += 1
                        continue
                    q = QUADRANTS[(k - 1) % len(QUADRANTS)]
                    qc = hex_rgb((lib.quadrant_labels.get(q) or {}).get("color") or "#888888")
                    still = tmpd / f"{pid}_{k:02d}.jpg"
                    _scene_image((size[0] * 2, size[1] * 2), hex_rgb(p.color), qc, seed=9000 + pi * 10 + k,
                                 title=p.world, big="예비 영상", small=f"FB {k:02d}", tag="FALLBACK · 임시", fpath=fpath
                                 ).save(still, "JPEG", quality=90)
                    out = tmpd / f"{pid}_{k:02d}.mp4"
                    kenburns(still, out, duration_s=o["fallback_s"], fps=fps, size=size)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(out), str(dest))
                    made_vid += 1
        finally:
            shutil.rmtree(tmpd, ignore_errors=True)

    summary = {"images": made_img, "videos": made_vid, "skipped": skipped, "seconds": round(time.monotonic() - t0, 1)}
    log.info("임시 자산: %s", summary)
    return summary
