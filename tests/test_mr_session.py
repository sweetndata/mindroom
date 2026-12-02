"""mindroom 세션 흐름: 실제 서버(TestClient, lifespan 포함) + 시간 압축 설정 + 작은 임시 자산.

LED 는 가짜 웹소켓 클라이언트(FakeLed) 또는 클라이언트 없음(서버 타이머).
수용 기준(10장): 2, 4a~4e, 5, 10, 11, 12, 14, 15 와 7.3 의 추가 항목(완료 타임아웃, idle_reset, 허브 재시작, 예외 내성).
"""
import asyncio
import base64
import io
import json
import threading
import time
from pathlib import Path

import anyio
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

import mindroom.session as S
from luvfume.config import _deep_merge
from luvfume.video.ffmpeg import probe
from mindroom.app import create_app
from mindroom.demo import make_demo_assets
from mindroom.settings import load_settings

DEMO = {"ad_s": 1, "intro_s": 1, "loading_s": 1, "fallback_s": 2, "fallback_per_world": 2, "images_per_cell": 2,
        "fps": 4, "video_size": [64, 96], "image_size": [54, 96]}
NAME = "홍길동테스트"
WORLD = "eau_swamp"


# ---------------------------------------------------------------- 공통 도우미
def make_cfg(work: Path, assets: Path, extra: dict | None = None) -> dict:
    over = {
        "paths": {"sessions_dir": str(work / "sessions"), "cache_dir": str(work / "cache"),
                  "outputs_dir": str(work / "outputs")},
        "video": {"duration_s": 2, "resolution": "240p"},
        "postprocess": {"fps": 10},
        "mindroom": {
            "storage": {"data_dir": str(work / "data"), "backend": "files"},
            "media": {"root": str(assets / "media"), "max_loading_wait_s": 3, "end_hold_s": 0.3},
            "assets": {"images_dir": str(assets / "images")},
            "eeg": {"baseline_discard_s": 0.2, "baseline_min_s": 0.5, "stimulus_skip_s": 0.2, "measure_s": 0.6,
                    "analysis_pad_s": 0.1, "window": {"length_s": 0.4, "hop_s": 0.1, "min_windows": 3},
                    "wear_override_after_s": 0.5},
            "generation": {"sim_delay_s": 0.2, "lock_wait_s": 3},
            "session": {"finish_timeout_s": 1, "idle_reset_s": 900},
            "demo": DEMO,
        },
    }
    return load_settings("sim", overrides=_deep_merge(over, extra or {}))


def signature() -> str:
    img = Image.new("RGBA", (240, 90), (0, 0, 0, 0))
    ImageDraw.Draw(img).line((10, 50, 230, 40), fill=(10, 10, 10, 255), width=6)
    b = io.BytesIO()
    img.save(b, "PNG")
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


def wait_for(pred, timeout: float, step: float = 0.05, what: str = ""):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v:
            return v
        time.sleep(step)
    raise AssertionError(f"시간 초과: {what}")


def snap(c) -> dict:
    return c.get("/api/session").json()


def _recv(ws, timeout: float):
    """TestClient 웹소켓에서 timeout 까지 한 메시지 (없으면 None)."""
    async def r():
        with anyio.move_on_after(timeout):
            return await ws._send_rx.receive()
        return None
    return ws.portal.call(r)


class WsCollector(threading.Thread):
    """한 채널의 메시지를 (시각, 메시지) 로 모은다. on_msg(ws, msg) 로 응답할 수 있다."""

    def __init__(self, client, path: str, on_msg=None, on_open=None):
        super().__init__(daemon=True)
        self.client, self.path, self.on_msg, self.on_open = client, path, on_msg, on_open
        self.msgs: list[tuple[float, dict]] = []
        self.stop_evt = threading.Event()
        self.ready = threading.Event()
        self.error = None

    def run(self):
        try:
            with self.client.websocket_connect(self.path) as ws:
                self.ws = ws
                if self.on_open:
                    self.on_open(ws)
                self.ready.set()
                while not self.stop_evt.is_set():
                    m = _recv(ws, 0.1)
                    if m is None:
                        self.tick(ws)
                        continue
                    if m.get("type") == "websocket.close":
                        break
                    msg = json.loads(m["text"])
                    self.msgs.append((time.time(), msg))
                    if self.on_msg:
                        self.on_msg(ws, msg)
                    self.tick(ws)
        except Exception as e:  # noqa: BLE001
            self.error = e
            self.ready.set()

    def tick(self, ws):
        pass

    def stop(self):
        self.stop_evt.set()
        self.join(timeout=5)


