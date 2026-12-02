"""디스플레이 규격 계산 (LED 픽셀 캔버스, 비율, 생성 영상 crop 손실)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class DisplaySpec:
    name: str
    physical_mm: tuple[int, int]
    canvas_px: tuple[int, int]
    pitch_mm: float | None = None
    module_grid: tuple[int, int] | None = None
    pitch_px: tuple[int, int] | None = None   # 물리 치수 / 피치 (참고용)

    @property
    def aspect(self) -> float:
        return self.canvas_px[0] / self.canvas_px[1]

    def crop_from(self, src_w: int, src_h: int) -> dict:
        """src 영상을 캔버스 비율로 중앙 crop 할 때 남는 영역과 손실 비율."""
        if src_w / src_h > self.aspect:
            cw, ch = int(src_h * self.aspect), src_h
        else:
            cw, ch = src_w, int(src_w / self.aspect)
        return {"crop": (cw, ch), "kept_ratio": round(cw * ch / (src_w * src_h), 3),
                "scale_to_canvas": round(self.canvas_px[0] / cw, 3)}

    def report(self) -> str:
        w, h = self.canvas_px
        lines = [f"[{self.name}] 물리 {self.physical_mm[0]} x {self.physical_mm[1]} mm",
                 f"  캔버스 {w} x {h} px  (비율 {self.aspect:.4f} ~ {w // _gcd(w, h)}:{h // _gcd(w, h)})"]
        if self.pitch_mm:
            lines.append(f"  피치 P{self.pitch_mm}: 물리/피치 = {self.pitch_px[0]} x {self.pitch_px[1]} px")
        if self.module_grid:
            lines.append(f"  모듈 그리드 {self.module_grid[0]} x {self.module_grid[1]} = {self.module_grid[0] * self.module_grid[1]} 장")
        for src in [(1080, 1920), (720, 1280), (1440, 1920)]:
            c = self.crop_from(*src)
            lines.append(f"  생성 {src[0]}x{src[1]} -> crop {c['crop'][0]}x{c['crop'][1]} "
                         f"(유지 {c['kept_ratio'] * 100:.0f}%, 캔버스 배율 x{c['scale_to_canvas']})")
        return "\n".join(lines)


def _gcd(a: int, b: int) -> int:
    while b:
        a, b = b, a % b
    return a


def display_spec(cfg: dict, profile: str | None = None) -> DisplaySpec:
    d = cfg["display"]
    name = profile or d["profile"]
    p = d["profiles"][name]
    phys = tuple(p["physical_mm"])
    pitch = p.get("pixel_pitch_mm")
    grid = pitch_px = None
    if pitch:
        pitch_px = (round(phys[0] / pitch), round(phys[1] / pitch))
    if p.get("module_mm"):
        mw, mh = p["module_mm"]
        grid = (phys[0] // mw, phys[1] // mh)
    return DisplaySpec(name, phys, tuple(p["canvas_px"]), pitch, grid, pitch_px)
