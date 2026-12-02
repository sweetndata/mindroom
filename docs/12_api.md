# 12. mindroom API · 화면 연동 계약

운영 서버(`mindroom`)와 화면(`web/`)이 주고받는 형식입니다. **화면을 고치는 디자이너와 백엔드를 고치는 개발자가 함께 보는 문서**입니다.
서버를 띄우면 `http://<서버>:8600/docs` 에서 같은 내용을 눌러 보며 시험할 수 있습니다.

- 화면은 서버가 주는 **스냅샷**(지금 상태를 통째로 담은 JSON)만 보고 그립니다. 화면 쪽에 따로 상태를 기억하지 않습니다.
- 그래서 태블릿을 새로고침하거나 다른 기기로 접속해도 같은 단계가 그대로 보입니다.
- 화면 세 개는 모두 서버 없이 `?demo=1` 로 열어 볼 수 있습니다 (예: `web/visualizer/index.html?demo=1`).

## 1. 화면 주소

| 화면 | 주소 | 기기 |
|---|---|---|
| 운영 페이지 | `/operator/` | 태블릿 |
| 뇌파 비주얼라이저 | `/visualizer/` | 55인치 모니터 |
| LED 재생 | `/led/` | LED 송출 PC (640×1024) |

## 2. 진행 단계

```
idle → wearing → consent → name → product → measuring → ready → ad → intro → [loading] → personal → finishing → idle
```

| state | 화면 단계(step) | 뜻 | phase |
|---|---|---|---|
| `idle` | 0 | 손님 대기 | `waiting` |
| `wearing` | 1 | 머리띠 착용·신호 확인 | `checking` |
| `consent` | 2 | 동의서 서명 | `signing` |
| `name` | 3 | 이름 입력 | `typing` |
| `product` | 4 | 향 선택 | `choosing` |
| `measuring` | 4 | 향 반응 측정 | `waiting_baseline` → (`resting`) → `sniffing` → `analyzing` |
| `ready` | 5 | "영상 재생" 대기 (뒤에서 영상 제작 중) | `generating` / `generated` / `fallback` |
| `ad` · `intro` · `loading` · `personal` | 6 | LED 재생 중 | `playing` |
| `finishing` | 7 | 카드 전달·기기 회수 | `handover` |

## 3. 스냅샷

`GET /api/session` 의 응답이자, 운영 페이지 웹소켓이 보내는 `state` 메시지의 내용입니다. 없는 값은 `null` 입니다.

```json
{
  "session_id": "20261202_153000_123",
  "state": "measuring", "phase": "sniffing", "step": 4, "steps_total": 7,
  "started_at": "2026-12-02T15:30:00", "state_since": "2026-12-02T15:31:12", "mode": "sim",
  "name": "홍길동",
  "product": {"id": "eau_swamp", "name": "BERRYBAIE EAU", "name_ko": "베리베이 오", "world": "EAU SWAMP", "color": "#7A3B8F"},
  "eeg": {
    "origin": "real",
    "fallback_reason": null,
    "ok": true,
    "channels": {"TP9": {"status": "good", "std_uv": 12.3}, "AF7": {"status": "good", "std_uv": 9.8},
                 "AF8": {"status": "noisy", "std_uv": 71.0}, "TP10": {"status": "good", "std_uv": 11.1}},
    "baseline_s": 12.4, "baseline_ready": true, "wear_override_allowed": false, "degraded": false
  },
  "countdown": {"label": "sniff", "remaining_s": 2.1, "total_s": 4.5},
  "emotion": {"quadrant": "flutter", "label_ko": "설렘", "valence": 0.42, "arousal": 0.31, "confidence": "normal", "source": "eeg"},
  "generation": {"status": "running", "source": null, "elapsed_s": 34.2, "message": "영상 제작 중"},
  "playback": {"item": "ad", "remaining_s": 41.0, "total_s": 60.0},
  "print": {"status": "idle", "message": null, "preview_url": null},
  "devices": {"printer": {"ok": true, "message": null},
              "generator": {"breaker_open": false, "cooldown_remaining_s": 0},
              "led_clients": 1,
              "usage": {"ok": true, "message": null}},
  "warnings": []
}
```