class FakeLed(WsCollector):
    """LED 화면 흉내: play 를 받으면 started, (반복·검정·end 가 아니면) ended_after[kind] 초 뒤 ended."""

    def __init__(self, client, ended_after: dict | None = None, path: str = "/ws/led"):
        super().__init__(client, path, on_msg=self._on, on_open=lambda ws: ws.send_json({"type": "hello"}))
        self.ended_after = ended_after or {}
        self.pending: list[tuple[float, int]] = []
        self.cur_seq = None

    def _on(self, ws, msg):
        if msg.get("type") != "play":
            return
        item = msg["item"]
        self.cur_seq = msg["seq"]
        ws.send_json({"type": "started", "seq": msg["seq"]})
        if item["loop"] or item["kind"] in ("black", "end") or not item["url"]:
            return
        self.pending.append((time.time() + float(self.ended_after.get(item["kind"], 0.0)), msg["seq"]))

    def tick(self, ws):
        now = time.time()
        due = [p for p in self.pending if p[0] <= now]
        self.pending = [p for p in self.pending if p[0] > now]
        for _, seq in due:
            if seq == self.cur_seq:
                ws.send_json({"type": "ended", "seq": seq})

    def plays(self) -> list[dict]:
        return [m for _, m in self.msgs if m.get("type") == "play"]


def to_ready(c, product: str = WORLD, name: str = NAME, drop: bool = False, wait_generated: bool = True) -> dict:
    s = c.post("/api/session/start").json()
    assert s["state"] == "wearing", s
    if drop:
        assert c.post("/api/dev/sim", json={"eeg_drop": True}).json() == {"ok": True}
    wait_for(lambda: snap(c)["eeg"]["ok"], 15, what="신호 good")
    r = c.post("/api/session/wear-confirm", json={"override": False})
    assert r.status_code == 200, r.json()
    r = c.post("/api/session/consent", json={"agreed": ["privacy", "eeg"], "signature_png": signature()})
    assert r.status_code == 200, r.json()
    assert c.post("/api/session/name", json={"name": name}).json()["state"] == "product"
    s = c.post("/api/session/product", json={"product_id": product}).json()
    assert s["state"] == "measuring" and s["phase"] == "waiting_baseline"
    if wait_generated:
        return wait_for(lambda: (x := snap(c))["state"] == "ready" and x["phase"] != "generating" and x, 60,
                        what="ready(생성 완료)")
    return wait_for(lambda: (x := snap(c))["state"] == "ready" and x, 60, what="ready")


def play_to_idle(c, finish: bool = True, timeout: float = 60) -> dict:
    assert c.post("/api/session/play").json()["state"] == "ad"
    s = wait_for(lambda: (x := snap(c))["state"] in ("finishing", "idle") and x, timeout, what="finishing")
    if finish and s["state"] == "finishing":
        r = c.post("/api/session/finish")
        assert r.status_code in (200, 409)
    wait_for(lambda: snap(c)["state"] == "idle", 15, what="idle")
    return s


def sid_files(data: Path, sid: str) -> list[Path]:
    return [p for p in data.rglob("*") if sid in p.as_posix()]


@pytest.fixture(scope="module")
def assets(tmp_path_factory):
    root = tmp_path_factory.mktemp("mr_session_assets")
    make_demo_assets(make_cfg(root / "w", root))
    return root


@pytest.fixture
def client_factory(tmp_path, assets):
    clients = []

    def make(extra: dict | None = None):
        cfg = make_cfg(tmp_path, assets, extra)
        c = TestClient(create_app(cfg))
        c.__enter__()
        clients.append(c)
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)


