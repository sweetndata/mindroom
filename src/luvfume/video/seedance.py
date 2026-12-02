"""Seedance (BytePlus ModelArk) image-to-video.

Docs (2026-11 확인): https://ai.byteplus.com/ark/region:ap-southeast-1/docs/seedance-2-5
  POST {base}/contents/generations/tasks     Authorization: Bearer $ARK_API_KEY
  GET  {base}/contents/generations/tasks/{id} -> status running|succeeded|failed, content.video_url
  - 이미지 입력은 공개 URL 또는 asset:// (base64 data URI 는 공식 문서상 미확인)
  - role: first_frame / last_frame  -> 같은 이미지를 둘 다 주면 이음매 없는 루프에 유리
  - ratio 9:16, resolution 1080p(2.5 전용; Flash 는 720p 까지), duration 4-30
  - fps / seed 요청 파라미터 없음. 카메라 무빙은 프롬프트로
  - 동시 실행: 개인 3 / 기업 10
"""
from __future__ import annotations

import os

import httpx

from .base import VideoJob, VideoProvider, VideoRequest


class SeedanceProvider(VideoProvider):
    name = "seedance"

    def __init__(self, cfg: dict, image_url_for, **kw):
        super().__init__(**kw)
        self.base = os.getenv("ARK_BASE_URL", cfg["base_url"]).rstrip("/")
        self.model = cfg["model"]
        key = os.getenv(cfg["api_key_env"], "")
        if not key:
            raise RuntimeError(f"{cfg['api_key_env']} 가 .env 에 없습니다")
        self.http = httpx.Client(timeout=60, headers={"Authorization": f"Bearer {key}"})
        self.image_url_for = image_url_for

    def build_body(self, req: VideoRequest) -> dict:
        content = [
            {"type": "text", "text": req.prompt},
            {"type": "image_url", "image_url": {"url": self.image_url_for(req.image_path)}, "role": "first_frame"},
        ]
        if req.last_frame_path:
            content.append({"type": "image_url", "image_url": {"url": self.image_url_for(req.last_frame_path)},
                            "role": "last_frame"})
        return {
            "model": self.model,
            "content": content,
            "ratio": req.aspect_ratio,
            "duration": int(req.duration_s),
            "resolution": req.resolution,
            "generate_audio": False,
            "watermark": False,
            **req.extra,
        }

    def submit(self, req: VideoRequest) -> VideoJob:
        r = self.http.post(f"{self.base}/contents/generations/tasks", json=self.build_body(req))
        r.raise_for_status()
        d = r.json()
        return VideoJob(d["id"], "queued", raw=d)

    def poll(self, job: VideoJob) -> VideoJob:
        r = self.http.get(f"{self.base}/contents/generations/tasks/{job.job_id}")
        r.raise_for_status()
        d = r.json()
        st = d.get("status", "running")
        status = {"succeeded": "succeeded", "failed": "failed", "cancelled": "failed"}.get(st, "running")
        url = (d.get("content") or {}).get("video_url")
        err = (d.get("error") or {}).get("message") if isinstance(d.get("error"), dict) else d.get("error")
        return VideoJob(job.job_id, status, url, err, d)
