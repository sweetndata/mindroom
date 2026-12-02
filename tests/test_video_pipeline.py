"""ffmpeg 후처리 + mock provider + 전체 파이프라인 (네트워크 불필요)."""
import numpy as np
import pytest

from luvfume.catalog import build_catalog
from luvfume.config import load_config
from luvfume.demo_assets import make_demo_images
from luvfume.eeg.recorder import simulate_recording
from luvfume.pipeline import Popup
from luvfume.video.ffmpeg import probe
from luvfume.video.mock import kenburns
from luvfume.video.postprocess import postprocess


@pytest.fixture
def small_cfg(tmp_path):
    over = {
        "paths": {k: str(tmp_path / k) for k in ("images_dir", "sessions_dir", "cache_dir")}
        | {"catalog": str(tmp_path / "catalog.csv")},
        "video": {"provider": "mock", "duration_s": 2},
        "postprocess": {"fps": 15, "upscale_to": 320, "crossfade_s": 0.3},
        "display": {"profiles": {"led_p25": {"canvas_px": [160, 256]}}},
    }
    cfg = load_config(overrides=over)
    make_demo_images(tmp_path / "images_dir", per_emotion=1, size=(180, 320))
    build_catalog(tmp_path / "images_dir", tmp_path / "catalog.csv")
    return cfg


