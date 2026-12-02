"""mindroom.generation: 시뮬레이션 생성, 폴백 사슬, 차단기, 토큰(늦은 결과 버림), 가짜 higgsfield provider.

실제 원격 API 는 부르지 않는다. higgsfield 경로는 monkeypatch 로 넣은 가짜 provider 로만 시험한다.
"""
import shutil
import threading
import time
from pathlib import Path

import httpx
import pytest

import mindroom.generation as G
from luvfume.config import _deep_merge
from luvfume.video.ffmpeg import probe
from luvfume.video.mock import kenburns
from mindroom.assets import load_library
from mindroom.demo import make_demo_assets
from mindroom.fair import FairSelector, UsageCounter
from mindroom.settings import load_settings

DEMO = {"ad_s": 1, "intro_s": 1, "loading_s": 1, "fallback_s": 2, "fallback_per_world": 2, "images_per_cell": 2,
        "fps": 4, "video_size": [64, 96], "image_size": [54, 96]}
WORLD = "eau_swamp"


def make_cfg(work: Path, assets: Path, extra: dict | None = None) -> dict:
    over = {
        "paths": {"sessions_dir": str(work / "sessions"), "cache_dir": str(work / "cache"),
                  "outputs_dir": str(work / "outputs")},
        "video": {"duration_s": 2, "resolution": "240p"},
        "postprocess": {"fps": 10},
        "mindroom": {"storage": {"data_dir": str(work / "data"), "backend": "files"},
                     "media": {"root": str(assets / "media")},
                     "assets": {"images_dir": str(assets / "images")},
                     "generation": {"sim_delay_s": 0.2, "lock_wait_s": 3, "breaker": {"failures": 100, "cooldown_s": 600}},
                     "demo": DEMO},
    }
    return load_settings("sim", overrides=_deep_merge(over, extra or {}))


@pytest.fixture(scope="module")
def assets(tmp_path_factory):
    root = tmp_path_factory.mktemp("mr_gen_assets")
    make_demo_assets(make_cfg(root / "w", root))
    return root


def build(work: Path, assets: Path, extra: dict | None = None):
    cfg = make_cfg(work, assets, extra)
    lib = load_library(cfg)
    usage = UsageCounter(work / "data" / "usage.json")
    sel = FairSelector(lib, usage, seed=1, prompt_style=cfg["video"]["prompt_style"])
    return cfg, G.GenerationService(cfg, lib, sel), usage


def gen_threads_done(timeout: float = 10.0) -> None:
    """앞 시험의 작업 스레드가 모듈 락을 쥔 채 남지 않게."""
    end = time.time() + timeout
    while time.time() < end:
        if not any(t.name.startswith("mr-gen-") and t.is_alive() for t in threading.enumerate()):
            return
        time.sleep(0.05)
    raise AssertionError("생성 스레드가 끝나지 않았습니다")


@pytest.fixture(autouse=True)
def _clean_threads():
    gen_threads_done()
    yield
    gen_threads_done()


def wait_result(gen, token, timeout=30.0):
    end = time.time() + timeout
    while time.time() < end:
        r = gen.result(token)
        if r is not None:
            return r
        time.sleep(0.05)
    raise AssertionError(f"결과가 오지 않았습니다: {gen.status(token)}")


