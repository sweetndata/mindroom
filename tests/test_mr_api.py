"""mindroom HTTP API·인증·미디어·정적 화면·CLI (서버를 띄우되 세션은 돌리지 않는 빠른 시험).

수용 기준 17(auto + Supabase 미설정 → FileStore), 8(check 는 호출 없음·키 값 출력 금지), 7.3 추가(키 없는 GET /api/session → 401,
/media/session/<sid>/eeg_raw.npz → 404).
"""
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import mindroom.cli as cli
from luvfume.config import _deep_merge
from mindroom.app import create_app
from mindroom.demo import make_demo_assets
from mindroom.settings import load_settings
from mindroom.storage import FileStore

DEMO = {"ad_s": 1, "intro_s": 1, "loading_s": 1, "fallback_s": 2, "fallback_per_world": 1, "images_per_cell": 1,
        "fps": 4, "video_size": [64, 96], "image_size": [54, 96]}
SID = "20261202_101500_001"
ERROR_KEYS = {"error", "message", "state"}


def make_cfg(work: Path, assets: Path, extra: dict | None = None, mode: str = "sim") -> dict:
    over = {
        "paths": {"sessions_dir": str(work / "sessions"), "cache_dir": str(work / "cache"),
                  "outputs_dir": str(work / "outputs")},
        "video": {"duration_s": 2, "resolution": "240p"},
        "mindroom": {"storage": {"data_dir": str(work / "data"), "backend": "files"},
                     "media": {"root": str(assets / "media")},
                     "assets": {"images_dir": str(assets / "images")},
                     "demo": DEMO},
    }
    return load_settings(mode, overrides=_deep_merge(over, extra or {}))


@pytest.fixture(scope="module")
def assets(tmp_path_factory):
    root = tmp_path_factory.mktemp("mr_api_assets")
    make_demo_assets(make_cfg(root / "w", root))
    return root


@pytest.fixture
def client(tmp_path, assets):
    with TestClient(create_app(make_cfg(tmp_path, assets))) as c:
        yield c


@pytest.fixture
def keyed(tmp_path, assets):
    with TestClient(create_app(make_cfg(tmp_path, assets, {"mindroom": {"server": {"access_key": "s3cret"}}}))) as c:
        yield c


def test_health_and_config(client):
    h = client.get("/api/health").json()
    assert h["ok"] is True and h["mode"] == "sim" and h["store"] == "files" and h["eeg_origin"] in ("sim", "sim_fallback")
    assert h["version"]
    cfg = client.get("/api/config").json()
    assert cfg["mode"] == "sim" and cfg["auth_required"] is False
    ids = [p["id"] for p in cfg["products"]]
    assert "eau_swamp" in ids and all({"id", "name", "name_ko", "world", "color", "tagline", "placeholder"} <= set(p)
                                      for p in cfg["products"])
    assert [q["id"] for q in cfg["quadrants"]] == ["flutter", "comfort", "clarity", "calm"]
    assert all(q["label_ko"] and q["color"] for q in cfg["quadrants"])
    assert [m["id"] for m in cfg["metrics"]] == ["focus", "arousal", "relax", "valence", "drowsy", "interest"]
    assert {"version", "title", "body", "items", "legal_reviewed"} <= set(cfg["consent"])
    t = cfg["timings"]
    assert abs(t["ad_s"] - 1.0) < 0.3 and abs(t["intro_s"] - 1.0) < 0.3          # ffprobe 길이
    assert t["stimulus_skip_s"] == 1.5 and t["measure_s"] == 3.0 and t["finish_timeout_s"] == 120
    assert cfg["led"] == {"canvas": [640, 1024]}


