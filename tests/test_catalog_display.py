from luvfume.catalog import ImageItem, ImageSelector, build_catalog, load_catalog
from luvfume.config import load_config
from luvfume.demo_assets import make_demo_images
from luvfume.display.spec import display_spec


def test_led_canvas():
    s = display_spec(load_config(), "led_p25")
    assert s.canvas_px == (640, 1024)
    assert s.module_grid == (5, 16)
    assert s.pitch_px == (644, 1040)
    c = s.crop_from(1080, 1920)
    assert c["crop"] == (1080, 1728)


def test_catalog_build_and_select(tmp_path):
    make_demo_images(tmp_path / "img", per_emotion=2, size=(90, 160))
    n = build_catalog(tmp_path / "img", tmp_path / "c.csv")
    items = load_catalog(tmp_path / "c.csv")
    assert n == len(items) == 16
    sel = ImageSelector(items, k_nearest=3, temperature=0.01, avoid_recent=0, seed=0)
    assert sel.select(0.6, 0.6, "joy").emotion in ("joy", "excited", "romantic")


def test_avoid_recent():
    items = [ImageItem(f"i{i}", f"{i}.jpg", "joy", 0.5, 0.5) for i in range(5)]
    sel = ImageSelector(items, k_nearest=5, temperature=0.1, avoid_recent=5, seed=0)
    picks = {sel.select(0.5, 0.5).image_id for _ in range(5)}
    assert len(picks) == 5


def test_catalog_rebuild_keeps_ids_unique(tmp_path):
    make_demo_images(tmp_path / "img", per_emotion=1, size=(90, 160))
    build_catalog(tmp_path / "img", tmp_path / "c.csv")
    before = {it.file: it.image_id for it in load_catalog(tmp_path / "c.csv")}
    # 맨 앞에 정렬되는 새 이미지 추가 -> 예전 방식(img{len(rows)})이면 기존 id 와 겹쳤다
    first = sorted((tmp_path / "img").rglob("*.jpg"))[0]
    (first.parent / "000_new.jpg").write_bytes(first.read_bytes())
    build_catalog(tmp_path / "img", tmp_path / "c.csv")
    after = load_catalog(tmp_path / "c.csv")
    ids = [it.image_id for it in after]
    assert len(ids) == len(set(ids)) == len(before) + 1
    assert all(before[it.file] == it.image_id for it in after if it.file in before)
