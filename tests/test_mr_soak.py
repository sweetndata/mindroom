"""연속 30 세션 (시간 압축 + 즉시 ended 를 보내는 가짜 LED).

수용 기준 9: 예외로 죽지 않음, 스레드 수 일정(±2), RSS 증가 < 80 MB (psutil 필수 — 건너뛰지 않는다).
수용 기준 3(뒷부분): sim_fallback 으로 한 세계관 연속 → 그 세계관의 분면 횟수 차 ≤ 1.
수용 기준 13: 10 세션 연속 (image, prompt, objects) 조합이 전부 다르고, 이미지·프롬프트·오브젝트 사용 횟수 차 ≤ 1.
"""
import base64
import io
import json
import threading
import time
from pathlib import Path

import anyio
import psutil
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from luvfume.config import _deep_merge
from mindroom.assets import QUADRANTS, load_library
from mindroom.app import create_app
from mindroom.demo import make_demo_assets
from mindroom.settings import load_settings

DEMO = {"ad_s": 1, "intro_s": 1, "loading_s": 1, "fallback_s": 2, "fallback_per_world": 2, "images_per_cell": 2,
        "fps": 4, "video_size": [64, 96], "image_size": [54, 96]}
WORLD = "eau_swamp"
N_SESSIONS = 30
RSS_LIMIT_MB = 80
RESULT: dict = {}          # 소크 결과 (rss 바이트 목록, 증가 MB, 걸린 시간)


def make_cfg(work: Path, assets: Path) -> dict:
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
                    "analysis_pad_s": 0.1, "window": {"length_s": 0.4, "hop_s": 0.1, "min_windows": 3}},
            "generation": {"sim_delay_s": 0.2, "lock_wait_s": 3},
            "session": {"finish_timeout_s": 1},
            "demo": DEMO,
        },
    }
    return load_settings("sim", config_path="config/test_soak.yaml", overrides=over)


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


class InstantLed(threading.Thread):
    """play 를 받으면 바로 started + (반복·end 가 아니면) ended."""

    def __init__(self, client):
        super().__init__(daemon=True)
        self.client = client
        self.stop_evt = threading.Event()
        self.ready = threading.Event()
        self.kinds: list[str] = []

    def run(self):
        with self.client.websocket_connect("/ws/led") as ws:
            ws.send_json({"type": "hello"})
            self.ready.set()

            async def recv():
                with anyio.move_on_after(0.1):
                    return await ws._send_rx.receive()
                return None

            while not self.stop_evt.is_set():
                m = ws.portal.call(recv)
                if m is None or m.get("type") != "websocket.send":
                    continue
                msg = json.loads(m["text"])
                if msg.get("type") != "play":
                    continue
                item = msg["item"]
                self.kinds.append(item["kind"])
                ws.send_json({"type": "started", "seq": msg["seq"]})
                if not item["loop"] and item["kind"] not in ("end", "black") and item["url"]:
                    ws.send_json({"type": "ended", "seq": msg["seq"]})

    def stop(self):
        self.stop_evt.set()
        self.join(timeout=5)


def one_session(c) -> str:
    snap = lambda: c.get("/api/session").json()  # noqa: E731
    s = c.post("/api/session/start").json()
    assert s["state"] == "wearing", s
    assert c.post("/api/dev/sim", json={"eeg_drop": True}).json() == {"ok": True}
    wait_for(lambda: snap()["eeg"]["ok"], 15, what="신호")
    # eeg_drop 직후에는 대체 신호로 바뀌며 잠깐 '신호 안 좋음'이 될 수 있다 (시작 직후 스냅샷의 ok 는 앞 세션 값일 수 있음).
    # 직원이 다시 누르듯 200 이 될 때까지 다시 보낸다.
    wait_for(lambda: c.post("/api/session/wear-confirm", json={}).status_code == 200, 15, step=0.2, what="착용 확인")
    assert c.post("/api/session/consent", json={"agreed": ["privacy", "eeg"], "signature_png": signature()}).status_code == 200
    assert c.post("/api/session/name", json={"name": "소크"}).status_code == 200
    assert c.post("/api/session/product", json={"product_id": WORLD}).status_code == 200
    r = wait_for(lambda: (x := snap())["state"] == "ready" and x, 30, what="ready")
    assert r["eeg"]["origin"] == "sim_fallback" and r["emotion"]["source"] == "fair_fallback"
    assert c.post("/api/session/play").status_code == 200
    wait_for(lambda: snap()["state"] in ("finishing", "idle"), 40, what="finishing")
    c.post("/api/session/finish")
    wait_for(lambda: snap()["state"] == "idle", 10, what="idle")
    return s["session_id"]