def test_snapshot_shape_in_idle(client):
    s = client.get("/api/session").json()
    assert s["state"] == "idle" and s["phase"] == "waiting" and s["step"] == 0 and s["steps_total"] == 7
    for k in ("session_id", "name", "product", "countdown", "emotion"):
        assert s[k] is None
    assert set(s) >= {"started_at", "state_since", "mode", "eeg", "generation", "playback", "print", "devices", "warnings"}
    assert set(s["eeg"]) == {"origin", "fallback_reason", "ok", "channels", "baseline_s", "baseline_ready",
                             "wear_override_allowed", "degraded"}
    assert s["eeg"]["degraded"] is False
    assert s["generation"]["status"] == "idle" and s["playback"]["item"] == "idle" and s["print"]["status"] == "idle"
    assert s["devices"]["generator"] == {"breaker_open": False, "cooldown_remaining_s": 0.0}
    assert s["devices"]["led_clients"] == 0 and s["devices"]["printer"]["ok"] is True
    assert s["devices"]["usage"] == {"ok": True, "message": None}


def test_led_gets_idle_on_hello_right_after_start(client):
    """서버를 막 띄운 아침·재시작 직후에도 LED 의 hello 에 대기 화면을 보낸다 (첫 손님을 기다리지 않음)."""
    with client.websocket_connect("/ws/led") as ws:
        ws.send_json({"type": "hello"})
        m = ws.receive_json()
    assert m["type"] == "play" and m["item"]["kind"] == "idle" and m["item"]["loop"] is True
    assert m["seq"] >= 1


def test_usage_file_unreadable_is_reported(tmp_path, assets):
    """usage.json 을 읽지 못하면(여기서는 같은 이름의 폴더): devices.usage.ok=false + 경고 한 번 (세션마다)."""
    (tmp_path / "data" / "usage.json").mkdir(parents=True)
    with TestClient(create_app(make_cfg(tmp_path, assets))) as c:
        s = c.get("/api/session").json()
        u = s["devices"]["usage"]
        assert u["ok"] is False and u["message"] and "usage.json" in u["message"]
        assert sum(1 for w in s["warnings"] if "usage.json" in w) == 1
        s = c.post("/api/session/start").json()
        time.sleep(1.2)
        s = c.get("/api/session").json()
        assert s["devices"]["usage"]["ok"] is False
        assert sum(1 for w in s["warnings"] if "usage.json" in w) == 1
        c.post("/api/session/cancel")


def test_access_key_is_masked_in_logs():
    import logging

    from mindroom.app import KeyMaskFilter, install_key_filter, mask_key
    assert mask_key("GET /media/shared/ad.mp4?key=s3cret HTTP/1.1") == "GET /media/shared/ad.mp4?key=*** HTTP/1.1"
    assert mask_key("/ws/led?x=1&key=a-b_c&y=2") == "/ws/led?x=1&key=***&y=2"
    assert mask_key("/api/health") == "/api/health" and mask_key("monkey=1") == "monkey=1"
    f = KeyMaskFilter()
    # uvicorn.access 의 실제 모양: 형식 문자열 + args
    rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                            ("127.0.0.1:5000", "GET", "/operator/?key=s3cret", "1.1", 200), None)
    assert f.filter(rec) is True
    assert "s3cret" not in rec.getMessage() and "key=***" in rec.getMessage() and "/operator/" in rec.getMessage()
    assert isinstance(rec.args, tuple) and len(rec.args) == 5             # uvicorn AccessFormatter 가 5개로 푼다
    from uvicorn.logging import AccessFormatter
    assert "s3cret" not in AccessFormatter(use_colors=False).format(rec)
    # uvicorn.error 의 웹소켓 연결 줄
    rec = logging.LogRecord("uvicorn.error", logging.INFO, __file__, 1, '%s - "WebSocket %s" [accepted]',
                            ("127.0.0.1:5000", "/ws/led?key=s3cret"), None)
    f.filter(rec)
    assert "s3cret" not in rec.getMessage()
    install_key_filter()
    install_key_filter()
    for name in ("uvicorn.access", "uvicorn.error"):
        assert sum(isinstance(x, KeyMaskFilter) for x in logging.getLogger(name).filters) == 1


