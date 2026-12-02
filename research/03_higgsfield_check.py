"""Higgsfield 공식 SDK 연결 확인 (Seedance 2.5 text-to-video).

실제 과금되는 생성 요청을 1건 보낸다. 자격증명 + SDK 호출 규약 + 모델 ID 가
맞는지 확인하는 용도이고, 파이프라인 본체(`video/higgsfield.py`)와는 별개다.

  python research/03_higgsfield_check.py

자격증명: 저장소 루트의 `.env.local` 에 `HF_KEY=<key-id>:<key-secret>`.
(`higgsfield_client.auth.get_credential_key` 가 HF_KEY 를 먼저 보고,
 없으면 HF_API_KEY + HF_API_SECRET 조합을 본다.)
값은 절대 출력하지 않는다.

SDK 규약 (설치된 0.2.0 을 직접 introspect 해서 확인):
  subscribe(application: str, arguments: dict, *, on_enqueue, on_queue_update) -> dict
  - Python 은 arguments= (TypeScript 는 input= 중첩) 이다.
  - subscribe 는 종료 상태에 도달하면 결과 JSON 을 그대로 돌려줄 뿐
    Failed / NSFW / Cancelled 에서 예외를 던지지 않는다.
    그래서 on_queue_update 로 마지막 상태를 받아 Completed 인지 직접 확인한다.
"""
from __future__ import annotations

import os
from pathlib import Path

import higgsfield_client as hc
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]

MODEL = "bytedance/seedance-2.5/text-to-video"
ARGUMENTS = {
    "prompt": "A cinematic scene at sunset",
    "duration": 5,              # 4-30, 기본 5
    "resolution": "720p",       # 480p | 720p | 1080p
    "aspect_ratio": "16:9",     # 16:9 | 4:3 | 1:1 | 3:4 | 9:16 | 21:9
}


def main() -> int:
    load_dotenv(ROOT / ".env.local")
    if not (os.getenv("HF_KEY") or (os.getenv("HF_API_KEY") and os.getenv("HF_API_SECRET"))):
        print("[실패] 자격증명이 없습니다. .env.local 에 HF_KEY=<key-id>:<key-secret> 를 넣으세요.")
        return 2

    seen: dict[str, object] = {}

    def on_enqueue(request_id: str) -> None:
        print(f"request_id: {request_id}", flush=True)

    def on_queue_update(status: hc.Status) -> None:
        name = type(status).__name__
        if name != seen.get("name"):
            seen["name"] = name
            print(f"  status: {name}", flush=True)
        seen["status"] = status

    print(f"model: {MODEL}")
    print(f"arguments: {ARGUMENTS}")
    try:
        result = hc.subscribe(MODEL, ARGUMENTS, on_enqueue=on_enqueue, on_queue_update=on_queue_update)
    except hc.HiggsfieldClientError as e:
        print(f"[실패] SDK 오류: {type(e).__name__}: {e}")
        return 1

    final = seen.get("status")
    if final is not None and not isinstance(final, hc.Completed):
        print(f"[실패] 완료되지 않았습니다: {type(final).__name__}")
        print(f"응답: {result}")
        return 1

    video = (result or {}).get("video") or {}
    url = video.get("url") if isinstance(video, dict) else None
    if not url:
        print("[실패] completed 이지만 video.url 을 찾지 못했습니다. 응답 키:",
              list(result) if isinstance(result, dict) else type(result).__name__)
        print(f"응답: {result}")
        return 1

    print(f"[성공] video url: {url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
