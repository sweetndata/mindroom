from __future__ import annotations

from pathlib import Path

from ..config import resolve_path
from .base import VideoProvider


def make_image_url_resolver(cfg: dict):
    """원격 API 에 넘길 이미지 URL.

    두 API 모두 **공개 HTTP(S) URL 만** 받는다. base64 data URI 는 Higgsfield 가 명시적으로 거부한다
    (2026-11-26 확인). 따라서 둘 중 하나다.

      1. `video.image_url_base` 지정 → 미리 올려 둔 CDN/S3 경로를 그대로 조합 (2,400장 운영 방식)
      2. 미지정 → Higgsfield SDK 로 그 자리에서 업로드하고 URL 을 캐시 (테스트/소량에 편함)
    """
    base = (cfg["video"].get("image_url_base") or "").rstrip("/")
    images_dir = resolve_path(cfg["paths"]["images_dir"])
    cache_dir = resolve_path(cfg["paths"]["cache_dir"])
    cache = None

    def get_cache():
        nonlocal cache
        if cache is None and not base:
            from .upload import UploadCache
            cache = UploadCache(cache_dir / "uploaded_urls.json")
        return cache

    def resolve(p: Path) -> str:
        p = Path(p)
        if base:
            try:
                rel = p.resolve().relative_to(images_dir.resolve()).as_posix()
            except ValueError:
                rel = p.name
            return f"{base}/{rel}"
        from .upload import upload_image
        return upload_image(p, get_cache())

    # 4xx 실패 시 HiggsfieldProvider.forget_image 가 부른다 (만료된 업로드 URL 을 다음에 다시 올리도록).
    # image_url_base 를 쓰면 캐시가 없으므로 할 일이 없다.
    resolve.forget = lambda p: get_cache().forget(p) if get_cache() else None
    return resolve


def make_provider(cfg: dict, name: str | None = None) -> VideoProvider:
    v = cfg["video"]
    name = name or v["provider"]
    kw = {"timeout_s": v["timeout_s"], "poll_interval_s": v["poll_interval_s"]}
    if name == "mock":
        from .mock import MockProvider
        return MockProvider(**kw)
    if name == "seedance":
        from .seedance import SeedanceProvider
        return SeedanceProvider(v["seedance"], make_image_url_resolver(cfg), **kw)
    if name == "higgsfield":
        from .higgsfield import HiggsfieldProvider
        return HiggsfieldProvider(v["higgsfield"], make_image_url_resolver(cfg), **kw)
    raise ValueError(f"unknown video provider: {name}")