def test_error_shapes(client):
    r = client.post("/api/session/play")
    assert r.status_code == 409 and set(r.json()) == ERROR_KEYS
    assert r.json()["error"] == "bad_state" and r.json()["state"] == "idle"
    assert client.post("/api/session/finish").status_code == 409
    assert client.post("/api/print/reprint").status_code == 409
    assert client.post("/api/session/cancel").json()["state"] == "idle"        # idle 에서 취소는 그냥 스냅샷

    assert client.post("/api/session/start").json()["state"] == "wearing"
    assert client.post("/api/session/start").json()["error"] == "bad_state"
    # 신호가 good 이 되기 전 착용 확인 → 409 signal_not_ready (시작 직후엔 데이터가 모자란다)
    r = client.post("/api/session/wear-confirm", json={"override": False})
    assert r.status_code in (200, 409)
    if r.status_code == 409:
        assert r.json()["error"] == "signal_not_ready" and r.json()["state"] == "wearing"
        hub = client.app.state.hub
        end = time.time() + 15
        while time.time() < end and not client.get("/api/session").json()["eeg"]["ok"]:
            time.sleep(0.1)
        assert hub.alive()
        assert client.post("/api/session/wear-confirm", json={}).status_code == 200

    r = client.post("/api/session/consent", json={"agreed": ["privacy"], "signature_png": "data:image/png;base64,AAAA"})
    assert r.status_code == 422 and r.json()["error"] == "consent_incomplete" and r.json()["state"] == "consent"
    r = client.post("/api/session/consent", json={"agreed": "nope"})
    assert r.status_code == 422 and set(r.json()) == ERROR_KEYS and r.json()["error"] == "consent_incomplete"
    client.app.state.controller.state = "name"          # 동의 단계를 건너뛰고 이름 검증만 본다
    for bad in ("", "   ", "가" * 21):
        r = client.post("/api/session/name", json={"name": bad})
        assert r.status_code == 422 and r.json()["error"] == "invalid_name"
    r = client.post("/api/session/name", json={})
    assert r.status_code == 422 and r.json()["error"] == "invalid_name" and set(r.json()) == ERROR_KEYS
    assert client.post("/api/session/name", json={"name": "  김 하나  "}).json()["name"] == "김 하나"
    r = client.post("/api/session/product", json={"product_id": "nope"})
    assert r.status_code == 422 and r.json()["error"] == "unknown_product"
    r = client.post("/api/session/product", json={"pid": 1})
    assert r.status_code == 422 and r.json()["error"] == "unknown_product"
    assert client.post("/api/session/cancel").json()["state"] == "idle"
    r = client.get("/api/nope")
    assert r.status_code == 404 and set(r.json()) == ERROR_KEYS


def test_auth_when_key_set(keyed):
    c = keyed
    r = c.get("/api/session")
    assert r.status_code == 401 and r.json()["error"] == "unauthorized" and set(r.json()) == ERROR_KEYS
    assert c.get("/api/session", headers={"X-Mindroom-Key": "wrong"}).status_code == 401
    assert c.get("/api/session", headers={"X-Mindroom-Key": "s3cret"}).status_code == 200
    assert c.get("/api/session?key=s3cret").status_code == 200
    for path in ("/api/sessions", "/api/stats"):
        assert c.get(path).status_code == 401 and c.get(path + "?key=s3cret").status_code == 200
    for path in ("/api/session/start", "/api/session/cancel", "/api/dev/sim", "/api/print/reprint"):
        assert c.post(path, json={}).status_code == 401
    assert c.get(f"/media/private/{SID}/card.png").status_code == 401
    assert c.get(f"/media/private/{SID}/card.png?key=s3cret").status_code == 404
    # 공개: health, config, 화면, 공용 미디어
    assert c.get("/api/health").status_code == 200
    assert c.get("/api/config").json()["auth_required"] is True
    assert c.get("/operator/").status_code == 200 and c.get("/media/shared/ad.mp4").status_code == 200
    # 웹소켓: operator·led 는 키 필요, visualizer 는 공개
    for ch in ("operator", "led"):
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect(f"/ws/{ch}") as ws:
                ws.receive_json()
    with c.websocket_connect("/ws/operator?key=s3cret") as ws:
        m = ws.receive_json()
        assert m["type"] == "state" and m["data"]["state"] == "idle"
    with c.websocket_connect("/ws/led?key=s3cret") as ws:
        ws.send_json({"type": "hello"})
    with c.websocket_connect("/ws/visualizer") as ws:
        types = {ws.receive_json()["type"] for _ in range(5)}
        assert "frame" in types


