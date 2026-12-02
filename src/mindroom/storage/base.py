"""저장소 인터페이스. 익명 세션 기록과 개인정보(이름·서명)는 서로 다른 곳에 둔다."""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class StoreUnavailable(Exception):
    """저장소를 쓸 수 없음(설정 없음·연결 실패). make_store 가 파일 저장소로 넘어간다."""


class Store(ABC):
    name: str = ""   # "files" | "supabase"

    @abstractmethod
    def save_session(self, sid: str, record: dict) -> None:
        """익명 기록(덮어쓰기). 이름을 넣지 않는다."""

    @abstractmethod
    def load_session(self, sid: str) -> dict | None: ...

    @abstractmethod
    def save_private(self, sid: str, record: dict, signature_png: bytes | None) -> None: ...

    @abstractmethod
    def session_dir(self, sid: str, *, create: bool = True) -> Path:
        """create=True 면 만들어서 반환, False 면 경로만 (아무것도 만들지 않음). 잘못된 sid 는 ValueError."""

    @abstractmethod
    def private_dir(self, sid: str, *, create: bool = True) -> Path: ...

    @abstractmethod
    def list_sessions(self, limit: int = 50) -> list[dict]:
        """최신순 요약."""

    @abstractmethod
    def close_dangling(self) -> int:
        """ended_at 없는 세션을 aborted 로 마감. 마감한 수."""

    @abstractmethod
    def purge_expired(self, retention_days: int) -> int:
        """sessions·private 모두. 지운 세션 수."""

    @abstractmethod
    def mirror(self, sid: str) -> None:
        """mirror_dir 로 복사. 없거나 실패하면 조용히 넘어감."""