# ---------------------------------------------------------------- 시험
def test_e2e_full_session(tmp_path, client_factory):
    """수용 기준 2·10·11·12·14 + 비주얼라이저 10 Hz(분석·굽기·인쇄 중에도) + 운영 웹소켓."""
    c = client_factory()
    led = FakeLed(c, ended_after={"ad": 2.6})
    vis = WsCollector(c, "/ws/visualizer")
    op = WsCollector(c, "/ws/operator")
    for w in (led, vis, op):
        w.start()
        assert w.ready.wait(5) and w.error is None
    try:
        t_start = time.time()
        s = to_ready(c)
        sid = s["session_id"]
        assert s["emotion"]["quadrant"] in ("flutter", "comfort", "clarity", "calm")
        assert s["emotion"]["source"] in ("eeg", "fair_fallback") and s["name"] == NAME
        assert s["generation"]["status"] in ("ready", "fallback")
        assert c.post("/api/session/play").json()["state"] == "ad"
        wait_for(lambda: snap(c)["state"] == "personal", 30, what="personal")
        t_personal = time.time()
        p = wait_for(lambda: (x := snap(c)["print"])["status"] in ("sim_saved", "done") and x, 5, what="자동 인쇄")
        assert time.time() - t_personal < 5                                       # 수용 기준 11
        assert p["preview_url"] == f"/media/private/{sid}/card.png"
        assert c.get(p["preview_url"]).status_code == 200
        wait_for(lambda: snap(c)["state"] == "finishing", 30, what="finishing")
        fin = snap(c)
        assert fin["countdown"]["label"] == "finish" and fin["step"] == 7
        assert c.post("/api/session/finish").json()["state"] == "idle"
        t_end = time.time()
        wait_for(lambda: any(m["item"]["kind"] == "idle" and m["seq"] > 1 for m in led.plays()), 5, what="LED idle")
    finally:
        for w in (led, vis, op):
            w.stop()

    # 12: LED 순서 = ad → intro(fade_out 1.5) → [loading] → personal → end → idle
    kinds = [m["item"]["kind"] for m in led.plays()]
    order = kinds[kinds.index("ad"):]
    assert order[0] == "ad" and order[1] == "intro"
    rest = order[2:]
    if rest[0] == "loading":
        rest = rest[1:]
    assert rest[:3] == ["personal", "end", "idle"], kinds
    intro = next(m for m in led.plays() if m["item"]["kind"] == "intro")
    assert intro["item"]["fade_out_s"] == 1.5 and intro["item"]["url"] == "/media/shared/intro.mp4"
    pers = next(m for m in led.plays() if m["item"]["kind"] == "personal")
    assert pers["item"]["url"] == f"/media/session/{sid}/personal.mp4" and pers["item"]["loop"] is False
    seqs = [m["seq"] for m in led.plays()]
    assert seqs == sorted(seqs)

    r = c.get(pers["item"]["url"])
    assert r.status_code == 200
    mp4 = tmp_path / "dl_personal.mp4"
    mp4.write_bytes(r.content)
    info = probe(mp4)
    assert info["size"] == (640, 1024) and abs(info["duration"] - 4.4) <= 0.3

    # 10: 광고 반응
    data = tmp_path / "data"
    rec = json.loads((data / "sessions" / sid / "session.json").read_text(encoding="utf-8"))
    ad = rec["ad_response"]
    assert ad["duration_s"] > 0 and set(ad["mean"]) == {"focus", "arousal", "relax", "valence", "drowsy", "interest"}
    assert isinstance(ad["per_second"], list) and len(ad["per_second"]) >= 1
    assert rec["ended_at"] and rec["aborted"] is False and rec["print"]["status"] == "sim_saved"
    assert rec["selection"]["image_id"] and rec["selection"]["prompt"] and rec["generation"]["source"] in ("generated", "fallback")
    assert rec["consent"]["agreed"] == ["privacy", "eeg"] and rec["emotion"]["quadrant"]
    assert (data / "sessions" / sid / "eeg_raw.npz").is_file()

    # 14: 이름·서명은 private 에만
    for f in (data / "sessions" / sid).rglob("*"):
        if f.suffix in (".json", ".txt", ".csv"):
            assert NAME not in f.read_text(encoding="utf-8")
    person = json.loads((data / "private" / sid / "person.json").read_text(encoding="utf-8"))
    assert person["name"] == NAME and person["consent_version"]
    assert (data / "private" / sid / "signature.png").is_file() and (data / "private" / sid / "card.png").is_file()
    assert not (data / "sessions" / sid / "signature.png").exists()

    # 비주얼라이저: 세션 내내 10 Hz 프레임 (분석·굽기·인쇄 중에도)
    frames = [(t, m) for t, m in vis.msgs if m["type"] == "frame" and t_start <= t <= t_end]
    rate = len(frames) / (t_end - t_start)
    gaps = [b[0] - a[0] for a, b in zip(frames, frames[1:])]
    assert rate >= 8.0, rate
    assert max(gaps) < 0.6, max(gaps)
    f = frames[-1][1]
    assert set(f["metrics"]) == {"focus", "arousal", "relax", "valence", "drowsy", "interest"}
    assert all(0 <= v <= 100 for _, m in frames for v in m["metrics"].values())
    assert set(f["wave"]["channels"]) == {"TP9", "AF7", "AF8", "TP10"} and f["origin"] == "sim"
    assert abs(sum(f["bands"].values()) - 1.0) < 0.01
    vstates = [m["data"] for _, m in vis.msgs if m["type"] == "state"]
    assert any(d["state"] == "measuring" and d["name"] == NAME for d in vstates)
    assert all(d["name"] is None for d in vstates if d["state"] in ("idle", "wearing", "consent", "name", "product"))
    assert all(set(d["eeg"]) == {"origin", "ok"} for d in vstates)

    # 운영 웹소켓: 연결 즉시 + 1 Hz 스냅샷
    ops = [m for _, m in op.msgs if m["type"] == "state"]
    assert len(ops) >= (t_end - t_start) * 0.8
    assert {"session_id", "state", "phase", "devices", "warnings"} <= set(ops[-1]["data"])