def out_dir(work: Path, n: int = 0) -> Path:
    d = work / "data" / "sessions" / f"20261202_120000_{n:03d}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def test_sim_generation_bakes_personal(tmp_path, assets):
    cfg, gen, usage = build(tmp_path, assets)
    d = out_dir(tmp_path)
    tok = gen.start("sid", WORLD, "flutter", 0.5, d)
    st = gen.status(tok)
    assert st["status"] == "running" and st["message"] == "임시 제작 중 (시뮬레이션)"
    res = wait_result(gen, tok)
    assert res.source == "generated" and res.reason is None
    assert res.video == d / "personal.mp4" and res.video.is_file()
    assert res.image_id.startswith(f"{WORLD}/flutter/") and res.prompt and len(res.objects) == 2 and res.prompt_id
    info = probe(res.video)
    assert info["size"] == (640, 1024)
    assert abs(info["duration"] - (2 * 2 + 0.4)) <= 0.3          # 수용 기준 12: 2 s 원본 × 2 + 0.4
    assert gen.status(tok)["status"] == "ready"
    gen_threads_done()        # 결과 공개 직후의 usage commit 까지 끝난 뒤에 센다
    snap = usage.snapshot()
    assert sum(snap["image"].values()) == 1 and sum(snap["prompt"].values()) == 1
    assert snap[f"quadrant:{WORLD}"] == {"flutter": 1}
    assert not list(d.glob(".work_*"))                           # 중간 파일은 지운다
    assert gen.selection(tok)["image_id"] == res.image_id


def test_gen_failure_uses_least_used_fallback(tmp_path, assets):
    cfg, gen, usage = build(tmp_path, assets)
    gen.inject_failure(True)
    files = []
    for i in range(4):
        tok = gen.start(f"s{i}", WORLD, "calm", 0.3, out_dir(tmp_path, i))
        res = wait_result(gen, tok)
        assert res.source == "fallback" and res.reason == "injected"
        assert gen.status(tok)["status"] == "fallback" and gen.status(tok)["message"] == "준비된 영상 사용"
        assert res.video.is_file() and probe(res.video)["size"] == (640, 1024)
        files.append(res.fallback_file)
    gen_threads_done()        # 결과 공개 직후의 usage commit 까지 끝난 뒤에 센다
    fb = usage.snapshot()["fallback"]
    assert len(fb) == 2 and max(fb.values()) - min(fb.values()) <= 1      # 같은 세계관 2편을 번갈아
    assert all(f.startswith(f"fallback/{WORLD}/") for f in files)
    assert files[0] != files[1]
    assert "image" not in usage.snapshot()                                 # 실패한 생성의 이미지는 세지 않는다


def test_breaker_opens_after_three_failures(tmp_path, assets):
    cfg, gen, usage = build(tmp_path, assets, {"mindroom": {"generation": {"breaker": {"failures": 3, "cooldown_s": 600}}}})
    gen.inject_failure(True)
    for i in range(3):
        wait_result(gen, gen.start(f"s{i}", WORLD, "flutter", 0.3, out_dir(tmp_path, i)))
    assert gen.provider_calls == 3
    br = gen.breaker()
    assert br["breaker_open"] and br["cooldown_remaining_s"] > 500
    gen.inject_failure(False)
    res = wait_result(gen, gen.start("s3", WORLD, "flutter", 0.3, out_dir(tmp_path, 3)))
    assert gen.provider_calls == 3                                         # 수용 기준 16: 4번째는 호출 0회
    assert res.source == "fallback" and res.reason == "breaker_open"


def test_empty_fallback_dir_uses_kenburns(tmp_path, assets):
    cfg, gen, usage = build(tmp_path, assets, {"mindroom": {"media": {"fallback_dir": "no_such_fallback"}}})
    gen.inject_failure(True)
    tok = gen.start("s", WORLD, "comfort", 0.3, out_dir(tmp_path))
    res = wait_result(gen, tok)
    assert res.source == "fallback" and "kenburns" in res.reason and res.fallback_file is None
    assert res.image_id and res.image_id.startswith(f"{WORLD}/comfort/")
    assert probe(res.video)["size"] == (640, 1024)
    gen_threads_done()        # 결과 공개 직후의 usage commit 까지 끝난 뒤에 센다
    assert usage.snapshot()["image"] == {res.image_id: 1}


