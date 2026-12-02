"""API 없이 동작하는 로컬 provider: 이미지로 Ken Burns(천천히 확대 + 미세 색 흐름) 영상 생성.

- 개발/테스트용 mock
- 현장에서 API 장애/타임아웃 시 폴백 영상으로도 사용
"""
from __future__ import annotations

import shutil
import tempfile
import uuid
from pathlib import Path

from .base import VideoJob, VideoProvider, VideoRequest
from .ffmpeg import ENCODE, run

_ASPECT_SIZE = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1440, 1440),
                "3:4": (1440, 1920), "4:3": (1920, 1440), "2:3": (1280, 1920)}


def kenburns(image: Path, dest: Path, duration_s: float = 8, fps: int = 30,
             size: tuple[int, int] = (1080, 1920), zoom_to: float = 1.12) -> Path:
    w, h = size
    frames = int(duration_s * fps)
    step = (zoom_to - 1.0) / frames
    vf = (
        f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2},"
        f"zoompan=z='min(zoom+{step:.6f},{zoom_to})':d={frames}"
        f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps},"
        f"hue=h='4*sin(2*PI*t/{duration_s})'"
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    run(["-loop", "1", "-i", str(image), "-vf", vf, "-frames:v", str(frames), *ENCODE, "-crf", "16", str(dest)])
    return dest


class MockProvider(VideoProvider):
    name = "mock"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._tmp = Path(tempfile.mkdtemp(prefix="luvfume_mock_"))

    def submit(self, req: VideoRequest) -> VideoJob:
        job_id = uuid.uuid4().hex[:12]
        out = self._tmp / f"{job_id}.mp4"
        kenburns(req.image_path, out, req.duration_s, size=_ASPECT_SIZE.get(req.aspect_ratio, (1080, 1920)))
        return VideoJob(job_id, "succeeded", video_url=str(out))

    def poll(self, job: VideoJob) -> VideoJob:
        return job

    def download(self, job: VideoJob, dest: Path) -> Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(job.video_url, dest)
        return dest