def test_no_led_client_timers_and_finish_timeout(tmp_path, client_factory):
    """수용 기준 4c: LED 화면 없이 서버 타이머로 완주. 추가: finish_timeout_s 경과 → idle."""
    c = client_factory()
    s = to_ready(c)
    sid = s["session_id"]
    assert snap(c)["devices"]["led_clients"] == 0
    assert c.post("/api/session/play").json()["state"] == "ad"
    seen = []
    t0 = time.time()
    while time.time() - t0 < 40:
        x = snap(c)
        if not seen or seen[-1] != x["state"]:
            seen.append(x["state"])
        if x["state"] == "idle":
            break
        time.sleep(0.05)
    assert seen[-1] == "idle", seen                                  # finish 를 누르지 않아도 1 s 뒤 idle
    assert [s for s in seen if s != "loading"] == ["ad", "intro", "personal", "finishing", "idle"], seen
    rec = json.loads((tmp_path / "data" / "sessions" / sid / "session.json").read_text(encoding="utf-8"))
    assert rec["ended_at"] and not rec["aborted"]


def test_eeg_drop_completes_with_sim_fallback(tmp_path, client_factory):
    """수용 기준 4a."""
    c = client_factory()
    led = FakeLed(c)
    led.start()
    try:
        s = to_ready(c, drop=True)
        assert s["eeg"]["origin"] == "sim_fallback" and s["eeg"]["fallback_reason"] == "injected"
        assert s["emotion"]["source"] == "fair_fallback" and s["emotion"]["confidence"] == "low"
        sid = s["session_id"]
        play_to_idle(c)
    finally:
        led.stop()
    rec = json.loads((tmp_path / "data" / "sessions" / sid / "session.json").read_text(encoding="utf-8"))
    assert rec["eeg"]["origin"] == "sim_fallback" and rec["emotion"]["source"] == "fair_fallback"
    assert rec["ended_at"] and not rec["aborted"]


def test_gen_fail_completes_with_least_used_fallback(tmp_path, client_factory):
    """수용 기준 4b."""
    c = client_factory()
    led = FakeLed(c)
    led.start()
    try:
        assert c.post("/api/dev/sim", json={"gen_fail": True}).json() == {"ok": True}
        sids = []
        for _ in range(2):
            s = to_ready(c)
            assert s["generation"]["status"] == "fallback" and s["phase"] == "fallback"
            assert s["generation"]["message"] == "준비된 영상 사용"
            sids.append(s["session_id"])
            play_to_idle(c)
        c.post("/api/dev/sim", json={"gen_fail": False})
    finally:
        led.stop()
    files = []
    for sid in sids:
        rec = json.loads((tmp_path / "data" / "sessions" / sid / "session.json").read_text(encoding="utf-8"))
        assert rec["generation"]["source"] == "fallback" and rec["generation"]["reason"] == "injected"
        files.append(rec["generation"]["fallback_file"])
    assert files[0] != files[1] and all(f.startswith(f"fallback/{WORLD}/") for f in files)   # 덜 쓰인 것 → 번갈아
    usage = c.get("/api/stats").json()["usage"]
    assert sorted(usage["fallback"].values()) == [1, 1]