def test_no_images_no_fallback_uses_solid_colour(tmp_path, assets):
    (tmp_path / "noimg").mkdir()
    cfg, gen, usage = build(tmp_path, assets, {"mindroom": {"media": {"fallback_dir": "nothing"},
                                                            "assets": {"images_dir": str(tmp_path / "noimg")}}})
    res = wait_result(gen, gen.start("s", WORLD, "calm", 0.3, out_dir(tmp_path)))
    assert res.source == "fallback" and res.reason.startswith("no_image") and "solid" in res.reason
    assert probe(res.video)["size"] == (640, 1024)


def test_lock_held_waits_then_falls_back(tmp_path, assets):
    """직전 생성이 아직 락을 쥐고 있으면 lock_wait_s 만 기다리고 예비 영상으로."""
    cfg, gen, usage = build(tmp_path, assets, {"mindroom": {"generation": {"lock_wait_s": 0.5}}})
    assert G._GEN_LOCK.acquire(timeout=5)
    try:
        t0 = time.time()
        b = gen.start("b", WORLD, "clarity", 0.3, out_dir(tmp_path, 2))
        time.sleep(0.2)
        assert gen.status(b)["message"] == "앞 작업 정리 중"
        rb = wait_result(gen, b)
    finally:
        G._GEN_LOCK.release()
    assert time.time() - t0 >= 0.5
    assert rb.source == "fallback" and rb.reason == "lock_timeout" and gen.provider_calls == 0
    gen_threads_done()        # 결과 공개 직후의 usage commit 까지 끝난 뒤에 센다
    snap = usage.snapshot()
    assert "image" not in snap and sum(snap["fallback"].values()) == 1


def test_superseded_job_is_discarded_and_not_committed(tmp_path, assets):
    cfg, gen, usage = build(tmp_path, assets, {"mindroom": {"generation": {"sim_delay_s": 1.0}}})
    a = gen.start("a", WORLD, "flutter", 0.3, out_dir(tmp_path, 1))
    time.sleep(0.3)
    b = gen.start("b", WORLD, "clarity", 0.3, out_dir(tmp_path, 2))       # 새 토큰 → a 는 더 이상 현재가 아니다
    rb = wait_result(gen, b)
    gen_threads_done()
    assert rb.source == "generated" and rb.image_id.startswith(f"{WORLD}/clarity/")
    assert gen.result(a) is None                                           # a 의 결과는 버렸다
    snap = usage.snapshot()
    assert snap["image"] == {rb.image_id: 1} and sum(snap["prompt"].values()) == 1   # a 는 commit 하지 않았다
    assert snap[f"quadrant:{WORLD}"] == {"clarity": 1}
    assert not (tmp_path / "data" / "sessions" / "20261202_120000_001" / "personal.mp4").exists()


def test_abort_stops_thread_quickly(tmp_path, assets):
    cfg, gen, usage = build(tmp_path, assets, {"mindroom": {"generation": {"sim_delay_s": 20}}})
    tok = gen.start("s", WORLD, "flutter", 0.3, out_dir(tmp_path))
    time.sleep(0.3)
    t0 = time.time()
    gen.abort(tok)
    gen_threads_done(timeout=2.0)
    assert time.time() - t0 < 2.0
    gen_threads_done()        # 결과 공개 직후의 usage commit 까지 끝난 뒤에 센다
    assert gen.result(tok) is None and usage.snapshot() == {}
    assert not G._GEN_LOCK.locked()


def test_force_fallback_returns_now_and_old_thread_is_ignored(tmp_path, assets):
    cfg, gen, usage = build(tmp_path, assets, {"mindroom": {"generation": {"sim_delay_s": 20}}})
    d = out_dir(tmp_path)
    tok = gen.start("s", WORLD, "comfort", 0.3, d)
    time.sleep(0.3)
    t0 = time.time()
    res = gen.force_fallback(tok, "loading_timeout")
    assert time.time() - t0 < 10
    assert res.source == "fallback" and res.reason == "loading_timeout" and res.video.is_file()
    assert gen.result(tok) is res and gen.status(tok)["status"] == "fallback"
    gen_threads_done(timeout=3.0)
    gen_threads_done()        # 결과 공개 직후의 usage commit 까지 끝난 뒤에 센다
    snap = usage.snapshot()
    assert "prompt" not in snap and sum(snap["fallback"].values()) == 1
    assert gen.force_fallback(tok, "again") is res                         # 이미 결과가 있으면 그대로


