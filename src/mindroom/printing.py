"""출력 카드(4×6인치 세로, 1240×1844 @300dpi) 그리기와 프린터.

카드 구성(위→아래): 세계관 색 그라데이션 + 감정 좌표 그림 → "무의식 속 향기의 감정" + 큰 감정 라벨 + 한두 문장
→ 향 정보(왼쪽) · 뇌파 지표 6개 막대(오른쪽) → "{이름} 님 · 날짜 · No.0000".
WindowsPrinter 는 pywin32 를 쓸 때만 import 한다(설치·프린터가 없어도 서버는 뜬다).
"""
from __future__ import annotations

import functools
import logging
import shutil
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .assets import Product
from .settings import mr

log = logging.getLogger(__name__)

FONT_CANDIDATES = ("C:/Windows/Fonts/NotoSansKR-VF.ttf", "C:/Windows/Fonts/malgun.ttf")
BOLD_FALLBACK = "C:/Windows/Fonts/malgunbd.ttf"

PAPER = (250, 247, 243)
INK = (34, 30, 40)
MUTED = (128, 120, 132)
WHITE = (255, 255, 255)


# ---------------------------------------------------------------- 글꼴·색 도우미
@functools.lru_cache(maxsize=64)
def font(size: int, weight: int = 400, path: str = "") -> ImageFont.FreeTypeFont:
    """한글 글꼴. path 가 비면 NotoSansKR-VF → malgun 순. 가변 글꼴이면 wght 축을 맞춘다."""
    for cand in ([path] if path else []) + list(FONT_CANDIDATES):
        if not cand or not Path(cand).exists():
            continue
        f = ImageFont.truetype(cand, size)
        try:
            f.set_variation_by_axes([weight])
            return f
        except Exception:  # noqa: BLE001 — 가변 글꼴이 아니면 굵은 파일로
            if weight >= 600 and Path(BOLD_FALLBACK).exists() and "malgun" in cand.lower():
                return ImageFont.truetype(BOLD_FALLBACK, size)
            return f
    return ImageFont.load_default(size)


def hex_rgb(h: str) -> tuple[int, int, int]:
    h = (h or "#888888").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        return (136, 136, 136)


def mix(a, b, t: float) -> tuple[int, int, int]:
    return tuple(int(round(x + (y - x) * t)) for x, y in zip(a, b))


