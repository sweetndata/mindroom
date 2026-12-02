"""생성 영상 후처리: 업스케일 -> LED 비율 crop -> 색 보정(쨍하게) -> 루프 x N.

LED 캔버스(P2.5, 640x1024 = 5:8)는 세로형. 생성은 9:16(1080x1920) 으로 받고
상하를 약 10% 잘라 5:8 로 맞춘 뒤 캔버스 해상도로 내린다.
"""
from __future__ import annotations

from pathlib import Path

from .ffmpeg import ENCODE, probe, run


def grade_filter(g: dict) -> str:
    parts = [f"eq=contrast={g['contrast']}:saturation={g['saturation']}:gamma={g['gamma']}"]
    if g.get("vibrance"):
        parts.append(f"vibrance=intensity={g['vibrance']}")
    if g.get("sharpen"):
        parts.append(f"unsharp=5:5:{g['sharpen']}:5:5:0")
    return ",".join(parts)


def fit_filter(src_size: tuple[int, int], out_size: tuple[int, int], upscale_to: int) -> str:
    """중앙 crop 으로 out 비율에 맞추고 out 크기로 lanczos 스케일. 짧은 변이 upscale_to 미만이면 먼저 업스케일."""
    sw, sh = src_size
    ow, oh = out_size
    chain = []
    if min(sw, sh) < upscale_to:
        k = upscale_to / min(sw, sh)
        sw, sh = int(round(sw * k / 2) * 2), int(round(sh * k / 2) * 2)
        chain.append(f"scale={sw}:{sh}:flags=lanczos")
    target = ow / oh
    if sw / sh > target:          # 너무 넓음 -> 좌우 crop
        cw, ch = int(sh * target) // 2 * 2, sh
    else:                         # 너무 높음 -> 상하 crop
        cw, ch = sw, int(sw / target) // 2 * 2
    chain.append(f"crop={cw}:{ch}")
    chain.append(f"scale={ow}:{oh}:flags=lanczos")
    return ",".join(chain)


def master_clip(src: Path, dst: Path, out_size: tuple[int, int], pp: dict) -> Path:
    """루프 1회분 클립: fit + grade + fps 통일."""
    info = probe(src)
    vf = ",".join([
        fit_filter(info["size"], out_size, pp["upscale_to"]),
        grade_filter(pp["grade"]),
        f"fps={pp['fps']}",
        "setsar=1",
    ])
    run(["-i", str(src), "-vf", vf, *ENCODE, "-crf", str(pp["crf"]), str(dst)])
    return dst


def make_loopable(src: Path, dst: Path, mode: str, crossfade_s: float, crf: int) -> Path:
    """이음매 처리.
    concat    : 그대로 (첫=끝 프레임으로 생성된 경우)
    crossfade : 끝 c초를 처음 c초와 교차 -> 길이 D-c, 끝이 시작으로 자연스럽게 이어짐
    pingpong  : 정방향 + 역방향 (항상 seamless, 단 역재생이 어색할 수 있음)
    """
    if mode == "concat":
        run(["-i", str(src), "-c", "copy", str(dst)])
        return dst
    D = probe(src)["duration"]
    if mode == "crossfade":
        c = min(crossfade_s, D / 4)
        fc = (
            f"[0:v]split[a][b];"
            f"[a]trim=start={c},setpts=PTS-STARTPTS[main];"
            f"[b]trim=end={c},setpts=PTS-STARTPTS[head];"
            f"[main][head]xfade=transition=fade:duration={c}:offset={D - 2 * c}[v]"
        )
    elif mode == "pingpong":
        fc = "[0:v]split[a][b];[b]reverse[r];[a][r]concat=n=2:v=1[v]"
    else:
        raise ValueError(f"unknown loop_mode {mode}")
    run(["-i", str(src), "-filter_complex", fc, "-map", "[v]", *ENCODE, "-crf", str(crf), str(dst)])
    return dst


def repeat(src: Path, dst: Path, n: int) -> Path:
    run(["-stream_loop", str(n - 1), "-i", str(src), "-c", "copy", "-movflags", "+faststart", str(dst)])
    return dst


def master_personal(src: Path, dst: Path, out_size: tuple[int, int], pp: dict, repeat: int = 2,
                    fade_in_s: float = 1.2, fade_out_s: float = 1.0, black_gap_s: float = 0.4) -> Path:
    """mindroom 개인화 영상 한 파일: (페이드인 · 원본 · 페이드아웃) x repeat, 회차 사이 검정 black_gap_s.

    fit + grade 는 기존 `fit_filter` / `grade_filter`. H.264 yuv420p, 무음.
    길이 = repeat x 원본 + (repeat - 1) x black_gap_s  (8 s, 2회 -> 16.4 s).
    LED 화면은 이 파일을 1회만 재생한다 (반복·페이드는 여기서 굽는다).
    """
    info = probe(src)
    D = float(info["duration"])
    ow, oh = out_size
    fps = pp["fps"]
    repeat = max(1, int(repeat))
    fi = max(0.0, min(fade_in_s, D / 2))
    fo = max(0.0, min(fade_out_s, D / 2))
    base = ",".join([
        fit_filter(info["size"], out_size, pp["upscale_to"]),
        grade_filter(pp["grade"]),
        f"fps={fps}", "setsar=1", "format=yuv420p",
        f"trim=duration={D}", "setpts=PTS-STARTPTS",
    ])
    parts = [f"[0:v]{base},split={repeat}" + "".join(f"[s{i}]" for i in range(repeat))]
    seq = []
    for i in range(repeat):
        fades = []
        if fi > 0:
            fades.append(f"fade=t=in:st=0:d={fi}")
        if fo > 0:
            fades.append(f"fade=t=out:st={max(0.0, D - fo):.3f}:d={fo}")
        parts.append(f"[s{i}]{','.join(fades) or 'null'},setpts=PTS-STARTPTS[p{i}]")
        seq.append(f"[p{i}]")
        if i < repeat - 1 and black_gap_s > 0:
            parts.append(f"color=c=black:s={ow}x{oh}:r={fps}:d={black_gap_s},format=yuv420p,setsar=1[g{i}]")
            seq.append(f"[g{i}]")
    parts.append(f"{''.join(seq)}concat=n={len(seq)}:v=1:a=0[v]")
    dst.parent.mkdir(parents=True, exist_ok=True)
    # 현장에서는 손님이 기다리는 동안 굽는다 -> 인코딩 속도가 중요하다. ENCODE 의 preset(slow)을 설정값으로 바꾼다.
    preset = str(pp.get("personal_preset") or "fast")
    enc = [preset if (i > 0 and ENCODE[i - 1] == "-preset") else x for i, x in enumerate(ENCODE)]
    run(["-i", str(src), "-filter_complex", ";".join(parts), "-map", "[v]",
         *enc, "-crf", str(pp.get("personal_crf", pp["crf"])), str(dst)])
    return dst


def postprocess(src: Path, out_dir: Path, out_size: tuple[int, int], pp: dict) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    clip = master_clip(src, out_dir / "clip_graded.mp4", out_size, pp)
    loop = make_loopable(clip, out_dir / "clip_loop.mp4", pp["loop_mode"], pp["crossfade_s"], pp["crf"])
    reps = pp["repeat"] if pp["loop_mode"] != "pingpong" else max(1, pp["repeat"] // 2)
    final = repeat(loop, out_dir / "final.mp4", reps)
    return {"graded": clip, "loop": loop, "final": final}
