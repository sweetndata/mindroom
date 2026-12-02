"""mindroom.settings: 병합 순서, mode 파일, 경로 해석."""
from pathlib import Path

import pytest

from mindroom.settings import data_dir, load_settings, media_path, media_root, mr


def test_default_mode_is_sim_and_mode_file_applies():
    cfg = load_settings()
    assert mr(cfg)["mode"] == "sim"
    assert cfg["eeg"]["source"] == "synthetic"
    assert mr(cfg)["generation"]["provider"] == "sim"
    assert mr(cfg)["demo"]["ad_s"] == 15          # mode_sim.yaml 이 default(60)를 덮음
    assert mr(cfg)["demo"]["loading_s"] == 6      # 덮지 않은 값은 default 그대로


def test_real_mode():
    cfg = load_settings("real")
    assert mr(cfg)["mode"] == "real"
    assert cfg["video"]["higgsfield"]["model"] == "kling-video/v4.0-flash/image-to-video"
    assert cfg["video"]["provider"] == "higgsfield"
    assert mr(cfg)["printer"]["driver"] == "windows"
    assert mr(cfg)["generation"]["provider"] == "higgsfield"
    assert cfg["eeg"]["source"] == "brainflow"


def test_order_mode_then_config_then_overrides():
    cfg = load_settings("sim", "config/test_soak.yaml")
    assert mr(cfg)["demo"]["ad_s"] == 2           # --config 가 mode 파일을 이김
    assert mr(cfg)["generation"]["sim_delay_s"] == 1
    cfg = load_settings("sim", "config/test_soak.yaml", {"mindroom": {"demo": {"ad_s": 7}}})
    assert mr(cfg)["demo"]["ad_s"] == 7           # CLI overrides 가 마지막


def test_mode_from_merged_result_when_none():
    cfg = load_settings(None, overrides={"mindroom": {"mode": "real"}})
    assert mr(cfg)["mode"] == "real"
    assert mr(cfg)["printer"]["driver"] == "windows"


def test_overrides_can_beat_mode_file():
    cfg = load_settings("real", overrides={"mindroom": {"printer": {"driver": "sim"}}})
    assert mr(cfg)["printer"]["driver"] == "sim"
    assert mr(cfg)["mode"] == "real"


def test_unknown_mode():
    with pytest.raises(ValueError):
        load_settings("nope")


def test_paths(tmp_path):
    cfg = load_settings("sim", overrides={"paths": {"sessions_dir": str(tmp_path / "x" / "sessions")},
                                          "mindroom": {"media": {"root": str(tmp_path / "media")}}})
    assert data_dir(cfg) == tmp_path / "x" / "mindroom"
    assert media_root(cfg) == tmp_path / "media"
    assert media_path(cfg, "ad_video") == tmp_path / "media" / "ad.mp4"
    assert media_path(cfg, "fallback_dir") == tmp_path / "media" / "fallback"
    assert media_path(cfg, "idle_video") is None   # "" → None
    with pytest.raises(KeyError):
        media_path(cfg, "bogus")
    cfg = load_settings("sim", overrides={"mindroom": {"storage": {"data_dir": str(tmp_path / "dd")}}})
    assert data_dir(cfg) == tmp_path / "dd"
    cfg = load_settings("sim", overrides={"mindroom": {"storage": {"data_dir": "data/mr"}}})
    assert data_dir(cfg).parts[-2:] == ("data", "mr") and Path(data_dir(cfg)).is_absolute()
