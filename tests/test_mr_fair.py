"""mindroom.fair: 공평성 불변식, 깨진 usage.json 복구, 저장 실패 재시도."""
import json
import os
import random
import re
import threading

import pytest

from mindroom import fair
from mindroom.assets import QUADRANTS, load_library
from mindroom.fair import FairSelector, UsageCounter
from mindroom.settings import load_settings


def _cfg(tmp_path):
    return load_settings("sim", overrides={
        "paths": {"sessions_dir": str(tmp_path / "sessions")},
        "mindroom": {"storage": {"data_dir": str(tmp_path / "data")}, "media": {"root": str(tmp_path / "media")},
                     "assets": {"images_dir": str(tmp_path / "images")}}})


def _touch(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")


def _spread(counter, ns, keys):
    c = [counter.count(ns, k) for k in keys]
    return max(c) - min(c)


def _selector(tmp_path, seed=1, prompt_style=""):
    lib = load_library(_cfg(tmp_path))
    return FairSelector(lib, UsageCounter(tmp_path / "usage.json"), seed=seed, prompt_style=prompt_style), lib


def test_fairness_invariant(tmp_path):
    for k in range(5):
        _touch(tmp_path / "images" / "eau_swamp" / "calm" / f"i{k}.jpg")
    for k in range(3):
        _touch(tmp_path / "media" / "fallback" / "eau_swamp" / f"fb_{k}.mp4")
    sel, lib = _selector(tmp_path)
    for n in range(23):
        q = sel.least_used_quadrant("eau_swamp")
        img = sel.pick_image("eau_swamp", "calm")
        pick = sel.pick_prompt("eau_swamp", "calm")
        fb = sel.pick_fallback("eau_swamp")
        sel.commit(world_id="eau_swamp", quadrant=q, image=img, pick=pick, fallback=fb)
        u = sel.usage
        assert _spread(u, "quadrant:eau_swamp", list(QUADRANTS)) <= 1
        assert _spread(u, "image", [i.image_id for i in lib.images("eau_swamp", "calm")]) <= 1
        assert _spread(u, "prompt", [t.id for t in lib.prompts("calm")]) <= 1
        assert _spread(u, "object1:eau_swamp", lib.objects("eau_swamp", 1)) <= 1
        assert _spread(u, "object2:eau_swamp", lib.objects("eau_swamp", 2)) <= 1
        assert _spread(u, "fallback", [f"fallback/eau_swamp/fb_{k}.mp4" for k in range(3)]) <= 1
    assert sum(sel.usage.snapshot()["quadrant:eau_swamp"].values()) == 23


def test_pick_does_not_count(tmp_path):
    _touch(tmp_path / "images" / "peach_hills" / "flutter" / "a.jpg")
    sel, _ = _selector(tmp_path)
    sel.pick_image("peach_hills", "flutter")
    sel.pick_prompt("peach_hills", "flutter")
    sel.least_used_quadrant("peach_hills")
    assert sel.usage.snapshot() == {}
    assert not (tmp_path / "usage.json").exists()


def test_image_fallback_chain(tmp_path):
    sel, _ = _selector(tmp_path)
    assert sel.pick_image("peach_hills", "flutter") is None
    assert sel.pick_fallback("peach_hills") is None
    _touch(tmp_path / "images" / "rose_garden" / "calm" / "r.jpg")
    assert sel.pick_image("peach_hills", "flutter").world_id == "rose_garden"     # 전체에서
    _touch(tmp_path / "images" / "peach_hills" / "comfort" / "p.jpg")
    img = sel.pick_image("peach_hills", "flutter")                                 # 같은 world 다른 분면
    assert (img.world_id, img.quadrant) == ("peach_hills", "comfort")
    _touch(tmp_path / "media" / "fallback" / "rose_garden" / "x.mp4")
    assert sel.pick_fallback("peach_hills").name == "x.mp4"                       # 같은 world 없으면 전체


def test_prompt_text(tmp_path):
    sel, lib = _selector(tmp_path, prompt_style="Cinematic, vertical.")
    pick = sel.pick_prompt("cloud_coast", "clarity")
    assert pick.prompt.id.startswith("k")
    assert pick.objects[0] in lib.objects("cloud_coast", 1) and pick.objects[1] in lib.objects("cloud_coast", 2)
    assert "{" not in pick.text and lib.world_style("cloud_coast") in pick.text
    assert pick.objects[0] in pick.text and pick.objects[1] in pick.text
    assert pick.text.endswith(" Cinematic, vertical.")
    sel2, _ = _selector(tmp_path / "b")
    assert not sel2.pick_prompt("cloud_coast", "clarity").text.endswith(" ")


def test_persistence_and_broken_file(tmp_path):
    p = tmp_path / "usage.json"
    u = UsageCounter(p)
    u.bump("prompt", "f01")
    u.bump("prompt", "f01")
    assert UsageCounter(p).count("prompt", "f01") == 2
    p.write_text("{not json", encoding="utf-8")
    u = UsageCounter(p)
    assert u.snapshot() == {} and not u.degraded
    bads = list(tmp_path.glob("usage.json.bad-*"))                     # 시각이 붙은 이름으로 옮긴다
    assert len(bads) == 1 and re.fullmatch(r"usage\.json\.bad-\d{8}-\d{6}", bads[0].name)
    assert bads[0].read_text(encoding="utf-8") == "{not json"
    u.bump("a", "b")
    assert json.loads(p.read_text(encoding="utf-8")) == {"a": {"b": 1}}


def test_transient_read_error_retries(tmp_path, monkeypatch):
    p = tmp_path / "usage.json"
    UsageCounter(p).bump("image", "a")
    real, calls = type(p).read_text, []

    def flaky(self, *a, **k):
        calls.append(1)
        if len(calls) <= 2:
            raise PermissionError("locked")
        return real(self, *a, **k)

    monkeypatch.setattr(type(p), "read_text", flaky)
    monkeypatch.setattr(fair, "RETRY_SLEEP_S", 0)
    u = UsageCounter(p)
    assert len(calls) == 3 and u.count("image", "a") == 1 and not u.degraded
    assert list(tmp_path.glob("usage.json.bad*")) == []


def test_unreadable_file_is_never_overwritten(tmp_path, monkeypatch):
    p = tmp_path / "usage.json"
    UsageCounter(p).bump("image", "a")
    original = p.read_bytes()

    def boom(self, *a, **k):
        raise PermissionError("locked")

    monkeypatch.setattr(type(p), "read_text", boom)
    monkeypatch.setattr(fair, "RETRY_SLEEP_S", 0)
    u = UsageCounter(p)
    monkeypatch.undo()
    assert u.degraded and "PermissionError" in u.degraded_reason
    assert u.snapshot() == {}
    u.bump("image", "b")
    assert p.read_bytes() == original                                   # 원본은 그대로
    assert json.loads((tmp_path / "usage.json.recovered").read_text(encoding="utf-8")) == {"image": {"b": 1}}
    assert list(tmp_path.glob("usage.json.bad*")) == []


def test_overlapping_picks_reserve(tmp_path):
    for k in range(3):
        _touch(tmp_path / "images" / "eau_swamp" / "calm" / f"i{k}.jpg")
    _touch(tmp_path / "media" / "fallback" / "eau_swamp" / "a.mp4")
    _touch(tmp_path / "media" / "fallback" / "eau_swamp" / "b.mp4")
    sel, lib = _selector(tmp_path)
    a, b = sel.pick_image("eau_swamp", "calm"), sel.pick_image("eau_swamp", "calm")
    assert a.image_id != b.image_id                                     # 겹친 두 세션이 다른 이미지를 받는다
    pa, pb = sel.pick_prompt("eau_swamp", "calm"), sel.pick_prompt("eau_swamp", "calm")
    assert pa.prompt.id != pb.prompt.id
    assert sel.least_used_quadrant("eau_swamp") != sel.least_used_quadrant("eau_swamp")
    assert sel.pick_fallback("eau_swamp") != sel.pick_fallback("eau_swamp")
    assert sel.usage.snapshot() == {}                                   # 예약은 횟수가 아니다
    sel.commit(world_id="eau_swamp", image=a, pick=pa)
    assert sel.usage.count("image", a.image_id) == 1 and sel.usage.pending("image", a.image_id) == 0
    sel.release(world_id="eau_swamp", image=b, pick=pb)
    assert sel.usage.count("image", b.image_id) == 0 and sel.usage.pending("image", b.image_id) == 0
    c = sel.pick_image("eau_swamp", "calm")                             # 남은 두 개 중 하나
    assert c.image_id != a.image_id
    sel.release(world_id="eau_swamp", image=c)
    d = sel.pick_image("eau_swamp", "calm")
    assert d.image_id != a.image_id                                     # release 로 후보가 돌아왔다
    sel.release(world_id="eau_swamp", image=d)
    assert sel.usage.pending("image", d.image_id) == 0
    img = lib.images("eau_swamp", "calm")[0]
    sel.commit(world_id="eau_swamp", image=img)                         # 예약 없이 commit 해도 센다
    assert sel.usage.count("image", img.image_id) >= 1


def test_release_restores_candidate(tmp_path):
    for k in range(2):
        _touch(tmp_path / "images" / "eau_swamp" / "calm" / f"i{k}.jpg")
    sel, _ = _selector(tmp_path)
    a = sel.pick_image("eau_swamp", "calm")
    b = sel.pick_image("eau_swamp", "calm")
    assert a.image_id != b.image_id
    sel.release(world_id="eau_swamp", image=a)                          # a 를 돌려놓으면
    for _ in range(5):
        c = sel.pick_image("eau_swamp", "calm")
        assert c.image_id == a.image_id                                 # b 는 아직 예약 중이라 a 가 뽑힌다
        sel.release(world_id="eau_swamp", image=c)
    assert sel.usage.snapshot() == {}


def test_stale_reservations_ignored(tmp_path, monkeypatch):
    for k in range(2):
        _touch(tmp_path / "images" / "eau_swamp" / "calm" / f"i{k}.jpg")
    sel, _ = _selector(tmp_path)
    t = [1000.0]
    monkeypatch.setattr(fair.time, "monotonic", lambda: t[0])
    a = sel.pick_image("eau_swamp", "calm")
    sel.commit(world_id="eau_swamp", image=a)
    b = sel.pick_image("eau_swamp", "calm")                             # 세션이 죽어 commit/release 없음
    assert b.image_id != a.image_id and sel.usage.pending("image", b.image_id) == 1
    t[0] += fair.PENDING_TTL_S + 1
    assert sel.usage.pending("image", b.image_id) == 0                  # 10 분 지나면 무시
    assert sel.pick_image("eau_swamp", "calm").image_id == b.image_id


def test_save_failure_retries_and_recovers(tmp_path, monkeypatch):
    p = tmp_path / "usage.json"
    u = UsageCounter(p)
    calls = []
    real_replace = os.replace

    def boom(src, dst):
        calls.append(dst)
        raise PermissionError("locked")

    monkeypatch.setattr(fair.os, "replace", boom)
    monkeypatch.setattr(fair, "RETRY_SLEEP_S", 0)
    u.bump("image", "a")                       # 예외가 나지 않는다
    assert len(calls) == 3 and u.dirty
    assert u.count("image", "a") == 1 and not p.exists()
    monkeypatch.setattr(fair.os, "replace", real_replace)
    u.bump("image", "b")                       # 다음 bump 때 전체를 다시 저장
    assert not u.dirty
    assert json.loads(p.read_text(encoding="utf-8")) == {"image": {"a": 1, "b": 1}}


def test_least_used_and_threads(tmp_path):
    u = UsageCounter(tmp_path / "usage.json")
    with pytest.raises(ValueError):
        u.least_used("x", [], random.Random(0))
    u.bump("x", "a")
    assert u.least_used("x", ["a", "b"], random.Random(0)) == "b"

    def work():
        for _ in range(25):
            u.bump("t", "k")
    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert u.count("t", "k") == 200
    assert UsageCounter(tmp_path / "usage.json").count("t", "k") == 200
