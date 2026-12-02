"""mindroom 명령줄.

  mindroom run [--mode sim|real] [--eeg sim|real] [--video sim|real] [--printer sim|real] [--port N] [--config F] [--open]
  mindroom demo-assets [--mode M] [--force]
  mindroom print-test [--mode M] [--name 홍길동]
  mindroom check [--mode M]          장비·자산·키 점검표 (네트워크 호출 없음, 키 값은 출력하지 않는다)

--config 는 서브커맨드 앞(`mindroom --config F run`)과 뒤 어디에 써도 된다.
"""
from __future__ import annotations

import argparse
import importlib.util
import logging
import os
import socket
import sys
import threading
import time
import webbrowser
from datetime import datetime

from . import __version__
from .settings import data_dir, load_settings, media_path, media_root, mr

log = logging.getLogger("mindroom")

SCREENS = ("operator", "visualizer", "led")


def _overrides(args) -> dict:
    o: dict = {}
    if getattr(args, "eeg", None):
        o.setdefault("eeg", {})["source"] = "synthetic" if args.eeg == "sim" else "brainflow"
    if getattr(args, "video", None):
        prov = "sim" if args.video == "sim" else "higgsfield"
        o.setdefault("mindroom", {}).setdefault("generation", {})["provider"] = prov
        if prov == "higgsfield":
            o.setdefault("video", {})["provider"] = "higgsfield"
    if getattr(args, "printer", None):
        o.setdefault("mindroom", {}).setdefault("printer", {})["driver"] = "sim" if args.printer == "sim" else "windows"
    if getattr(args, "port", None):
        o.setdefault("mindroom", {}).setdefault("server", {})["port"] = int(args.port)
    return o


def _settings(args) -> dict:
    config = getattr(args, "sub_config", None) or getattr(args, "config", None)
    return load_settings(getattr(args, "mode", None), config, _overrides(args))


