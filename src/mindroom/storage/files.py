"""파일 저장소.

data_dir/sessions/<sid>/session.json (+ 영상·npz)      — 익명
data_dir/private/<sid>/{person.json, signature.png, card.png}   — 이름·서명 (분리 보관)
mirror_dir/sessions/<sid>/                              — 익명 폴더만 복사 (private 은 절대 미러하지 않는다)
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from .base import Store

log = logging.getLogger(__name__)

SESSION_FILE = "session.json"
PERSON_FILE = "person.json"
SIGNATURE_FILE = "signature.png"

SID_RE = re.compile(r"^\d{8}_\d{6}_\d{3}$")
REPLACE_RETRIES = 5
REPLACE_BACKOFF_S = 0.05
SCRUB_KEYS = frozenset({"name", "signature", "signature_png"})   # 익명 기록에 들어가면 안 되는 키
SCRUB_KEEP = frozenset({"product", "timeline"})                   # product.name 은 상품명, timeline.name 은 '이름 입력' 단계의 시각이라 남긴다


def check_sid(sid: str) -> str:
    """sid 형식("YYYYMMDD_HHMMSS_mmm")이 아니면 ValueError (경로 조작 방지)."""
    if not isinstance(sid, str) or not SID_RE.fullmatch(sid):
        raise ValueError(f"잘못된 세션 id: {sid!r}")
    return sid


def _atomic_write(path: Path, data: bytes) -> None:
    """같은 폴더의 고유 임시 파일에 쓰고 os.replace. Windows 에서 대상이 열려 있으면 잠깐씩 다시 시도한다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_bytes(data)
        for attempt in range(REPLACE_RETRIES):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == REPLACE_RETRIES - 1:
                    raise
                time.sleep(REPLACE_BACKOFF_S * (attempt + 1))
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _write_json(path: Path, obj: dict) -> None:
    _atomic_write(path, json.dumps(obj, ensure_ascii=False, indent=1, default=str).encode("utf-8"))


def _scrub(obj, keep: bool = False):
    """이름·서명 키를 어느 깊이에서든 지운다. product 객체 안은 그대로 둔다."""
    if keep:
        return obj
    if isinstance(obj, dict):
        return {k: _scrub(v, k in SCRUB_KEEP) for k, v in obj.items() if k not in SCRUB_KEYS}
    if isinstance(obj, (list, tuple)):
        return [_scrub(v) for v in obj]
    return obj


def _sid_time(sid: str) -> datetime | None:
    """sid = "YYYYMMDD_HHMMSS_xxx" → 시작 시각."""
    try:
        return datetime.strptime(sid[:15], "%Y%m%d_%H%M%S")
    except ValueError:
        return None


class FileStore(Store):
    name = "files"

    def __init__(self, data_dir: Path, mirror_dir: Path | None = None):
        self.data_dir = Path(data_dir)
        self.mirror_dir = Path(mirror_dir) if mirror_dir else None
        self.sessions_root = self.data_dir / "sessions"
        self.private_root = self.data_dir / "private"
        self.sessions_root.mkdir(parents=True, exist_ok=True)
        self.private_root.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.Lock()   # 같은 sid 를 여러 스레드가 저장해도 차례로

    # ---------------------------------------------------------------- 경로
    def session_dir(self, sid: str, *, create: bool = True) -> Path:
        d = self.sessions_root / check_sid(sid)
        if create:
            d.mkdir(parents=True, exist_ok=True)
        return d

    def private_dir(self, sid: str, *, create: bool = True) -> Path:
        d = self.private_root / check_sid(sid)
        if create:
            d.mkdir(parents=True, exist_ok=True)
        return d

    # ---------------------------------------------------------------- 기록
    def save_session(self, sid: str, record: dict) -> None:
        rec = _scrub(record)   # 익명 기록에는 이름·서명을 어느 깊이에도 두지 않는다
        with self._write_lock:
            _write_json(self.session_dir(sid) / SESSION_FILE, rec)

    def load_session(self, sid: str) -> dict | None:
        p = self.sessions_root / check_sid(sid) / SESSION_FILE
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def save_private(self, sid: str, record: dict, signature_png: bytes | None) -> None:
        with self._write_lock:
            d = self.private_dir(sid)
            _write_json(d / PERSON_FILE, record)
            if signature_png:
                _atomic_write(d / SIGNATURE_FILE, signature_png)

    def _sids(self) -> list[str]:
        return sorted((p.name for p in self.sessions_root.iterdir() if p.is_dir() and SID_RE.fullmatch(p.name)),
                      reverse=True)

    def list_sessions(self, limit: int = 50) -> list[dict]:
        out = []
        for sid in self._sids():
            if len(out) >= limit:
                break
            rec = self.load_session(sid)
            if rec is None:
                continue
            out.append({"session_id": sid, **rec})
        return out

    def close_dangling(self) -> int:
        n = 0
        now = datetime.now().isoformat(timespec="seconds")
        for sid in self._sids():
            rec = self.load_session(sid)
            if rec is None or rec.get("ended_at"):
                continue
            rec["aborted"] = True
            rec["ended_at"] = now
            try:
                self.save_session(sid, rec)
                n += 1
            except OSError:
                log.exception("미완 세션 마감 실패: %s", sid)
        return n

    def purge_expired(self, retention_days: int) -> int:
        """sid 의 시작 시각(없으면 폴더 수정 시각) 기준으로 retention_days 가 지난 세션을 지운다.
        미러의 sessions 도 같이 지우고, 예전 버전이 미러에 남긴 private 은 통째로 지운다."""
        if retention_days is None or retention_days <= 0:
            return 0
        cutoff = time.time() - retention_days * 86400
        removed: set[str] = set()
        roots = [(self.sessions_root, True), (self.private_root, True)]
        if self.mirror_dir is not None:
            roots.append((self.mirror_dir / "sessions", False))
        for root, count in roots:
            try:
                entries = list(root.iterdir())
            except OSError:
                continue                         # 미러가 없거나 접근 불가
            for d in entries:
                try:
                    if not d.is_dir():
                        continue
                    t = _sid_time(d.name)
                    ts = t.timestamp() if t else d.stat().st_mtime
                    if ts < cutoff:
                        shutil.rmtree(d)
                        if count:
                            removed.add(d.name)
                except OSError:
                    log.exception("보관 기간 지난 세션 삭제 실패: %s", d)
        if self.mirror_dir is not None:
            old_private = self.mirror_dir / "private"
            if old_private.exists():
                try:
                    shutil.rmtree(old_private)
                except OSError:
                    log.exception("미러의 private 삭제 실패: %s", old_private)
        return len(removed)

    def mirror(self, sid: str) -> None:
        """익명 sessions/<sid>/ 만 미러로 복사한다. private(이름·서명)은 복사하지 않는다."""
        if self.mirror_dir is None:
            return
        try:
            src = self.sessions_root / check_sid(sid)
            if src.is_dir():
                shutil.copytree(src, self.mirror_dir / "sessions" / sid, dirs_exist_ok=True)
        except Exception as e:  # noqa: BLE001 — 미러 실패는 운영을 멈추지 않는다
            log.warning("mirror 실패(무시): %s: %s", sid, e)
