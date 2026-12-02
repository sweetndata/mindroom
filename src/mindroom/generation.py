"""개인화 영상 만들기 (한 번에 1건, 실패하면 예비 영상).

흐름 (작업 스레드 하나):
  pick_image + pick_prompt → 모듈 락(lock_wait_s 까지 대기, 못 잡으면 폴백) → 차단기 열림이면 폴백
  → provider 생성 (sim: sim_delay_s 동안 0.2 s 간격으로 stop 확인 후 Ken Burns / higgsfield: make_provider)
  → 검증(파일·길이·해상도) → master_personal 로 <out_dir>/personal.mp4 → commit → ready
  어떤 실패든: 덜 쓰인 예비 영상 → (없으면) 고른 이미지 Ken Burns → (그것도 없으면) 단색 → master_personal → fallback

- 작업마다 토큰. 지금 토큰이 아니거나 멈춤 신호를 받은 스레드는 결과를 버리고 usage 도 세지 않는다.
- 차단기: 생성이 연속 breaker.failures 회 실패하면 cooldown_s 동안 provider 를 부르지 않고 바로 폴백.
  provider 가 끝내기 전에 force_fallback(로딩 대기 초과)으로 끊긴 것도 실패 1회로 센다 (멈춘 원격 대비).
- 중간 파일은 <out_dir>/.work_<token>/ 에 만들고 끝나면 지운다.
"""
from __future__ import annotations

import copy
import logging
import os
import random
import shutil
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from luvfume.video import VideoRequest, make_provider
from luvfume.video.ffmpeg import ENCODE, probe, run
from luvfume.video.mock import kenburns
from luvfume.video.postprocess import master_personal

from .assets import AssetLibrary, ImageAsset
from .fair import FairSelector, PromptPick
from .settings import media_root, mr

log = logging.getLogger(__name__)

_GEN_LOCK = threading.Lock()      # 원격 생성은 반드시 1건씩 (docs/00 함정 1)
MAX_JOBS = 4
STOP_POLL_S = 0.2

MSG = {"sim": "임시 제작 중 (시뮬레이션)", "higgsfield": "영상 제작 중", "lock": "앞 작업 정리 중",
       "fallback": "준비된 영상 사용"}


@dataclass
class GenResult:
    video: Path                       # <out_dir>/personal.mp4 (master_personal 로 구운 것)
    source: str                       # "generated" | "fallback"
    reason: str | None
    image_id: str | None
    prompt: str
    objects: list[str]
    fallback_file: str | None
    timings: dict
    prompt_id: str | None = None


class _Stopped(Exception):
    """취소·교체로 이 작업의 결과는 버린다."""


class _GenFail(Exception):
    def __init__(self, reason: str, count: bool = True):
        super().__init__(reason)
        self.reason = reason
        self.count = count            # 차단기에 셀 실패인가 (락 대기·차단기·이미지 없음은 세지 않는다)


@dataclass
class _Job:
    token: str
    sid: str
    world: str
    quadrant: str
    intensity: float
    out_dir: Path
    t0: float
    message: str
    t1: float | None = None
    status: str = "running"
    source: str | None = None
    result: GenResult | None = None
    stop: threading.Event = field(default_factory=threading.Event)
    forced: bool = False
    image: ImageAsset | None = None
    pick: PromptPick | None = None
    timings: dict = field(default_factory=dict)
    # 골라서 예약만 해 둔 예비 영상 ("thread": 작업 스레드, "forced": force_fallback). commit 하거나 풀면 지운다.
    fallbacks: dict = field(default_factory=dict)
    provider: str | None = None       # None → "calling"(provider 가 만드는 중) → "done"


def _even(v: float) -> int:
    return max(2, int(round(v / 2.0)) * 2)


