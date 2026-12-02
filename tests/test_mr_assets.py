"""mindroom.assets: yaml 형식, 이미지·폴백 영상 폴더 훑기."""
from mindroom.assets import QUADRANTS, load_library
from mindroom.settings import load_settings


def _cfg(tmp_path):
    return load_settings("sim", overrides={
        "paths": {"sessions_dir": str(tmp_path / "sessions")},
        "mindroom": {"storage": {"data_dir": str(tmp_path / "data")}, "media": {"root": str(tmp_path / "media")},
                     "assets": {"images_dir": str(tmp_path / "images")}}})


def test_products_and_prompts(tmp_path):
    lib = load_library(_cfg(tmp_path))
    ids = list(lib.products)
    assert ids == ["peach_hills", "fleur_forest", "eau_swamp", "cloud_coast", "rose_garden", "world_06"]
    assert set(lib.quadrant_labels) == set(QUADRANTS)
    assert lib.quadrant_labels["flutter"]["label_ko"] == "설렘"
    p = lib.products["eau_swamp"]
    assert p.name == "BERRYBAIE EAU" and p.color == "#7A3B8F" and p.draft and not p.placeholder
    assert set(p.card_lines) == set(QUADRANTS)
    assert lib.products["world_06"].placeholder
    assert sum(len(lib.prompts(q)) for q in QUADRANTS) == 30
    for q in QUADRANTS:
        assert lib.prompts(q) and all(q in t.quadrants for t in lib.prompts(q))
    for w in ids:
        assert lib.world_style(w)
        assert len(lib.objects(w, 1)) == 8 and len(lib.objects(w, 2)) == 8
    assert lib.world_style("nope") == "" and lib.objects("nope", 1) == []


def test_images_and_fallbacks(tmp_path):
    cfg = _cfg(tmp_path)
    lib = load_library(cfg)
    assert lib.images("peach_hills", "flutter") == [] and lib.all_images() == []
    cell = tmp_path / "images" / "peach_hills" / "flutter"
    cell.mkdir(parents=True)
    for n in ("b.jpg", "a.PNG", "c.webp", "notes.txt"):
        (cell / n).write_bytes(b"x")
    (tmp_path / "images" / "eau_swamp" / "calm").mkdir(parents=True)
    (tmp_path / "images" / "eau_swamp" / "calm" / "z.jpg").write_bytes(b"x")
    imgs = lib.images("peach_hills", "flutter")
    assert [i.image_id for i in imgs] == ["peach_hills/flutter/a.PNG", "peach_hills/flutter/b.jpg", "peach_hills/flutter/c.webp"]
    assert imgs[0].world_id == "peach_hills" and imgs[0].quadrant == "flutter" and imgs[0].path.exists()
    assert len(lib.all_images()) == 4

    fb = tmp_path / "media" / "fallback"
    (fb / "eau_swamp").mkdir(parents=True)
    (fb / "rose_garden").mkdir(parents=True)
    (fb / "eau_swamp" / "fb_01.mp4").write_bytes(b"x")
    (fb / "rose_garden" / "fb_01.mp4").write_bytes(b"x")
    assert [p.name for p in lib.fallback_videos("eau_swamp")] == ["fb_01.mp4"]
    assert lib.fallback_videos("peach_hills") == []
    assert len(lib.fallback_videos(None)) == 2