| 필드 | 값 |
|---|---|
| `eeg.origin` | `real` 실제 머리띠 · `sim` 시뮬레이션 모드 · `sim_fallback` 실제 모드인데 연결 문제로 대체 신호 사용 중 |
| `eeg.channels.*.status` | `good` · `noisy` · `flat`(안 닿음) · `no-data` |
| `eeg.degraded` | `true` = 실제 머리띠가 받아야 할 신호의 80% 미만만 보내는 중 (연결 불안정). 측정 중에 그랬다면 결과는 `fair_fallback` 으로 정하고, 경고를 세션마다 한 번 남깁니다 |
| `devices.usage` | `{"ok", "message"}`. `ok: false` = 사용 기록 파일(usage.json)을 읽지 못해 "덜 쓰인 것 우선" 횟수를 처음부터 다시 세는 중 (원본은 그대로 두고 `usage.json.recovered` 에 저장). 경고를 세션마다 한 번 남깁니다 |
| `countdown.label` | `baseline_wait`(평소 상태를 더 읽는 중) · `rest` · `sniff`(향 맡는 중) · `finish`(마무리 화면 남은 시간) |
| `emotion.quadrant` | `flutter` 설렘 · `comfort` 편안함 · `clarity` 또렷함 · `calm` 차분함 |
| `emotion.source` | `eeg` 측정 결과 · `fair_fallback` 신호를 믿기 어려워 덜 쓰인 쪽으로 배정 |
| `generation.status` | `idle` · `running` · `ready`(새로 만든 영상) · `fallback`(준비된 예비 영상) |
| `playback.item` | `idle` · `ad` · `intro` · `loading` · `personal` · `end` |
| `print.status` | `idle` · `rendering` · `printing` · `done` · `failed` · `sim_saved`(시뮬레이션: 파일로만 저장) |

## 4. 요청 (운영 페이지 → 서버)

모두 JSON. 응답은 항상 최신 스냅샷입니다.

| 요청 | 본문 | 언제 |
|---|---|---|
| `POST /api/session/start` | | 새 손님 시작 |
| `POST /api/session/wear-confirm` | `{"override": false}` | 착용 확인. 신호가 계속 나쁘면 `override: true` 로 "그래도 진행" |
| `POST /api/session/consent` | `{"agreed": ["privacy", "eeg"], "signature_png": "data:image/png;base64,..."}` | 동의·서명 |
| `POST /api/session/name` | `{"name": "홍길동"}` | 이름 (1~20자) |
| `POST /api/session/product` | `{"product_id": "eau_swamp"}` | 향 확정 → 곧바로 측정 |
| `POST /api/session/play` | | "영상 재생" |
| `POST /api/session/finish` | | "완료" |
| `POST /api/session/cancel` | | "처음으로" |
| `POST /api/print/reprint` | | "다시 인쇄" |

그 밖에: `GET /api/config`(제품 목록·동의서 문안·지표 이름·시간 값), `GET /api/health`, `GET /api/sessions`, `GET /api/stats`.
시뮬레이션 모드에서만: `POST /api/dev/sim` `{"eeg_drop": true}` / `{"gen_fail": true|false}` — 장애를 일부러 일으켜 대응을 확인합니다.

**접속 키** (`mindroom.server.access_key` 를 설정한 경우): 모든 `POST`, `GET /api/session`, `/api/sessions`, `/api/stats`, 카드 이미지, 운영·LED 웹소켓에 필요합니다.
요청 헤더 `X-Mindroom-Key` 또는 주소 끝 `?key=...`. 화면은 주소에 `?key=` 를 한 번 붙여 열면 기억합니다. 비주얼라이저는 전시 화면이라 키 없이 열립니다.

**오류 응답**은 항상 같은 모양입니다: `{"error": "bad_state", "message": "사람이 읽을 설명", "state": "ready"}`

| HTTP | error | 뜻 |
|---|---|---|
| 409 | `bad_state` | 지금 단계에서는 할 수 없는 요청 |
| 409 | `signal_not_ready` | 머리띠 신호가 아직 좋지 않음 |
| 422 | `consent_incomplete` · `invalid_name` · `unknown_product` | 입력이 모자라거나 잘못됨 |
| 401 | `unauthorized` | 접속 키가 필요하거나 틀림 |
| 422 | `bad_request` | 그 밖의 요청 형식 오류 |
| 404 | `not_found` | 없는 주소·파일 |
| 500 | `internal_error` | 서버 내부 오류 (서버는 계속 동작) |

## 5. 웹소켓 (서버 → 화면)

| 주소 | 받는 화면 | 내용 |
|---|---|---|
| `/ws/operator` | 운영 페이지 | `{"type": "state", "data": <스냅샷>}` — 바뀔 때마다 + 1초에 한 번 |
| `/ws/visualizer` | 비주얼라이저 | `frame`(초당 10번) + `state` |
| `/ws/led` | LED | `play` 명령. 화면은 `hello` / `started` / `ended` / `error` 를 돌려보냄 |

