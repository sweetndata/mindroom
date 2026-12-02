"""세션 상태 머신 (계약: .omc/plans/mindroom-plan.md 4장, 7.3).

idle → wearing → consent → name → product → measuring → ready → ad → intro → [loading] → personal → finishing → idle
어느 상태에서든 cancel → idle.

- 전이용 asyncio.Lock 하나, 세션당 긴 작업 Task(`_flow`) 하나. 공개 메서드는 락 안에서 검사·변경만 하고 바로 스냅샷을 돌려준다.
- 막힐 수 있는 호출(허브 녹화 복사·기준선·특징 추출·광고 반응·폴백 굽기·카드·인쇄·저장소·ffprobe)은 전부 asyncio.to_thread.
- `ready` 에 들어가기 전에는 디스크에 아무것도 쓰지 않는다. 이름·서명은 private 에만.
- 백그라운드 실패는 snapshot.warnings 로 남기고 다음 단계로 간다(최악이면 idle).
"""
from __future__ import annotations

import asyncio
import copy
import logging
import math
import os
import random
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import numpy as np

from luvfume.eeg.features import extract_features
from luvfume.emotion import QUADRANTS as EMO_QUADRANTS
from luvfume.emotion import classify_quadrant, to_valence_arousal
from luvfume.video.ffmpeg import probe

from .consent import load_consent, validate_consent
from .metrics import METRICS, segment_report
from .printing import CardData, render_card
from .settings import data_dir, media_path, media_root, mr

log = logging.getLogger(__name__)

STEP = {"idle": 0, "wearing": 1, "consent": 2, "name": 3, "product": 4, "measuring": 4, "ready": 5,
        "ad": 6, "intro": 6, "loading": 6, "personal": 6, "finishing": 7}
STEPS_TOTAL = 7
DEFAULT_PHASE = {"idle": "waiting", "wearing": "checking", "consent": "signing", "name": "typing",
                 "product": "choosing", "measuring": "waiting_baseline", "ready": "generating", "ad": "playing",
                 "intro": "playing", "loading": "playing", "personal": "playing", "finishing": "handover"}
NAMED_STATES = ("measuring", "ready", "ad", "intro", "loading", "personal", "finishing")
GEN_PHASE = {"running": "generating", "ready": "generated", "fallback": "fallback"}
QUAD_SIGN = {"flutter": (1, 1), "comfort": (1, -1), "clarity": (-1, 1), "calm": (-1, -1)}
SNIFF_WALL_LIMIT_S = 10.0
MAX_WARNINGS = 20
NAME_MAX = 20
MEDIA_FILES = ("ad_video", "intro_video", "loading_video", "idle_video", "end_image")
PROBED = ("ad_video", "intro_video")      # 길이를 미리 재 두는 미디어
EEG_DEGRADED_WARN = "머리띠 신호가 80% 미만으로만 들어오고 있습니다 (연결 불안정) — 이번 결과는 공평 선택으로 정합니다"


class FlowError(Exception):
    """API 오류: code(bad_state 등), message, http."""

    def __init__(self, code: str, message: str, http: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http = http


class _Superseded(Exception):
    """이 흐름의 세션이 이미 끝났다 (취소·완료)."""


def _iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _jsonable(o):
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, np.ndarray):
        return _jsonable(o.tolist())
    if isinstance(o, np.generic):
        o = o.item()
    if isinstance(o, float) and not math.isfinite(o):
        return None
    if isinstance(o, Path):
        return str(o)
    return o