class FakeProvider:
    """higgsfield 자리에 넣는 가짜. 실제로는 로컬에서 Ken Burns 로 영상을 만든다."""

    def __init__(self, cfg2, mode="ok"):
        self.cfg2 = cfg2
        self.mode = mode
        self.calls = []
        self.forgotten = []

    def generate(self, req, dest, on_status=None, should_stop=None):
        self.calls.append(req)
        assert should_stop is not None and should_stop() is False
        if self.mode == "http403":
            resp = httpx.Response(403, request=httpx.Request("POST", "https://example.invalid/x"))
            raise httpx.HTTPStatusError("forbidden", request=resp.request, response=resp)
        dur = 0.5 if self.mode == "short" else req.duration_s
        return kenburns(req.image_path, Path(dest), duration_s=dur, fps=10, size=(240, 426))

    def forget_image(self, p):
        self.forgotten.append(Path(p))


@pytest.mark.parametrize("mode", ["ok", "http403", "short"])
def test_higgsfield_branch_with_fake_provider(tmp_path, assets, monkeypatch, mode):
    made = []

    def fake_make_provider(cfg2, name=None):
        assert name == "higgsfield"
        p = FakeProvider(cfg2, mode)
        made.append(p)
        return p

    monkeypatch.setattr(G, "make_provider", fake_make_provider)
    cfg, gen, usage = build(tmp_path, assets, {"mindroom": {"generation": {"provider": "higgsfield"}}})
    tok = gen.start("s", WORLD, "flutter", 0.5, out_dir(tmp_path))
    assert gen.status(tok)["message"] in ("영상 제작 중", "앞 작업 정리 중")
    res = wait_result(gen, tok)
    (prov,) = made
    assert prov.cfg2["paths"]["images_dir"] == cfg["mindroom"]["assets"]["images_dir"]
    assert len(prov.calls) == 1 and prov.calls[0].prompt == res.prompt
    assert gen.provider_calls == 1
    if mode == "ok":
        assert res.source == "generated" and probe(res.video)["size"] == (640, 1024)
        assert prov.forgotten == []
    elif mode == "http403":
        assert res.source == "fallback" and "HTTPStatusError" in res.reason
        assert prov.forgotten == [prov.calls[0].image_path]                  # 4xx → 업로드 캐시에서 지운다
    else:
        assert res.source == "fallback" and res.reason.startswith("verify")   # 길이 검증 실패


def _pending_fallbacks(gen) -> dict:
    sel = gen.selector
    keys = [sel._fallback_key(p) for p in gen.lib.fallback_videos(WORLD)]
    assert keys
    return {k: sel.usage.pending("fallback", k) for k in keys}


def _slow_bake(gen, monkeypatch, delay: float = 1.0):
    """_bake 를 느리게 하고, 들어온 횟수를 센다 (폴백을 굽는 '도중'을 확실히 잡으려고)."""
    orig = gen._bake
    entered = []

    def slow(src, dst):
        entered.append(dst)
        time.sleep(delay)
        return orig(src, dst)

    monkeypatch.setattr(gen, "_bake", slow)
    return entered


