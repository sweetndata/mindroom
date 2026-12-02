# %% [markdown]
# # 02. LED 색보정 A/B
# 같은 클립을 여러 grade 로 후처리해 나란히 붙인 비교 영상을 만든다 -> LED 에 띄워 현장에서 선택.

# %%
from pathlib import Path

from luvfume.config import load_config, resolve_path
from luvfume.display.spec import display_spec
from luvfume.video.ffmpeg import ENCODE, run
from luvfume.video.mock import kenburns
from luvfume.video.postprocess import fit_filter, grade_filter

cfg = load_config()
out = resolve_path("outputs/grade_ab")
out.mkdir(parents=True, exist_ok=True)
imgs = sorted(resolve_path(cfg["paths"]["images_dir"]).rglob("*.jpg"))
src = kenburns(imgs[0], out / "src.mp4", 4) if imgs else Path("clip.mp4")

# %%
GRADES = {
    "A_none": {"contrast": 1.0, "saturation": 1.0, "gamma": 1.0, "vibrance": 0, "sharpen": 0},
    "B_default": cfg["postprocess"]["grade"],
    "C_punchy": {"contrast": 1.12, "saturation": 1.5, "gamma": 0.92, "vibrance": 0.4, "sharpen": 0.6},
}
w, h = display_spec(cfg).canvas_px
cw = w // len(GRADES)  # 세로 띠로 나란히
filters, labels = [], []
for i, (name, g) in enumerate(GRADES.items()):
    filters.append(f"[0:v]{fit_filter((1080, 1920), (w, h), 1080)},{grade_filter(g)},crop={cw}:{h}:{i * cw}:0[v{i}]")
    labels.append(f"[v{i}]")
fc = ";".join(filters) + f";{''.join(labels)}hstack=inputs={len(GRADES)}[v]"
run(["-i", str(src), "-filter_complex", fc, "-map", "[v]", *ENCODE, "-crf", "14", str(out / "ab.mp4")])
print("->", out / "ab.mp4", list(GRADES))
