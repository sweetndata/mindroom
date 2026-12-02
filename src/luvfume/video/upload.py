"""로컬 이미지를 Higgsfield 에 올려 공개 URL 을 얻는다.

Higgsfield 는 **공개 HTTP(S) URL 만** 받는다. base64 data URI 는 명시적으로 거부된다
(2026-11-26 확인: `image_url: base64 data URLs are not supported, pass an HTTP(S) URL instead`).

공식 SDK(`higgsfield-client`)의 `upload_file(path) -> url` 이 CloudFront URL 을 돌려주므로
S3/R2 를 따로 붙이지 않아도 된다. 다만 같은 이미지를 매 세션 다시 올리면 낭비이므로
(경로, 크기, mtime) 기준으로 캐시한다. 2,400장을 미리 한 번 올려 두면 현장에서는 캐시만 읽는다.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

_LOCK = threading.Lock()


def _key(p: Path) -> str:
    st = p.stat()
    return f"{p.resolve().as_posix()}|{st.st_size}|{int(st.st_mtime)}"


class UploadCache:
    """업로드한 URL 을 JSON 파일에 기억한다. 파일이 바뀌면 키가 달라져 자동으로 다시 올린다."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._map: dict[str, str] = {}
        if self.path.exists():
            try:
                self._map = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._map = {}

    def get(self, p: Path) -> str | None:
        return self._map.get(_key(p))

    def put(self, p: Path, url: str) -> None:
        self._map[_key(p)] = url
        self._save()

    def forget(self, p: Path) -> None:
        """이 파일의 캐시 항목을 지운다 (URL 이 만료돼 원격 API 가 4xx 를 낼 때 다음 번에 다시 올리도록).

        파일이 바뀌었거나 지워졌어도 지울 수 있게 경로 부분으로 찾는다.
        """
        prefix = Path(p).resolve().as_posix() + "|"
        stale = [k for k in self._map if k.startswith(prefix)]
        if not stale:
            return
        for k in stale:
            del self._map[k]
        self._save()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._map, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)


def upload_image(path: Path, cache: UploadCache | None = None) -> str:
    """로컬 이미지를 올리고 공개 URL 을 돌려준다. 캐시에 있으면 올리지 않는다."""
    path = Path(path)
    if cache is not None:
        hit = cache.get(path)
        if hit:
            return hit
    try:
        import higgsfield_client as hc
    except ImportError as e:  # pragma: no cover - 설치 안내
        raise RuntimeError(
            "로컬 이미지를 올리려면 higgsfield-client 가 필요합니다 "
            "(uv pip install higgsfield-client). 또는 video.image_url_base 에 공개 URL 루트를 지정하세요."
        ) from e
    with _LOCK:
        url = hc.upload_file(path)
    if cache is not None:
        cache.put(path, url)
    return url
