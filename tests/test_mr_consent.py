"""mindroom.consent: 문안 치환과 서명 검증."""
import base64
import io

import pytest
from PIL import Image, ImageDraw

from mindroom.consent import PNG_MAGIC, load_consent, validate_consent
from mindroom.settings import load_settings


def _cfg(tmp_path, days=30):
    return load_settings("sim", overrides={
        "paths": {"sessions_dir": str(tmp_path / "sessions")},
        "mindroom": {"storage": {"data_dir": str(tmp_path / "data"), "retention_days": days},
                     "media": {"root": str(tmp_path / "media")}, "assets": {"images_dir": str(tmp_path / "images")}}})


def _png(bg=(0, 0, 0, 0), stroke=True, size=(400, 200), mode="RGBA", fmt="PNG") -> bytes:
    im = Image.new(mode, size, bg if mode == "RGBA" else bg[:3])
    if stroke:
        ImageDraw.Draw(im).line((20, 150, 120, 40, 220, 160, 380, 50), fill=(0, 0, 0, 255) if mode == "RGBA" else (0, 0, 0), width=6)
    buf = io.BytesIO()
    im.save(buf, fmt)
    return buf.getvalue()


def _url(b: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(b).decode()


ALL = ["privacy", "eeg", "research"]


def test_load_consent(tmp_path):
    c = load_consent(_cfg(tmp_path, days=14))
    assert c["version"] and c["title"]
    assert "14일간" in c["body"] and "{retention_days}" not in c["body"]
    assert [i["id"] for i in c["items"]] == ALL
    assert [i["id"] for i in c["items"] if i["required"]] == ["privacy", "eeg"]
    assert c["legal_reviewed"] is False


def test_valid_signatures(tmp_path):
    c = load_consent(_cfg(tmp_path))
    raw = _png()
    assert validate_consent(c, ["privacy", "eeg"], _url(raw)) == raw
    raw2 = _png(bg=(255, 255, 255, 255), mode="RGB")              # 흰 바탕 캔버스
    assert validate_consent(c, ALL, _url(raw2)) == raw2


@pytest.mark.parametrize("agreed", [[], ["privacy"], ["eeg", "research"]])
def test_missing_required(tmp_path, agreed):
    with pytest.raises(ValueError):
        validate_consent(load_consent(_cfg(tmp_path)), agreed, _url(_png()))


def test_bad_signatures(tmp_path):
    c = load_consent(_cfg(tmp_path))
    with pytest.raises(ValueError):
        validate_consent(c, ALL, "")
    with pytest.raises(ValueError):
        validate_consent(c, ALL, base64.b64encode(_png()).decode())                # data URL 아님
    with pytest.raises(ValueError):
        validate_consent(c, ALL, "data:image/png;base64,@@@not-base64@@@")
    with pytest.raises(ValueError):
        validate_consent(c, ALL, _url(_png(mode="RGB", bg=(255, 255, 255, 255), fmt="JPEG")))   # PNG 아님
    with pytest.raises(ValueError):
        validate_consent(c, ALL, _url(b"\x89PNG\r\n\x1a\n" + b"\0" * (2 * 1024 * 1024)))      # 2 MB 초과
    with pytest.raises(ValueError):
        validate_consent(c, ALL, _url(_png(stroke=False)))                         # 빈 투명 서명
    with pytest.raises(ValueError):
        validate_consent(c, ALL, _url(_png(bg=(255, 255, 255, 255), mode="RGB", stroke=False)))   # 빈 흰 서명
    with pytest.raises(ValueError):
        validate_consent(c, ALL, _url(b"\x89PNG\r\n\x1a\nbroken"))                  # 깨진 PNG


def test_huge_compressible_png_rejected_fast(tmp_path):
    import time
    import tracemalloc

    c = load_consent(_cfg(tmp_path))
    buf = io.BytesIO()
    Image.new("1", (6000, 6000), 1).save(buf, "PNG")          # 작은 파일, 거대한 크기 (36 MP)
    raw = buf.getvalue()
    assert len(raw) < 2 * 1024 * 1024
    tracemalloc.start()
    t = time.perf_counter()
    with pytest.raises(ValueError, match="너무 큽니다"):
        validate_consent(c, ALL, _url(raw))
    elapsed = time.perf_counter() - t
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert elapsed < 1.0
    assert peak < 20 * 1024 * 1024                         # 픽셀을 풀지 않는다 (36 MP 를 풀면 수백 MB)


@pytest.mark.parametrize("size", [(4001, 10), (10, 4001), (2001, 2001)])
def test_size_limits(tmp_path, size):
    with pytest.raises(ValueError):
        validate_consent(load_consent(_cfg(tmp_path)), ALL, _url(_png(size=size)))


def test_large_valid_signature_uses_thumbnail(tmp_path):
    im = Image.new("RGB", (2000, 1000), (255, 255, 255))
    ImageDraw.Draw(im).line((50, 900, 600, 100, 1200, 900, 1900, 150), fill=(0, 0, 0), width=24)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    raw = buf.getvalue()
    assert validate_consent(load_consent(_cfg(tmp_path)), ALL, _url(raw)) == raw


def test_png_magic_but_other_format(tmp_path):
    gif = io.BytesIO()
    Image.new("RGB", (50, 50)).save(gif, "GIF")
    fake = PNG_MAGIC + gif.getvalue()[8:]                    # 매직만 PNG 로 바꾼 다른 형식
    with pytest.raises(ValueError):
        validate_consent(load_consent(_cfg(tmp_path)), ALL, _url(fake))
