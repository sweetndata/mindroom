# %% [markdown]
# # 01. EEG 탐색: 녹화 파일의 ERP / 스펙트럼 / FA 안정성
# VS Code/Cursor 에서 셀(# %%) 단위 실행. 필요: `uv pip install -e ".[research]"`
# 실제 녹화가 없으면 합성 데이터로 동작합니다.

# %%
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

from luvfume.config import load_config, resolve_path
from luvfume.eeg.features import extract_features
from luvfume.eeg.preprocess import preprocess
from luvfume.eeg.recorder import simulate_recording
from luvfume.eeg.types import EEGRecording
from luvfume.emotion import analyze

cfg = load_config()
recs = sorted(resolve_path("data/sessions").glob("*/eeg_raw.npz")) + sorted(resolve_path("outputs").glob("rec_*.npz"))
rec = EEGRecording.load(recs[-1]) if recs else simulate_recording(cfg, valence=0.6, arousal=0.5)
print(rec.channels, f"{rec.duration:.1f}s", [(round(m.t, 1), m.label) for m in rec.markers])

# %% 원신호 + 마커
clean = preprocess(rec, cfg["eeg"]["preprocess"])
t = np.arange(clean.data.shape[1]) / rec.fs
fig, axes = plt.subplots(len(rec.channels), 1, figsize=(14, 7), sharex=True)
for ax, ch, x in zip(axes, rec.channels, clean.data):
    ax.plot(t, x, lw=0.5)
    ax.set_ylabel(ch)
    for m in rec.markers:
        ax.axvline(m.t, color="r" if m.label == "sniff" else "g", lw=0.8)
plt.tight_layout()

# %% ERP + 특징
f = extract_features(rec, cfg["eeg"])
e = analyze(f, cfg)
plt.figure(figsize=(8, 3))
plt.plot(f.erp_times, f.erp)
plt.axvspan(*cfg["eeg"]["epoch"]["p300_window"], alpha=0.2)
plt.axvline(0, color="k")
plt.title(f"ERP ({'/'.join(cfg['eeg']['epoch']['p300_channels'])}), n={f.n_trials}")
print({k: round(v, 3) for k, v in f.to_dict().items() if isinstance(v, float)})
print("z:", {k: round(v, 2) for k, v in f.z.items()})
print("emotion:", e)

# %% FAA 안정성: band_window 길이에 따른 FAA 변화 (창이 짧을수록 분산 ↑)
import copy

for win in [0.6, 1.2, 2.0, 3.0]:
    c = copy.deepcopy(cfg["eeg"])
    c["epoch"]["tmax"] = max(win, c["epoch"]["tmax"])
    c["epoch"]["band_window"] = [0.0, win]
    vals = [extract_features(simulate_recording(cfg, 0.6, 0.3, seed=s), c).z.get("faa", np.nan) for s in range(10)]
    print(f"window {win:.1f}s  z_FAA mean={np.mean(vals):+.2f} sd={np.std(vals):.2f}")