def test_media_routes(client):
    store = client.app.state.store
    sdir = store.session_dir(SID)
    (sdir / "personal.mp4").write_bytes(b"\x00" * 4096)
    (sdir / "eeg_raw.npz").write_bytes(b"npz")
    (sdir / "session.json").write_text("{}", encoding="utf-8")
    pdir = store.private_dir(SID)
    (pdir / "card.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 10)
    (pdir / "person.json").write_text("{}", encoding="utf-8")

    r = client.get(f"/media/session/{SID}/personal.mp4")
    assert r.status_code == 200 and len(r.content) == 4096
    r = client.get(f"/media/session/{SID}/personal.mp4", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100                # LED offset_s 이동에 필요
    for name in ("eeg_raw.npz", "session.json", "card.png"):
        r = client.get(f"/media/session/{SID}/{name}")
        assert r.status_code == 404 and set(r.json()) == ERROR_KEYS
    assert client.get("/media/session/..%2F..%2Fx/personal.mp4").status_code == 404
    assert client.get("/media/session/20261202_999999_000/personal.mp4").status_code == 404
    assert not (store.sessions_root / "20261202_999999_000").exists()     # 없는 세션 폴더를 만들지 않는다
    assert client.get(f"/media/private/{SID}/card.png").status_code == 200
    assert client.get(f"/media/private/{SID}/person.json").status_code == 404
    assert client.get("/media/shared/ad.mp4").status_code == 200
    assert client.get("/media/shared/fallback/eau_swamp/fb_01.mp4").status_code == 200
    assert client.get("/media/shared/../../pyproject.toml").status_code == 404
    assert client.get("/media/shared/%2e%2e/%2e%2e/pyproject.toml").status_code == 404


def test_static_screens(client):
    for path in ("/", "/operator/", "/operator/index.html", "/visualizer/", "/led/", "/shared/api.js",
                 "/shared/tokens.css", "/operator/app.js", "/led/app.js", "/visualizer/app.js"):
        r = client.get(path)
        assert r.status_code == 200, path
    assert "MR" in client.get("/shared/api.js").text
    assert client.get("/docs").status_code == 200


def test_sessions_stats_and_close_dangling(tmp_path, assets, monkeypatch):
    cfg = make_cfg(tmp_path, assets)
    store = FileStore(tmp_path / "data")
    store.save_session(SID, {"session_id": SID, "started_at": "2026-12-02T10:15:00", "ended_at": None,
                             "product": {"id": "eau_swamp"}, "eeg": {"origin": "sim_fallback"},
                             "emotion": {"quadrant": "calm", "source": "fair_fallback"},
                             "generation": {"source": "fallback"}})
    with TestClient(create_app(cfg)) as c:
        rec = json.loads((tmp_path / "data" / "sessions" / SID / "session.json").read_text(encoding="utf-8"))
        assert rec["aborted"] is True and rec["ended_at"]                     # 시작 시 미완 세션 마감
        rows = c.get("/api/sessions?limit=5").json()
        assert rows[0]["session_id"] == SID and rows[0]["quadrant"] == "calm" and rows[0]["aborted"] is True
        assert "name" not in rows[0]
        st = c.get("/api/stats").json()
        assert st["sessions"] == 1 and st["fallback_rate"] == 1.0 and st["sim_fallback_rate"] == 1.0
        assert isinstance(st["usage"], dict)


def test_dev_sim_only_in_sim_mode(tmp_path, assets):
    with TestClient(create_app(make_cfg(tmp_path, assets))) as c:
        gen, hub = c.app.state.gen, c.app.state.hub
        assert c.post("/api/dev/sim", json={"gen_fail": True}).json() == {"ok": True} and gen._inject is True
        assert c.post("/api/dev/sim", json={"gen_fail": False}).json() == {"ok": True} and gen._inject is False
        assert c.post("/api/dev/sim", json={"eeg_drop": True}).json() == {"ok": True}
        assert hub.origin == "sim_fallback" and hub.fallback_reason == "injected"
    real = create_app(make_cfg(tmp_path / "r", assets, mode="real"))      # lifespan 없이 경로만 본다 (장비 연결 안 함)
    paths = {getattr(r, "path", None) for r in real.routes}
    assert "/api/dev/sim" not in paths and "/api/session/start" in paths


def test_storage_auto_without_supabase_is_filestore(tmp_path, assets, monkeypatch):
    """수용 기준 17."""
    cfg = make_cfg(tmp_path, assets, {"mindroom": {"storage": {"backend": "auto"}}})
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_KEY", raising=False)
    app = create_app(cfg)
    assert isinstance(app.state.store, FileStore) and app.state.store.name == "files"
    assert (app.state.usage.path == tmp_path / "data" / "usage.json")


# ---------------------------------------------------------------- CLI
def _write_cfg_yaml(tmp_path: Path, assets: Path) -> Path:
    import yaml
    over = {"paths": {"sessions_dir": str(tmp_path / "sessions"), "cache_dir": str(tmp_path / "cache"),
                      "outputs_dir": str(tmp_path / "outputs")},
            "mindroom": {"storage": {"data_dir": str(tmp_path / "data"), "backend": "files"},
                         "media": {"root": str(assets / "media")}, "assets": {"images_dir": str(assets / "images")},
                         "demo": DEMO}}
    p = tmp_path / "cfg.yaml"
    p.write_text(yaml.safe_dump(over, allow_unicode=True), encoding="utf-8")
    return p


def test_cli_check_makes_no_secret_output(tmp_path, assets, monkeypatch, capsys):
    p = _write_cfg_yaml(tmp_path, assets)
    monkeypatch.setenv("HF_KEY", "id-SECRETVALUE123:secret-SECRETVALUE456")
    monkeypatch.setattr("socket.socket.connect", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    for mode in ("real", "sim"):
        rc = cli.main(["check", "--mode", mode, "--config", str(p)])
        out = capsys.readouterr().out
        assert "SECRETVALUE" not in out and "Higgsfield" in out
        assert "kling-video/v4.0-flash/image-to-video" in out
        assert "eau_swamp" in out and "legal_reviewed" in out
        assert rc in (0, 1)


def test_cli_print_test_and_demo_detection(tmp_path, assets, capsys):
    p = _write_cfg_yaml(tmp_path, assets)
    assert cli.main(["print-test", "--mode", "sim", "--config", str(p), "--name", "김테스트"]) == 0
    out = capsys.readouterr().out
    assert "sim_saved" in out
    cards = list((tmp_path / "data" / "print_test").glob("card_*.png"))
    assert len(cards) == 1
    from PIL import Image
    assert Image.open(cards[0]).size == (1240, 1844)
    cfg = make_cfg(tmp_path, assets)
    assert cli.demo_assets_missing(cfg) is False
    empty = make_cfg(tmp_path, tmp_path / "nothing_here")
    assert cli.demo_assets_missing(empty) is True
    args = cli.build_parser().parse_args(["run", "--mode", "real", "--video", "sim", "--printer", "sim", "--port", "8611"])
    o = cli._overrides(args)
    assert o["mindroom"]["generation"]["provider"] == "sim" and o["mindroom"]["printer"]["driver"] == "sim"
    assert o["mindroom"]["server"]["port"] == 8611
    a2 = cli.build_parser().parse_args(["--config", "x.yaml", "check"])
    assert a2.config == "x.yaml"
