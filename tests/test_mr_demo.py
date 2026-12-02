"""mindroom.demo: 작은 크기·짧은 길이로 임시 자산 생성 → 건너뛰기 → force."""
from PIL import Image

from luvfume.video.ffmpeg import probe
from mindroom.assets import QUADRANTS, load_library
from mindroom.demo import make_demo_assets
from mindroom.settings import load_settings, media_path


def _cfg(tmp_path):
    return load_settings("sim", overrides={
        "paths": {"sessions_dir": str(tmp_path / "sessions")},
        "mindroom": {"storage": {"data_dir": str(tmp_path / "data")}, "media": {"root": str(tmp_path / "media")},
                     "assets": {"images_dir": str(tmp_path / "images")},
                     "demo": {"ad_s": 2, "intro_s": 1, "loading_s": 1, "fallback_s": 1, "fallback_per_world": 1,
                              "images_per_cell": 1, "fps": 4, "video_size": [64, 96], "image_size": [54, 96]}}})


def test_make_demo_assets(tmp_path):
    cfg = _cfg(tmp_path)
    lib = load_library(cfg)
    n_worlds = len(lib.products)
    s = make_demo_assets(cfg)
    assert s["images"] == n_worlds * len(QUADRANTS) and s["videos"] == 3 + n_worlds and s["skipped"] == 0

    img = tmp_path / "images" / "peach_hills" / "flutter" / "demo_01.jpg"
    assert Image.open(img).size == (54, 96)
    assert len(lib.all_images()) == n_worlds * len(QUADRANTS)
    assert len(lib.fallback_videos(None)) == n_worlds and lib.fallback_videos("world_06")

    ad = probe(media_path(cfg, "ad_video"))
    assert ad["size"] == (64, 96) and abs(ad["duration"] - 2) < 0.3
    for key in ("intro_video", "loading_video"):
        m = probe(media_path(cfg, key))
        assert m["size"] == (64, 96) and abs(m["duration"] - 1) < 0.3
    fb = probe(lib.fallback_videos("eau_swamp")[0])
    assert fb["size"] == (64, 96) and abs(fb["duration"] - 1) < 0.3
    assert not list((tmp_path / "media").glob(".demo_*")) and not list((tmp_path / "media").rglob("*.part"))

    again = make_demo_assets(cfg)
    assert again["images"] == 0 and again["videos"] == 0 and again["skipped"] == s["images"] + s["videos"]

    img.unlink()
    assert make_demo_assets(cfg)["images"] == 1        # 빠진 것만 다시 만든다
    assert make_demo_assets(cfg, force=True)["videos"] == 3 + n_worlds
