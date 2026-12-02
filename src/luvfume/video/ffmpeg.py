"""ffmpeg 헬퍼. 시스템 설치 없이 imageio-ffmpeg 가 번들한 바이너리를 사용."""
from __future__ import annotations

import functools
import os
import shutil
import subprocess
from pathlib import Path

import imageio_ffmpeg


@functools.cache
def ffmpeg_exe() -> str:
    """우선순위: $LUVFUME_FFMPEG > PATH 의 ffmpeg > 번들 바이너리의 로컬 복사본.

    프로젝트가 네트워크 드라이브(Z:)에 있으면 100 MB 바이너리를 매 호출마다 원격에서 로드해
    호출당 수 초가 걸린다 -> %LOCALAPPDATA%/luvfume 로 한 번 복사해 사용.
    """
    if os.getenv("LUVFUME_FFMPEG"):
        return os.environ["LUVFUME_FFMPEG"]
    if shutil.which("ffmpeg"):
        return shutil.which("ffmpeg")
    src = Path(imageio_ffmpeg.get_ffmpeg_exe())
    local_root = Path(os.getenv("LOCALAPPDATA") or Path.home() / ".cache") / "luvfume"
    dst = local_root / src.name
    try:
        if not dst.exists() or dst.stat().st_size != src.stat().st_size:
            local_root.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            dst.chmod(0o755)
        os.environ.setdefault("IMAGEIO_FFMPEG_EXE", str(dst))  # read_frames 도 로컬 사본 사용
        return str(dst)
    except OSError:
        return str(src)


def run(args: list[str]) -> None:
    cmd = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg 실패 ({proc.returncode}):\n{' '.join(cmd)}\n{proc.stderr[-2000:]}")


def probe(path: Path) -> dict:
    """{'size': (w, h), 'fps': float, 'duration': float}"""
    ffmpeg_exe()  # IMAGEIO_FFMPEG_EXE 설정
    gen = imageio_ffmpeg.read_frames(str(path))
    meta = next(gen)
    gen.close()
    return {"size": tuple(meta["size"]), "fps": float(meta.get("fps") or 0), "duration": float(meta.get("duration") or 0)}


ENCODE = ["-c:v", "libx264", "-preset", "slow", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an"]
