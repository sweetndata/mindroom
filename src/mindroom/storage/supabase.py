"""Supabase 저장소 — 자리만 있다 (사용자 결정, 2026-12-02).

SUPABASE_URL / SUPABASE_KEY 환경변수가 없으면 StoreUnavailable. 있어도 모든 메서드와 ping() 은
NotImplementedError 라서 make_store(auto) 는 파일 저장소를 쓴다. 구현할 때 아래 스키마를 기준으로 한다.

제안 스키마 (익명 기록과 개인정보를 테이블부터 분리한다):

    create table sessions (
        session_id   text primary key,              -- "20261202_153000_123"
        started_at   timestamptz not null,
        ended_at     timestamptz,
        aborted      boolean not null default false,
        mode         text not null,                 -- sim | real
        product_id   text,
        quadrant     text,                          -- flutter | comfort | clarity | calm
        emotion      jsonb,                         -- {valence, arousal, confidence, source}
        eeg          jsonb,                         -- {origin, fallback_reason, valid_ratio ...}
        generation   jsonb,                         -- {source, image_id, prompt_id, elapsed_s ...}
        ad_metrics   jsonb,                         -- 광고 시청 중 지표 요약
        record       jsonb not null                 -- 전체 기록 원본
    );
    create index sessions_started_at_idx on sessions (started_at desc);

    create table private_persons (
        session_id      text primary key references sessions(session_id) on delete cascade,
        name            text not null,
        consent_version text not null,
        agreed          text[] not null,
        signed_at       timestamptz not null,
        signature_path  text,                       -- Storage 버킷(비공개) 경로. 이미지 자체는 DB 에 넣지 않는다
        card_path       text
    );
    -- private_persons 는 RLS 로 service role 만 읽고 쓴다. 보관 기간이 지나면 두 테이블 모두 삭제.
"""
from __future__ import annotations

import os
from pathlib import Path

from .base import Store, StoreUnavailable


class SupabaseStore(Store):
    name = "supabase"

    def __init__(self, cfg: dict):
        self.url = os.getenv("SUPABASE_URL") or ""
        self.key = os.getenv("SUPABASE_KEY") or ""
        if not (self.url and self.key):
            raise StoreUnavailable("SUPABASE_URL / SUPABASE_KEY 가 설정되지 않았습니다")
        self.cfg = cfg

    def ping(self) -> None:
        raise NotImplementedError("TODO")

    def save_session(self, sid: str, record: dict) -> None:
        raise NotImplementedError("TODO")

    def load_session(self, sid: str) -> dict | None:
        raise NotImplementedError("TODO")

    def save_private(self, sid: str, record: dict, signature_png: bytes | None) -> None:
        raise NotImplementedError("TODO")

    def session_dir(self, sid: str, *, create: bool = True) -> Path:
        raise NotImplementedError("TODO")

    def private_dir(self, sid: str, *, create: bool = True) -> Path:
        raise NotImplementedError("TODO")

    def list_sessions(self, limit: int = 50) -> list[dict]:
        raise NotImplementedError("TODO")

    def close_dangling(self) -> int:
        raise NotImplementedError("TODO")

    def purge_expired(self, retention_days: int) -> int:
        raise NotImplementedError("TODO")

    def mirror(self, sid: str) -> None:
        raise NotImplementedError("TODO")