def luminance(c) -> float:
    return (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255.0


def vgradient(w: int, h: int, stops: list[tuple[float, tuple[int, int, int]]]) -> Image.Image:
    """세로 그라데이션. stops = [(0~1, rgb)...] 오름차순."""
    ys = np.linspace(0.0, 1.0, h)
    pos = [s[0] for s in stops]
    cols = np.array([s[1] for s in stops], dtype=np.float32)
    rgb = np.stack([np.interp(ys, pos, cols[:, i]) for i in range(3)], axis=1)
    arr = np.repeat(rgb[:, None, :], w, axis=1)
    return Image.fromarray(arr.clip(0, 255).astype(np.uint8), "RGB")


def tracked(draw: ImageDraw.ImageDraw, xy, text: str, fnt, fill, tracking: float = 0.0, align: str = "center") -> float:
    """자간을 둔 한 줄. align = left|center|right (xy 의 x 기준), y 는 글자 위쪽. 그린 폭을 돌려준다."""
    widths = [fnt.getlength(ch) for ch in text]
    total = sum(widths) + tracking * max(len(text) - 1, 0)
    x, y = xy
    x = x - total / 2 if align == "center" else x - total if align == "right" else x
    for ch, w in zip(text, widths):
        draw.text((x, y), ch, font=fnt, fill=fill, anchor="la")
        x += w + tracking
    return total


def wrap(text: str, fnt, max_w: float) -> list[str]:
    """단어 단위로 줄바꿈. 한 단어가 너무 길면 글자 단위로 자른다."""
    lines: list[str] = []
    cur = ""
    for word in text.split():
        cand = f"{cur} {word}".strip()
        if fnt.getlength(cand) <= max_w:
            cur = cand
            continue
        if cur:
            lines.append(cur)
        cur = ""
        for ch in word:
            if fnt.getlength(cur + ch) > max_w and cur:
                lines.append(cur)
                cur = ""
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def balanced_wrap(text: str, fnt, max_w: float) -> list[str]:
    """줄 수는 그대로 두고 줄 길이를 고르게(마지막 줄에 한 단어만 남지 않게)."""
    lines = wrap(text, fnt, max_w)
    w = max_w
    while len(lines) >= 2 and w > max_w * 0.5:
        cand = wrap(text, fnt, w - 8)
        if len(cand) != len(lines):
            break
        lines, w = cand, w - 8
    return lines


# ---------------------------------------------------------------- 카드
@dataclass
class CardData:
    name: str
    when: datetime
    product: Product
    quadrant: str
    label_ko: str
    valence: float
    arousal: float
    metrics: dict[str, int]
    metric_labels: dict[str, str]      # 막대 순서 = 이 dict 의 순서
    session_no: int


_DEFAULT_QUADRANTS = {"flutter": ("설렘", "#E2507A"), "comfort": ("편안함", "#E9A93B"),
                      "clarity": ("또렷함", "#2FA893"), "calm": ("차분함", "#6B3FA0")}


def _quadrant_style(cfg: dict) -> tuple[dict[str, str], dict[str, tuple[int, int, int]]]:
    """products.yaml 의 quadrant_labels → (이름, 색). 읽지 못하면 기본값."""
    labels: dict = {}
    try:
        from .assets import load_library  # noqa: PLC0415
        labels = load_library(cfg).quadrant_labels
    except Exception:  # noqa: BLE001
        log.exception("quadrant_labels 를 읽지 못해 기본값을 씁니다")
    names = {q: str((labels.get(q) or {}).get("label_ko") or n) for q, (n, _) in _DEFAULT_QUADRANTS.items()}
    colors = {q: hex_rgb((labels.get(q) or {}).get("color") or c) for q, (_, c) in _DEFAULT_QUADRANTS.items()}
    return names, colors


def _overlay(base: Image.Image, draw_fn) -> Image.Image:
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw_fn(ImageDraw.Draw(layer))
    return Image.alpha_composite(base, layer)


def render_card(data: CardData, cfg: dict) -> Image.Image:
    pcfg = mr(cfg).get("printer") or {}
    W, H = (int(v) for v in pcfg.get("paper_px", [1240, 1844]))
    fpath = pcfg.get("font") or ""
    s = W / 1240.0                     # 다른 용지 크기에도 비율 유지
    px = lambda v: int(round(v * s))   # noqa: E731
    F = lambda size, weight=400: font(px(size), weight, fpath)  # noqa: E731
    M = px(96)

    pc = hex_rgb(data.product.color)
    qnames, qcolors = _quadrant_style(cfg)
    qc = qcolors.get(data.quadrant, INK)
    qc_text = mix(qc, INK, 0.25) if luminance(qc) > 0.55 else qc   # 밝은 분면 색은 글자용으로 조금 어둡게

    # 1) 배경: 위쪽 세계관 색 → 종이색
    band_h = px(780)
    img = Image.new("RGB", (W, H), PAPER)
    img.paste(vgradient(W, band_h, [(0.0, pc), (0.45, mix(pc, PAPER, 0.35)), (1.0, PAPER)]), (0, 0))
    img = img.convert("RGBA")
    head_ink = INK if luminance(pc) > 0.62 else WHITE

    d = ImageDraw.Draw(img)
    tracked(d, (M, px(78)), "MIND ROOM", F(26, 700), head_ink, tracking=px(7), align="left")
    tracked(d, (W - M, px(78)), data.product.world.upper(), F(26, 500), head_ink, tracking=px(5), align="right")

    # 2) 감정 좌표 그림
    panel = px(560)
    pl, pt = (W - panel) // 2, px(160)
    plot = px(400)
    cx, cy = W // 2, pt + panel // 2
    x0, y0, x1, y1 = cx - plot // 2, cy - plot // 2, cx + plot // 2, cy + plot // 2
    cells = {"flutter": (cx, y0, x1, cy), "clarity": (x0, y0, cx, cy), "comfort": (cx, cy, x1, y1), "calm": (x0, cy, cx, y1)}

    def _panel(ld: ImageDraw.ImageDraw):
        ld.rounded_rectangle((pl, pt, pl + panel, pt + panel), radius=px(40), fill=(255, 255, 255, 240))
        for q, box in cells.items():
            ld.rectangle(box, fill=(*qcolors.get(q, INK), 92 if q == data.quadrant else 22))
    img = _overlay(img, _panel)
    d = ImageDraw.Draw(img)
    axis = mix(INK, WHITE, 0.55)
    d.line((x0, cy, x1, cy), fill=axis, width=px(2))
    d.line((cx, y0, cx, y1), fill=axis, width=px(2))
    small = F(22, 500)
    d.text((x1 + px(14), cy), "따뜻함", font=small, fill=MUTED, anchor="lm")
    d.text((x0 - px(14), cy), "깊이", font=small, fill=MUTED, anchor="rm")
    d.text((cx, y0 - px(14)), "활기", font=small, fill=MUTED, anchor="md")
    d.text((cx, y1 + px(14)), "이완", font=small, fill=MUTED, anchor="ma")
    corner = F(22, 700)
    pad = px(16)
    for q, (bx0, by0, bx1, by1) in cells.items():
        left, top = bx0 == x0, by0 == y0
        xy = (bx0 + pad if left else bx1 - pad, by0 + pad if top else by1 - pad)
        anchor = ("l" if left else "r") + ("a" if top else "d")
        col = qcolors.get(q, INK)
        col = mix(col, INK, 0.3) if luminance(col) > 0.55 else col
        d.text(xy, qnames.get(q, q), font=corner, fill=col if q == data.quadrant else mix(col, WHITE, 0.25), anchor=anchor)

    vx = max(-0.9, min(0.9, float(data.valence)))
    ay = max(-0.9, min(0.9, float(data.arousal)))
    dx, dy = cx + vx * plot / 2, cy - ay * plot / 2

    def _dot(ld: ImageDraw.ImageDraw):
        for r, a in ((px(58), 40), (px(40), 70), (px(28), 110)):
            ld.ellipse((dx - r, dy - r, dx + r, dy + r), fill=(*qc, a))
    img = _overlay(img, _dot)
    d = ImageDraw.Draw(img)
    r = px(17)
    d.ellipse((dx - r, dy - r, dx + r, dy + r), fill=qc, outline=WHITE, width=px(5))

    # 3) 감정 라벨 + 문장
    y = pt + panel + px(70)
    tracked(d, (W // 2, y), "무의식 속 향기의 감정", F(30, 500), MUTED, tracking=px(4))
    y += px(62)
    d.text((W // 2, y), data.label_ko, font=F(150, 800), fill=qc_text, anchor="ma")
    y += px(205)
    line_font = F(36, 400)
    for line in balanced_wrap(data.product.card_lines.get(data.quadrant, ""), line_font, W - 2 * M - px(60))[:3]:
        d.text((W // 2, y), line, font=line_font, fill=INK, anchor="ma")
        y += px(58)

    # 4) 아래 두 칸: 향 정보 | 뇌파 지표
    top2 = max(y + px(40), px(1250))
    d.line((M, top2, W - M, top2), fill=mix(PAPER, INK, 0.15), width=px(2))
    col_y = top2 + px(48)
    lx = M
    sw = px(18)
    d.rounded_rectangle((lx, col_y + px(8), lx + sw, col_y + px(8) + sw), radius=px(5), fill=pc)
    tracked(d, (lx + sw + px(14), col_y), "SCENT", F(22, 700), MUTED, tracking=px(5), align="left")
    yy = col_y + px(48)
    left_w = px(470)
    name_font = F(56, 800)
    while name_font.getlength(data.product.name) > left_w and name_font.size > px(30):
        name_font = font(name_font.size - 2, 800, fpath)
    d.text((lx, yy), data.product.name, font=name_font, fill=INK, anchor="la")
    yy += name_font.size + px(20)
    sub = " · ".join(t for t in (data.product.name_ko, data.product.world) if t)
    d.text((lx, yy), sub, font=F(28, 500), fill=MUTED, anchor="la")
    yy += px(52)
    for line in wrap(data.product.tagline, F(30, 400), left_w)[:2]:
        d.text((lx, yy), line, font=F(30, 400), fill=INK, anchor="la")
        yy += px(44)
    chips = [k for k in data.product.keywords if k][:5]
    if chips:                          # 향의 키워드를 작은 태그로
        yy += px(16)
        chip_font = F(22, 500)
        tx = lx
        for k in chips:
            cw = chip_font.getlength(k) + px(32)
            if tx + cw > lx + left_w:
                break
            d.rounded_rectangle((tx, yy, tx + cw, yy + px(44)), radius=px(22), outline=mix(pc, INK, 0.25), width=px(2))
            d.text((tx + cw / 2, yy + px(22)), k, font=chip_font, fill=mix(pc, INK, 0.55), anchor="mm")
            tx += cw + px(10)
        yy += px(52)
    notes = [(k.upper(), str(v).strip()) for k, v in (data.product.notes or {}).items() if str(v or "").strip()]
    if notes:
        yy += px(14)
        for k, v in notes[:3]:
            d.text((lx, yy), k, font=F(20, 700), fill=MUTED, anchor="la")
            for line in wrap(v, F(24, 400), left_w - px(110))[:1]:
                d.text((lx + px(110), yy - px(3)), line, font=F(24, 400), fill=INK, anchor="la")
            yy += px(38)

    rx0 = W // 2 + px(40)
    rx1 = W - M
    tracked(d, (rx0, col_y), "MIND SIGNAL", F(22, 700), MUTED, tracking=px(5), align="left")
    d.text((rx1, col_y + px(2)), "50 = 평소", font=F(20, 500), fill=MUTED, anchor="ra")
    row_y = col_y + px(56)
    label_font, val_font = F(26, 500), F(26, 700)
    bar_x0 = rx0 + px(96)
    bar_x1 = rx1 - px(60)
    bar_h = px(12)
    track = mix(PAPER, INK, 0.10)
    for key, label in data.metric_labels.items():
        val = max(0, min(100, int(round(float(data.metrics.get(key, 0) or 0)))))
        d.text((rx0, row_y), label, font=label_font, fill=INK, anchor="lm")
        d.rounded_rectangle((bar_x0, row_y - bar_h // 2, bar_x1, row_y + bar_h // 2), radius=bar_h // 2, fill=track)
        fx = bar_x0 + (bar_x1 - bar_x0) * val / 100
        if fx - bar_x0 >= bar_h:
            d.rounded_rectangle((bar_x0, row_y - bar_h // 2, fx, row_y + bar_h // 2), radius=bar_h // 2, fill=qc)
        mx = (bar_x0 + bar_x1) / 2
        d.line((mx, row_y - px(14), mx, row_y + px(14)), fill=mix(PAPER, INK, 0.45), width=px(2))
        d.text((rx1, row_y), str(val), font=val_font, fill=INK, anchor="rm")
        row_y += px(62)

    # 5) 아래: 이름 · 날짜 · 번호
    fy = H - px(150)
    d.line((M, fy, W - M, fy), fill=mix(PAPER, INK, 0.15), width=px(2))
    foot = f"{data.name} 님 · {data.when:%Y.%m.%d %H:%M} · No.{int(data.session_no):04d}"
    d.text((W // 2, fy + px(62)), foot, font=F(32, 500), fill=INK, anchor="mm")
    return img.convert("RGB")


# ---------------------------------------------------------------- 프린터
class Printer(ABC):
    @abstractmethod
    def print_image(self, path: Path) -> str:
        """"done" | "sim_saved". 실패 시 예외."""

    @abstractmethod
    def status(self) -> dict:
        """{"ok": bool, "message": str | None}"""


class SimPrinter(Printer):
    """인쇄하지 않고 PNG 만 남긴다. out_dir 를 주면 거기에도 복사."""

    def __init__(self, out_dir: Path | None = None):
        self.out_dir = Path(out_dir) if out_dir else None

    def print_image(self, path: Path) -> str:
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(f"카드 파일이 없습니다: {path}")
        if self.out_dir is not None:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, self.out_dir / path.name)
        return "sim_saved"

    def status(self) -> dict:
        return {"ok": True, "message": "시뮬레이션 프린터 (PNG 저장만)"}


# winspool 상태 비트 → 안내 문구
_PRINTER_FLAGS = [
    (0x00000080, "프린터가 오프라인입니다"),
    (0x00000010, "용지가 없습니다"),
    (0x00000008, "용지가 걸렸습니다"),
    (0x00000040, "용지 문제가 있습니다"),
    (0x00040000, "리본(잉크)을 확인해 주세요"),
    (0x00400000, "프린터 덮개가 열려 있습니다"),
    (0x00100000, "프린터에서 사용자 조치가 필요합니다"),
    (0x00001000, "프린터를 사용할 수 없습니다"),
    (0x00000002, "프린터 오류"),
]
_JOB_FLAGS = [
    (0x00000020, "프린터가 오프라인입니다"),
    (0x00000040, "용지가 없습니다"),
    (0x00000400, "프린터에서 사용자 조치가 필요합니다"),
    (0x00000200, "인쇄 작업이 막혀 있습니다"),
    (0x00000002, "인쇄 작업 오류"),
]
_ATTR_WORK_OFFLINE = 0x00000400


class WindowsPrinter(Printer):
    """윈도우 프린터로 인쇄(pywin32). 인쇄 후 대기열을 확인해 용지·리본·오프라인 문제를 예외로 알린다."""

    def __init__(self, name: str, wait_s: float = 45.0, poll_s: float = 0.5):
        self.name = name
        self.wait_s = wait_s
        self.poll_s = poll_s

    @staticmethod
    def _win32():
        import win32print  # noqa: PLC0415 — pywin32 는 실제 인쇄 때만
        return win32print

    def _installed(self, win32print) -> bool:
        flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        return any(p[2] == self.name for p in win32print.EnumPrinters(flags, None, 1))

    def status(self) -> dict:
        try:
            win32print = self._win32()
        except ImportError:
            return {"ok": False, "message": "pywin32 가 설치되어 있지 않아 인쇄할 수 없습니다"}
        try:
            if not self._installed(win32print):
                return {"ok": False, "message": f"프린터 '{self.name}' 를 찾을 수 없습니다 (윈도우 프린터 이름을 확인해 주세요)"}
            h = win32print.OpenPrinter(self.name)
            try:
                info = win32print.GetPrinter(h, 2)
            finally:
                win32print.ClosePrinter(h)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": f"프린터 상태를 읽지 못했습니다: {e}"}
        if info.get("Attributes", 0) & _ATTR_WORK_OFFLINE:
            return {"ok": False, "message": "프린터가 오프라인으로 설정되어 있습니다"}
        for bit, msg in _PRINTER_FLAGS:
            if info.get("Status", 0) & bit:
                return {"ok": False, "message": msg}
        return {"ok": True, "message": None}

    def print_image(self, path: Path) -> str:
        st = self.status()
        if not st["ok"]:
            raise RuntimeError(st["message"])
        import win32con  # noqa: PLC0415
        import win32ui  # noqa: PLC0415
        from PIL import ImageWin  # noqa: PLC0415

        win32print = self._win32()
        img = Image.open(path).convert("RGB")
        hdc = win32ui.CreateDC()
        hdc.CreatePrinterDC(self.name)
        try:
            pw, ph = hdc.GetDeviceCaps(win32con.HORZRES), hdc.GetDeviceCaps(win32con.VERTRES)
            if (pw > ph) != (img.width > img.height):
                img = img.rotate(90, expand=True)     # 드라이버가 가로 용지로 잡혀 있으면 돌려서 맞춘다
            sc = min(pw / img.width, ph / img.height)
            w, h = int(img.width * sc), int(img.height * sc)
            x, y = (pw - w) // 2, (ph - h) // 2
            hdc.StartDoc(Path(path).name)
            hdc.StartPage()
            ImageWin.Dib(img).draw(hdc.GetHandleOutput(), (x, y, x + w, y + h))
            hdc.EndPage()
            hdc.EndDoc()
        finally:
            hdc.DeleteDC()
        self._wait_queue(win32print)
        return "done"

    def _wait_queue(self, win32print) -> None:
        """대기열이 빌 때까지(최대 wait_s) 보면서 오류 비트가 서면 예외. 시간이 다 되면 인쇄 중으로 보고 넘어간다."""
        deadline = time.monotonic() + self.wait_s
        while time.monotonic() < deadline:
            h = win32print.OpenPrinter(self.name)
            try:
                jobs = win32print.EnumJobs(h, 0, -1, 1)
                info = win32print.GetPrinter(h, 2)
            finally:
                win32print.ClosePrinter(h)
            for bit, msg in _PRINTER_FLAGS:
                if info.get("Status", 0) & bit:
                    raise RuntimeError(msg)
            for job in jobs:
                for bit, msg in _JOB_FLAGS:
                    if job.get("Status", 0) & bit:
                        raise RuntimeError(msg)
            if not jobs:
                return
            time.sleep(self.poll_s)


def make_printer(cfg: dict) -> Printer:
    pcfg = mr(cfg).get("printer") or {}
    if pcfg.get("driver") == "windows":
        return WindowsPrinter(str(pcfg.get("name") or ""), float(pcfg.get("wait_s", 45)))
    return SimPrinter()
