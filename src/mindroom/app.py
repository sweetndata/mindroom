"""mindroom 운영 서버 (FastAPI). 계약: .omc/plans/mindroom-plan.md 5·6장.

- HTTP API(/api/*), 미디어(/media/*), 웹소켓(/ws/operator|visualizer|led), 화면(web/ 정적 파일).
- server.access_key 가 비어 있지 않으면 POST /api/*, GET /api/session|sessions|stats, /media/private/*,
  /ws/operator, /ws/led 에 키가 필요하다 (헤더 X-Mindroom-Key 또는 ?key=). /ws/visualizer 는 공개.
- 오류 응답은 전부 {"error", "message", "state"}.
"""
from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import re
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from luvfume.config import ROOT

from . import __version__
from .assets import load_library
from .eeg_hub import EEGHub
from .fair import FairSelector, UsageCounter
from .generation import GenerationService
from .metrics import METRICS
from .playback import LedDirector
from .printing import make_printer
from .session import FlowError, SessionController
from .settings import data_dir, load_settings, media_root, mr
from .storage import make_store
from .wsbus import WsBus

log = logging.getLogger(__name__)

WEB_DIR = ROOT / "web"
SID_RE = re.compile(r"^\d{8}_\d{6}_\d{3}$")
VALIDATION_CODES = {"/api/session/consent": "consent_incomplete", "/api/session/name": "invalid_name",
                    "/api/session/product": "unknown_product"}


class WearBody(BaseModel):
    override: bool = False


class ConsentBody(BaseModel):
    agreed: list[str] = []
    signature_png: str = ""


class NameBody(BaseModel):
    name: str


class ProductBody(BaseModel):
    product_id: str


class DevSimBody(BaseModel):
    eeg_drop: bool | None = None
    gen_fail: bool | None = None


class _AuthError(Exception):
    pass


def _err(code: str, message: str, state: str | None, http: int) -> JSONResponse:
    return JSONResponse({"error": code, "message": message, "state": state}, status_code=http)


KEY_RE = re.compile(r"(?i)\b(key=)[^&\s\"']*")


def mask_key(text: str) -> str:
    """주소 속 `key=<값>` 을 `key=***` 로 가린다 (접근 키가 콘솔 로그에 남지 않게)."""
    return KEY_RE.sub(r"\1***", text)