@pytest.mark.parametrize("mode", ["concat", "crossfade", "pingpong"])
def test_postprocess_modes(tmp_path, small_cfg, mode):
    img = next((tmp_path / "images_dir").rglob("*.jpg"))
    raw = kenburns(img, tmp_path / "raw.mp4", 2, fps=15, size=(180, 320))
    pp = dict(small_cfg["postprocess"], loop_mode=mode)
    out = postprocess(raw, tmp_path / mode, (160, 256), pp)
    info = probe(out["final"])
    assert info["size"] == (160, 256)
    # 기대 길이는 설정에서 유도한다 (repeat 값을 바꿔도 테스트가 따라가도록).
    # pingpong 은 루프 1회가 정방향+역방향이라 postprocess 가 repeat 를 절반으로 줄인다.
    n, d = pp["repeat"], 2.0
    c = min(pp["crossfade_s"], d / 4)
    expected = {"concat": n * d, "crossfade": n * (d - c), "pingpong": max(1, n // 2) * (2 * d)}[mode]
    assert abs(info["duration"] - expected) < 0.5, info


def test_full_session_mock(small_cfg):
    popup = Popup(small_cfg, seed=0)
    shown = {}
    r = popup.run_session(simulate_recording(small_cfg, 0.8, 0.5),
                          on_image=lambda p: shown.setdefault("image", p),
                          on_video=lambda p: shown.setdefault("video", p), log=lambda *_: None)
    assert shown["image"].exists() and shown["video"].exists()
    assert (r.dir / "session.json").exists() and (r.dir / "eeg_raw.npz").exists()
    assert r.fallback_used is None
    assert probe(r.video)["size"] == (160, 256)


def test_fallback_on_provider_error(small_cfg):
    popup = Popup(small_cfg, seed=0)

    def boom(*a, **k):
        raise RuntimeError("api down")

    popup.provider.generate = boom
    r = popup.run_session(simulate_recording(small_cfg, -0.5, 0.5), log=lambda *_: None)
    assert r.fallback_used in ("cache", "kenburns")
    assert r.video.exists()


def test_postprocess_failure_falls_back_to_kenburns(small_cfg, monkeypatch):
    """받은 영상이 깨져 후처리가 실패해도 Ken Burns 로 세션을 끝낸다."""
    import luvfume.pipeline as pipeline

    real, calls = pipeline.postprocess, []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("corrupt video")
        return real(*a, **k)

    monkeypatch.setattr(pipeline, "postprocess", flaky)
    r = Popup(small_cfg, seed=0).run_session(simulate_recording(small_cfg, 0.5, 0.5), log=lambda *_: None)
    assert r.fallback_used == "kenburns" and r.video.exists() and len(calls) == 2
    assert (r.dir / "postprocess_error.txt").exists()


# --------------------------------------------------------------- 개인화 영상 (mindroom)
def test_master_personal(tmp_path, small_cfg):
    import imageio_ffmpeg

    from luvfume.video.postprocess import master_personal

    img = next((tmp_path / "images_dir").rglob("*.jpg"))
    src = kenburns(img, tmp_path / "src.mp4", 2, fps=15, size=(180, 320))
    pp = small_cfg["postprocess"]
    out = master_personal(src, tmp_path / "personal.mp4", (160, 256), pp,
                          repeat=2, fade_in_s=0.5, fade_out_s=0.5, black_gap_s=0.4)
    info = probe(out)
    assert info["size"] == (160, 256)
    assert info["duration"] == pytest.approx(2 * 2.0 + 0.4, abs=0.3)
    gen = imageio_ffmpeg.read_frames(str(out))
    meta = next(gen)
    frames = [np.frombuffer(f, np.uint8).mean() for f in gen]
    fps = meta["fps"]
    assert frames[0] < 0.3 * frames[int(1.0 * fps)]          # 페이드인으로 시작
    assert frames[int(2.2 * fps)] < 5                          # 회차 사이 검정
    assert frames[int(3.2 * fps)] > 5 * max(frames[int(2.2 * fps)], 1)   # 두 번째 회차


# --------------------------------------------------------------- provider 공통 규칙
def _http_error(code):
    import httpx

    req = httpx.Request("GET", "https://example.invalid/x")
    return httpx.HTTPStatusError(f"{code}", request=req, response=httpx.Response(code, request=req))


def _fake_provider(polls, download_errors=(), **kw):
    from luvfume.video.base import VideoJob, VideoProvider

    class Fake(VideoProvider):
        name = "fake"

        def __init__(self):
            super().__init__(timeout_s=kw.get("timeout_s", 5), poll_interval_s=0.01)
            self.RETRY_DELAY_S = 0.0
            self.cancelled, self.polls, self.downloads = [], list(polls), list(download_errors)

        def submit(self, req):
            return VideoJob("j1", "queued", raw={"cancel_url": "c"})

        def poll(self, job):
            item = self.polls.pop(0) if self.polls else "running"
            if isinstance(item, Exception):
                raise item
            return VideoJob("j1", item, video_url="u" if item == "succeeded" else None, raw=job.raw)

        def download(self, job, dest):
            if self.downloads:
                raise self.downloads.pop(0)
            dest.write_bytes(b"x")
            return dest

        def cancel(self, job):
            self.cancelled.append(job.job_id)

    return Fake()


def _req(tmp_path):
    from luvfume.video import VideoRequest

    return VideoRequest(tmp_path / "i.jpg", "p")


def test_poll_retries_transient_errors(tmp_path):
    import httpx

    p = _fake_provider([httpx.ConnectError("x"), _http_error(503), httpx.ReadTimeout("t"), "succeeded"])
    assert p.generate(_req(tmp_path), tmp_path / "o.mp4").exists()
    assert p.cancelled == []


def test_poll_gives_up_after_three_retries(tmp_path):
    p = _fake_provider([_http_error(502)] * 4)
    with pytest.raises(Exception, match="502"):
        p.generate(_req(tmp_path), tmp_path / "o.mp4")
    assert p.cancelled == ["j1"]


def test_poll_4xx_fails_immediately(tmp_path):
    p = _fake_provider([_http_error(404), "succeeded"])
    with pytest.raises(Exception, match="404"):
        p.generate(_req(tmp_path), tmp_path / "o.mp4")
    assert p.cancelled == ["j1"] and p.polls == ["succeeded"]


def test_should_stop_and_timeout_cancel(tmp_path):
    p = _fake_provider(["running"] * 1000)
    with pytest.raises(RuntimeError, match="stopped"):
        p.generate(_req(tmp_path), tmp_path / "o.mp4", should_stop=lambda: True)
    assert p.cancelled == ["j1"]
    p = _fake_provider(["running"] * 1000, timeout_s=0.1)
    with pytest.raises(TimeoutError):
        p.generate(_req(tmp_path), tmp_path / "o.mp4")
    assert p.cancelled == ["j1"]


def test_download_retried_twice(tmp_path):
    import httpx

    p = _fake_provider(["succeeded"], download_errors=[httpx.ConnectError("a"), httpx.ConnectError("b")])
    assert p.generate(_req(tmp_path), tmp_path / "o.mp4").exists()
    p = _fake_provider(["succeeded"], download_errors=[httpx.ConnectError("a")] * 3)
    with pytest.raises(httpx.ConnectError):
        p.generate(_req(tmp_path), tmp_path / "o.mp4")


# --------------------------------------------------------------- Higgsfield (네트워크 없음: http 를 가짜로)
class _FakeHttp:
    """post_status: 숫자면 그 상태 코드 응답, 예외 인스턴스면 그 예외를 낸다."""

    def __init__(self, get_json=None, fail_post=False, post_status=200, post_json=None):
        self.posts, self.get_json, self.fail_post = [], get_json or {}, fail_post
        self.post_status, self.post_json, self.timeouts = post_status, post_json or {}, []

    def post(self, url, **kw):
        import httpx

        self.posts.append(url)
        self.timeouts.append(kw.get("timeout"))
        if self.fail_post:
            raise RuntimeError("network down")
        if isinstance(self.post_status, Exception):
            raise self.post_status
        req = httpx.Request("POST", url)
        return httpx.Response(self.post_status, request=req, json=self.post_json)

    def get(self, url, **kw):
        get_json = self.get_json

        class R:
            def raise_for_status(self):
                pass

            def json(self):
                return dict(get_json)

        return R()


@pytest.fixture
def higgs(monkeypatch, tmp_path):
    from luvfume.video.higgsfield import HiggsfieldProvider

    monkeypatch.setenv("HF_API_KEY_ID", "test-id")
    monkeypatch.setenv("HF_API_KEY_SECRET", "test-secret")
    forgotten = []

    def resolver(p):
        return f"https://cdn.invalid/{p.name}"

    resolver.forget = forgotten.append
    cfg = load_config()
    prov = HiggsfieldProvider(cfg["video"]["higgsfield"], resolver)
    prov.forgotten = forgotten
    return prov


def test_default_model_is_kling_flash():
    assert load_config()["video"]["higgsfield"]["model"] == "kling-video/v4.0-flash/image-to-video"


def test_higgsfield_body_cancel_forget(higgs, tmp_path):
    from luvfume.video.base import VideoJob

    body = higgs.build_body(_req(tmp_path))
    assert body["generate_audio"] is False
    higgs.http = _FakeHttp(get_json={"status": "in_progress"})
    job = VideoJob("r1", "queued", raw={"status_url": "https://s.invalid/st", "cancel_url": "https://s.invalid/cancel"})
    polled = higgs.poll(job)
    assert polled.raw["cancel_url"] == "https://s.invalid/cancel"      # 상태 응답에 없어도 유지
    higgs.cancel(polled)
    assert higgs.http.posts == ["https://s.invalid/cancel"]
    higgs.http = _FakeHttp(fail_post=True)
    with pytest.raises(RuntimeError):                                   # 실패가 보여야 generate 가 busy_until 을 둔다
        higgs.cancel(polled)
    higgs.http = _FakeHttp(post_status=500)
    with pytest.raises(Exception, match="500"):                         # 2xx 아님 -> 예외
        higgs.cancel(polled)
    with pytest.raises(RuntimeError):                                   # cancel_url 없음 -> 취소 불가
        higgs.cancel(VideoJob("r2", "queued", raw={}))
    higgs.forget_image(tmp_path / "i.jpg")
    assert higgs.forgotten == [tmp_path / "i.jpg"]


def test_upload_cache_forget_and_resolver_hook(tmp_path):
    from luvfume.video.factory import make_image_url_resolver
    from luvfume.video.upload import UploadCache

    img = tmp_path / "a.jpg"
    img.write_bytes(b"jpg")
    cache = UploadCache(tmp_path / "cache" / "uploaded_urls.json")
    cache.put(img, "https://cdn.invalid/a.jpg")
    assert cache.get(img)
    UploadCache(cache.path).forget(img)
    assert UploadCache(cache.path).get(img) is None                   # 파일에서도 지워짐

    cfg = load_config(overrides={"paths": {"images_dir": str(tmp_path), "cache_dir": str(tmp_path / "cache")},
                                 "video": {"image_url_base": ""}})
    cache.put(img, "https://cdn.invalid/a.jpg")
    resolve = make_image_url_resolver(cfg)
    resolve.forget(img)                                                 # 새 프로세스여도 캐시 파일에서 지운다
    assert UploadCache(cache.path).get(img) is None
    based = make_image_url_resolver(load_config(overrides={"video": {"image_url_base": "https://cdn.invalid"}}))
    based.forget(img)                                                   # 공개 URL 방식은 캐시가 없어 no-op


# --------------------------------------------------------------- 마감·다운로드·busy_until
class _Stream:
    """httpx.stream 대역: delay 마다 b"x"*10 을 n 번 (None 이면 끝없이) 흘려보낸다."""

    def __init__(self, n=None, delay=0.02):
        self.n, self.delay = n, delay

    def __call__(self, method, url, **kw):
        self.timeout = kw.get("timeout")
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        pass

    def iter_bytes(self, *a):
        import time

        k = 0
        while self.n is None or k < self.n:
            time.sleep(self.delay)
            k += 1
            yield b"x" * 10


def _base_dl_provider(timeout_s=5.0, grace=60.0, submit_error=None):
    """download 를 덮어쓰지 않는 provider (base.download 사용)."""
    from luvfume.video.base import VideoJob, VideoProvider

    class P(VideoProvider):
        name = "p"
        DOWNLOAD_GRACE_S = grace
        RETRY_DELAY_S = 0.01

        def submit(self, req):
            if submit_error is not None:
                raise submit_error
            return VideoJob("j", "succeeded", video_url="https://v.invalid/v.mp4", raw={})

        def poll(self, job):
            return job

    return P(timeout_s=timeout_s, poll_interval_s=0.01)


def test_poll_timeouts_end_by_deadline(tmp_path):
    import time

    import httpx

    from luvfume.video.base import VideoJob, VideoProvider

    class Slow(VideoProvider):
        name = "slow"
        POLL_RETRIES = 100                     # 재시도 횟수가 아니라 마감이 끝을 정해야 한다
        RETRY_DELAY_S = 0.05
        HTTP_TIMEOUT_FLOOR_S = 0.05

        def __init__(self):
            super().__init__(timeout_s=0.5, poll_interval_s=0.01)
            self.http_timeouts, self.cancelled = [], []

        def submit(self, req):
            return VideoJob("j", "queued", raw={})

        def poll(self, job):
            t = self._http_timeout(10)          # 실제 provider 처럼 남은 시간으로 깎인 http 타임아웃
            self.http_timeouts.append(t)
            time.sleep(t)
            raise httpx.ReadTimeout("slow")

        def cancel(self, job):
            self.cancelled.append(job.job_id)

    p = Slow()
    t0 = time.perf_counter()
    with pytest.raises(TimeoutError):
        p.generate(_req(tmp_path), tmp_path / "o.mp4")
    assert time.perf_counter() - t0 < 0.5 + 0.3
    assert max(p.http_timeouts) <= 0.5 and p.cancelled == ["j"]
    assert p.busy_until == 0.0                 # 취소가 확인됐다


def test_trickling_download_aborted_without_partial(tmp_path, monkeypatch):
    import time

    import httpx

    monkeypatch.setattr(httpx, "stream", _Stream(n=None, delay=0.02))
    p = _base_dl_provider(timeout_s=0.3, grace=0.3)
    dest = tmp_path / "o.mp4"
    t0 = time.perf_counter()
    with pytest.raises(TimeoutError):
        p.generate(_req(tmp_path), dest)
    assert time.perf_counter() - t0 < 0.6 + 0.4               # 마감 0.3 s + 다운로드 여유 0.3 s
    assert not dest.exists() and not (tmp_path / "o.mp4.part").exists()


def test_should_stop_during_download(tmp_path, monkeypatch):
    import time

    import httpx

    monkeypatch.setattr(httpx, "stream", _Stream(n=None, delay=0.02))
    p = _base_dl_provider(timeout_s=30)
    dest = tmp_path / "o.mp4"
    t_stop = time.perf_counter() + 0.2
    t0 = time.perf_counter()
    with pytest.raises(RuntimeError, match="stopped"):
        p.generate(_req(tmp_path), dest, should_stop=lambda: time.perf_counter() > t_stop)
    assert time.perf_counter() - t0 < 1.0
    assert not dest.exists() and not (tmp_path / "o.mp4.part").exists()


def test_base_download_ok_and_timeout_capped(tmp_path, monkeypatch):
    import httpx

    s = _Stream(n=3, delay=0.0)
    monkeypatch.setattr(httpx, "stream", s)
    p = _base_dl_provider(timeout_s=5.0, grace=2.0)
    dest = tmp_path / "sub" / "o.mp4"
    assert p.generate(_req(tmp_path), dest) == dest
    assert dest.read_bytes() == b"x" * 30 and not (tmp_path / "sub" / "o.mp4.part").exists()
    assert s.timeout <= 7.0                                    # 120 s 가 아니라 남은 시간 (5 + 여유 2)
    assert p.busy_until == 0.0


def test_busy_until_submit_timeout(tmp_path):
    import time

    import httpx

    p = _base_dl_provider(timeout_s=300, submit_error=httpx.ReadTimeout("no response"))
    with pytest.raises(httpx.ReadTimeout):
        p.generate(_req(tmp_path), tmp_path / "o.mp4")
    assert p.busy_until == pytest.approx(time.time() + 300, abs=5)   # 작업이 만들어졌을 수 있다
    p = _base_dl_provider(timeout_s=300, submit_error=_http_error(400))
    with pytest.raises(httpx.HTTPStatusError):
        p.generate(_req(tmp_path), tmp_path / "o.mp4")
    assert p.busy_until == 0.0                                       # 4xx 는 작업이 안 만들어졌다


def test_busy_until_cancel_failure_and_clear(tmp_path):
    import time

    p = _fake_provider(["running"] * 1000, timeout_s=0.1)

    def bad_cancel(job):
        raise RuntimeError("cancel failed")

    p.cancel = bad_cancel
    with pytest.raises(TimeoutError):                                # 원래 예외는 그대로
        p.generate(_req(tmp_path), tmp_path / "o.mp4")
    assert p.busy_until > time.time() + 0.05
    p.polls, p.cancel = ["succeeded"], lambda job: None
    assert p.generate(_req(tmp_path), tmp_path / "o.mp4").exists()   # 깨끗한 성공 -> 지움
    assert p.busy_until == 0.0


def test_busy_until_provider_without_cancel(tmp_path):
    import time

    from luvfume.video.base import VideoJob, VideoProvider

    class NoCancel(VideoProvider):
        name = "nc"

        def submit(self, req):
            return VideoJob("j", "queued")

        def poll(self, job):
            return job

    p = NoCancel(timeout_s=0.1, poll_interval_s=0.01)
    with pytest.raises(TimeoutError):
        p.generate(_req(tmp_path), tmp_path / "o.mp4")
    assert p.busy_until > time.time()                                # 취소 수단이 없으니 남았다고 본다


def test_higgsfield_generate_busy_until(higgs, tmp_path):
    import time

    import httpx

    higgs.timeout_s, higgs.poll_interval_s = 0.2, 0.01
    higgs.http = _FakeHttp(get_json={"status": "in_progress"}, post_status=httpx.ConnectTimeout("submit lost"))
    with pytest.raises(httpx.ConnectTimeout):
        higgs.generate(_req(tmp_path), tmp_path / "o.mp4")
    assert higgs.busy_until > time.time()                            # submit 응답 없음
    assert all(t is not None and t <= 1.0 for t in higgs.http.timeouts)   # 남은 시간으로 깎인 타임아웃

    class Http(_FakeHttp):
        def post(self, url, **kw):
            if url.endswith("/cancel"):
                return super().post(url, **kw)
            self.posts.append(url)
            req = httpx.Request("POST", url)
            return httpx.Response(200, request=req, json={"request_id": "r1", "status": "queued",
                                                          "status_url": "https://s.invalid/st",
                                                          "cancel_url": "https://s.invalid/cancel"})

    higgs.http = Http(get_json={"status": "in_progress"}, post_status=500)
    with pytest.raises(TimeoutError):
        higgs.generate(_req(tmp_path), tmp_path / "o.mp4")
    assert higgs.http.posts[-1] == "https://s.invalid/cancel" and higgs.busy_until > time.time()   # 취소 500
    higgs.http = Http(get_json={"status": "in_progress"}, post_status=200)
    with pytest.raises(TimeoutError):
        higgs.generate(_req(tmp_path), tmp_path / "o.mp4")
    assert higgs.busy_until == 0.0                                   # 취소 확인 -> 지움