@pytest.mark.slow
def test_soak_30_sessions(tmp_path_factory):
    root = tmp_path_factory.mktemp("mr_soak")
    cfg = make_cfg(root, root)
    make_demo_assets(cfg)
    assert cfg["mindroom"]["session"]["finish_timeout_s"] == 1            # test_soak.yaml 이 적용됐다
    lib = load_library(cfg)
    proc = psutil.Process()
    with TestClient(create_app(cfg)) as c:
        led = InstantLed(c)
        led.start()
        assert led.ready.wait(5)
        sids, threads, rss = [], [], []
        t0 = time.time()
        try:
            for i in range(N_SESSIONS):
                sids.append(one_session(c))
                time.sleep(0.3)
                threads.append(threading.active_count())
                rss.append(proc.memory_info().rss)
            assert c.get("/api/health").json()["ok"] is True
            stats = c.get("/api/stats").json()
            final = c.get("/api/session").json()
        finally:
            led.stop()
        elapsed = time.time() - t0

    growth_mb = (rss[-1] - rss[4]) / 2**20          # 5번째 세션(준비 운동 뒤)부터 마지막까지
    RESULT.update(rss=rss, elapsed=elapsed, growth_mb=growth_mb)
    print(f"\n[soak] {N_SESSIONS} sessions in {elapsed:.0f} s, RSS {rss[4] / 2**20:.1f} -> {rss[-1] / 2**20:.1f} MB "
          f"(growth {growth_mb:+.1f} MB, peak {max(rss) / 2**20:.1f} MB), threads {min(threads[4:])}..{max(threads[4:])}")
    data = root / "data"
    recs = [json.loads((data / "sessions" / sid / "session.json").read_text(encoding="utf-8")) for sid in sids]

    # 9: 죽지 않고 모두 끝까지, 스레드 수 일정
    assert len(set(sids)) == N_SESSIONS and final["state"] == "idle"
    assert all(r["ended_at"] and not r["aborted"] for r in recs)
    assert all(r["generation"]["source"] == "generated" for r in recs), [r["generation"] for r in recs]
    warm = threads[4:]
    assert max(warm) - min(warm) <= 2, threads
    assert growth_mb < RSS_LIMIT_MB, (growth_mb, [round(x / 2**20, 1) for x in rss])
    assert stats["sessions"] == N_SESSIONS and stats["sim_fallback_rate"] == 1.0

    # LED: 세션마다 ad → intro → [loading] → personal → end → idle
    assert led.kinds.count("ad") == N_SESSIONS and led.kinds.count("personal") == N_SESSIONS

    usage = stats["usage"]
    # 3: sim_fallback 으로 한 세계관 30 세션 → 분면 횟수 차 ≤ 1
    qc = usage[f"quadrant:{WORLD}"]
    assert sum(qc.values()) == N_SESSIONS and set(qc) == set(QUADRANTS)
    assert max(qc.values()) - min(qc.values()) <= 1, qc

    # 13: 처음 10 세션의 (image, prompt, objects) 조합이 모두 다르다
    combos = [(r["selection"]["image_id"], r["selection"]["prompt_id"], tuple(r["selection"]["objects"])) for r in recs[:10]]
    assert len(set(combos)) == 10, combos
    # 같은 후보 집합 안에서 사용 횟수 차 ≤ 1 (이미지는 분면 칸별, 프롬프트는 분면별, 오브젝트는 세계관 slot 별)
    for q in QUADRANTS:
        imgs = [img.image_id for img in lib.images(WORLD, q)]
        cnt = [usage["image"].get(k, 0) for k in imgs]
        assert max(cnt) - min(cnt) <= 1, (q, cnt)
        pr = [usage["prompt"].get(t.id, 0) for t in lib.prompts(q)]
        assert max(pr) - min(pr) <= 1, (q, pr)
    for slot in (1, 2):
        oc = [usage[f"object{slot}:{WORLD}"].get(o, 0) for o in lib.objects(WORLD, slot)]
        assert max(oc) - min(oc) <= 1, (slot, oc)
    assert usage["session"]["total"] == N_SESSIONS
