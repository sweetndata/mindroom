"""luvfume CLI.

  luvfume led-spec                       디스플레이 픽셀/비율/crop 계산
  luvfume demo-assets                    데모 이미지(감정별) + LED 테스트 패턴 생성
  luvfume catalog                        data/images 스캔 -> data/catalog.csv
  luvfume eeg-check [--seconds 20]       Muse 연결 + 채널 접촉 품질 확인
  luvfume record                         시향 프로토콜 녹화 -> .npz
  luvfume analyze FILE.npz               특징/감정 분석
  luvfume generate IMAGE [--emotion joy] 영상 1개 생성 + 후처리 (API 테스트)
  luvfume postprocess VIDEO              후처리만 (색보정/루프 실험)
  luvfume run [--simulate] [--display]   전체 파이프라인
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
from pathlib import Path

from .config import load_config, resolve_path


def _end_frame(args, img: Path, v: dict) -> Path | None:
    """엔딩 프레임. --end-image 가 있으면 그 이미지, 없으면 루프 설정에 따라 시작 이미지 재사용."""
    if getattr(args, "end_image", None):
        return Path(args.end_image)
    return img if v["loop_seamless_first_last"] else None


def _outputs(cfg) -> Path:
    """CLI 산출물 폴더. 네트워크 공유는 쓰기가 느리므로 local.yaml 로 로컬 디스크를 지정할 수 있다."""
    return resolve_path(cfg["paths"].get("outputs_dir", "outputs"))


def _cfg(args):
    over = {}
    if getattr(args, "provider", None):
        over.setdefault("video", {})["provider"] = args.provider
    if getattr(args, "source", None):
        over.setdefault("eeg", {})["source"] = args.source
    return load_config(args.config, over)


def cmd_led_spec(args):
    from .display.spec import display_spec

    cfg = _cfg(args)
    for name in cfg["display"]["profiles"]:
        print(display_spec(cfg, name).report(), "\n")


def cmd_demo_assets(args):
    from .catalog import build_catalog
    from .demo_assets import make_demo_images, make_led_test_patterns
    from .display.spec import display_spec

    cfg = _cfg(args)
    images = resolve_path(cfg["paths"]["images_dir"])
    n = make_demo_images(images, args.per_emotion)
    print(f"데모 이미지 {n}장 -> {images}")
    pats = make_led_test_patterns(_outputs(cfg) / "led_test_patterns", display_spec(cfg).canvas_px)
    print(f"LED 테스트 패턴 {len(pats)}장 -> {pats[0].parent}")
    print(f"catalog {build_catalog(images, resolve_path(cfg['paths']['catalog']))}개 항목")


def cmd_catalog(args):
    from .catalog import build_catalog

    cfg = _cfg(args)
    n = build_catalog(resolve_path(cfg["paths"]["images_dir"]), resolve_path(cfg["paths"]["catalog"]))
    print(f"{n}개 항목 -> {cfg['paths']['catalog']}")


def cmd_eeg_check(args):
    from .eeg.preprocess import channel_quality
    from .eeg.recorder import Recorder
    from .eeg.sources import make_source

    cfg = _cfg(args)
    rec = Recorder(make_source(cfg))
    rec.start()
    try:
        for i in range(int(args.seconds)):
            rec.wait(1.0)
            q = channel_quality(rec.snapshot(), seconds=4)
            line = "  ".join(f"{ch}:{v['status']:<7}({v['std_uv']})" for ch, v in q.items())
            print(f"{i + 1:>3}s  {line}", flush=True)
    finally:
        rec.source.stop()


def cmd_record(args):
    from datetime import datetime

    from .eeg.recorder import run_protocol
    from .eeg.sources import make_source

    cfg = _cfg(args)
    rec = run_protocol(make_source(cfg), cfg["eeg"]["protocol"])
    out = Path(args.out or _outputs(cfg) / f"rec_{datetime.now():%Y%m%d_%H%M%S}.npz")
    rec.save(out)
    print(f"{rec.duration:.1f}s, markers={len(rec.markers)} -> {out}")


def cmd_analyze(args):
    from .eeg.features import extract_features
    from .eeg.types import EEGRecording
    from .emotion import analyze

    cfg = _cfg(args)
    rec = EEGRecording.load(args.file)
    f = extract_features(rec, cfg["eeg"])
    e = analyze(f, cfg)
    d = f.to_dict()
    d.pop("erp", None), d.pop("erp_times", None)   # 윈도우 방식에는 ERP 파형이 없다
    print(json.dumps({"features": d, "emotion": e.to_dict()}, ensure_ascii=False, indent=2))


def cmd_generate(args):
    from .catalog import ImageItem
    from .display.spec import display_spec
    from .video import VideoRequest, make_provider
    from .video.postprocess import postprocess
    from .video.prompt import build_prompt

    cfg = _cfg(args)
    v = cfg["video"]
    # 레퍼런스 프롬프트가 설정과 다른 길이/비율을 요구할 때 그 자리에서 덮어쓴다
    for flag, key in (("duration", "duration_s"), ("aspect_ratio", "aspect_ratio"),
                      ("resolution", "resolution")):
        val = getattr(args, flag, None)
        if val:
            v[key] = val
    img = Path(args.image)
    item = ImageItem("adhoc", img.name, args.emotion, 0, 0, args.prompt or "")
    # --raw-prompt: 직접 쓴 프롬프트를 그대로 보낸다. build_prompt 는 스타일과
    # "Seamless loop, no cuts." 를 덧붙이는데, 엔딩 프레임이 시작과 다른 1-shot 테스트에서는 방해가 된다.
    if args.raw_prompt:
        rp = Path(args.raw_prompt)
        prompt = rp.read_text(encoding="utf-8").strip() if rp.is_file() else args.raw_prompt
    else:
        prompt = build_prompt(item, args.emotion, v["prompt_style"])
    print("prompt:", prompt)
    out_dir = (resolve_path(args.out) if getattr(args, "out", None)
               else _outputs(cfg) / f"gen_{img.stem}_{v['provider']}")
    raw = make_provider(cfg).generate(
        VideoRequest(img, prompt, v["negative_prompt"], v["duration_s"], v["aspect_ratio"], v["resolution"],
                     v["seed"], last_frame_path=_end_frame(args, img, v)),
        out_dir / "gen_raw.mp4", on_status=lambda j, dt: print(f"  {j.status} {dt:.0f}s", flush=True))
    if getattr(args, "no_postprocess", False):
        # 생성 원본만 본다. 비율이 LED 캔버스와 다른 레퍼런스 테스트에서는 crop 이 의미가 없다.
        print("->", raw)
        return
    out = postprocess(raw, out_dir, display_spec(cfg).canvas_px, cfg["postprocess"])
    print("->", out["final"])


def cmd_postprocess(args):
    from .display.spec import display_spec
    from .video.postprocess import postprocess

    cfg = _cfg(args)
    pp = cfg["postprocess"]
    if args.loop_mode:
        pp["loop_mode"] = args.loop_mode
    if args.saturation:
        pp["grade"]["saturation"] = args.saturation
    src = Path(args.video)
    out = postprocess(src, Path(args.out or src.parent / f"{src.stem}_pp"), display_spec(cfg, args.profile).canvas_px, pp)
    print("->", out["final"])


def cmd_run(args):
    from .eeg.recorder import simulate_recording
    from .pipeline import Popup

    cfg = _cfg(args)
    popup = Popup(cfg, seed=args.seed)
    player = None
    if args.display:
        from .display.player import player_from_config

        player = player_from_config(cfg, windowed=args.windowed)

    def sessions():
        for i in range(args.repeat):
            rec = None
            if args.simulate:
                import random
                rec = simulate_recording(cfg, random.uniform(-1, 1), random.uniform(-1, 1), seed=i)
            elif i > 0:
                input("다음 피험자 준비되면 Enter ...")
            try:
                r = popup.run_session(rec,
                                      on_image=(lambda p: player.send("image", p)) if player else None,
                                      on_video=(lambda p: player.send("video", p)) if player else None)
            except Exception:  # noqa: BLE001 - 한 세션의 실패가 루프(현장)를 멈추면 안 된다
                import traceback
                print(f"[session {i + 1}] 실패 -> 다음 세션으로:\n{traceback.format_exc()}", file=sys.stderr)
                continue
            print(f"=> {r.emotion['label']} / {r.image['file']} / {r.video} (fallback={r.fallback_used})")
        if player and not args.keep_open:
            player.send("quit")

    if player:
        t = threading.Thread(target=sessions, daemon=True)
        t.start()
        player.run()  # pygame 은 메인 스레드
    else:
        sessions()


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="luvfume")
    p.add_argument("--config", help="추가 설정 YAML (default.yaml 위에 병합)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("led-spec").set_defaults(fn=cmd_led_spec)
    s = sub.add_parser("demo-assets"); s.add_argument("--per-emotion", type=int, default=6); s.set_defaults(fn=cmd_demo_assets)
    sub.add_parser("catalog").set_defaults(fn=cmd_catalog)
    s = sub.add_parser("eeg-check"); s.add_argument("--seconds", type=float, default=20)
    s.add_argument("--source"); s.set_defaults(fn=cmd_eeg_check)
    s = sub.add_parser("record"); s.add_argument("--out"); s.add_argument("--source"); s.set_defaults(fn=cmd_record)
    s = sub.add_parser("analyze"); s.add_argument("file"); s.set_defaults(fn=cmd_analyze)
    s = sub.add_parser("generate"); s.add_argument("image"); s.add_argument("--emotion", default="dreamy")
    s.add_argument("--prompt"); s.add_argument("--provider")
    s.add_argument("--out", help="출력 폴더 (같은 이미지를 조건만 바꿔 여러 번 뽑을 때 지정)")
    s.add_argument("--raw-prompt", help="프롬프트 전문 또는 그 텍스트 파일 경로 (스타일/루프 문구를 덧붙이지 않음)")
    s.add_argument("--end-image", help="엔딩 프레임 이미지 (시작과 다른 끝 장면으로 1-shot 생성)")
    s.add_argument("--duration", type=int, help="영상 길이(초). 설정값을 덮어씀")
    s.add_argument("--aspect-ratio", help="예: 16:9, 9:16. 설정값을 덮어씀")
    s.add_argument("--resolution", help="예: 480p, 720p, 1080p. 설정값을 덮어씀")
    s.add_argument("--no-postprocess", action="store_true", help="LED crop/보정 없이 생성 원본만 둔다")
    s.set_defaults(fn=cmd_generate)
    s = sub.add_parser("postprocess"); s.add_argument("video"); s.add_argument("--out")
    s.add_argument("--loop-mode", choices=["concat", "crossfade", "pingpong"]); s.add_argument("--saturation", type=float)
    s.add_argument("--profile"); s.set_defaults(fn=cmd_postprocess)
    s = sub.add_parser("run")
    s.add_argument("--simulate", action="store_true", help="합성 EEG 사용 (하드웨어 없이)")
    s.add_argument("--display", action="store_true", help="LED 플레이어 창 띄우기 (pygame)")
    s.add_argument("--windowed", action="store_true"); s.add_argument("--keep-open", action="store_true")
    s.add_argument("--repeat", type=int, default=1); s.add_argument("--seed", type=int)
    s.add_argument("--provider"); s.add_argument("--source"); s.set_defaults(fn=cmd_run)

    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