### 비주얼라이저 `frame`
```json
{"type": "frame", "t": 123.4, "origin": "real", "state": "measuring", "phase": "sniffing",
 "wave": {"fs": 64, "channels": {"TP9": [3.1, -2.0], "AF7": [], "AF8": [], "TP10": []}},
 "bands": {"delta": 0.2, "theta": 0.25, "alpha": 0.35, "beta": 0.2},
 "metrics": {"focus": 62, "arousal": 48, "relax": 55, "valence": 51, "drowsy": 20, "interest": 66},
 "quality": {"TP9": "good", "AF7": "good", "AF8": "noisy", "TP10": "good"}}
```
- `wave`: 이번 프레임에 새로 들어온 파형 조각(µV, 초당 64점). 이어 붙여 그립니다.
- `bands`: 느린 파 → 빠른 파 네 구간의 비율(합 1).
- `metrics`: **실시간 지표 6개**, 0~100. **50 이 그 사람의 평소 상태**이고, 그보다 높으면 평소보다 높다는 뜻입니다.

| id | 화면 이름 | 뜻 |
|---|---|---|
| `focus` | 집중 | 한 곳에 주의를 모으는 정도 |
| `arousal` | 각성 | 깨어 있고 활성화된 정도 |
| `relax` | 이완 | 편안하게 풀어진 정도 |
| `valence` | 긍정 | 좋다고 느끼는 쪽으로 기운 정도 |
| `drowsy` | 졸림 | 느린 파가 우세한 정도 |
| `interest` | 흥미 | 몰입해서 보고 있는 정도 |

비주얼라이저용 `state` 메시지: `{"type": "state", "data": {state, phase, step, name, product, emotion, countdown, playback, eeg: {origin, ok}}}`.
이름은 측정~종료 구간에만 들어옵니다.

### LED `play`
```json
{"type": "play", "seq": 17,
 "item": {"kind": "intro", "url": "/media/shared/intro.mp4", "loop": false,
          "fade_in_s": 0.4, "fade_out_s": 1.5, "offset_s": 0, "muted": true}}
```
- `kind`: `idle` · `ad` · `intro` · `loading` · `personal` · `end` · `black`. `url` 이 없으면 검정 화면.
- `fade_out_s`: 끝나기 전 이 시간 동안 검정으로 사라짐. `loop: true` 는 다음 명령이 올 때까지 반복(끝났다는 보고를 하지 않음).
- `offset_s`: 화면이 끊겼다 다시 붙었을 때, 이 위치부터 이어서 재생.
- 개인화 영상은 "서서히 등장 → 한 번 더 반복" 이 **이미 파일에 들어 있습니다**. 화면은 한 번만 재생하면 됩니다.
- 화면이 응답하지 않아도 서버가 영상 길이로 시간을 재서 다음으로 넘어갑니다.
- 영상 파일 주소: 광고·인트로·로딩·예비 영상은 `/media/shared/...`, 개인화 영상은 `/media/session/<세션 ID>/personal.mp4` (세션 폴더에서 내려주는 파일은 이것 하나뿐).
- **LED·비주얼라이저는 화면에 보이는 창이어야 합니다.** 크롬은 가려진 탭의 영상과 애니메이션을 멈춥니다.

## 6. 화면을 고칠 때

| 고치고 싶은 것 | 파일 |
|---|---|
| 색·글꼴·둥글기 | `web/shared/tokens.css` (변수 `--mr-*`) |
| 운영 페이지 문구·배치 | `web/operator/index.html`, `style.css` |
| 비주얼라이저 모양 | `web/visualizer/style.css`, `app.js` |
| LED 전환 효과 | `web/led/style.css`, `app.js` |
| 제품 이름·카드 문구 | `assets/products.yaml` |
| 동의서 문안 | `assets/consent_ko.yaml` |
| 영상 프롬프트 | `assets/prompts.yaml` |

서버와 통신하는 부분은 `web/shared/api.js` 한 파일에 모여 있습니다 (`MR.api.get/post`, `MR.connectWs`). 이 파일과 위 메시지 형식만 그대로 두면 나머지는 자유롭게 바꿔도 됩니다.

## 7. Supabase (자리만 있음)

지금은 파일 저장소(`FileStore`)가 기본입니다. `SUPABASE_URL` / `SUPABASE_KEY` 를 넣고 `mindroom/storage/supabase.py` 를 구현하면 바꿀 수 있습니다.
테이블 초안은 그 파일 맨 위 주석에 있습니다. 이름·서명(private)과 측정 기록(sessions)은 **다른 테이블**에 둡니다.
