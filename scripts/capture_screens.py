"""실행 중인 mindroom 서버에 헤드리스 크롬 3창(운영·비주얼라이저·LED)을 붙이고,
API 로 손님 한 분의 흐름을 진행시키면서 장면마다 화면을 실시간으로 찍는다 (검증·문서 캡처용).

    python scripts/capture_screens.py OUT_DIR [--base http://localhost:8600] [--product eau_swamp] [--name 하늘] [--dev gen_fail|eeg_drop]

서버는 미리 띄워 둔다:  mindroom run --mode sim
크롬은 DevTools 프로토콜로 직접 조종한다 (추가 패키지 없음: httpx + websockets).
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import io
import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import httpx
import websockets
from PIL import Image, ImageDraw

CHROME = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
          r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
          r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]
SCREENS = {"operator": (1280, 800), "visualizer": (1920, 1080), "led": (640, 1024)}


class Page:
    """DevTools 로 조종하는 탭 하나."""

    def __init__(self, ws):
        self.ws, self._id, self._wait = ws, 0, {}
        self._task = asyncio.create_task(self._pump())

    async def _pump(self):
        try:
            async for raw in self.ws:
                m = json.loads(raw)
                fut = self._wait.pop(m.get("id"), None)
                if fut and not fut.done():
                    fut.set_result(m)
        except Exception:  # noqa: BLE001
            pass

    async def call(self, method: str, **params):
        self._id += 1
        fut = asyncio.get_running_loop().create_future()
        self._wait[self._id] = fut
        await self.ws.send(json.dumps({"id": self._id, "method": method, "params": params}))
        return (await asyncio.wait_for(fut, 20)).get("result", {})

    async def shot(self, path: Path):
        r = await self.call("Page.captureScreenshot", format="jpeg", quality=88)
        path.write_bytes(base64.b64decode(r["data"]))

    async def js(self, expr: str):
        r = await self.call("Runtime.evaluate", expression=expr, returnByValue=True)
        return (r.get("result") or {}).get("value")


def signature() -> str:
    im = Image.new("RGBA", (400, 160), (0, 0, 0, 0))
    ImageDraw.Draw(im).line([(20, 120), (90, 40), (150, 130), (220, 30), (300, 110), (380, 60)], fill=(30, 20, 40, 255), width=5)
    b = io.BytesIO()
    im.save(b, "PNG")
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--base", default="http://localhost:8600")
    ap.add_argument("--product", default="eau_swamp")
    ap.add_argument("--name", default="하늘")
    ap.add_argument("--dev", default="", choices=["", "gen_fail", "eeg_drop"])
    ap.add_argument("--port", type=int, default=9333)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    exe = next(c for c in CHROME if Path(c).exists())
    # 화면마다 크롬을 따로 띄운다: 한 창의 뒷탭은 그리기가 멈춰(애니메이션·영상 정지) 실제 키오스크와 다르게 보인다.
    procs = []
    for i, name in enumerate(SCREENS):
        prof = Path(tempfile.gettempdir()) / f"mr_capture_{a.port + i}"      # 로컬 임시 폴더 (공유 폴더에 프로필을 두지 않는다)
        shutil.rmtree(prof, ignore_errors=True)
        w, h = SCREENS[name]
        procs.append(subprocess.Popen(
            [exe, "--headless=new", "--disable-gpu", f"--remote-debugging-port={a.port + i}", f"--user-data-dir={prof}",
             f"--window-size={w},{h}", "--autoplay-policy=no-user-gesture-required", "--hide-scrollbars", "--no-first-run",
             "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows", "--disable-background-timer-throttling",
             "--remote-allow-origins=*", f"{a.base}/{name}/"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    t0 = time.monotonic()
    log: list[str] = []

    def stamp(msg: str):
        line = f"{time.monotonic() - t0:6.2f}s  {msg}"
        log.append(line)
        print(line, flush=True)

    try:
        async with httpx.AsyncClient(timeout=20) as hc:
            pages: dict[str, Page] = {}
            for i, (name, (w, h)) in enumerate(SCREENS.items()):
                port = a.port + i
                targets = []
                for _ in range(60):
                    try:
                        targets = [t for t in (await hc.get(f"http://127.0.0.1:{port}/json/list")).json() if t.get("type") == "page"]
                        if targets:
                            break
                    except httpx.HTTPError:
                        pass
                    await asyncio.sleep(0.25)
                p = Page(await websockets.connect(targets[0]["webSocketDebuggerUrl"], max_size=None))
                await p.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=False)
                await p.call("Emulation.setFocusEmulationEnabled", enabled=True)
                await p.call("Page.enable")
                await p.call("Runtime.enable")
                pages[name] = p
            await asyncio.sleep(2.5)

            n = [0]

            async def snap(tag: str, which=("operator", "visualizer", "led")):
                n[0] += 1
                await asyncio.gather(*(pages[w].shot(out / f"{n[0]:02d}_{tag}_{w}.jpg") for w in which))
                stamp(f"[shot {n[0]:02d}] {tag}")

            last: dict = {}

            async def op_ws():
                async with websockets.connect(a.base.replace("http", "ws") + "/ws/operator") as ws:
                    async for raw in ws:
                        m = json.loads(raw)
                        if m.get("type") == "state":
                            d = m["data"]
                            if (d["state"], d["phase"]) != (last.get("state"), last.get("phase")):
                                stamp(f"state={d['state']} phase={d['phase']}")
                            last.update(d)

            wst = asyncio.create_task(op_ws())

            async def until(pred, timeout=240):
                end = time.monotonic() + timeout
                while not pred(last):
                    if time.monotonic() > end:
                        raise TimeoutError("상태를 기다리다 시간 초과")
                    await asyncio.sleep(0.05)

            async with httpx.AsyncClient(base_url=a.base, timeout=20) as c:
                async def post(path, body=None):
                    r = await c.post(path, json=body)
                    if r.status_code >= 400:
                        stamp(f"POST {path} -> {r.status_code} {r.text[:160]}")
                    return r

                await post("/api/session/cancel")
                await asyncio.sleep(1.0)
                t0 = time.monotonic()
                await snap("idle")
                await post("/api/session/start")
                if a.dev == "eeg_drop":
                    await post("/api/dev/sim", {"eeg_drop": True})
                if a.dev == "gen_fail":
                    await post("/api/dev/sim", {"gen_fail": True})
                await until(lambda s: s.get("state") == "wearing" and (s.get("eeg") or {}).get("ok"))
                await asyncio.sleep(1.5)
                await snap("wearing")
                await post("/api/session/wear-confirm", {"override": False})
                await asyncio.sleep(1.5)
                await snap("consent")
                await post("/api/session/consent", {"agreed": ["privacy", "eeg"], "signature_png": signature()})
                await asyncio.sleep(1.0)
                await snap("name")
                await post("/api/session/name", {"name": a.name})
                await asyncio.sleep(10.5)
                await snap("product")
                await post("/api/session/product", {"product_id": a.product})
                await until(lambda s: s.get("phase") == "sniffing")
                await asyncio.sleep(2.2)
                await snap("sniffing")
                await until(lambda s: s.get("state") == "ready")
                await asyncio.sleep(2.2)
                await snap("ready_reveal")
                await asyncio.sleep(6.5)
                await snap("ready_settled")
                await post("/api/session/play")
                await until(lambda s: s.get("state") == "ad")
                await asyncio.sleep(4.0)
                await snap("ad")
                await until(lambda s: s.get("state") == "intro")
                await asyncio.sleep(3.0)
                await snap("intro")
                await until(lambda s: (s.get("playback") or {}).get("remaining_s", 9) < 0.9 or s.get("state") != "intro")
                await snap("intro_fadeout", which=("led",))
                await until(lambda s: s.get("state") in ("personal", "loading"))
                if last.get("state") == "loading":
                    await asyncio.sleep(1.0)
                    await snap("loading")
                    await until(lambda s: s.get("state") == "personal")
                await asyncio.sleep(0.5)
                await snap("personal_fadein", which=("led",))
                await asyncio.sleep(3.0)
                await snap("personal_1")
                await asyncio.sleep(4.6)                     # 8 s 원본이면 8.2 s 부근이 회차 사이 검정
                await snap("personal_gap", which=("led",))
                await asyncio.sleep(4.0)
                await snap("personal_2")
                await until(lambda s: s.get("state") == "finishing")
                await asyncio.sleep(2.0)
                await snap("finishing")
                s = (await c.get("/api/session")).json()
                stamp(f"generation={s.get('generation')}")
                stamp(f"print={s.get('print')}  emotion={s.get('emotion')}")
                stamp(f"warnings={s.get('warnings')}")
                led_state = await pages["led"].js("JSON.stringify({vids:[...document.querySelectorAll('video')].map(v=>({t:+v.currentTime.toFixed(1),d:+(v.duration||0).toFixed(1),paused:v.paused,src:(v.currentSrc||'').split('/').slice(-2).join('/')}))})")
                stamp(f"led page: {led_state}")
                await post("/api/session/finish")
                if a.dev == "gen_fail":
                    await post("/api/dev/sim", {"gen_fail": False})
                await asyncio.sleep(2.0)
                await snap("idle_again")
            wst.cancel()
    finally:
        for pr in procs:
            pr.terminate()
        (out / "timeline.txt").write_text("\n".join(log), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
