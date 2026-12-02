from __future__ import annotations

import base64
import mimetypes
import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import httpx


@dataclass
class VideoRequest:
    image_path: Path
    prompt: str
    negative_prompt: str = ""
    duration_s: int = 8
    aspect_ratio: str = "9:16"
    resolution: str = "1080p"
    seed: int = -1
    last_frame_path: Path | None = None   # 루프용: 첫 프레임 = 마지막 프레임
    extra: dict = field(default_factory=dict)


@dataclass
class VideoJob:
    job_id: str
    status: str                 # queued | running | succeeded | failed
    video_url: str | None = None
    error: str | None = None
    raw: dict = field(default_factory=dict)

    @property
    def done(self) -> bool:
        return self.status in ("succeeded", "failed")


class VideoProvider(ABC):
    name = "base"

    # 원격에서 작업이 아직 돌고 있을 수 있는 시각 (time.time() 기준 epoch 초). 0.0 = 없음.
    # submit 이 응답 전에 끊겼거나(작업은 만들어졌는데 id 를 모름) cancel 이 실패하면 now + timeout_s 로 둔다.
    # 동시 2건이면 둘 다 300 s 를 넘기므로, 이 값이 미래인 동안 호출자가 새 요청 대신 폴백한다.
    # generate 자체는 이 값을 기다리지 않는다.
    busy_until: float = 0.0

    def __init__(self, timeout_s: float = 300, poll_interval_s: float = 3):
        self.timeout_s = timeout_s
        self.poll_interval_s = poll_interval_s
        self.busy_until = 0.0
        self._deadline: float | None = None   # generate 중의 마감 (perf_counter). http 타임아웃 상한에 쓴다

    @abstractmethod
    def submit(self, req: VideoRequest) -> VideoJob: ...

    @abstractmethod
    def poll(self, job: VideoJob) -> VideoJob: ...

    POLL_RETRIES = 3        # poll 의 연결 오류·타임아웃·5xx 재시도 횟수 (4xx 는 즉시 실패)
    DOWNLOAD_RETRIES = 2
    RETRY_DELAY_S = 1.0
    DOWNLOAD_GRACE_S = 60.0   # 마감 직전에 끝난 영상도 받을 수 있게, 다운로드는 마감 뒤 min(이 값, timeout_s) 까지
    HTTP_TIMEOUT_FLOOR_S = 1.0

    def cancel(self, job: VideoJob) -> None:  # noqa: B027 - 선택 구현
        """진행 중인 작업 취소. 실패하면 예외를 낸다 (generate 가 busy_until 을 기록하고 삼킨다).
        기본은 아무것도 하지 않는다 -> 취소를 확인할 수 없으므로 generate 는 busy_until 을 둔다."""

    def forget_image(self, p: Path) -> None:  # noqa: B027 - 선택 구현
        """업로드 URL 캐시에서 이 이미지를 지운다 (URL 이 만료돼 4xx 가 날 때). 기본은 no-op."""

    # ---------------------------------------------------------------- 마감
    def _http_timeout(self, default: float, deadline: float | None = None) -> float:
        """http 요청 하나의 타임아웃 = min(default, 마감까지 남은 시간), 최소 HTTP_TIMEOUT_FLOOR_S."""
        deadline = self._deadline if deadline is None else deadline
        if deadline is None:
            return default
        return max(self.HTTP_TIMEOUT_FLOOR_S, min(default, deadline - time.perf_counter()))

    @staticmethod
    def _check(deadline: float | None, should_stop, what: str) -> None:
        if should_stop and should_stop():
            raise RuntimeError("stopped")
        if deadline is not None and time.perf_counter() > deadline:
            raise TimeoutError(f"{what}: 마감 초과")

    def _mark_busy(self) -> None:
        self.busy_until = time.time() + float(self.timeout_s)

    def download(self, job: VideoJob, dest: Path, *, deadline: float | None = None,
                 should_stop: Callable[[], bool] | None = None) -> Path:
        """dest.part 에 받고 끝나면 dest 로 바꾼다. 실패하면 .part 를 지운다 (반쪽 파일이 dest 에 남지 않음).
        deadline(perf_counter)·should_stop 은 받는 도중에도 확인한다 (느리게 흘려보내는 서버 대비)."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_suffix(dest.suffix + ".part")
        try:
            with httpx.stream("GET", job.video_url, timeout=self._http_timeout(120, deadline),
                              follow_redirects=True) as r:
                r.raise_for_status()
                with open(part, "wb") as f:
                    for chunk in r.iter_bytes():          # chunk_size 없이: 받는 대로 넘겨받아 자주 확인
                        self._check(deadline, should_stop, f"{self.name} download")
                        f.write(chunk)
            os.replace(part, dest)
        except BaseException:
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return dest

    @staticmethod
    def _retryable(e: Exception) -> bool:
        """연결 오류·타임아웃·5xx 만 다시 시도한다. 4xx 는 요청 자체가 잘못된 것이라 즉시 실패."""
        if isinstance(e, httpx.HTTPStatusError):
            return e.response.status_code >= 500
        return isinstance(e, (httpx.TransportError, TimeoutError, ConnectionError))

    def _sleep(self, seconds: float, should_stop: Callable[[], bool] | None,
               deadline: float | None = None) -> None:
        """should_stop 을 0.2 s 간격으로 확인하며 잔다. 마감이 먼저 오면 마감까지만."""
        end = time.perf_counter() + seconds
        if deadline is not None:
            end = min(end, deadline)
        while True:
            if should_stop and should_stop():
                raise RuntimeError("stopped")
            left = end - time.perf_counter()
            if left <= 0:
                return
            time.sleep(min(0.2, left))

    def _poll_retry(self, job: VideoJob, should_stop, deadline: float | None = None) -> VideoJob:
        for attempt in range(self.POLL_RETRIES + 1):
            self._check(deadline, should_stop, f"{self.name} poll (job {job.job_id})")
            try:
                return self.poll(job)
            except Exception as e:
                if attempt >= self.POLL_RETRIES or not self._retryable(e):
                    raise
                self._check(deadline, should_stop, f"{self.name} poll (job {job.job_id})")
                self._sleep(self.RETRY_DELAY_S, should_stop, deadline)
        raise AssertionError("unreachable")

    def _download_once(self, job: VideoJob, dest: Path, should_stop, deadline: float | None) -> Path:
        if type(self).download is VideoProvider.download:
            return self.download(job, dest, deadline=deadline, should_stop=should_stop)
        return self.download(job, dest)          # 하위 클래스 구현 (예: MockProvider) 은 옛 시그니처

    def _download_retry(self, job: VideoJob, dest: Path, should_stop, deadline: float | None = None) -> Path:
        for attempt in range(self.DOWNLOAD_RETRIES + 1):
            self._check(deadline, should_stop, f"{self.name} download")
            try:
                return self._download_once(job, dest, should_stop, deadline)
            except Exception as e:
                if attempt >= self.DOWNLOAD_RETRIES or not self._retryable(e):
                    raise
                self._check(deadline, should_stop, f"{self.name} download")
                self._sleep(self.RETRY_DELAY_S, should_stop, deadline)
        raise AssertionError("unreachable")

    def _cancel_quietly(self, job: VideoJob) -> None:
        """취소가 확인되면 busy_until 을 지우고, 실패·미지원이면 원격 작업이 남았다고 보고 기록한다."""
        if type(self).cancel is VideoProvider.cancel:
            self._mark_busy()                     # 취소를 못 하는 provider -> 작업이 계속 돌 수 있다
            return
        try:
            self.cancel(job)
        except Exception:  # noqa: BLE001 - 취소는 best-effort. 대신 busy_until 로 알린다
            self._mark_busy()
            return
        self.busy_until = 0.0

    def generate(self, req: VideoRequest, dest: Path,
                 on_status: Callable[[VideoJob, float], None] | None = None,
                 should_stop: Callable[[], bool] | None = None) -> Path:
        """submit -> poll -> download. 실패 시 예외 (상위에서 폴백 처리).

        타임아웃 -> TimeoutError, should_stop() 이 True -> RuntimeError("stopped"), 그 밖에는 원래 예외.
        마감은 하나: t0 + timeout_s. 재시도·http 타임아웃도 이 마감을 넘지 않는다.
        다운로드만 마감 뒤 min(DOWNLOAD_GRACE_S, timeout_s) 까지 더 받는다.
        작업이 이미 제출된 뒤라면 예외 전에 cancel 을 시도한다 (쓸데없는 과금·동시 실행 방지).
        원격 작업이 남았을 수 있으면 busy_until 을 미래로 둔다 (호출자가 판단).
        """
        t0 = time.perf_counter()
        deadline = t0 + float(self.timeout_s)
        self._deadline = deadline
        try:
            try:
                job = self.submit(req)
            except Exception as e:
                if self._retryable(e) and not isinstance(e, httpx.HTTPStatusError):
                    self._mark_busy()             # 응답 전에 끊김 -> 작업은 만들어졌을 수 있는데 id 를 모른다
                raise
            try:
                while not job.done:
                    self._check(deadline, should_stop, f"{self.name}: {self.timeout_s}s 초과 (job {job.job_id})")
                    self._sleep(self.poll_interval_s, should_stop, deadline)
                    self._check(deadline, should_stop, f"{self.name}: {self.timeout_s}s 초과 (job {job.job_id})")
                    job = self._poll_retry(job, should_stop, deadline)
                    if on_status:
                        on_status(job, time.perf_counter() - t0)
            except BaseException:
                self._cancel_quietly(job)
                raise
            self.busy_until = 0.0                 # 원격 작업이 끝났다 (성공이든 실패든)
            if job.status != "succeeded" or not job.video_url:
                raise RuntimeError(f"{self.name}: 생성 실패 {job.error or job.raw}")
            if should_stop and should_stop():
                raise RuntimeError("stopped")
            dl_deadline = deadline + min(self.DOWNLOAD_GRACE_S, float(self.timeout_s))
            self._deadline = dl_deadline
            return self._download_retry(job, dest, should_stop, dl_deadline)
        finally:
            self._deadline = None


def image_to_data_uri(path: Path) -> str:
    mime = mimetypes.guess_type(str(path))[0] or "image/jpeg"
    return f"data:{mime};base64," + base64.b64encode(Path(path).read_bytes()).decode()
