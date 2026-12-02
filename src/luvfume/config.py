"""YAML 설정 로딩.

병합 순서: `default.yaml` -> `local.yaml`(PC 별, 선택) -> `--config` 로 준 파일 -> CLI 인자.
`local.yaml` 은 경로 같은 PC 설정을 담으므로 `--config` 를 줘도 항상 먼저 적용된다.
"""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = ROOT / "config" / "default.yaml"


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path: str | Path | None = None, overrides: dict | None = None) -> dict[str, Any]:
    load_dotenv(ROOT / ".env.local")   # 먼저 읽은 값이 이긴다 -> .env.local 이 .env 를 덮음
    load_dotenv(ROOT / ".env")
    with open(DEFAULT_CONFIG, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    # 병합 순서: default(공통) -> local(이 PC) -> --config(이번 작업) -> CLI 인자
    # local 을 항상 먼저 깔아야 --config 를 줘도 경로 같은 PC 설정이 유지된다.
    local = ROOT / "config" / "local.yaml"
    if local.exists() and Path(path or "").resolve() != local.resolve():
        with open(local, encoding="utf-8") as f:
            cfg = _deep_merge(cfg, yaml.safe_load(f) or {})
    if path is not None:
        with open(path, encoding="utf-8") as f:
            cfg = _deep_merge(cfg, yaml.safe_load(f) or {})
    if overrides:
        cfg = _deep_merge(cfg, overrides)
    return cfg


def resolve_path(p: str | Path) -> Path:
    """설정의 상대 경로는 프로젝트 루트 기준."""
    p = Path(p)
    return p if p.is_absolute() else ROOT / p