def test_force_during_fallback_bake_releases_reservation(tmp_path, assets, monkeypatch):
    """스레드가 예비 영상을 굽는 중에 force_fallback → 스레드가 고른 예비 영상 예약은 풀리고, 강제 쪽 1건만 센다."""
    cfg, gen, usage = build(tmp_path, assets)
    entered = _slow_bake(gen, monkeypatch)
    gen.inject_failure(True)
    tok = gen.start("s", WORLD, "calm", 0.3, out_dir(tmp_path))
    end = time.time() + 10
    while not entered and time.time() < end:
        time.sleep(0.02)
    assert entered, "스레드가 폴백 굽기에 들어가지 않았습니다"
    res = gen.force_fallback(tok, "loading_timeout")
    assert res.source == "fallback" and res.reason == "loading_timeout"
    gen_threads_done()
    assert set(_pending_fallbacks(gen).values()) == {0}
    assert sum(usage.snapshot()["fallback"].values()) == 1


def test_stop_during_fallback_bake_releases_reservation(tmp_path, assets, monkeypatch):
    cfg, gen, usage = build(tmp_path, assets)
    entered = _slow_bake(gen, monkeypatch)
    gen.inject_failure(True)
    tok = gen.start("s", WORLD, "calm", 0.3, out_dir(tmp_path))
    end = time.time() + 10
    while not entered and time.time() < end:
        time.sleep(0.02)
    assert entered
    gen.abort(tok)
    gen_threads_done()
    assert gen.result(tok) is None
    assert set(_pending_fallbacks(gen).values()) == {0}
    assert "fallback" not in usage.snapshot()


def test_cancel_while_force_baking_does_not_commit(tmp_path, assets, monkeypatch):
    """force_fallback 이 굽는 동안 세션이 취소되면: 결과를 걸지 않고, usage 도 세지 않고, 예약도 푼다."""
    cfg, gen, usage = build(tmp_path, assets, {"mindroom": {"generation": {"sim_delay_s": 20}}})
    entered = _slow_bake(gen, monkeypatch)
    tok = gen.start("s", WORLD, "comfort", 0.3, out_dir(tmp_path))
    time.sleep(0.3)
    out = {}
    th = threading.Thread(target=lambda: out.setdefault("res", gen.force_fallback(tok, "loading_timeout")))
    th.start()
    end = time.time() + 10
    while not entered and time.time() < end:
        time.sleep(0.02)
    assert entered
    gen.abort(tok)
    th.join(timeout=10)
    gen_threads_done()
    assert out["res"].source == "fallback"
    assert gen.result(tok) is None
    assert set(_pending_fallbacks(gen).values()) == {0}
    assert "fallback" not in usage.snapshot()


class HangProvider:
    """받기는 하지만 끝내지 않는 원격 흉내 (should_stop 이 참이 될 때까지 붙잡고 있다). mode="ok" 면 바로 만든다."""

    def __init__(self):
        self.calls = []
        self.mode = "hang"
        self.busy_until = 0.0

    def generate(self, req, dest, on_status=None, should_stop=None):
        self.calls.append(req)
        if self.mode == "hang":
            while not should_stop():
                time.sleep(0.02)
            raise RuntimeError("stopped by caller")
        return kenburns(req.image_path, Path(dest), duration_s=req.duration_s, fps=10, size=(240, 426))

    def forget_image(self, p):
        pass


def _hang_gen(tmp_path, assets, monkeypatch, cooldown_s=600.0):
    prov = HangProvider()
    monkeypatch.setattr(G, "make_provider", lambda cfg2, name=None: prov)
    cfg, gen, usage = build(tmp_path, assets, {"mindroom": {"generation": {
        "provider": "higgsfield", "breaker": {"failures": 3, "cooldown_s": cooldown_s}}}})
    return prov, gen


def _forced_hang(gen, prov, tmp_path: Path, i: int) -> None:
    n = len(prov.calls)
    tok = gen.start(f"s{i}", WORLD, "flutter", 0.3, out_dir(tmp_path, i))
    end = time.time() + 10
    while len(prov.calls) == n and time.time() < end:
        time.sleep(0.02)
    assert len(prov.calls) == n + 1, "provider 가 불리지 않았습니다"
    res = gen.force_fallback(tok, "loading_timeout")
    assert res.source == "fallback"
    gen_threads_done()