class GenerationService:
    def __init__(self, cfg: dict, lib: AssetLibrary, selector: FairSelector):
        self.cfg = cfg
        self.lib = lib
        self.selector = selector
        g = mr(cfg)["generation"]
        self.provider_name = str(g.get("provider") or "sim")
        self._g = g
        self._state = threading.Lock()
        self._jobs: OrderedDict[str, _Job] = OrderedDict()
        self._current: str | None = None
        self._inject = False
        self._fails = 0
        self._breaker_until = 0.0
        self._provider = None
        self._rng = random.Random()
        self.provider_calls = 0           # provider 에 실제로 요청한 횟수 (차단기 시험용)

        v, pp = cfg["video"], cfg["postprocess"]
        self.duration_s = float(v.get("duration_s", 8))
        self.fps = int(pp.get("fps", 30))
        prof = cfg["display"]["profiles"][cfg["display"]["profile"]]
        self.out_size = tuple(int(x) for x in prof["canvas_px"])
        # sim·Ken Burns 원본 크기: video.resolution(짧은 변) × aspect_ratio
        try:
            short = int(str(v.get("resolution", "720p")).rstrip("pP"))
            aw, ah = (float(x) for x in str(v.get("aspect_ratio", "9:16")).split(":"))
        except ValueError:
            short, aw, ah = 720, 9.0, 16.0
        self.src_size = (_even(short), _even(short * ah / aw)) if aw <= ah else (_even(short * aw / ah), _even(short))
        self.personal = dict(mr(cfg)["media"].get("personal") or {})

    # ------------------------------------------------------------------ 공개
    def start(self, sid: str, world_id: str, quadrant: str, intensity: float, out_dir: Path) -> str:
        token = uuid.uuid4().hex[:12]
        job = _Job(token=token, sid=sid, world=world_id, quadrant=quadrant, intensity=float(intensity),
                   out_dir=Path(out_dir), t0=time.monotonic(), message=self._run_message())
        with self._state:
            self._jobs[token] = job
            while len(self._jobs) > MAX_JOBS:
                old_token, old = next(iter(self._jobs.items()))
                if old_token == token:
                    break
                old.stop.set()
                del self._jobs[old_token]
            self._current = token
        threading.Thread(target=self._run, args=(job,), name=f"mr-gen-{token}", daemon=True).start()
        return token

    def status(self, token: str) -> dict:
        with self._state:
            job = self._jobs.get(token)
            if job is None:
                return {"status": "idle", "source": None, "elapsed_s": None, "message": None}
            end = job.t1 if job.t1 is not None else time.monotonic()
            return {"status": job.status, "source": job.source, "elapsed_s": round(end - job.t0, 1),
                    "message": job.message}

    def result(self, token: str) -> GenResult | None:
        with self._state:
            job = self._jobs.get(token)
            return job.result if job else None

    def force_fallback(self, token: str, reason: str) -> GenResult:
        """지금 바로 예비 영상으로 (굽는 시간만). 옛 스레드는 멈춤 신호를 받고, 결과는 버려진다.

        provider 가 아직 만드는 중이었다면(느리거나 멈춘 원격) 차단기에 실패 1회로 센다.
        굽는 동안 세션이 취소·교체되면 결과를 걸지 않고 usage 도 세지 않는다."""
        with self._state:
            job = self._jobs.get(token)
            if job is None:
                raise KeyError(f"알 수 없는 생성 토큰: {token}")
            if job.result is not None:
                return job.result
            hung = job.provider == "calling" and not job.forced
            job.forced = True
            job.stop.set()
            job.message = MSG["fallback"]
        if hung:
            log.warning("생성 작업 %s: provider 가 제때 끝내지 못함 → 차단기에 실패로 셈", token)
            self._count_failure()
        t0 = time.monotonic()
        work = job.out_dir / f".work_{token}_ff"
        try:
            tmp, res, commit = self._fallback(job, reason, work, slot="forced")
            res.timings = {**job.timings, "fallback_bake_s": round(time.monotonic() - t0, 2)}
            with self._state:
                cancelled = self._current != token
                if not cancelled:
                    if tmp is not None:
                        os.replace(tmp, res.video)
                    job.result, job.status, job.source, job.t1 = res, "fallback", "fallback", time.monotonic()
            if cancelled:
                log.info("생성 작업 %s: 예비 영상을 굽는 동안 세션이 끝남 → 결과 버림", token)
                return res
            job.fallbacks.pop("forced", None)       # commit 이 예약을 실제 횟수로 바꾼다
            self._commit(commit)
            return res
        finally:
            fb = job.fallbacks.pop("forced", None)  # 쓰지 않은 예약은 푼다 (취소·예외)
            if fb is not None:
                try:
                    self.selector.release(world_id=job.world, fallback=fb)
                except Exception:  # noqa: BLE001
                    log.exception("예약 해제 실패")
            shutil.rmtree(work, ignore_errors=True)

    def abort(self, token: str | None = None) -> None:
        with self._state:
            token = token or self._current
            job = self._jobs.get(token) if token else None
            if job is not None:
                job.stop.set()
            if token is not None and self._current == token:
                self._current = None

    def breaker(self) -> dict:
        left = max(0.0, self._breaker_until - time.monotonic())
        return {"breaker_open": left > 0, "cooldown_remaining_s": round(left, 1)}

    def inject_failure(self, on: bool) -> None:
        self._inject = bool(on)

    def selection(self, token: str) -> dict:
        """기록용: 고른 이미지·프롬프트 (결과가 없어도 고른 것은 남긴다)."""
        with self._state:
            job = self._jobs.get(token)
        if job is None:
            return {}
        res = job.result
        pick = job.pick
        return {
            "image_id": res.image_id if res else (job.image.image_id if job.image else None),
            "prompt_id": pick.prompt.id if pick else None,
            "prompt": pick.text if pick else "",
            "objects": list(pick.objects) if pick else [],
        }

    # ------------------------------------------------------------------ 작업 스레드
    def _run_message(self) -> str:
        return MSG["sim"] if self.provider_name == "sim" else MSG["higgsfield"]

    def _alive(self, job: _Job) -> bool:
        return not job.stop.is_set() and not job.forced and self._current == job.token

    def _run(self, job: _Job) -> None:
        work = job.out_dir / f".work_{job.token}"
        try:
            self._pipeline(job, work)
        except _Stopped:
            log.info("생성 작업 %s: 멈춤/교체 → 결과 버림", job.token)
            self._release(job)
        except Exception:  # noqa: BLE001 - 작업 스레드는 서버를 죽이지 않는다
            log.exception("생성 작업 %s: 예상 못한 오류", job.token)
            self._release(job)
            with self._state:
                if job.result is None and not job.forced:
                    job.status, job.t1, job.message = "fallback", time.monotonic(), MSG["fallback"]
                    job.result = GenResult(job.out_dir / "personal.mp4", "fallback", "internal_error",
                                           None, "", [], None, dict(job.timings))
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _pipeline(self, job: _Job, work: Path) -> None:
        t = job.timings
        t0 = time.monotonic()
        try:
            job.image = self.selector.pick_image(job.world, job.quadrant)
        except Exception:  # noqa: BLE001
            log.exception("이미지 선택 실패")
        try:
            job.pick = self.selector.pick_prompt(job.world, job.quadrant)
        except Exception:  # noqa: BLE001
            log.exception("프롬프트 선택 실패")
        t["pick_s"] = round(time.monotonic() - t0, 3)
        if not self._alive(job):
            raise _Stopped()
        try:
            tmp = self._generate_locked(job, work)
            res = GenResult(job.out_dir / "personal.mp4", "generated", None,
                            job.image.image_id if job.image else None, job.pick.text if job.pick else "",
                            list(job.pick.objects) if job.pick else [], None, t,
                            job.pick.prompt.id if job.pick else None)
            commit = {"world_id": job.world, "quadrant": job.quadrant, "image": job.image, "pick": job.pick}
            self._publish(job, tmp, res, commit, "ready")
            self._release(job, commit)
        except _Stopped:
            raise
        except Exception as e:  # noqa: BLE001 - 모든 실패 → 폴백
            if not self._alive(job):
                raise _Stopped() from None
            reason = e.reason if isinstance(e, _GenFail) else f"{type(e).__name__}: {e}"[:200]
            if not isinstance(e, _GenFail) or e.count:
                self._count_failure()
            log.warning("생성 실패 → 폴백 (%s)", reason)
            job.message = MSG["fallback"]
            tb = time.monotonic()
            tmp, res, commit = self._fallback(job, reason, work / "fb")
            t["fallback_bake_s"] = round(time.monotonic() - tb, 2)
            res.timings = t
            self._publish(job, tmp, res, commit, "fallback")
            self._release(job, commit)

    def _generate_locked(self, job: _Job, work: Path) -> Path:
        t = job.timings
        tl = time.monotonic()
        got = _GEN_LOCK.acquire(blocking=False)
        if not got:
            job.message = MSG["lock"]
            wait_s = float(self._g.get("lock_wait_s", 20))
            while not got and time.monotonic() - tl < wait_s:
                if not self._alive(job):
                    raise _Stopped()
                got = _GEN_LOCK.acquire(timeout=STOP_POLL_S)
        t["lock_wait_s"] = round(time.monotonic() - tl, 2)
        if not got:
            raise _GenFail("lock_timeout", count=False)
        try:
            job.message = self._run_message()
            tg = time.monotonic()
            raw = self._generate(job, work)
            t["generate_s"] = round(time.monotonic() - tg, 2)
            tv = time.monotonic()
            self._verify(raw)
            t["verify_s"] = round(time.monotonic() - tv, 2)
            if not self._alive(job):
                raise _Stopped()
            tb = time.monotonic()
            out = self._bake(raw, work / "personal.mp4")
            t["bake_s"] = round(time.monotonic() - tb, 2)
        finally:
            _GEN_LOCK.release()
        with self._state:
            self._fails = 0
        return out

    def _generate(self, job: _Job, work: Path) -> Path:
        if self.breaker()["breaker_open"]:
            raise _GenFail("breaker_open", count=False)
        if job.image is None:
            raise _GenFail("no_image", count=False)
        if job.pick is None:
            raise _GenFail("no_prompt", count=False)
        provider = None
        if self.provider_name != "sim":
            provider = self._get_provider()
            busy = float(getattr(provider, "busy_until", 0.0) or 0.0) - time.time()
            if busy > 0:      # 2건 동시 요청은 둘 다 300 s 를 넘긴다 (docs/00 함정 1) -> 이번 손님은 예비 영상
                log.warning("원격에 이전 생성 작업이 남아 있을 수 있음 (%.0f s) -> 요청 보류", busy)
                raise _GenFail("remote_busy", count=False)
        with self._state:
            self.provider_calls += 1
        if self._inject:
            raise _GenFail("injected")
        work.mkdir(parents=True, exist_ok=True)
        raw = work / "raw.mp4"
        if provider is None:
            job.provider = "calling"
            try:
                end = time.monotonic() + float(self._g.get("sim_delay_s", 12))
                while time.monotonic() < end:
                    if not self._alive(job):
                        raise _Stopped()
                    time.sleep(min(STOP_POLL_S, max(0.0, end - time.monotonic())))
                if self._rng.random() < float(self._g.get("sim_fail_rate", 0.0) or 0.0):
                    raise _GenFail("sim_fail")
            finally:
                job.provider = "done"
            if not self._alive(job):
                raise _Stopped()
            return kenburns(job.image.path, raw, duration_s=self.duration_s, fps=self.fps, size=self.src_size)
        v = self.cfg["video"]
        req = VideoRequest(image_path=job.image.path, prompt=job.pick.text,
                           negative_prompt=str(v.get("negative_prompt") or ""), duration_s=int(self.duration_s),
                           aspect_ratio=str(v.get("aspect_ratio", "9:16")), resolution=str(v.get("resolution", "720p")),
                           seed=int(v.get("seed", -1)))
        job.provider = "calling"
        try:
            return provider.generate(req, raw, should_stop=lambda: not self._alive(job))
        except httpx.HTTPStatusError as e:
            if 400 <= e.response.status_code < 500:
                try:
                    provider.forget_image(job.image.path)
                except Exception:  # noqa: BLE001
                    log.exception("forget_image 실패")
            raise
        finally:
            job.provider = "done"

    def _get_provider(self):
        if self._provider is None:
            cfg2 = copy.deepcopy(self.cfg)
            cfg2["paths"]["images_dir"] = mr(self.cfg)["assets"]["images_dir"]
            self._provider = make_provider(cfg2, "higgsfield")
        return self._provider

    def _verify(self, raw: Path) -> None:
        if not Path(raw).is_file() or Path(raw).stat().st_size == 0:
            raise _GenFail("verify: 파일 없음")
        info = probe(raw)
        w, h = info["size"]
        if w <= 0 or h <= 0:
            raise _GenFail("verify: 해상도 0")
        if float(info["duration"]) < self.duration_s - 1.0:
            raise _GenFail(f"verify: 길이 {info['duration']:.1f}s < {self.duration_s - 1:.1f}s")

    def _bake(self, src: Path, dst: Path) -> Path:
        dst.parent.mkdir(parents=True, exist_ok=True)
        p = self.personal
        return master_personal(Path(src), dst, self.out_size, self.cfg["postprocess"],
                               repeat=int(p.get("repeat", 2)), fade_in_s=float(p.get("fade_in_s", 1.2)),
                               fade_out_s=float(p.get("fade_out_s", 1.0)), black_gap_s=float(p.get("black_gap_s", 0.4)))

    def _count_failure(self) -> None:
        n = int((self._g.get("breaker") or {}).get("failures", 3))
        cool = float((self._g.get("breaker") or {}).get("cooldown_s", 600))
        with self._state:
            self._fails += 1
            if self._fails >= n:
                self._breaker_until = time.monotonic() + cool
                log.warning("생성 차단기 열림: 연속 %d회 실패 → %.0f s 동안 예비 영상만", self._fails, cool)

    def _fallback(self, job: _Job, reason: str, work: Path, slot: str = "thread") -> tuple[Path | None, GenResult, dict]:
        """예비 영상 → Ken Burns → 단색. (구운 임시 파일, 결과, commit 인자). 전부 실패하면 임시 파일 None.
        고른 예비 영상은 job.fallbacks[slot] 에 남긴다 (쓰지 않게 되면 부른 쪽이 예약을 푼다)."""
        work.mkdir(parents=True, exist_ok=True)
        pick = job.pick
        base = dict(video=job.out_dir / "personal.mp4", source="fallback", prompt=pick.text if pick else "",
                    objects=list(pick.objects) if pick else [], timings={},
                    prompt_id=pick.prompt.id if pick else None)
        commit = {"world_id": job.world, "quadrant": job.quadrant}
        try:
            fb = self.selector.pick_fallback(job.world)
        except Exception:  # noqa: BLE001
            log.exception("예비 영상 선택 실패")
            fb = None
        if fb is not None:
            job.fallbacks[slot] = fb
            try:
                out = self._bake(fb, work / "personal.mp4")
                try:
                    key = Path(fb).relative_to(media_root(self.cfg)).as_posix()
                except ValueError:
                    key = Path(fb).as_posix()
                return out, GenResult(reason=reason, image_id=None, fallback_file=key, **base), {**commit, "fallback": fb}
            except Exception as e:  # noqa: BLE001
                log.exception("예비 영상 굽기 실패: %s", fb)
                job.fallbacks.pop(slot, None)
                try:
                    self.selector.release(world_id=job.world, fallback=fb)
                except Exception:  # noqa: BLE001
                    log.exception("예약 해제 실패")
                reason = f"{reason}; fallback_bake: {type(e).__name__}"
        img = job.image
        if img is None:
            try:
                img = self.selector.pick_image(job.world, job.quadrant)
            except Exception:  # noqa: BLE001
                img = None
        if img is not None:
            try:
                kb = kenburns(img.path, work / "kb.mp4", duration_s=self.duration_s, fps=self.fps, size=self.src_size)
                out = self._bake(kb, work / "personal.mp4")
                return out, GenResult(reason=f"{reason}; kenburns", image_id=img.image_id, fallback_file=None, **base), \
                    {**commit, "image": img}
            except Exception as e:  # noqa: BLE001
                log.exception("Ken Burns 폴백 실패")
                reason = f"{reason}; kenburns: {type(e).__name__}"
        try:
            prod = self.lib.products.get(job.world)
            color = (prod.color if prod else "#333333").lstrip("#")[:6] or "333333"
            w, h = self.src_size
            solid = work / "solid.mp4"
            run(["-f", "lavfi", "-i", f"color=c=0x{color}:s={w}x{h}:r={self.fps}:d={self.duration_s}",
                 *ENCODE, "-crf", "23", str(solid)])
            out = self._bake(solid, work / "personal.mp4")
            return out, GenResult(reason=f"{reason}; solid", image_id=None, fallback_file=None, **base), commit
        except Exception as e:  # noqa: BLE001
            log.exception("단색 폴백도 실패")
            return None, GenResult(reason=f"{reason}; solid: {type(e).__name__}", image_id=None, fallback_file=None,
                                   **base), commit

    def _publish(self, job: _Job, tmp: Path | None, res: GenResult, commit: dict, status: str) -> None:
        with self._state:
            if not self._alive(job):
                raise _Stopped()
            if tmp is not None:
                os.replace(tmp, res.video)
            job.result, job.status, job.source, job.t1 = res, status, res.source, time.monotonic()
            if status == "fallback":
                job.message = MSG["fallback"]
        self._commit(commit)

    def _release(self, job: _Job, keep: dict | None = None) -> None:
        """고르기만 하고 쓰지 않은 것의 예약을 푼다 (FairSelector 의 예약은 commit/release 전까지 선택 순위에 반영된다).
        작업 스레드가 고른 예비 영상도 포함 (멈춤·예외로 굽다가 버린 경우)."""
        keep = keep or {}
        fb = job.fallbacks.pop("thread", None)
        try:
            self.selector.release(
                world_id=job.world,
                quadrant=None if keep.get("quadrant") else job.quadrant,
                image=None if keep.get("image") is not None else job.image,
                pick=None if keep.get("pick") is not None else job.pick,
                fallback=None if keep.get("fallback") is not None else fb)
        except Exception:  # noqa: BLE001 - 예약 해제 실패는 진행을 막지 않는다
            log.exception("예약 해제 실패")

    def _commit(self, commit: dict) -> None:
        try:
            self.selector.commit(**commit)
        except Exception:  # noqa: BLE001 - 사용 횟수 저장 실패는 진행을 막지 않는다
            log.exception("usage commit 실패")
