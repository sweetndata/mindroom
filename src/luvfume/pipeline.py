"""1명(1세션) 전체 흐름.

  EEG 녹화 -> 특징(P300, FA1/FA2) -> 감정 -> 이미지 선택 -> [LED 에 이미지 표시]
  -> 영상 생성(API) -> 후처리(crop/grade/loop x4) -> [LED 에 영상 재생]

모든 중간 산출물과 단계별 소요 시간을 data/sessions/<session_id>/ 에 남긴다 (연구용).
세션 ID 는 시간 기반 익명 ID. 이름/연락처 등 개인정보는 저장하지 않는다.
"""
from __future__ import annotations

import json
import shutil
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from .catalog import ImageItem, ImageSelector, load_catalog
from .config import resolve_path
from .display.spec import display_spec
from .eeg.features import extract_features
from .eeg.recorder import run_protocol
from .eeg.sources import make_source
from .eeg.types import EEGRecording
from .emotion import analyze
from .video import VideoRequest, make_provider
from .video.mock import kenburns
from .video.postprocess import postprocess
from .video.prompt import build_prompt


@dataclass
class SessionResult:
    session_id: str
    dir: Path
    emotion: dict = field(default_factory=dict)
    image: dict = field(default_factory=dict)
    video: Path | None = None
    fallback_used: str | None = None
    timings: dict = field(default_factory=dict)


class Popup:
    """팝업 운영 동안 유지되는 상태 (카탈로그, 선택기의 최근 사용 이력, provider)."""

    def __init__(self, cfg: dict, provider: str | None = None, seed: int | None = None):
        self.cfg = cfg
        self.images_dir = resolve_path(cfg["paths"]["images_dir"])
        self.sessions_dir = resolve_path(cfg["paths"]["sessions_dir"])
        self.cache_dir = resolve_path(cfg["paths"]["cache_dir"])
        self.items = load_catalog(resolve_path(cfg["paths"]["catalog"]))
        self.selector = ImageSelector.from_config(cfg, self.items, seed)
        self.provider = make_provider(cfg, provider)
        self.spec = display_spec(cfg)

    # ------------------------------------------------------------------
    def run_session(self, recording: EEGRecording | None = None,
                    on_image: Callable[[Path], None] | None = None,
                    on_video: Callable[[Path], None] | None = None,
                    log: Callable[[str], None] = print) -> SessionResult:
        sid = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
        sdir = self.sessions_dir / sid
        sdir.mkdir(parents=True, exist_ok=True)
        res = SessionResult(sid, sdir)
        T = res.timings
        t0 = time.perf_counter()

        def lap(name: str):
            T[name] = round(time.perf_counter() - t0, 2)
            log(f"[{sid}] {name:<12} +{T[name]:.1f}s")

        # 1. EEG
        if recording is None:
            with_src = make_source(self.cfg)
            recording = run_protocol(with_src, self.cfg["eeg"]["protocol"])
        recording.save(sdir / "eeg_raw.npz")
        lap("eeg")

        # 2. 특징 + 감정
        feats = extract_features(recording, self.cfg["eeg"])
        emo = analyze(feats, self.cfg)
        res.emotion = emo.to_dict()
        _dump(sdir / "features.json", feats.to_dict())
        log(f"[{sid}] FAA(AF8-AF7)={feats.faa:+.3f} b/a={feats.beta_alpha:+.3f} P300={feats.p300_amp_uv:+.2f}uV "
            f"z={ {k: round(v, 2) for k, v in feats.z.items()} }")
        log(f"[{sid}] emotion={emo.label} V={emo.valence:+.2f} A={emo.arousal:+.2f}")
        if getattr(feats, "low_confidence", False):
            log(f"[{sid}] [warn] 유효 윈도우 {feats.n_windows}개뿐 - 감정 추정 신뢰도 낮음 "
                f"(기준선 길이/전극 접촉 확인)")
        lap("analysis")

        # 3. 이미지 선택 -> 즉시 표시
        item = self.selector.select(emo.valence, emo.arousal, emo.label)
        img_path = self.images_dir / item.file
        res.image = {**item.__dict__, "path": str(img_path)}
        if on_image:
            on_image(img_path)
        lap("select")

        # 4. 영상 생성 (실패 시 캐시 -> 로컬 Ken Burns 순 폴백)
        v = self.cfg["video"]
        prompt = build_prompt(item, emo.label, v["prompt_style"], emo.intensity)
        req = VideoRequest(img_path, prompt, v["negative_prompt"], v["duration_s"], v["aspect_ratio"],
                           v["resolution"], v["seed"],
                           last_frame_path=img_path if v["loop_seamless_first_last"] else None)
        raw = sdir / "gen_raw.mp4"
        try:
            self.provider.generate(req, raw, on_status=lambda j, dt: log(f"[{sid}]   {j.status} {dt:.0f}s"))
        except Exception as e:  # noqa: BLE001 - 현장에서는 어떤 실패든 폴백
            log(f"[{sid}] 생성 실패 -> 폴백: {e}")
            (sdir / "gen_error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            res.fallback_used = self._fallback(item, raw)
        lap("generate")

        # 5. 후처리 -> 재생. 받은 영상이 깨져 후처리가 실패하면 Ken Burns 로 다시 만든다
        try:
            out = postprocess(raw, sdir / "out", self.spec.canvas_px, self.cfg["postprocess"])
        except Exception as e:  # noqa: BLE001 - 현장에서는 어떤 실패든 폴백
            log(f"[{sid}] 후처리 실패 -> Ken Burns: {e}")
            (sdir / "postprocess_error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            kenburns(img_path, raw, self.cfg["video"]["duration_s"])
            res.fallback_used = "kenburns"
            out = postprocess(raw, sdir / "out", self.spec.canvas_px, self.cfg["postprocess"])
        res.video = out["final"]
        if res.fallback_used is None:
            self._cache_put(item, raw)
        if on_video:
            on_video(res.video)
        lap("postprocess")

        _dump(sdir / "session.json", {
            "session_id": sid, "emotion": res.emotion, "image": res.image, "prompt": prompt,
            "provider": self.provider.name, "fallback": res.fallback_used, "timings": T,
            "display": self.spec.name, "canvas_px": self.spec.canvas_px,
        })
        return res

    # ------------------------------------------------------------------
    def _cache_path(self, item: ImageItem) -> Path:
        return self.cache_dir / f"{item.image_id}.mp4"

    def _cache_put(self, item: ImageItem, raw: Path) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(raw, self._cache_path(item))

    def _fallback(self, item: ImageItem, raw: Path) -> str:
        cached = self._cache_path(item)
        if cached.exists():
            shutil.copyfile(cached, raw)
            return "cache"
        kenburns(self.images_dir / item.file, raw, self.cfg["video"]["duration_s"])
        return "kenburns"


def _dump(path: Path, obj) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
