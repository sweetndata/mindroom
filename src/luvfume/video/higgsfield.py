"""Higgsfield image-to-video.

Docs (2026-11 확인): https://docs.higgsfield.ai/docs/models/wan-2-7/image-to-video
  POST https://api.higgsfield.ai/{model_path}     Authorization: Key {KEY_ID}:{KEY_SECRET}
    예) wan/v2.7/image-to-video, bytedance/seedance/v2/pro/image-to-video (경로는 콘솔에서 재확인)
  응답: {status, request_id, status_url, cancel_url}
  GET status_url -> queued|in_progress|completed|failed|nsfw|canceled, 완료 시 video.url
  - image_url 은 공개 URL 필수, end_image_url 로 마지막 프레임 지정 가능
  - 9:16 지원 여부는 모델별로 미확인 -> 세로 입력 이미지로 테스트 필요
  - 동시 20 요청
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path

import httpx

from .base import VideoJob, VideoProvider, VideoRequest

_STATUS = {"completed": "succeeded", "failed": "failed", "nsfw": "failed", "canceled": "failed",
           "queued": "queued", "in_progress": "running"}


class HiggsfieldProvider(VideoProvider):
    name = "higgsfield"

    def __init__(self, cfg: dict, image_url_for, **kw):
        super().__init__(**kw)
        self.base = os.getenv("HIGGSFIELD_BASE_URL", cfg["base_url"]).rstrip("/")
        self.model_path = cfg["model"].strip("/")
        kid, sec = os.getenv(cfg["api_key_env"], ""), os.getenv(cfg["api_secret_env"], "")
        if not (kid and sec):
            # 공식 SDK(higgsfield-client) 와 같은 단일 변수 형식도 받는다: HF_KEY=<key-id>:<key-secret>
            combined = os.getenv("HF_KEY", "")
            if ":" in combined:
                kid, sec = combined.split(":", 1)
        if not (kid and sec):
            raise RuntimeError(
                f"Higgsfield 자격증명이 없습니다. .env.local 에 HF_KEY=<key-id>:<key-secret> 를 넣거나 "
                f"{cfg['api_key_env']} / {cfg['api_secret_env']} 를 설정하세요")
        self.http = httpx.Client(timeout=60, headers={"Authorization": f"Key {kid}:{sec}"})
        self.image_url_for = image_url_for

    def build_body(self, req: VideoRequest) -> dict:
        body = {
            "image_url": self.image_url_for(req.image_path),
            "prompt": req.prompt,
            "negative_prompt": req.negative_prompt,
            "resolution": req.resolution,
            "duration": int(req.duration_s),
            "aspect_ratio": req.aspect_ratio,
            "generate_audio": False,      # LED 는 무음. 기본값 true 를 그대로 두면 시간·비용만 든다
        }
        if req.seed and req.seed > 0:
            body["seed"] = req.seed
        if req.last_frame_path:
            body["end_image_url"] = self.image_url_for(req.last_frame_path)
        body.update(req.extra)
        return body

    def submit(self, req: VideoRequest) -> VideoJob:
        r = self.http.post(f"{self.base}/{self.model_path}", json=self.build_body(req),
                           headers={"Idempotency-Key": uuid.uuid4().hex}, timeout=self._http_timeout(60))
        r.raise_for_status()
        d = r.json()
        return VideoJob(d["request_id"], _STATUS.get(d.get("status"), "queued"), raw=d)

    def poll(self, job: VideoJob) -> VideoJob:
        url = job.raw.get("status_url") or f"{self.base}/requests/{job.job_id}/status"
        r = self.http.get(url, timeout=self._http_timeout(60))
        r.raise_for_status()
        d = r.json()
        d.setdefault("status_url", url)
        d.setdefault("cancel_url", job.raw.get("cancel_url"))   # 상태 응답에 없으면 제출 응답 값을 유지
        status = _STATUS.get(d.get("status"), "running")
        video_url = (d.get("video") or {}).get("url")
        err = d.get("status") if status == "failed" else None
        return VideoJob(job.job_id, status, video_url, err, d)

    def cancel(self, job: VideoJob) -> None:
        """실패(연결 오류·2xx 아님)하면 예외. generate 가 busy_until 을 기록한 뒤 삼킨다.
        cancel_url 이 없으면 취소할 수 없으므로 역시 예외 (원격 작업이 남아 있을 수 있다)."""
        url = job.raw.get("cancel_url")
        if not url:
            raise RuntimeError(f"higgsfield: cancel_url 없음 (job {job.job_id})")
        r = self.http.post(url, timeout=self._http_timeout(30))
        r.raise_for_status()

    def forget_image(self, p: Path) -> None:
        forget = getattr(self.image_url_for, "forget", None)
        if forget is not None:
            forget(p)