def test_breaker_counts_hanging_provider(tmp_path, assets, monkeypatch):
    """받기만 하고 끝내지 않는 원격: 로딩 대기 끝에 강제 폴백된 3번 → 차단기 열림 → 4번째는 provider 호출 0회."""
    prov, gen = _hang_gen(tmp_path, assets, monkeypatch)
    for i in range(3):
        assert not gen.breaker()["breaker_open"]
        _forced_hang(gen, prov, tmp_path, i)
    br = gen.breaker()
    assert br["breaker_open"] and br["cooldown_remaining_s"] > 500
    res = wait_result(gen, gen.start("s3", WORLD, "flutter", 0.3, out_dir(tmp_path, 3)))
    assert res.source == "fallback" and res.reason == "breaker_open"
    assert len(prov.calls) == 3 and gen.provider_calls == 3


def test_breaker_closes_after_cooldown(tmp_path, assets, monkeypatch):
    """7.3: cooldown 이 지나면 다시 provider 를 부른다. 지금 동작(바꾸지 않음): 그 뒤 첫 실패에 곧바로 다시 열리고, 성공하면 초기화."""
    cool = 1.5
    prov, gen = _hang_gen(tmp_path, assets, monkeypatch, cooldown_s=cool)
    for i in range(2):
        _forced_hang(gen, prov, tmp_path, i)
    t = time.monotonic()
    _forced_hang(gen, prov, tmp_path, 2)
    assert gen._fails == 3 and gen._breaker_until >= t + cool              # 3번째에 열렸다 (굽는 동안 풀릴 수 있어 시각으로 본다)
    time.sleep(max(0.0, gen._breaker_until - time.monotonic()) + 0.1)
    assert gen.breaker() == {"breaker_open": False, "cooldown_remaining_s": 0.0}
    t = time.monotonic()
    _forced_hang(gen, prov, tmp_path, 3)                                   # 다시 불렀고(호출 4회), 또 멈춤
    assert len(prov.calls) == 4 and gen._fails == 4 and gen._breaker_until >= t + cool   # 첫 실패에 바로 다시 열림
    time.sleep(max(0.0, gen._breaker_until - time.monotonic()) + 0.1)
    prov.mode = "ok"
    res = wait_result(gen, gen.start("s5", WORLD, "flutter", 0.3, out_dir(tmp_path, 5)))
    assert res.source == "generated" and len(prov.calls) == 5
    assert gen._fails == 0 and not gen.breaker()["breaker_open"]


def test_remote_busy_skips_provider_without_counting(tmp_path, assets, monkeypatch):
    """원격에 앞 작업이 남아 있으면(busy_until 이 미래): 요청하지 않고 예비 영상, 차단기에 세지 않는다."""
    prov = HangProvider()
    prov.busy_until = time.time() + 300
    monkeypatch.setattr(G, "make_provider", lambda cfg2, name=None: prov)
    cfg, gen, usage = build(tmp_path, assets, {"mindroom": {"generation": {"provider": "higgsfield",
                                                                           "breaker": {"failures": 1}}}})
    res = wait_result(gen, gen.start("s", WORLD, "calm", 0.3, out_dir(tmp_path)))
    assert res.source == "fallback" and res.reason == "remote_busy"
    assert prov.calls == [] and gen.provider_calls == 0
    assert gen._fails == 0 and not gen.breaker()["breaker_open"]


def test_status_unknown_token_and_breaker_shape(tmp_path, assets):
    cfg, gen, usage = build(tmp_path, assets)
    assert gen.status("nope") == {"status": "idle", "source": None, "elapsed_s": None, "message": None}
    assert gen.result("nope") is None
    assert gen.breaker() == {"breaker_open": False, "cooldown_remaining_s": 0.0}
    gen.abort()          # 작업이 없어도 오류 없이
    shutil.rmtree(tmp_path / "data", ignore_errors=True)
