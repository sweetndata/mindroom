"""mindroom 설정 로딩과 경로 해석.

병합 순서: default.yaml → config/local.yaml(PC별) → config/mode_<mode>.yaml → config_path(--config) → overrides(CLI).
상대 경로는 `luvfume.config.resolve_path` 로 프로젝트 루트 기준 해석한다.
"""
from __future__ import annotations

from pathlib import Path

import yaml

from luvfume.config import ROOT, _deep_merge, load_config, resolve_path

MEDIA_KEYS = ("ad_video", "intro_video", "loading_video", "idle_video", "end_image", "fallback_dir")


def _read_yaml(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _config_file(config_path: str | Path) -> Path:
    p = Path(config_path)
    if not p.exists() and not p.is_absolute():
        p = resolve_path(p)   # 작업 폴더가 루트가 아니어도 "config/test_soak.yaml" 이 통하게
    return p


def load_settings(mode: str | None = None, config_path: str | None = None, overrides: dict | None = None) -> dict:
    """mode 가 None 이면 (default → local → config_path → overrides) 의 mindroom.mode 를 쓴다."""
    extra = _read_yaml(_config_file(config_path)) if config_path else {}
    later = _deep_merge(extra, overrides or {})   # config_path 뒤에 overrides
    if mode is None:
        mode = (load_config(None, later).get("mindroom") or {}).get("mode") or "sim"
    mode_file = ROOT / "config" / f"mode_{mode}.yaml"
    if not mode_file.exists():
        raise ValueError(f"알 수 없는 mode: {mode!r} ({mode_file} 없음)")
    cfg = load_config(None, _deep_merge(_read_yaml(mode_file), later))
    cfg.setdefault("mindroom", {})["mode"] = mode
    return cfg


def mr(cfg: dict) -> dict:
    return cfg["mindroom"]


def data_dir(cfg: dict) -> Path:
    """storage.data_dir. 비면 <paths.sessions_dir 의 부모>/mindroom."""
    d = (mr(cfg).get("storage") or {}).get("data_dir") or ""
    if d:
        return resolve_path(d)
    return resolve_path(cfg["paths"]["sessions_dir"]).parent / "mindroom"


def media_root(cfg: dict) -> Path:
    return resolve_path(mr(cfg)["media"]["root"])


def media_path(cfg: dict, key: str) -> Path | None:
    """media.<key> 를 media.root 기준으로 해석. 값이 "" 이면 None."""
    if key not in MEDIA_KEYS:
        raise KeyError(f"알 수 없는 media 키: {key}")
    v = mr(cfg)["media"].get(key) or ""
    return media_root(cfg) / v if v else None