class SessionController:
    def __init__(self, cfg, hub, lib, selector, gen, led, store, printer, bus):
        self.cfg = cfg
        self.hub, self.lib, self.selector, self.gen = hub, lib, selector, gen
        self.led, self.store, self.printer, self.bus = led, store, printer, bus
        self.usage = selector.usage
        m = mr(cfg)
        self.mode = m.get("mode", "sim")
        self._m_eeg = m["eeg"]
        self._media = m["media"]
        self._sess = m["session"]
        self._printer_cfg = m.get("printer") or {}
        self._demo = m.get("demo") or {}
        self.consent_doc = load_consent(cfg)
        self._eeg_cfg = self._analysis_cfg()

        self._lock = asyncio.Lock()
        self._flow: asyncio.Task | None = None
        self._flows: set[asyncio.Task] = set()    # 이 세션의 흐름 전부 (play 가 넘겨받은 앞 흐름 포함)
        self._bg: set[asyncio.Task] = set()
        self._dirty = True
        self._quality = {"ok": False, "channels": {}}
        self._printer_status = {"ok": True, "message": None}
        self._durations: dict[str, tuple[float, float]] = {}
        self._media_cache: dict[str, tuple[Path | None, str | None, float | None]] = {}   # key → (경로, URL, 길이)
        self._media_task: asyncio.Task | None = None
        # 저장은 한 줄로 (취소된 흐름의 늦은 쓰기가 나중 쓰기를 덮지 않게, 임시 파일이 겹치지 않게)
        self._writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mr-store")
        self._last_frame: dict | None = None
        self.led.on_error = self._warn
        self.warnings: list[str] = []
        self._reset()
        self._usage_warn()

    # ------------------------------------------------------------------ 상태
    def _reset(self) -> None:
        self.state, self.phase = "idle", "waiting"
        self.sid: str | None = None
        self.started_at: str | None = None
        self.state_since = _iso()
        self._t_state = time.monotonic()
        self.name: str | None = None
        self.product = None
        self._consent: dict | None = None
        self._wear_t0: float | None = None
        self._baseline_marked = False
        self._cd: tuple | None = None
        self.emotion: dict | None = None
        self._features: dict | None = None
        self._origin: str | None = None
        self._fallback_reason: str | None = None
        self._intensity = 0.0
        self._token: str | None = None
        self._session_no = 0
        self._baseline: tuple[float, float] | None = None
        self._card_metrics: dict[str, int] = dict.fromkeys(METRICS, 50)
        self._card_path: Path | None = None
        self.print_state = {"status": "idle", "message": None, "preview_url": None}
        self._ad_response: dict | None = None
        self._ad_task: asyncio.Task | None = None
        self._timeline: dict[str, str] = {}
        self._persisted = False
        self._private_saved = False
        self._eeg_degraded_seen = False     # 측정 중 표본이 80% 미만이었던 적이 있다
        self._eeg_degraded_warned = False
        self._flow = None
        self._flows = set()
        self._dirty = True

    def _set(self, state: str, phase: str | None = None) -> None:
        self.state = state
        self.phase = phase or DEFAULT_PHASE[state]
        self.state_since = _iso()
        self._t_state = time.monotonic()
        self._timeline[state] = self.state_since
        if state != "measuring" and state != "finishing":
            self._cd = None
        self._dirty = True

    def _set_phase(self, phase: str) -> None:
        self.phase = phase
        self._dirty = True

    def _warn(self, text: str) -> None:
        text = str(text)[:240]
        log.warning("%s", text)
        if not self.warnings or self.warnings[-1] != text:
            self.warnings = (self.warnings + [text])[-MAX_WARNINGS:]
        self._dirty = True

    def _usage_status(self) -> dict:
        if not getattr(self.usage, "degraded", False):
            return {"ok": True, "message": None}
        why = getattr(self.usage, "degraded_reason", None) or "알 수 없음"
        return {"ok": False, "message": f"사용 기록(usage.json)을 읽지 못해 공평 선택 횟수를 새로 세는 중입니다 ({why})"[:240]}

    def _usage_warn(self) -> None:
        st = self._usage_status()
        if not st["ok"]:
            self._warn(st["message"])

    def _check(self, *states: str) -> None:
        if self.state not in states:
            raise FlowError("bad_state", f"지금 단계({self.state})에서는 할 수 없는 요청입니다", 409)

    # ------------------------------------------------------------------ 스냅샷
    def _countdown(self) -> dict | None:
        cd = self._cd
        if not cd:
            return None
        label, end, total = cd
        if label == "baseline_wait":
            remaining = total - self.hub.baseline_seconds()
        else:
            remaining = end - time.monotonic()
        return {"label": label, "remaining_s": round(max(0.0, remaining), 1), "total_s": round(float(total), 1)}

    def _product_dict(self) -> dict | None:
        p = self.product
        if p is None:
            return None
        return {"id": p.id, "name": p.name, "name_ko": p.name_ko, "world": p.world, "color": p.color}

    def _eeg_block(self) -> dict:
        q = self._quality
        ok = bool(q.get("ok"))
        in_session = self.state != "idle"
        bs = round(self.hub.baseline_seconds(), 1) if in_session else 0.0
        allowed = (self.state == "wearing" and not ok and self._wear_t0 is not None
                   and time.monotonic() - self._wear_t0 >= float(self._m_eeg.get("wear_override_after_s", 20)))
        return {"origin": self.hub.origin, "fallback_reason": self.hub.fallback_reason, "ok": ok,
                "channels": q.get("channels") or {}, "baseline_s": bs,
                "baseline_ready": in_session and bs >= float(self._m_eeg.get("baseline_min_s", 10)),
                "wear_override_allowed": bool(allowed), "degraded": bool(q.get("degraded"))}

    def _gen_block(self) -> dict:
        if not self._token:
            if self._persisted and self.state != "idle":    # ready 직후, 생성 작업을 막 넘기는 중
                return {"status": "running", "source": None, "elapsed_s": 0.0, "message": None}
            return {"status": "idle", "source": None, "elapsed_s": None, "message": None}
        return self.gen.status(self._token)

    def snapshot(self) -> dict:
        idle = self.state == "idle"
        return {
            "session_id": self.sid, "state": self.state, "phase": self.phase, "step": STEP[self.state],
            "steps_total": STEPS_TOTAL, "started_at": self.started_at, "state_since": self.state_since,
            "mode": self.mode,
            "name": None if idle else self.name,
            "product": None if idle else self._product_dict(),
            "eeg": self._eeg_block(),
            "countdown": None if idle else self._countdown(),
            "emotion": None if idle else self.emotion,
            "generation": self._gen_block(),
            "playback": self.led.current(),
            "print": dict(self.print_state),
            "devices": {"printer": dict(self._printer_status), "generator": self.gen.breaker(),
                        "led_clients": self.bus.count("led"), "usage": self._usage_status()},
            "warnings": list(self.warnings),
        }

    def visualizer_state(self) -> dict:
        idle = self.state == "idle"
        q = self._quality
        return {"state": self.state, "phase": self.phase, "step": STEP[self.state],
                "name": self.name if self.state in NAMED_STATES else None,
                "product": None if idle else self._product_dict(),
                "emotion": None if idle else self.emotion,
                "countdown": None if idle else self._countdown(),
                "playback": self.led.current(),
                "eeg": {"origin": self.hub.origin, "ok": bool(q.get("ok"))}}

    # ------------------------------------------------------------------ 공개 메서드
    async def start(self) -> dict:
        async with self._lock:
            self._check("idle")
            self._reset()
            self.warnings = []
            self._usage_warn()
            self._media_task = asyncio.create_task(self.refresh_media(), name="mr-media")   # 손님 사이에 바뀐 파일 반영
            now = datetime.now()
            self.sid = now.strftime("%Y%m%d_%H%M%S_") + f"{now.microsecond // 1000:03d}"
            self.started_at = now.isoformat(timespec="seconds")
            self.hub.begin_session()
            # 허브가 버퍼를 비웠으니 앞 세션의 신호 판정은 버린다 (다음 tick 에서 새로 읽는다, 0.5 s 안).
            # 그러지 않으면 착용 확인이 이 세션 전에 읽은 'ok' 로 통과할 수 있다.
            self._quality = {"ok": False, "channels": {}}
            self._wear_t0 = time.monotonic()
            self._set("wearing")
            return self.snapshot()

    async def wear_confirm(self, override: bool = False) -> dict:
        async with self._lock:
            self._check("wearing")
            eeg = self._eeg_block()
            if not eeg["ok"]:
                if not (override and eeg["wear_override_allowed"]):
                    raise FlowError("signal_not_ready", "머리띠 신호가 아직 좋지 않습니다", 409)
                self.hub.force_sim("wear_override")
                self._warn("신호 불량으로 '그래도 진행' → 대체 신호 사용")
            self._set("consent")
            self._new_flow(self._wear_flow(self.sid), "mr-flow-wear")
            return self.snapshot()

    async def consent(self, agreed: list[str], signature_png: str) -> dict:
        async with self._lock:
            self._check("consent")
            try:
                png = await asyncio.to_thread(validate_consent, self.consent_doc, list(agreed or []), signature_png)
            except ValueError as e:
                raise FlowError("consent_incomplete", str(e), 422) from None
            self._consent = {"agreed": [str(a) for a in agreed or []], "png": png, "signed_at": _iso(),
                             "version": self.consent_doc.get("version")}
            self._set("name")
            return self.snapshot()

    async def set_name(self, name: str) -> dict:
        async with self._lock:
            self._check("name")
            n = " ".join(str(name or "").split())
            if not (1 <= len(n) <= NAME_MAX) or any(ord(c) < 32 for c in n):
                raise FlowError("invalid_name", f"이름은 1~{NAME_MAX}자로 입력해 주세요", 422)
            self.name = n
            self._set("product")
            return self.snapshot()

    async def set_product(self, product_id: str) -> dict:
        async with self._lock:
            self._check("product")
            p = self.lib.products.get(str(product_id or ""))
            if p is None:
                raise FlowError("unknown_product", f"알 수 없는 제품입니다: {product_id}", 422)
            self.product = p
            self._set("measuring", "waiting_baseline")
            need = float(self._m_eeg.get("baseline_min_s", 10))
            self._cd = ("baseline_wait", None, need)
            prev, sid = self._flow, self.sid
            self._new_flow(self._measure_flow(prev, sid), "mr-flow-measure")
            return self.snapshot()

    async def play(self) -> dict:
        async with self._lock:
            self._check("ready")
            self._set("ad")
            prev, sid = self._flow, self.sid
            self._new_flow(self._play_flow(prev, sid), "mr-flow-play")
            return self.snapshot()

    async def finish(self) -> dict:
        async with self._lock:
            self._check("finishing")
            await self._finish_locked()
            return self.snapshot()

    async def cancel(self) -> dict:
        async with self._lock:
            if self.state != "idle":
                await self._abort_locked("cancel")
            return self.snapshot()

    async def reprint(self) -> dict:
        async with self._lock:
            if self._card_path is None or self.state == "idle" or self.print_state["status"] in ("rendering", "printing"):
                raise FlowError("bad_state", "다시 인쇄할 카드가 없습니다", 409)
            self.print_state["status"] = "printing"
            self._spawn(self._print(self.sid, self._card_path))
            return self.snapshot()

    async def shutdown(self) -> None:
        for t in [self._flow, *self._flows, *self._bg, self._media_task]:
            if t is not None and not t.done():
                t.cancel()
        if self._token:
            self.gen.abort(self._token)
        self._writer.shutdown(wait=False)

    # ------------------------------------------------------------------ 내부 도우미
    def _new_flow(self, coro, name: str) -> asyncio.Task:
        t = asyncio.create_task(coro, name=name)
        self._flow = t
        self._flows.add(t)
        return t

    async def _cancel_flows(self) -> None:
        """이 세션의 흐름을 전부 멈춘다 (지금 도는 흐름 자신은 빼고)."""
        cur = asyncio.current_task()
        live = [t for t in {self._flow, *self._flows} if t is not None and not t.done() and t is not cur]
        for t in live:
            t.cancel()
        if live:
            await asyncio.wait(live, timeout=1.0)

    async def _write(self, fn, *args):
        """저장소 쓰기: 한 줄로 차례대로 (asyncio.to_thread 대신)."""
        return await asyncio.get_running_loop().run_in_executor(self._writer, fn, *args)
    def _spawn(self, coro) -> asyncio.Task:
        t = asyncio.create_task(coro)
        self._bg.add(t)
        t.add_done_callback(self._bg_done)
        return t

    def _bg_done(self, t: asyncio.Task) -> None:
        self._bg.discard(t)
        if not t.cancelled() and t.exception() is not None:
            self._warn(f"백그라운드 작업 오류: {type(t.exception()).__name__}: {t.exception()}")

    @staticmethod
    async def _await_prev(prev: asyncio.Task | None) -> None:
        if prev is not None and not prev.done() and prev is not asyncio.current_task():
            await asyncio.wait({prev})          # 직전 흐름의 예외는 여기서 다시 던지지 않는다

    async def _transition(self, sid: str, state: str, phase: str | None = None) -> None:
        async with self._lock:
            if self.sid != sid:
                raise _Superseded()
            self._set(state, phase)

    def _guard(self, sid: str) -> None:
        if self.sid != sid:
            raise _Superseded()

    def _analysis_cfg(self) -> dict:
        m = self._m_eeg
        e = copy.deepcopy(self.cfg["eeg"])
        skip, measure = float(m.get("stimulus_skip_s", 1.5)), float(m.get("measure_s", 3.0))
        e.setdefault("protocol", {}).update({"mode": "stimulus", "stimulus_skip_s": skip,
                                              "decide_after_s": skip + measure,
                                              "baseline_use_last_s": float(m.get("baseline_use_last_s", 30.0))})
        e["window"] = dict(m.get("window") or e.get("window") or {})
        return e

    def _media_entry(self, key: str) -> tuple[Path | None, str | None, float | None]:
        """막히는 호출(공유 폴더 확인·ffprobe). 이벤트 루프에서 직접 부르지 않는다."""
        p = media_path(self.cfg, key)
        try:
            if p is None or not p.is_file():
                return p, None, None
            url = "/media/shared/" + p.relative_to(media_root(self.cfg)).as_posix()
        except (OSError, ValueError):
            return p, None, None
        dur = None
        if key in PROBED:
            try:
                st = p.stat()
                hit = self._durations.get(str(p))
                if hit and hit[0] == st.st_mtime:
                    dur = hit[1]
                else:
                    d = float(probe(p)["duration"])
                    if d > 0:
                        self._durations[str(p)] = (st.st_mtime, d)
                        dur = d
            except Exception:  # noqa: BLE001 - 길이를 못 재면 기본값
                dur = None
        return p, url, dur

    def _resolve_media(self) -> dict:
        return {k: self._media_entry(k) for k in MEDIA_FILES}

    async def refresh_media(self) -> None:
        """고정 미디어(광고·인트로·로딩·대기·종료)의 URL·길이를 스레드에서 다시 확인해 둔다."""
        try:
            self._media_cache = await asyncio.to_thread(self._resolve_media)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("미디어 확인 실패: %s", e)

    def media_url(self, key: str) -> tuple[Path | None, str | None]:
        """미리 확인해 둔 값 (막히지 않음). 아직 확인 전이면 그 자리에서 한 번 확인한다 (서버 시작 전에만 일어난다)."""
        hit = self._media_cache.get(key)
        if hit is None:
            hit = self._media_entry(key)
            self._media_cache = {**self._media_cache, key: hit}
        return hit[0], hit[1]

    async def duration_of(self, p: Path | None, default: float) -> float:
        """ffprobe 길이 (캐시). 파일이 없거나 실패하면 default."""
        if p is None:
            return float(default)
        try:
            st = await asyncio.to_thread(os.stat, p)
        except OSError:
            return float(default)
        key = str(p)
        hit = self._durations.get(key)
        if hit and hit[0] == st.st_mtime:
            return hit[1]
        try:
            d = float((await asyncio.to_thread(probe, p))["duration"])
        except Exception:  # noqa: BLE001
            return float(default)
        if d > 0:
            self._durations[key] = (st.st_mtime, d)
            return d
        return float(default)

    async def media_duration(self, key: str, default: float) -> float:
        hit = self._media_cache.get(key)
        if hit is not None:
            return float(hit[2]) if hit[1] and hit[2] else float(default)
        p, url = await asyncio.to_thread(self.media_url, key)
        return await self.duration_of(p if url else None, default)

    # ------------------------------------------------------------------ 흐름: 착용 → 기준선
    async def _wear_flow(self, sid: str) -> None:
        try:
            await asyncio.sleep(float(self._m_eeg.get("baseline_discard_s", 2.0)))
            self._guard(sid)
            self.hub.mark("baseline_start")
            self._baseline_marked = True
        except _Superseded:
            return
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            self._warn(f"기준선 시작 표시 실패: {e}")

    # ------------------------------------------------------------------ 흐름: 측정 → 분석 → ready
    async def _measure_flow(self, prev, sid: str) -> None:
        await self._await_prev(prev)
        try:
            await self._measure(sid)
        except _Superseded:
            return
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.exception("측정 흐름 오류")
            self._warn(f"측정·분석 오류: {type(e).__name__}: {e}")
            await self._recover(sid)

    async def _measure(self, sid: str) -> None:
        m, hub = self._m_eeg, self.hub
        if not self._baseline_marked:
            hub.mark("baseline_start")
            self._baseline_marked = True
        need = float(m.get("baseline_min_s", 10))
        while hub.baseline_seconds() < need:
            await asyncio.sleep(0.1)
            self._guard(sid)
        rest = float(m.get("rest_before_stimulus_s") or 0.0)
        if rest > 0:
            self._set_phase("resting")
            hub.mark("baseline_start")
            self._cd = ("rest", time.monotonic() + rest, rest)
            await asyncio.sleep(rest)
            self._guard(sid)

        skip, measure = float(m.get("stimulus_skip_s", 1.5)), float(m.get("measure_s", 3.0))
        pad = float(m.get("analysis_pad_s", 0.5))
        hub.mark("baseline_end")
        await asyncio.to_thread(hub.set_baseline_now)
        self._guard(sid)
        t_stim = hub.mark("stimulus")
        self._set_phase("sniffing")
        self._cd = ("sniff", time.monotonic() + skip + measure, skip + measure)
        target = t_stim + skip + measure + pad
        w0 = time.monotonic()
        timed_out = False
        while hub.now() < target:
            if time.monotonic() - w0 > SNIFF_WALL_LIMIT_S:
                timed_out = True
                self._warn("측정 시간이 너무 길어져 공평 선택으로 넘어갑니다")
                break
            await asyncio.sleep(0.1)
            self._guard(sid)

        self._set_phase("analyzing")
        self._cd = None
        rec = await asyncio.to_thread(hub.recording)
        self._guard(sid)
        use_last = float(m.get("baseline_use_last_s", 30.0))
        b1 = max((mk.t for mk in rec.markers if mk.label == "baseline_end"), default=t_stim)
        b0 = max((mk.t for mk in rec.markers if mk.label == "baseline_start" and mk.t <= b1), default=0.0)
        self._baseline = (max(b0, b1 - use_last), b1)

        feats, low, v, a, quad = None, True, 0.0, 0.0, None
        try:
            feats = await asyncio.to_thread(extract_features, rec, self._eeg_cfg)
            v, a = to_valence_arousal(feats, self.cfg)
            quad = classify_quadrant(v, a)
            low = bool(getattr(feats, "low_confidence", False))
        except Exception as e:  # noqa: BLE001 - 분석 실패 = 신뢰도 낮음
            self._warn(f"감정 분석 실패 → 공평 선택: {type(e).__name__}: {e}")
        self._guard(sid)
        degraded = self._eeg_degraded_seen
        try:
            degraded = degraded or bool((await asyncio.to_thread(hub.quality)).get("degraded"))
        except Exception:  # noqa: BLE001
            pass
        self._guard(sid)
        if degraded:
            self._eeg_degraded_seen = True
            self._warn_eeg_degraded()
        origin = (rec.meta or {}).get("origin") or hub.origin
        self._origin, self._fallback_reason = origin, (rec.meta or {}).get("fallback_reason")
        pid = self.product.id
        if origin == "sim_fallback" or low or timed_out or quad is None or degraded:
            quad = await asyncio.to_thread(self.selector.least_used_quadrant, pid)
            self._guard(sid)
            sv, sa = QUAD_SIGN[quad]
            v, a = sv * random.uniform(0.3, 0.8), sa * random.uniform(0.3, 0.8)
            hub.set_sim_state(v, a)
            source, conf = "fair_fallback", "low"
        else:
            source, conf = "eeg", "normal"
        self._intensity = min(1.0, math.hypot(v, a))
        label = str((self.lib.quadrant_labels.get(quad) or {}).get("label_ko") or EMO_QUADRANTS.get(quad, quad))
        self._features = _jsonable(feats.to_dict()) if feats is not None else None

        try:   # 카드용: 자극 측정 구간의 6지표 평균
            rep = await asyncio.to_thread(segment_report, rec, t_stim + skip, t_stim + skip + measure,
                                          self._eeg_cfg, self._baseline)
            self._card_metrics = {k: int(round(float(rep["mean"].get(k, 50)))) for k in METRICS}
        except Exception as e:  # noqa: BLE001
            self._warn(f"측정 구간 지표 계산 실패: {e}")

        # ---- ready: 상태 전환과 '기록 시작'을 락 안에서 한 번에. 디스크 쓰기는 전부 이 뒤에.
        # 이보다 먼저 온 취소는 _guard 에 걸려 파일을 하나도 남기지 않는다.
        async with self._lock:
            self._guard(sid)
            self.emotion = {"quadrant": quad, "label_ko": label, "valence": round(float(v), 3),
                            "arousal": round(float(a), 3), "confidence": conf, "source": source}
            self._persisted = True
            self._set("ready", "generating")
            person, png = self._person(sid)      # 동의 증빙은 지금 값으로 고정 (뒤 세션 값을 읽지 않게)
        try:
            sdir = await asyncio.to_thread(self.store.session_dir, sid)
        except Exception as e:  # noqa: BLE001
            self._warn(f"세션 폴더를 만들지 못했습니다: {e}")
            sdir = data_dir(self.cfg) / "sessions" / sid
        self._guard(sid)
        self._token = self.gen.start(sid, pid, quad, self._intensity, sdir)
        if self.state == "ready":
            self._set_phase(GEN_PHASE.get(self.gen.status(self._token)["status"], "generating"))
        try:
            n = await asyncio.to_thread(self.usage.count, "session", "total")
            self._guard(sid)
            self._session_no = n + 1
            await asyncio.to_thread(self.usage.bump, "session", "total")
        except _Superseded:
            raise
        except Exception as e:  # noqa: BLE001
            self._warn(f"세션 번호 저장 실패: {e}")
        await self._save_npz(sid, rec)
        await self._save_record(sid)
        await self._save_private(sid, person, png)

    # ------------------------------------------------------------------ 흐름: 재생
    async def _play_flow(self, prev, sid: str) -> None:
        await self._await_prev(prev)
        try:
            await self._play(sid)
        except _Superseded:
            return
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.exception("재생 흐름 오류")
            self._warn(f"재생 흐름 오류: {type(e).__name__}: {e}")
            await self._recover(sid)

    async def _led_step(self, coro, what: str) -> None:
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - 한 항목이 실패해도 다음으로
            self._warn(f"LED {what} 실패: {type(e).__name__}: {e}")

    async def _play(self, sid: str) -> None:
        hub, led, media = self.hub, self.led, self._media
        t_ad0 = hub.mark("ad_start")
        _, url = self.media_url("ad_video")
        dur = await self.media_duration("ad_video", float(self._demo.get("ad_s", 60)))
        await self._led_step(led.play("ad", url, duration_s=dur), "광고")
        self._guard(sid)
        t_ad1 = hub.mark("ad_end")
        self._ad_task = self._spawn(self._ad_report(sid, t_ad0, t_ad1))

        await self._transition(sid, "intro")
        _, url = self.media_url("intro_video")
        dur = await self.media_duration("intro_video", float(self._demo.get("intro_s", 45)))
        await self._led_step(led.play("intro", url, duration_s=dur,
                                      fade_out_s=float(media.get("intro_fade_out_s", 1.5))), "인트로")
        self._guard(sid)

        token = self._token
        res = self.gen.result(token) if token else None
        if res is None:
            await self._transition(sid, "loading")
            _, url = self.media_url("loading_video")
            await self._led_step(led.show("loading", url, loop=True), "로딩")
            deadline = time.monotonic() + float(media.get("max_loading_wait_s", 25))
            while token and (res := self.gen.result(token)) is None and time.monotonic() < deadline:
                await asyncio.sleep(0.2)
                self._guard(sid)
            if res is None and token:
                try:
                    res = await asyncio.to_thread(self.gen.force_fallback, token, "loading_timeout")
                except Exception as e:  # noqa: BLE001
                    self._warn(f"예비 영상 준비 실패: {type(e).__name__}: {e}")
            self._guard(sid)

        await self._transition(sid, "personal")
        self._spawn(self._card_and_print(sid))
        pers = self._media.get("personal") or {}
        rep = int(pers.get("repeat", 2))
        default_d = rep * float(self.cfg["video"].get("duration_s", 8)) + max(0, rep - 1) * float(pers.get("black_gap_s", 0.4))
        url = None
        dur = default_d
        if res is not None and await asyncio.to_thread(Path(res.video).is_file):
            url = f"/media/session/{sid}/personal.mp4"
            dur = await self.duration_of(Path(res.video), default_d)
        elif res is not None:
            self._warn("개인화 영상 파일이 없어 검정 화면으로 진행합니다")
        await self._led_step(led.play("personal", url, duration_s=dur), "개인화 영상")
        self._guard(sid)

        if self._ad_task is not None and not self._ad_task.done():
            await asyncio.wait({self._ad_task}, timeout=5.0)
        ft = float(self._sess.get("finish_timeout_s", 120))
        async with self._lock:
            self._guard(sid)
            self._set("finishing")
            self._cd = ("finish", time.monotonic() + ft, ft)
        await self._save_record(sid)
        _, end_url = self.media_url("end_image")
        await self._led_step(led.show("end", end_url, loop=False), "종료 화면")
        hold = float(media.get("end_hold_s", 8))
        await asyncio.sleep(min(hold, ft))
        self._guard(sid)
        _, idle_url = self.media_url("idle_video")
        await self._led_step(led.show("idle", idle_url, loop=True), "대기 화면")
        if ft > hold:
            await asyncio.sleep(ft - hold)
        async with self._lock:
            if self.sid == sid and self.state == "finishing":
                await self._finish_locked()

    # ------------------------------------------------------------------ 광고 반응·카드·인쇄
    async def _ad_report(self, sid: str, t0: float, t1: float) -> None:
        try:
            rec = await asyncio.to_thread(self.hub.recording)
            rep = await asyncio.to_thread(segment_report, rec, t0, t1, self._eeg_cfg, self._baseline)
            if self.sid == sid:
                self._ad_response = _jsonable(rep)
                await self._save_record(sid)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            self._warn(f"광고 반응 분석 실패: {type(e).__name__}: {e}")

    async def _card_and_print(self, sid: str) -> None:
        try:
            self.print_state = {"status": "rendering", "message": None, "preview_url": None}
            self._dirty = True
            no = self._session_no or (await asyncio.to_thread(self.usage.count, "session", "total") or 1)
            if self.sid != sid:
                return
            e = self.emotion or {}
            data = CardData(name=self.name or "", when=datetime.now(), product=self.product,
                            quadrant=e.get("quadrant") or "flutter", label_ko=e.get("label_ko") or "",
                            valence=float(e.get("valence") or 0.0), arousal=float(e.get("arousal") or 0.0),
                            metrics=dict(self._card_metrics), metric_labels=METRICS, session_no=no)
            img = await asyncio.to_thread(render_card, data, self.cfg)
            pdir = await asyncio.to_thread(self.store.private_dir, sid)
            path = Path(pdir) / "card.png"
            await asyncio.to_thread(img.save, path)
            if self.sid != sid:
                return
            self._card_path = path
            self.print_state = {"status": "idle", "message": None, "preview_url": f"/media/private/{sid}/card.png"}
            self._dirty = True
            if self._printer_cfg.get("auto_print", True):
                await self._print(sid, path)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            if self.sid == sid:
                self.print_state = {**self.print_state, "status": "failed", "message": f"카드 만들기 실패: {e}"}
            self._warn(f"카드 만들기 실패: {type(e).__name__}: {e}")

    async def _print(self, sid: str, path: Path) -> None:
        self.print_state = {**self.print_state, "status": "printing", "message": None}
        self._dirty = True
        try:
            r = await asyncio.to_thread(self.printer.print_image, path)
            if self.sid == sid:
                self.print_state = {**self.print_state, "status": str(r or "done"), "message": None}
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            if self.sid == sid:
                self.print_state = {**self.print_state, "status": "failed", "message": str(e)[:200]}
            self._warn(f"인쇄 실패: {e}")
        self._dirty = True
        if self.sid == sid:
            await self._save_record(sid)

    # ------------------------------------------------------------------ 저장
    def _record(self, aborted: bool = False, ended: bool = False) -> dict:
        res = self.gen.result(self._token) if self._token else None
        gst = self.gen.status(self._token) if self._token else {}
        p = self.product
        rec = {
            "session_id": self.sid, "mode": self.mode, "started_at": self.started_at,
            "ended_at": _iso() if ended else None, "aborted": bool(aborted),
            "product": {"id": p.id, "name": p.name, "world": p.world} if p else None,
            "eeg": {"origin": self._origin or self.hub.origin, "fallback_reason": self._fallback_reason,
                    "baseline_s": round(self._baseline[1] - self._baseline[0], 2) if self._baseline else None,
                    "degraded": bool(self._eeg_degraded_seen), "features": self._features},
            "emotion": self.emotion,
            "selection": self.gen.selection(self._token) if self._token else None,
            "generation": {"source": res.source if res else gst.get("source"), "reason": res.reason if res else None,
                           "timings": res.timings if res else {}, "fallback_file": res.fallback_file if res else None},
            "ad_response": self._ad_response,
            "print": {"status": self.print_state.get("status")},
            "consent": {"version": (self._consent or {}).get("version"), "agreed": (self._consent or {}).get("agreed")},
            "timeline": dict(self._timeline),
            "warnings": list(self.warnings),
        }
        return _jsonable(rec)

    # 저장 도우미는 모두 sid 를 받고, 세션이 바뀌었으면(self.sid != sid) 아무것도 읽거나 쓰지 않는다.
    async def _save_record(self, sid: str, aborted: bool = False, ended: bool = False) -> None:
        if self.sid != sid or not self._persisted:
            return
        try:
            await self._write(self.store.save_session, sid, self._record(aborted, ended))
        except Exception as e:  # noqa: BLE001
            self._warn(f"세션 기록 저장 실패: {type(e).__name__}: {e}")

    def _person(self, sid: str) -> tuple[dict, bytes | None]:
        """동의 증빙 (이름·동의·서명). 지금 세션(sid)일 때만 부른다."""
        c = self._consent or {}
        return ({"session_id": sid, "name": self.name, "consent_version": c.get("version"),
                 "agreed": c.get("agreed"), "signed_at": c.get("signed_at")}, c.get("png"))

    async def _save_private(self, sid: str, person: dict, png: bytes | None) -> None:
        if self.sid != sid:
            return
        try:
            await self._write(self.store.save_private, sid, person, png)
            if self.sid == sid:
                self._private_saved = True
        except Exception as e:  # noqa: BLE001
            self._warn(f"동의 기록 저장 실패: {type(e).__name__}: {e}")

    async def _save_npz(self, sid: str, rec=None) -> None:
        if self.sid != sid or not self._persisted:
            return
        try:
            if rec is None:
                rec = await asyncio.to_thread(self.hub.recording)
                if self.sid != sid:          # 기다리는 동안 다음 세션이 시작됐다 → 그 녹화를 쓰면 안 된다
                    return
            sdir = await asyncio.to_thread(self.store.session_dir, sid)
            await self._write(_write_npz, Path(sdir) / "eeg_raw.npz", rec)
        except Exception as e:  # noqa: BLE001
            self._warn(f"뇌파 원본 저장 실패: {type(e).__name__}: {e}")

    # ------------------------------------------------------------------ 끝내기·취소
    async def _finish_locked(self) -> None:
        """락을 쥔 채로 부른다. 기록 확정 → mirror → LED idle → idle."""
        await self._cancel_flows()
        sid = self.sid
        await self._save_npz(sid)
        await self._save_record(sid, ended=True)
        if self._persisted:
            t = asyncio.create_task(asyncio.to_thread(self.store.mirror, sid))
            t.add_done_callback(lambda tt: tt.cancelled() or tt.exception())
        _, idle_url = self.media_url("idle_video")
        asyncio.create_task(self._led_step(self.led.show("idle", idle_url, loop=True), "대기 화면"))
        self._reset()
        self._set("idle")

    async def _abort_locked(self, reason: str) -> None:
        """락을 쥔 채로 부른다. 흐름 취소 → 생성 중단 → LED idle → 마커 → (ready 뒤라면 aborted 기록) → idle."""
        await self._cancel_flows()
        for t in list(self._bg):
            if t is not asyncio.current_task():
                t.cancel()
        if self._token:
            self.gen.abort(self._token)
        _, idle_url = self.media_url("idle_video")
        asyncio.create_task(self._led_step(self.led.show("idle", idle_url, loop=True), "대기 화면"))
        try:
            self.hub.mark("cancel")
        except Exception:  # noqa: BLE001
            pass
        if self._persisted:
            if reason != "cancel":
                self._warn(f"세션 중단: {reason}")
            await self._save_npz(self.sid)
            await self._save_record(self.sid, aborted=True, ended=True)
            if not self._private_saved:
                await self._save_private(self.sid, *self._person(self.sid))      # 동의 증빙은 남긴다
        keep = list(self.warnings) if reason not in ("cancel",) else []
        self._reset()
        self.warnings = keep
        self._set("idle")

    async def _recover(self, sid: str) -> None:
        """흐름이 감당 못 한 예외: 가능한 한 정리하고 idle 로."""
        async with self._lock:
            if self.sid == sid and self.state != "idle":
                await self._abort_locked("error")

    # ------------------------------------------------------------------ 주기 작업
    async def tick_loop(self) -> None:
        """10 Hz 비주얼라이저 프레임, 상태 방송(변경 시 + 1 Hz), idle_reset, 허브 감시."""
        period = 1.0 / float(self._m_eeg.get("live_rate_hz", 10) or 10)
        dev = asyncio.create_task(self._device_loop())
        last_state = last_q = 0.0
        try:
            while True:
                t0 = time.monotonic()
                try:
                    if not self.hub.alive():
                        self._warn("뇌파 허브가 멈춰 다시 시작합니다")
                        self.hub.start()
                    if t0 - last_q >= 0.5:
                        last_q = t0
                        self._quality = await asyncio.to_thread(self.hub.quality)
                        if self._quality.get("degraded") and self.state != "idle":
                            if self.state == "measuring":
                                self._eeg_degraded_seen = True
                            self._warn_eeg_degraded()
                    await self._send_frame()
                    if self.state == "ready" and self._token:
                        ph = GEN_PHASE.get(self.gen.status(self._token)["status"], "generating")
                        if ph != self.phase:
                            self._set_phase(ph)
                    idle_reset = float(self._sess.get("idle_reset_s", 900) or 0)
                    if idle_reset > 0 and self.state != "idle" and time.monotonic() - self._t_state > idle_reset:
                        async with self._lock:
                            if self.state != "idle" and time.monotonic() - self._t_state > idle_reset:
                                await self._abort_locked("idle_reset")
                                self._warn("오래 진행이 없어 자동으로 처음으로 돌아갔습니다")
                    if self._dirty or time.monotonic() - last_state >= 1.0:
                        self._dirty = False
                        last_state = time.monotonic()
                        await self.bus.send("operator", {"type": "state", "data": self.snapshot()})
                        await self.bus.send("visualizer", {"type": "state", "data": self.visualizer_state()})
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa: BLE001 - 주기 작업은 죽지 않는다
                    log.exception("tick 오류")
                    self._warn(f"주기 작업 오류: {type(e).__name__}: {e}")
                await asyncio.sleep(max(0.0, period - (time.monotonic() - t0)))
        finally:
            dev.cancel()

    def _warn_eeg_degraded(self) -> None:
        if not self._eeg_degraded_warned:      # 세션마다 한 번
            self._eeg_degraded_warned = True
            self._warn(EEG_DEGRADED_WARN)

    async def _send_frame(self) -> None:
        frame = await asyncio.to_thread(self.hub.live_frame)
        if frame is None:      # 세션 시작 직후 0.5 s: 빈 파형으로 박자만 유지
            last = self._last_frame or {}
            frame = {"t": round(self.hub.now(), 3), "origin": self.hub.origin,
                     "wave": {"fs": (last.get("wave") or {}).get("fs", 64),
                              "channels": {ch: [] for ch in self.hub.channels}},
                     "bands": last.get("bands") or {"delta": 0.25, "theta": 0.25, "alpha": 0.25, "beta": 0.25},
                     "metrics": last.get("metrics") or dict.fromkeys(METRICS, 50),
                     "quality": last.get("quality") or {ch: "no-data" for ch in self.hub.channels}}
        else:
            self._last_frame = frame
        await self.bus.send("visualizer", {"type": "frame", **frame, "state": self.state, "phase": self.phase})

    async def _device_loop(self) -> None:
        while True:
            try:
                self._printer_status = await asyncio.to_thread(self.printer.status)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self._printer_status = {"ok": False, "message": f"프린터 상태 확인 실패: {e}"}
            await asyncio.sleep(5.0)


def _write_npz(path: Path, rec) -> None:
    tmp = path.with_name(f"eeg_raw.{uuid.uuid4().hex}.tmp.npz")     # 쓰는 쪽마다 다른 임시 이름
    try:
        np.savez_compressed(tmp, data=np.asarray(rec.data, dtype=np.float32), fs=float(rec.fs),
                            channels=np.array(rec.channels), marker_t=np.array([m.t for m in rec.markers], dtype=float),
                            marker_label=np.array([m.label for m in rec.markers]))
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
