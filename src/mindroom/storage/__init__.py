"""저장소 선택. auto = Supabase 를 만들고 ping 까지 성공해야 채택, 아니면 파일 저장소."""
from __future__ import annotations

import logging

from luvfume.config import resolve_path

from ..settings import data_dir, mr
from .base import Store, StoreUnavailable
from .files import FileStore
from .supabase import SupabaseStore

log = logging.getLogger(__name__)

__all__ = ["Store", "StoreUnavailable", "FileStore", "SupabaseStore", "make_store"]


def make_store(cfg: dict) -> Store:
    scfg = mr(cfg).get("storage") or {}
    backend = scfg.get("backend") or "auto"
    if backend in ("auto", "supabase"):
        try:
            store = SupabaseStore(cfg)
            store.ping()
            return store
        except (StoreUnavailable, NotImplementedError) as e:
            # 명시적으로 supabase 를 골랐어도 현장은 멈추지 않는다 → 파일 저장소
            (log.warning if backend == "supabase" else log.info)("Supabase 미사용 → 파일 저장소: %s", e or "미구현")
    mirror = scfg.get("mirror_dir") or ""
    return FileStore(data_dir(cfg), resolve_path(mirror) if mirror else None)