class KeyMaskFilter(logging.Filter):
    """uvicorn 접근 로그(`GET /x?key=...`)·웹소켓 로그(`"WebSocket /ws/led?key=..."`)에서 키를 가린다."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.args, tuple):
                # uvicorn 의 AccessFormatter 는 args 를 (주소, 메서드, 경로, 버전, 상태) 5개로 풀어 쓴다 → 모양은 그대로, 값만 가린다
                record.args = tuple(mask_key(a) if isinstance(a, str) else a for a in record.args)
            if isinstance(record.msg, str):
                record.msg = mask_key(record.msg)
        except Exception:  # noqa: BLE001 - 로그 한 줄 때문에 서버가 멈추면 안 된다
            pass
        return True


def install_key_filter() -> None:
    """uvicorn.access(HTTP)·uvicorn.error(웹소켓 연결 줄) 로거에 한 번만 건다."""
    for name in ("uvicorn.access", "uvicorn.error"):
        lg = logging.getLogger(name)
        if not any(isinstance(f, KeyMaskFilter) for f in lg.filters):
            lg.addFilter(KeyMaskFilter())


def create_app(cfg: dict | None = None) -> FastAPI:
    cfg = cfg or load_settings()
    install_key_filter()
    m = mr(cfg)
    mode = m.get("mode", "sim")
    access_key = str((m.get("server") or {}).get("access_key") or "")

    bus = WsBus()
    lib = load_library(cfg)
    usage = UsageCounter(data_dir(cfg) / "usage.json")
    selector = FairSelector(lib, usage, prompt_style=cfg["video"].get("prompt_style") or "")
    gen = GenerationService(cfg, lib, selector)
    led = LedDirector(bus, cfg)
    store = make_store(cfg)
    printer = make_printer(cfg)
    hub = EEGHub(cfg)
    ctl = SessionController(cfg, hub, lib, selector, gen, led, store, printer, bus)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        install_key_filter()          # uvicorn 이 로깅을 다시 설정한 뒤에도 걸려 있게
        bus.bind_loop(asyncio.get_running_loop())
        try:
            n = await asyncio.to_thread(store.close_dangling)
            if n:
                log.info("미완 세션 %d건을 aborted 로 마감했습니다", n)
            await asyncio.to_thread(store.purge_expired, int((m.get("storage") or {}).get("retention_days", 30)))
        except Exception:  # noqa: BLE001 - 정리 실패로 서버가 못 뜨면 안 된다
            log.exception("저장소 정리 실패")
        hub.start()
        await ctl.refresh_media()     # 고정 미디어 URL·길이를 스레드에서 미리 확인
        try:                          # 첫 손님 전에도 LED 가 hello 에 대기 화면을 받게
            await led.show("idle", ctl.media_url("idle_video")[1], loop=True)
        except Exception:  # noqa: BLE001
            log.exception("LED 대기 화면 설정 실패")
        tick = asyncio.create_task(ctl.tick_loop(), name="mr-tick")
        try:
            yield
        finally:
            tick.cancel()
            with contextlib.suppress(BaseException):
                await tick
            await ctl.shutdown()
            gen.abort()
            await asyncio.to_thread(hub.stop)

    app = FastAPI(title="mindroom", version=__version__, lifespan=lifespan)
    app.state.cfg = cfg
    app.state.controller = ctl
    app.state.hub, app.state.gen, app.state.led, app.state.bus = hub, gen, led, bus
    app.state.store, app.state.printer, app.state.selector, app.state.usage, app.state.lib = store, printer, selector, usage, lib

    # ------------------------------------------------------------------ 인증·오류
    def _key_ok(headers, query) -> bool:
        if not access_key:
            return True
        given = headers.get("x-mindroom-key") or query.get("key") or ""
        return hmac.compare_digest(str(given).encode(), access_key.encode())

    def need_key(request: Request) -> None:
        if not _key_ok(request.headers, request.query_params):
            raise _AuthError()

    @app.exception_handler(_AuthError)
    async def _auth_handler(request: Request, exc: _AuthError):
        return _err("unauthorized", "접근 키가 필요하거나 틀렸습니다", ctl.state, 401)

    @app.exception_handler(FlowError)
    async def _flow_handler(request: Request, exc: FlowError):
        return _err(exc.code, exc.message, ctl.state, exc.http)

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(request: Request, exc: RequestValidationError):
        code = VALIDATION_CODES.get(request.url.path, "bad_request")
        detail = "; ".join(f"{'.'.join(str(x) for x in e.get('loc', ()))}: {e.get('msg')}" for e in exc.errors())
        return _err(code, f"요청 형식이 올바르지 않습니다 ({detail})"[:300], ctl.state, 422)

    @app.exception_handler(StarletteHTTPException)
    async def _http_handler(request: Request, exc: StarletteHTTPException):
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, f"http_{exc.status_code}")
        return _err(code, str(exc.detail), ctl.state, exc.status_code)

    @app.exception_handler(Exception)
    async def _any_handler(request: Request, exc: Exception):
        log.exception("처리 중 오류: %s", request.url.path)
        return _err("internal_error", f"{type(exc).__name__}: {exc}"[:300], ctl.state, 500)

    # ------------------------------------------------------------------ 조회
    @app.get("/api/health")
    async def health():
        return {"ok": True, "mode": mode, "version": __version__, "eeg_origin": hub.origin, "store": store.name}

    @app.get("/api/config")
    async def config():
        demo = m.get("demo") or {}
        e = m["eeg"]
        prof = cfg["display"]["profiles"][cfg["display"]["profile"]]
        return {
            "mode": mode,
            "products": [{"id": p.id, "name": p.name, "name_ko": p.name_ko, "world": p.world, "color": p.color,
                          "tagline": p.tagline, "placeholder": p.placeholder} for p in lib.products.values()],
            "quadrants": [{"id": q, "label_ko": (lib.quadrant_labels.get(q) or {}).get("label_ko") or q,
                           "color": (lib.quadrant_labels.get(q) or {}).get("color")}
                          for q in ("flutter", "comfort", "clarity", "calm")],
            "metrics": [{"id": k, "label_ko": v} for k, v in METRICS.items()],
            "consent": ctl.consent_doc,
            "timings": {"baseline_min_s": float(e.get("baseline_min_s", 10)),
                        "stimulus_skip_s": float(e.get("stimulus_skip_s", 1.5)),
                        "measure_s": float(e.get("measure_s", 3.0)),
                        "ad_s": round(await ctl.media_duration("ad_video", float(demo.get("ad_s", 60))), 2),
                        "intro_s": round(await ctl.media_duration("intro_video", float(demo.get("intro_s", 45))), 2),
                        "finish_timeout_s": float((m.get("session") or {}).get("finish_timeout_s", 120))},
            "led": {"canvas": [int(x) for x in prof["canvas_px"]]},
            "auth_required": bool(access_key),
        }

    @app.get("/api/session")
    async def get_session(request: Request):
        need_key(request)
        return ctl.snapshot()

    @app.get("/api/sessions")
    async def list_sessions(request: Request, limit: int = 50):
        need_key(request)
        rows = await asyncio.to_thread(store.list_sessions, max(1, min(int(limit), 1000)))
        return [_summary(r) for r in rows]

    @app.get("/api/stats")
    async def stats(request: Request):
        need_key(request)
        rows = await asyncio.to_thread(store.list_sessions, 100000)
        done = [r for r in rows if (r.get("generation") or {}).get("source")]
        fb = sum(1 for r in done if r["generation"]["source"] == "fallback")
        sf = sum(1 for r in rows if (r.get("eeg") or {}).get("origin") == "sim_fallback")
        return {"usage": await asyncio.to_thread(usage.snapshot), "sessions": len(rows),
                "fallback_rate": round(fb / len(done), 3) if done else 0.0,
                "sim_fallback_rate": round(sf / len(rows), 3) if rows else 0.0}

    # ------------------------------------------------------------------ 진행
    @app.post("/api/session/start")
    async def s_start(request: Request):
        need_key(request)
        return await ctl.start()

    @app.post("/api/session/wear-confirm")
    async def s_wear(request: Request, body: WearBody | None = None):
        need_key(request)
        return await ctl.wear_confirm(bool(body.override) if body else False)

    @app.post("/api/session/consent")
    async def s_consent(request: Request, body: ConsentBody):
        need_key(request)
        return await ctl.consent(body.agreed, body.signature_png)

    @app.post("/api/session/name")
    async def s_name(request: Request, body: NameBody):
        need_key(request)
        return await ctl.set_name(body.name)

    @app.post("/api/session/product")
    async def s_product(request: Request, body: ProductBody):
        need_key(request)
        return await ctl.set_product(body.product_id)

    @app.post("/api/session/play")
    async def s_play(request: Request):
        need_key(request)
        return await ctl.play()

    @app.post("/api/session/finish")
    async def s_finish(request: Request):
        need_key(request)
        return await ctl.finish()

    @app.post("/api/session/cancel")
    async def s_cancel(request: Request):
        need_key(request)
        return await ctl.cancel()

    @app.post("/api/print/reprint")
    async def s_reprint(request: Request):
        need_key(request)
        return await ctl.reprint()

    if mode == "sim":
        @app.post("/api/dev/sim")
        async def dev_sim(request: Request, body: DevSimBody):
            need_key(request)
            if body.eeg_drop:
                await asyncio.to_thread(hub.inject_drop)
            if body.gen_fail is not None:
                gen.inject_failure(bool(body.gen_fail))
            return {"ok": True}

    # ------------------------------------------------------------------ 미디어
    async def _file(path: Path, no_store: bool = False) -> FileResponse:
        if not await asyncio.to_thread(path.is_file):      # 공유 폴더가 멈춰도 이벤트 루프는 돈다
            raise StarletteHTTPException(404, "파일이 없습니다")
        headers = {"Cache-Control": "no-store"} if no_store else None
        return FileResponse(path, headers=headers)

    def _shared_target(p: str) -> Path | None:
        root = media_root(cfg).resolve()
        target = (root / p).resolve()
        return target if root in target.parents else None

    @app.get("/media/shared/{p:path}")
    async def media_shared(p: str):
        target = await asyncio.to_thread(_shared_target, p)
        if target is None:
            raise StarletteHTTPException(404, "파일이 없습니다")
        return await _file(target)

    def _sid_dir(kind: str, sid: str) -> Path:
        if not SID_RE.match(sid):
            raise StarletteHTTPException(404, "파일이 없습니다")
        base = getattr(store, "sessions_root" if kind == "sessions" else "private_root", None)
        if base is not None:
            return Path(base) / sid
        return store.session_dir(sid, create=False) if kind == "sessions" else store.private_dir(sid, create=False)

    @app.get("/media/session/{sid}/{name}")
    async def media_session(sid: str, name: str):
        if name != "personal.mp4":
            raise StarletteHTTPException(404, "파일이 없습니다")
        return await _file(_sid_dir("sessions", sid) / name, no_store=True)

    @app.get("/media/private/{sid}/{name}")
    async def media_private(request: Request, sid: str, name: str):
        need_key(request)
        if name != "card.png":
            raise StarletteHTTPException(404, "파일이 없습니다")
        return await _file(_sid_dir("private", sid) / name, no_store=True)

    # ------------------------------------------------------------------ 웹소켓
    async def _ws_serve(ws: WebSocket, channel: str, protected: bool, on_message=None):
        if protected and not _key_ok(ws.headers, ws.query_params):
            await ws.close(code=1008)
            return
        await bus.connect(channel, ws)
        try:
            if channel == "operator":
                await bus.send_to(channel, ws, {"type": "state", "data": ctl.snapshot()})
            elif channel == "visualizer":
                await bus.send_to(channel, ws, {"type": "state", "data": ctl.visualizer_state()})
            while True:
                text = await ws.receive_text()
                if on_message is None:
                    continue
                try:
                    msg = json.loads(text)
                except ValueError:
                    continue
                try:
                    await on_message(msg, ws)
                except Exception:  # noqa: BLE001 - 화면 메시지 하나가 연결을 끊지 않게
                    log.exception("웹소켓 메시지 처리 오류 (%s)", channel)
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001
            log.debug("웹소켓 종료 (%s)", channel, exc_info=True)
        finally:
            bus.disconnect(channel, ws)
            ctl._dirty = True      # led_clients 수가 바뀌었을 수 있다

    @app.websocket("/ws/operator")
    async def ws_operator(ws: WebSocket):
        await _ws_serve(ws, "operator", protected=True)

    @app.websocket("/ws/visualizer")
    async def ws_visualizer(ws: WebSocket):
        await _ws_serve(ws, "visualizer", protected=False)

    @app.websocket("/ws/led")
    async def ws_led(ws: WebSocket):
        ctl._dirty = True
        await _ws_serve(ws, "led", protected=True, on_message=led.on_client_message)

    # ------------------------------------------------------------------ 화면 (web/)
    if WEB_DIR.is_dir():
        app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return app


def _summary(r: dict) -> dict:
    """익명 요약 (이름 없음)."""
    return {
        "session_id": r.get("session_id"), "started_at": r.get("started_at"), "ended_at": r.get("ended_at"),
        "aborted": bool(r.get("aborted")), "mode": r.get("mode"),
        "product": (r.get("product") or {}).get("id"),
        "quadrant": (r.get("emotion") or {}).get("quadrant"),
        "emotion_source": (r.get("emotion") or {}).get("source"),
        "eeg_origin": (r.get("eeg") or {}).get("origin"),
        "generation_source": (r.get("generation") or {}).get("source"),
        "print_status": (r.get("print") or {}).get("status"),
    }