def test_printer_failure_then_reprint(tmp_path, client_factory, monkeypatch):
    """수용 기준 4d: 프린터 예외 → 완주 + print.status=failed, 다시 인쇄."""
    c = client_factory()
    printer = c.app.state.printer
    calls = []

    def broken(path):
        calls.append(path)
        raise RuntimeError("용지가 없습니다")

    monkeypatch.setattr(printer, "print_image", broken)
    led = FakeLed(c, ended_after={"personal": 3.0})
    led.start()
    try:
        to_ready(c)
        assert c.post("/api/print/reprint").status_code == 409                 # 카드가 아직 없다
        assert c.post("/api/session/play").status_code == 200
        p = wait_for(lambda: (x := snap(c)["print"])["status"] == "failed" and x, 20, what="인쇄 실패")
        assert "용지" in p["message"] and calls
        assert any("인쇄 실패" in w for w in snap(c)["warnings"])
        monkeypatch.undo()
        r = c.post("/api/print/reprint")
        assert r.status_code == 200 and r.json()["print"]["status"] == "printing"
        wait_for(lambda: snap(c)["print"]["status"] == "sim_saved", 10, what="다시 인쇄")
        wait_for(lambda: snap(c)["state"] in ("finishing", "idle"), 30, what="finishing")
        c.post("/api/session/finish")
        wait_for(lambda: snap(c)["state"] == "idle", 10)
    finally:
        led.stop()


def test_cancel_before_ready_writes_nothing(tmp_path, client_factory):
    """수용 기준 5: ready 전 취소 → 그 세션의 파일이 하나도 없다 (모든 단계에서)."""
    c = client_factory()
    data = tmp_path / "data"
    sids = []
    for stop_at in ("wearing", "consent", "name", "product", "measuring"):
        s = c.post("/api/session/start").json()
        sids.append(s["session_id"])
        if stop_at != "wearing":
            wait_for(lambda: snap(c)["eeg"]["ok"], 15)
            c.post("/api/session/wear-confirm", json={})
        if stop_at in ("name", "product", "measuring"):
            c.post("/api/session/consent", json={"agreed": ["privacy", "eeg"], "signature_png": signature()})
        if stop_at in ("product", "measuring"):
            c.post("/api/session/name", json={"name": NAME})
        if stop_at == "measuring":
            c.post("/api/session/product", json={"product_id": WORLD})
            wait_for(lambda: snap(c)["phase"] in ("sniffing", "analyzing"), 15)
        assert snap(c)["state"] == stop_at
        t0 = time.time()
        r = c.post("/api/session/cancel").json()
        assert r["state"] == "idle" and r["session_id"] is None and time.time() - t0 < 2

    # ready 직전(분석 마지막 단계)에 확실히 끼어드는 취소: 분석이 끝나는 바로 그 순간 취소가 먼저 처리된다
    ctl = c.app.state.controller
    orig_seg = S.segment_report

    def seg_then_cancel(*a, **k):
        out = orig_seg(*a, **k)
        asyncio.run_coroutine_threadsafe(ctl.cancel(), ctl.bus._loop).result(10)
        return out

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(S, "segment_report", seg_then_cancel)
        s = c.post("/api/session/start").json()
        sids.append(s["session_id"])
        wait_for(lambda: snap(c)["eeg"]["ok"], 15)
        c.post("/api/session/wear-confirm", json={})
        c.post("/api/session/consent", json={"agreed": ["privacy", "eeg"], "signature_png": signature()})
        c.post("/api/session/name", json={"name": NAME})
        c.post("/api/session/product", json={"product_id": WORLD})
        wait_for(lambda: snap(c)["state"] == "idle", 20, what="분석 끝 취소")
    time.sleep(0.5)
    for sid in sids:
        assert sid_files(data, sid) == [], sid
    assert snap(c)["state"] == "idle"
    assert c.app.state.usage.count("session", "total") == 0            # 세션 번호도 늘지 않는다


def test_cancel_racing_ready_is_atomic(tmp_path, client_factory, monkeypatch):
    """수용 기준 5 (경계): ready 와 '기록 시작'은 한 번에. 생성 시작 직후 취소가 끼어들면 그 세션은 이미 ready 였어야 한다."""
    c = client_factory()
    ctl, gen = c.app.state.controller, c.app.state.gen
    orig = gen.start
    fired = []

    def start_then_cancel(*a, **k):
        tok = orig(*a, **k)
        fired.append(asyncio.get_running_loop().create_task(ctl.cancel()))
        return tok

    monkeypatch.setattr(gen, "start", start_then_cancel)
    sid = c.post("/api/session/start").json()["session_id"]
    wait_for(lambda: snap(c)["eeg"]["ok"], 15)
    c.post("/api/session/wear-confirm", json={})
    c.post("/api/session/consent", json={"agreed": ["privacy", "eeg"], "signature_png": signature()})
    c.post("/api/session/name", json={"name": NAME})
    c.post("/api/session/product", json={"product_id": WORLD})
    wait_for(lambda: fired and snap(c)["state"] == "idle", 20, what="취소")
    time.sleep(0.5)
    rec = json.loads((tmp_path / "data" / "sessions" / sid / "session.json").read_text(encoding="utf-8"))
    assert rec["aborted"] is True and rec["ended_at"]
    assert "ready" in rec["timeline"], rec["timeline"]          # 기록이 있다면 손님은 ready 에 도달했었다