def lan_ip() -> str | None:
    """태블릿이 접속할 이 PC 의 LAN 주소. UDP connect 는 패킷을 보내지 않는다."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
            return None if ip.startswith("127.") else ip
    except OSError:
        return None


def demo_assets_missing(cfg: dict) -> bool:
    from .assets import load_library  # noqa: PLC0415
    lib = load_library(cfg)
    if not lib.all_images():
        return True
    return any((p := media_path(cfg, k)) is not None and not p.is_file()
               for k in ("ad_video", "intro_video", "loading_video"))


# ---------------------------------------------------------------- run
def cmd_run(args) -> int:
    import uvicorn  # noqa: PLC0415

    from .app import create_app  # noqa: PLC0415
    from .demo import make_demo_assets  # noqa: PLC0415

    cfg = _settings(args)
    m = mr(cfg)
    if m["mode"] == "sim" and demo_assets_missing(cfg):
        print("임시 자산이 없어 만듭니다 (처음 한 번, 수십 초)...", flush=True)
        try:
            print("  ", make_demo_assets(cfg), flush=True)
        except Exception as e:  # noqa: BLE001 - 자산이 없어도 서버는 뜬다 (영상은 단색 폴백으로라도 나간다)
            print(f"  [경고] 임시 자산을 다 만들지 못했습니다: {type(e).__name__}: {e}", flush=True)
            print("  `mindroom check` 로 빠진 것을 확인하세요. 서버는 그대로 시작합니다.", flush=True)
    host = str(m["server"].get("host") or "0.0.0.0")
    port = int(m["server"].get("port") or 8600)
    key = str(m["server"].get("access_key") or "")

    ip = lan_ip()
    print(f"\nmindroom {__version__}  mode={m['mode']}  eeg={cfg['eeg']['source']}  "
          f"video={m['generation']['provider']}  printer={m['printer']['driver']}")
    print(f"데이터: {data_dir(cfg)}   미디어: {media_root(cfg)}")
    print("화면 주소:")
    for s in SCREENS:
        line = f"  {s:<10} http://localhost:{port}/{s}/"
        if ip:
            line += f"    (다른 기기: http://{ip}:{port}/{s}/)"
        print(line)
    if key:
        print("  접근 키가 설정되어 있습니다 (config 의 mindroom.server.access_key). 화면 첫 접속 때 입력하거나 ?key=... 를 붙이세요.")
    print(f"  API 문서: http://localhost:{port}/docs\n", flush=True)

    if args.open:
        def _open():
            time.sleep(2.0)
            for s in SCREENS:
                url = f"http://localhost:{port}/{s}/" + (f"?key={key}" if key else "")
                webbrowser.open(url, new=1)
        threading.Thread(target=_open, daemon=True).start()

    uvicorn.run(create_app(cfg), host=host, port=port, log_level="info")
    return 0


# ---------------------------------------------------------------- demo-assets
def cmd_demo_assets(args) -> int:
    from .demo import make_demo_assets  # noqa: PLC0415
    cfg = _settings(args)
    print(make_demo_assets(cfg, force=bool(args.force)))
    return 0


# ---------------------------------------------------------------- print-test
def cmd_print_test(args) -> int:
    import random  # noqa: PLC0415

    from .assets import QUADRANTS, load_library  # noqa: PLC0415
    from .metrics import METRICS  # noqa: PLC0415
    from .printing import CardData, make_printer, render_card  # noqa: PLC0415

    cfg = _settings(args)
    lib = load_library(cfg)
    product = next((p for p in lib.products.values() if not p.placeholder), next(iter(lib.products.values())))
    q = random.choice(QUADRANTS)
    sv = 1 if q in ("flutter", "comfort") else -1
    sa = 1 if q in ("flutter", "clarity") else -1
    data = CardData(name=args.name, when=datetime.now(), product=product, quadrant=q,
                    label_ko=str((lib.quadrant_labels.get(q) or {}).get("label_ko") or q),
                    valence=sv * 0.5, arousal=sa * 0.4, metrics={k: random.randint(30, 80) for k in METRICS},
                    metric_labels=METRICS, session_no=0)
    out = data_dir(cfg) / "print_test" / f"card_{datetime.now():%Y%m%d_%H%M%S}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    render_card(data, cfg).save(out)
    print(f"카드 저장: {out}")
    printer = make_printer(cfg)
    st = printer.status()
    print(f"프린터({mr(cfg)['printer']['driver']}): {'정상' if st['ok'] else '문제'} {st.get('message') or ''}")
    try:
        print("인쇄 결과:", printer.print_image(out))
    except Exception as e:  # noqa: BLE001
        print(f"인쇄 실패: {e}")
        return 1
    return 0


# ---------------------------------------------------------------- check
def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def cmd_check(args) -> int:
    from .assets import QUADRANTS, load_library  # noqa: PLC0415
    from .consent import load_consent  # noqa: PLC0415
    from .printing import make_printer  # noqa: PLC0415

    cfg = _settings(args)
    m = mr(cfg)
    real = m["mode"] == "real"
    rows: list[tuple[str, str, str, str]] = []      # (구분, 항목, 상태, 설명)

    def row(group, item, ok, note="", warn_only=False):
        rows.append((group, item, "OK" if ok else ("WARN" if warn_only else "FAIL"), note))

    rows.append(("설정", "mode", "INFO", f"{m['mode']} (eeg={cfg['eeg']['source']}, video={m['generation']['provider']}, "
                                          f"printer={m['printer']['driver']})"))
    slug = str(cfg["video"].get("higgsfield", {}).get("model") or "")
    row("설정", "모델 slug", "kling-video/v4.0-flash" in slug, slug)
    row("설정", "접근 키(access_key)", bool(m["server"].get("access_key")),
        "설정됨" if m["server"].get("access_key") else "비어 있음 (누구나 접속 가능)", warn_only=True)

    need_eeg = cfg["eeg"]["source"] != "synthetic"
    need_hf = m["generation"]["provider"] == "higgsfield"
    need_print = m["printer"]["driver"] == "windows"
    for mod, label, needed in (("brainflow", "brainflow (Muse 2)", need_eeg),
                               ("win32print", "pywin32 (DNP 인쇄)", need_print),
                               ("higgsfield_client", "higgsfield_client (이미지 업로드)", need_hf),
                               ("fastapi", "fastapi", True), ("uvicorn", "uvicorn", True)):
        ok = _has_module(mod)
        row("패키지", label, ok, "설치됨" if ok else ("없음" + ("" if needed else " (이 모드에서는 안 씀)")),
            warn_only=not needed)

    def present(*names):
        return any(os.environ.get(n) for n in names)

    hf = cfg["video"].get("higgsfield", {})
    hf_ok = present("HF_KEY") or (present(hf.get("api_key_env", "HF_API_KEY_ID"))
                                  and present(hf.get("api_secret_env", "HF_API_KEY_SECRET")))
    row("키", "Higgsfield 키", hf_ok, "있음" if hf_ok else "없음", warn_only=not need_hf)
    sb = present("SUPABASE_URL") and present("SUPABASE_KEY")
    row("키", "Supabase", True, f"{'있음' if sb else '없음'} (저장소: {m['storage'].get('backend')} → "
                                f"{'Supabase 시도' if sb else '파일 저장소'})")
    url_base = cfg["video"].get("image_url_base") or ""
    row("키", "이미지 URL", bool(url_base) or _has_module("higgsfield_client"),
        "image_url_base 사용" if url_base else "SDK 업로드 (higgsfield_client 필요)", warn_only=not need_hf)

    lib = load_library(cfg)
    for pid, p in lib.products.items():
        counts = [len(lib.images(pid, q)) for q in QUADRANTS]
        note = " ".join(f"{q}={n}" for q, n in zip(QUADRANTS, counts))
        demo_only = all(img.path.name.startswith("demo_") for q in QUADRANTS for img in lib.images(pid, q))
        if sum(counts) and demo_only:
            note += " (임시 이미지)"
        row("이미지", f"{pid}{' (자리)' if p.placeholder else ''}", all(counts), note,
            warn_only=p.placeholder or not real)
        fbs = lib.fallback_videos(pid)
        row("예비 영상", pid, bool(fbs), f"{len(fbs)}편", warn_only=not real or p.placeholder)
    for key in ("ad_video", "intro_video", "loading_video", "idle_video", "end_image"):
        p = media_path(cfg, key)
        if p is None:
            rows.append(("미디어", key, "INFO", "설정 안 함 (검정 화면)"))
            continue
        row("미디어", key, p.is_file(), f"{p} ({p.stat().st_size // 1024} KB)" if p.is_file() else f"없음: {p}",
            warn_only=not real)

    try:
        st = make_printer(cfg).status()
        row("프린터", m["printer"].get("name") if need_print else "시뮬레이션", st["ok"], st.get("message") or "",
            warn_only=not need_print)
    except Exception as e:  # noqa: BLE001
        row("프린터", "상태", False, str(e), warn_only=not need_print)

    try:
        c = load_consent(cfg)
        row("동의서", f"version {c['version']}", c["legal_reviewed"],
            "법무 검토 완료" if c["legal_reviewed"] else "초안 (legal_reviewed: false)", warn_only=not real)
    except Exception as e:  # noqa: BLE001
        row("동의서", "읽기", False, str(e))
    d = data_dir(cfg)
    row("저장", "data_dir", True, str(d))

    w = [max(len(r[i]) for r in rows) for i in range(3)]
    print(f"mindroom check  (mode={m['mode']}, 외부 호출 없음)")
    for r in rows:
        print(f"  [{r[2]:<4}] {r[0]:<{w[0]}}  {r[1]:<{w[1]}}  {r[3]}")
    fails = sum(1 for r in rows if r[2] == "FAIL")
    warns = sum(1 for r in rows if r[2] == "WARN")
    print(f"\n문제 {fails}건, 주의 {warns}건")
    return 1 if fails else 0


# ---------------------------------------------------------------- main
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="mindroom", description="mindroom 현장 운영 서버")
    ap.add_argument("--config", help="추가 설정 파일 (default → local → mode → 이 파일 순으로 병합)")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--mode", choices=["sim", "real"])
    common.add_argument("--config", dest="sub_config")

    r = sub.add_parser("run", parents=[common], help="서버 실행")
    r.add_argument("--eeg", choices=["sim", "real"])
    r.add_argument("--video", choices=["sim", "real"])
    r.add_argument("--printer", choices=["sim", "real"])
    r.add_argument("--port", type=int)
    r.add_argument("--open", action="store_true", help="기본 브라우저로 화면 3개를 연다")
    r.set_defaults(func=cmd_run)

    d = sub.add_parser("demo-assets", parents=[common], help="임시 이미지·광고·인트로·예비 영상 만들기")
    d.add_argument("--force", action="store_true")
    d.set_defaults(func=cmd_demo_assets)

    p = sub.add_parser("print-test", parents=[common], help="견본 카드를 그려 설정된 프린터로 출력")
    p.add_argument("--name", default="홍길동")
    p.add_argument("--printer", choices=["sim", "real"])
    p.set_defaults(func=cmd_print_test)

    c = sub.add_parser("check", parents=[common], help="장비·자산·키 점검 (외부 호출 없음)")
    c.set_defaults(func=cmd_check)
    return ap


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
