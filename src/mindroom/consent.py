"""동의서 문안 로딩과 서명 검증."""
from __future__ import annotations

import base64
import binascii
import io

import numpy as np
import yaml
from PIL import Image

from luvfume.config import resolve_path

from .settings import mr

DATA_URL_PREFIX = "data:image/png;base64,"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MAX_PNG_BYTES = 2 * 1024 * 1024
MIN_INK_RATIO = 0.001        # 획이 그려진 픽셀이 0.1% 미만이면 빈 서명
INK_DIFF = 40                # 배경(왼쪽 위 픽셀)과 이만큼 밝기가 달라야 획으로 본다
MAX_SIDE = 4000              # 작게 압축된 거대 PNG(압축 폭탄) 방지: 가로·세로 상한
MAX_PIXELS = 4_000_000       # 전체 픽셀 수 상한
THUMB_SIDE = 800             # 잉크 비율은 이 크기 이하 썸네일에서 잰다


def load_consent(cfg: dict) -> dict:
    """{version, title, body, items:[{id,text,required}], legal_reviewed}. body 의 {retention_days} 치환."""
    m = mr(cfg)
    with open(resolve_path(m["assets"]["consent"]), encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    days = (m.get("storage") or {}).get("retention_days", 30)
    return {
        "version": str(doc.get("version") or ""),
        "title": str(doc.get("title") or ""),
        "body": str(doc.get("body") or "").replace("{retention_days}", str(days)),
        "items": [{"id": str(i["id"]), "text": str(i.get("text") or ""), "required": bool(i.get("required", False))}
                  for i in doc.get("items") or []],
        "legal_reviewed": bool(doc.get("legal_reviewed", False)),
    }


def _open_png(png: bytes) -> Image.Image:
    """헤더만 읽어(지연 로딩) 형식과 크기를 먼저 검사한다. 문제가 있으면 ValueError."""
    try:
        im = Image.open(io.BytesIO(png))
    except (Image.DecompressionBombError, OSError, SyntaxError, ValueError) as e:
        raise ValueError(f"서명 PNG 를 열 수 없습니다: {e}") from None
    if im.format != "PNG":
        raise ValueError("서명이 PNG 가 아닙니다")
    w, h = im.size
    if w <= 0 or h <= 0 or w > MAX_SIDE or h > MAX_SIDE or w * h > MAX_PIXELS:
        raise ValueError(f"서명 이미지가 너무 큽니다 ({w}×{h})")
    return im


def _ink_ratio(im: Image.Image) -> float:
    """투명 배경·흰 배경 모두에서 '배경과 다른' 픽셀 비율. 800 px 이하 썸네일에서 uint8 로 잰다."""
    im = im.convert("RGBA")
    if max(im.size) > THUMB_SIDE:
        im.thumbnail((THUMB_SIDE, THUMB_SIDE))
    a = np.asarray(im, dtype=np.uint8)
    alpha = a[..., 3].astype(np.uint16)
    gray = a[..., :3].astype(np.uint16).sum(axis=2) // 3                       # 0..255
    on_black = (gray * alpha // 255).astype(np.int16)                          # 검정 바탕에 합성
    on_white = (on_black + (255 - alpha)).astype(np.int16)                     # 흰 바탕에 합성
    ink = (np.abs(on_white - on_white[0, 0]) > INK_DIFF) | (np.abs(on_black - on_black[0, 0]) > INK_DIFF)
    return float(ink.mean()) if ink.size else 0.0


def validate_consent(consent: dict, agreed: list[str], signature_png: str) -> bytes:
    """문제가 있으면 ValueError. 통과하면 서명 PNG 바이트."""
    agreed_set = set(agreed or [])
    missing = [i["id"] for i in consent.get("items") or [] if i.get("required") and i["id"] not in agreed_set]
    if missing:
        raise ValueError(f"필수 동의 항목 누락: {', '.join(missing)}")
    if not isinstance(signature_png, str) or not signature_png.startswith(DATA_URL_PREFIX):
        raise ValueError("서명이 data:image/png;base64 형식이 아닙니다")
    b64 = signature_png[len(DATA_URL_PREFIX):]
    if len(b64) > MAX_PNG_BYTES * 4 // 3 + 4:
        raise ValueError("서명 이미지가 2 MB 를 넘습니다")
    try:
        png = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError) as e:
        raise ValueError(f"서명 base64 를 해석할 수 없습니다: {e}") from None
    if len(png) > MAX_PNG_BYTES:
        raise ValueError("서명 이미지가 2 MB 를 넘습니다")
    if not png.startswith(PNG_MAGIC):
        raise ValueError("서명이 PNG 가 아닙니다")
    im = _open_png(png)
    try:
        ratio = _ink_ratio(im)
    except Exception as e:  # noqa: BLE001 — 깨진 PNG (DecompressionBombError 포함)
        raise ValueError(f"서명 PNG 를 열 수 없습니다: {e}") from None
    if ratio < MIN_INK_RATIO:
        raise ValueError("서명이 비어 있습니다")
    return png