def test_cancel_after_play_keeps_private_record(tmp_path, client_factory, monkeypatch):
    """앞 흐름(측정 뒤 저장)이 늦게 끝나도, 취소된 세션의 person.json 을 비우거나 다음 손님 이름으로 덮지 않는다."""
    c = client_factory()
    store = c.app.state.store
    orig = store.save_session
    calls = []

    def slow_first(sid, rec):
        calls.append(sid)
        if len(calls) == 1:          # 측정 흐름의 첫 기록 저장만 느리게
            time.sleep(2.5)
        return orig(sid, rec)

    monkeypatch.setattr(store, "save_session", slow_first)
    s = to_ready(c, wait_generated=False)
    sid = s["session_id"]
    pfile = tmp_path / "data" / "private" / sid / "person.json"
    assert c.post("/api/session/play").json()["state"] == "ad"
    assert c.post("/api/session/cancel").json()["state"] == "idle"
    t_cancel = time.time()
    first = json.loads(pfile.read_text(encoding="utf-8"))
    assert first["name"] == NAME and first["consent_version"] and first["agreed"] == ["privacy", "eeg"]

    # 다음 손님이 곧바로 시작해 다른 이름을 넣는다 (앞 세션의 늦은 저장이 아직 진행 중일 때)
    other = "다른손님"
    assert c.post("/api/session/start").json()["state"] == "wearing"
    wait_for(lambda: snap(c)["eeg"]["ok"], 15)
    r = c.post("/api/session/wear-confirm", json={})
    assert r.status_code == 200, r.json()
    r = c.post("/api/session/consent", json={"agreed": ["privacy", "eeg"], "signature_png": signature()})
    assert r.status_code == 200, r.json()
    assert c.post("/api/session/name", json={"name": other}).json()["state"] == "product"
    time.sleep(max(0.0, 3.0 - (time.time() - t_cancel)) + 0.5)
    assert json.loads(pfile.read_text(encoding="utf-8")) == first
    rec = json.loads((tmp_path / "data" / "sessions" / sid / "session.json").read_text(encoding="utf-8"))
    assert rec["aborted"] is True and rec["ended_at"]
    assert c.post("/api/session/cancel").json()["state"] == "idle"
    time.sleep(0.3)
    assert json.loads(pfile.read_text(encoding="utf-8")) == first


def test_cancel_during_generation_and_playback(tmp_path, client_factory):
    """수용 기준 15: 생성 중·개인화 재생 중 취소 → 2 s 안에 idle, 생성 스레드에 stop, 다음 세션 정상."""
    c = client_factory({"mindroom": {"generation": {"sim_delay_s": 30}}})
    gen = c.app.state.gen
    s = to_ready(c, wait_generated=False)
    assert s["phase"] == "generating" and s["generation"]["status"] == "running"
    sid = s["session_id"]
    tok = wait_for(lambda: c.app.state.controller._token, 5, what="생성 토큰")   # ready 직후 곧바로 생긴다
    t0 = time.time()
    r = c.post("/api/session/cancel").json()
    assert r["state"] == "idle" and time.time() - t0 < 2
    assert gen._jobs[tok].stop.is_set()
    wait_for(lambda: not any(t.name == f"mr-gen-{tok}" and t.is_alive() for t in threading.enumerate()), 2,
             what="생성 스레드 종료")
    rec = json.loads((tmp_path / "data" / "sessions" / sid / "session.json").read_text(encoding="utf-8"))
    assert rec["aborted"] is True and rec["ended_at"]
    assert (tmp_path / "data" / "private" / sid / "person.json").is_file()    # 동의 증빙은 남긴다

    # 개인화 재생 중 취소 (생성을 빨리 끝내도록 sim_delay 를 줄인다)
    gen._g["sim_delay_s"] = 0.2
    led = FakeLed(c, ended_after={"personal": 60})
    led.start()
    try:
        to_ready(c)
        c.post("/api/session/play")
        wait_for(lambda: snap(c)["state"] == "personal", 20, what="personal")
        t0 = time.time()
        assert c.post("/api/session/cancel").json()["state"] == "idle"
        assert time.time() - t0 < 2
        wait_for(lambda: led.plays()[-1]["item"]["kind"] == "idle", 3, what="LED idle")
        # 다음 세션 정상
        to_ready(c)
        play_to_idle(c)
    finally:
        led.stop()


def test_wear_signal_not_ready_then_override(tmp_path, client_factory, monkeypatch):
    c = client_factory()
    hub = c.app.state.hub
    bad = {"ok": False, "channels": {ch: {"status": "flat", "std_uv": 0.1} for ch in hub.channels},
           "origin": "sim", "fallback_reason": None}
    monkeypatch.setattr(hub, "quality", lambda: dict(bad))
    c.post("/api/session/start")
    wait_for(lambda: not snap(c)["eeg"]["ok"], 3)
    r = c.post("/api/session/wear-confirm", json={"override": True})
    assert r.status_code == 409 and r.json()["error"] == "signal_not_ready" and r.json()["state"] == "wearing"
    wait_for(lambda: snap(c)["eeg"]["wear_override_allowed"], 5, what="override 허용")
    assert c.post("/api/session/wear-confirm", json={"override": False}).status_code == 409
    s = c.post("/api/session/wear-confirm", json={"override": True}).json()
    assert s["state"] == "consent" and s["eeg"]["origin"] == "sim_fallback"
    assert s["eeg"]["fallback_reason"] == "wear_override"
    assert c.post("/api/session/cancel").json()["state"] == "idle"


def test_idle_reset(tmp_path, client_factory):
    c = client_factory({"mindroom": {"session": {"idle_reset_s": 1.0}}})
    assert c.post("/api/session/start").json()["state"] == "wearing"
    s = wait_for(lambda: (x := snap(c))["state"] == "idle" and x, 5, what="idle_reset")
    assert any("자동" in w for w in s["warnings"])
    assert c.post("/api/session/start").json()["state"] == "wearing"       # 다음 세션 정상

    # ready 뒤에서 멈춰 있어도: idle 로 돌아가고 aborted 기록이 남는다
    sess = c.app.state.controller._sess
    sess["idle_reset_s"] = 0                                                # ready 까지 가는 동안은 끈다
    c.post("/api/session/cancel")
    s = to_ready(c)
    sid = s["session_id"]
    sess["idle_reset_s"] = 1.0
    s = wait_for(lambda: (x := snap(c))["state"] == "idle" and x, 5, what="ready 뒤 idle_reset")
    assert any("자동" in w for w in s["warnings"])
    time.sleep(0.3)
    rec = json.loads((tmp_path / "data" / "sessions" / sid / "session.json").read_text(encoding="utf-8"))
    assert rec["aborted"] is True and rec["ended_at"] and "ready" in rec["timeline"]
    assert any("idle_reset" in w for w in rec["warnings"])
    assert (tmp_path / "data" / "private" / sid / "person.json").is_file()


def test_loading_then_forced_fallback(tmp_path, client_factory):
    """인트로가 끝나도 영상이 없으면 loading → max_loading_wait_s 뒤 예비 영상으로 → 끝까지."""
    c = client_factory({"mindroom": {"generation": {"sim_delay_s": 120}, "media": {"max_loading_wait_s": 1}}})
    s = to_ready(c, wait_generated=False)
    sid = s["session_id"]
    assert s["generation"]["status"] == "running"
    assert c.post("/api/session/play").json()["state"] == "ad"
    seen, fin = [], None
    t0 = time.time()
    while time.time() - t0 < 60:
        x = snap(c)
        if not seen or seen[-1] != x["state"]:
            seen.append(x["state"])
        if x["state"] == "finishing" and fin is None:
            fin = x
        if x["state"] == "idle":
            break
        time.sleep(0.05)
    assert seen == ["ad", "intro", "loading", "personal", "finishing", "idle"], seen
    assert fin["generation"]["status"] == "fallback" and fin["generation"]["source"] == "fallback"
    rec = json.loads((tmp_path / "data" / "sessions" / sid / "session.json").read_text(encoding="utf-8"))
    assert rec["generation"]["source"] == "fallback" and rec["generation"]["reason"] == "loading_timeout"
    assert rec["generation"]["fallback_file"].startswith(f"fallback/{WORLD}/")
    assert rec["ended_at"] and not rec["aborted"]
    assert c.app.state.gen._fails == 1          # 끝내지 못한 생성은 차단기에 1회로 센다


def test_eeg_degraded_uses_fair_fallback(tmp_path, client_factory, monkeypatch):
    """허브가 degraded(표본 80% 미만)를 알리면: 공평 선택, snapshot.eeg.degraded, 경고는 세션마다 한 번."""
    c = client_factory()
    hub = c.app.state.hub
    assert snap(c)["eeg"]["degraded"] is False
    orig = hub.quality
    monkeypatch.setattr(hub, "quality", lambda: {**orig(), "degraded": True})
    s = to_ready(c)
    sid = s["session_id"]
    assert s["eeg"]["degraded"] is True
    assert s["emotion"]["source"] == "fair_fallback" and s["emotion"]["confidence"] == "low"
    time.sleep(1.2)
    w = [x for x in snap(c)["warnings"] if "80%" in x]
    assert len(w) == 1, snap(c)["warnings"]
    assert c.post("/api/session/cancel").json()["state"] == "idle"
    rec = json.loads((tmp_path / "data" / "sessions" / sid / "session.json").read_text(encoding="utf-8"))
    assert rec["eeg"]["degraded"] is True and rec["emotion"]["source"] == "fair_fallback"


def test_hub_restart_by_tick(tmp_path, client_factory):
    c = client_factory()
    hub = c.app.state.hub
    wait_for(hub.alive, 3)
    hub.stop()
    assert not hub.alive()
    wait_for(hub.alive, 3, what="허브 재시작")
    wait_for(lambda: hub.stats()["samples"] > 0, 3)


def test_unexpected_errors_do_not_kill_server(tmp_path, client_factory, monkeypatch):
    """한 세션의 알 수 없는 예외: warnings 기록, 가능한 다음 단계로, 최악이면 idle."""
    c = client_factory()
    led = FakeLed(c, ended_after={"ad": 2.2})
    led.start()
    try:
        def boom(*a, **k):
            raise RuntimeError("일부러 낸 오류")
        monkeypatch.setattr(S, "extract_features", boom)
        monkeypatch.setattr(S, "segment_report", boom)
        s = to_ready(c)
        assert s["emotion"]["source"] == "fair_fallback"                    # 분석 실패 → 공평 선택
        assert any("감정 분석 실패" in w for w in s["warnings"])
        play_to_idle(c)
        monkeypatch.undo()

        # 재생 흐름 한가운데서 예상 못한 예외 → idle 로 복구
        gen = c.app.state.gen
        to_ready(c)
        monkeypatch.setattr(gen, "result", boom)
        c.post("/api/session/play")
        s = wait_for(lambda: (x := snap(c))["state"] == "idle" and x, 20, what="복구")
        assert any("재생 흐름 오류" in w for w in s["warnings"])
        monkeypatch.undo()
        assert c.get("/api/health").json()["ok"] is True
        to_ready(c)
        play_to_idle(c)
    finally:
        led.stop()


def test_led_hello_resends_same_seq_with_offset(tmp_path, client_factory):
    c = client_factory()
    first = FakeLed(c, ended_after={"ad": 30})
    first.start()
    try:
        to_ready(c)
        c.post("/api/session/play")
        wait_for(lambda: any(m["item"]["kind"] == "ad" for m in first.plays()), 5)
        ad = next(m for m in first.plays() if m["item"]["kind"] == "ad")
        time.sleep(0.6)
        second = FakeLed(c, ended_after={"ad": 30})
        second.start()
        try:
            m = wait_for(lambda: second.plays() and second.plays()[0], 5, what="재전송")
            assert m["seq"] == ad["seq"] and m["item"]["kind"] == "ad"
            assert m["item"]["offset_s"] >= 0.5 and m["item"]["url"] == ad["item"]["url"]
            assert [x["seq"] for x in first.plays()].count(ad["seq"]) == 1   # 첫 화면에는 다시 보내지 않는다
            assert snap(c)["devices"]["led_clients"] == 2
        finally:
            second.stop()
        # ended 는 지금 seq 에 대해서만, 한 번만
        first.ws.send_json({"type": "ended", "seq": ad["seq"] - 1})
        time.sleep(0.3)
        assert snap(c)["state"] == "ad"
        first.ws.send_json({"type": "ended", "seq": ad["seq"]})
        wait_for(lambda: snap(c)["state"] != "ad", 3, what="ended 로 진행")
        c.post("/api/session/cancel")
    finally:
        first.stop()
