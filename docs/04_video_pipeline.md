# 04. 영상 생성 / 후처리

## Provider (2026-11-25 공식 문서 기준 조사. 계정별 모델 접근 권한은 콘솔에서 확인 필요)

### Seedance: BytePlus ModelArk (`video.provider: seedance`)
- `POST https://ark.ap-southeast.bytepluses.com/api/v3/contents/generations/tasks`, 헤더 `Authorization: Bearer $ARK_API_KEY`
- 모델 ID
  - `dreamina-seedance-2-5-260628`: 1080p, 4–30 s
  - `dreamina-seedance-2-5-flash-261115`: 480p/720p 만 지원, 더 빠르고 저렴
- body: `content[]` (text 프롬프트, `image_url` + `role: first_frame` / `last_frame`), `ratio: "9:16"`, `duration: 8`, `resolution: "1080p"`
- 조회: `GET .../tasks/{id}` → `status` running/succeeded/failed, 결과는 `content.video_url`
- fps/seed 요청 파라미터는 없습니다. 카메라 움직임은 프롬프트로만 지정합니다.
- 동시 실행: 개인 3 / 기업 10. RPM 180 / 600
- 가격 (비공식 추정): 토큰 = W×H×fps×s/1024. 1080p 8 s 에 약 $4.5 (공식 가격표로 재확인 필요)
- 이미지 입력은 **공개 URL 또는 `asset://`** 만 공식 지원합니다. base64 는 문서상 확인되지 않았습니다.
- 출처: https://ai.byteplus.com/ark/region:ap-southeast-1/docs/seedance-2-5

### Higgsfield (`video.provider: higgsfield`) — **운영 경로**
2026-11-26 에 실제 API 로 확인했습니다 (`research/03_higgsfield_check.py`).

- `POST https://api.higgsfield.ai/{model_path}`, 헤더 `Authorization: Key {key-id}:{key-secret}`
- **운영 모델: `kling-video/v4.0-flash/image-to-video`** (2026-11-30 확정, 아래 4차 측정). 이 절의 스키마 조사는 당시 설정이던 `bytedance/seedance-2.5/image-to-video` 로 했습니다
  - **"flash" 변형은 없습니다.** 2026-11-26 에 10가지 표기를 모두 시도했고 전부 `model_not_found` 였습니다
    (`seedance-2.5-flash`, `seedance-2.5/flash`, `seedance-2-5-flash`, `seedance/v2.5/flash`,
     `seedance-flash-2.5`, `seedance-2.5-lite`, `seedance-2.5-pro`, `seedance-2.5-fast` 등).
    SDK 문서의 Seedance 2.5 엔드포인트 목록에도 flash 는 없습니다.
  - **Flash 는 BytePlus ModelArk 직접 호출에만 있습니다** (`dreamina-seedance-2-5-flash-261115`).
    Higgsfield 를 쓰는 한 Flash 는 선택지가 아닙니다. 혼동하지 마세요.
  - 같이 확인된 것: `bytedance/seedance-2.0/image-to-video` 는 **존재합니다** (더 빠른지는 미측정).
    `seedance-1.5`, `seedance/v2/pro` 는 없습니다.
- **검증되는 파라미터** (잘못된 값을 보내 스키마 오류로 확인)

  | 필드 | 타입 | 비고 |
  |---|---|---|
  | `image_url` | string | **필수**. 공개 URL |
  | `end_image_url` | string | 선택. 엔딩 프레임 지정 가능 |
  | `resolution` | enum | `480p` / `720p` / `1080p` |
  | `duration` | int | 최대 30 |
  | `generate_audio` | bool | 기본 `true`. **LED 는 무음이므로 `false` 권장** |

- `negative_prompt`, `seed`, `aspect_ratio`, `output_format` 은 **스키마 검증을 통과만 하고 타입 체크가 없습니다.**
  알 수 없는 키도 그대로 통과하므로, 실제로 반영되는지는 생성해 봐야 알 수 있습니다.
  (i2v 는 비율을 입력 이미지에서 가져올 가능성이 큽니다 → 9:16 세로 이미지로 실측 필요)
- 검사 순서: **모델 확인 → 스키마 검증 → 잔액 확인**. 잔액이 없으면 `not_enough_credits`, 키가 틀리면 `Invalid credentials`.
- 공식 Python SDK: `pip install higgsfield-client` → `higgsfield_client.subscribe(model, arguments={...})`.
  자격증명은 **`HF_KEY=<key-id>:<key-secret>` 단일 변수** (또는 `HF_API_KEY` + `HF_API_SECRET`).
  `subscribe` 는 Failed/NSFW/Cancelled 에서 예외를 던지지 않으므로 `on_queue_update` 로 종료 상태를 직접 확인해야 합니다.
- **공식 단가** (2026-11-26, `POST /estimate/{model_path}` 응답). 영상 1초당:

  | 모델 | 480p | 720p | 1080p | 4K |
  |---|---|---|---|---|
  | `seedance-2.5` | $0.1177 | **$0.2647** | $0.6518 | — |
  | `seedance-2.0` | $0.0804 | **$0.1735** | $0.4293 | $0.8907 |

  → **720p 에서 2.0 은 2.5 보다 34.5% 저렴**합니다. 해상도를 내리지 않고 비용을 줄이는 유일한 레버입니다.
  `bytedance/seedance-2.0/fast/image-to-video` 는 `model_blocked` (존재하지만 이 계정에 미개방 — 열어줄 수 있는지 문의 가치 있음).
  `총액 = 단가 × 출력 영상 길이(초)`. 해상도와 길이만으로 정해지며 `generate_audio` 는 영향이 없습니다.

  | 조건 | 1편 | 하루 100명 | 샘플 5컷 | 폴백 10편 |
  |---|---|---|---|---|
  | 480p / 10 s | $1.18 | $118 | $5.89 | $11.77 |
  | **720p / 10 s (운영안)** | **$2.65** | **$265** | **$13.24** | **$26.47** |
  | 1080p / 10 s | $6.52 | $652 | $32.59 | $65.18 |

  → `docs/01` 의 "클립당 약 $4–5" 는 BytePlus 비공식 추정이었습니다. 위 값이 공식 수치입니다.

### 호스트별 단가 비교 (2026-11-26 조사)

**Higgsfield 가 공개 단가 중 가장 싼 축입니다. 호스트를 바꿔서는 비용이 내려가지 않습니다.**

| 호스트 / 모델 | 720p 단가 | 8 s 1편 | Higgsfield 대비 |
|---|---|---|---|
| **Higgsfield `seedance-2.5`** | **$0.2647/s** | **$2.12** | 기준 |
| fal.ai `seedance-2.5/us` | $0.4730/s | $3.78 | **+79%** |
| fal.ai `seedance-2.0/fast` | $0.2419/s | $1.94 | −8.6% (단 2.0 세대) |
| Replicate `seedance-2.5` | 미공개 | — | — |
| BytePlus `dreamina-seedance-2-5-flash-261115` | **미공개** | — | — |

- **BytePlus Flash 는 가격이 공개되어 있지 않습니다.** 모델 상세 페이지의 가격 영역이 빈 플레이스홀더입니다.
  게다가 활성화에 잔액 USD 30 이상 또는 AI Savings Plan 이 필요합니다. **싸다는 근거를 확인하지 못했습니다.**
- fal.ai 에는 Seedance **2.5 의 flash/lite/fast 변형이 없습니다.** `fast` 는 2.0 세대에만 있습니다.
- Replicate 의 `seedance-2.0-mini` 는 "2.0 대비 초당 약 절반" 이라고만 쓰여 있고 절대 가격이 없습니다.

### ⚠️ 생성 시간 실측 (2026-11-26) — 어떤 모델도 1분을 못 맞춘다

레퍼런스 자산(`data/refs`, 10 s / 16:9 / 시작·엔딩 프레임)으로 7종을 실제 생성했습니다.

| 모델 | 소요 | 비용 | 판정 (60 s 목표) |
|---|---|---|---|
| Kling 4.0 flash | **119.1 s** | $0.94 | 초과 |
| Kling 3.0 turbo | 134.6 s | $0.84 | 초과 |
| Kling 3.0 std | 143.8 s | $0.71 | 초과 |
| Kling 4.0 | 227.5 s | $1.26 | 초과 |
| Wan 3.0 | 229.4 s | $0.75 | 초과 |
| Seedance 2.5 | 230.5 s | $2.65 | 초과 |
| MAGI-2 (1080p) | **300 s 타임아웃** | — | 내내 `queued` 상태였음 |

총 $7.15. 생성 결과는 전부 1280×720 / 10.0 s 정상 (Wan 만 30 fps, 나머지 24 fps).

- **가장 빠른 Kling 4.0 flash 도 119 s** 입니다. "생성 1분 내외" 가정은 성립하지 않습니다.
- 가격 순위와 속도 순위가 다릅니다. 제일 싼 Kling 3.0 std 가 제일 빠르지 않고,
  제일 비싼 Seedance 2.5 가 제일 느린 축입니다.
- **MAGI-2 는 300 s 동안 `running` 에 들어가지도 못했습니다.** "계정당 동시 1건" 제약과 함께
  큐 대기가 길어 현장용으로 부적합합니다.
- 단서: **10 s 측정**입니다. 운영안 8 s 로 줄이면 비례 가정 시 약 80% (flash 기준 ~95 s) 지만 여전히 초과합니다.
  또한 **1회 측정**이라 큐 혼잡도에 따라 달라집니다. 운영 시간대에 재측정이 필요합니다.
- `video.timeout_s` 기본값 300 s 는 MAGI-2 를 걸러내는 데는 맞았지만, 운영에서는 폴백 전환 시점을 더 앞당겨야 합니다.

### 2차 측정 — 길이는 변수가 아니다 (단, 아래 3차에서 원인이 다시 밝혀짐)

8 s 로 줄이면 빨라지는지 보려고 상위 3종을 재측정하고, 같은 시간대에 **대조군**(Kling 4.0 flash 10 s, 1차 119.1 s)을 함께 돌렸습니다.

| 모델 | 8 s | 10 s (1차) | 비율 |
|---|---|---|---|
| Kling 4.0 flash | 111.7 s | 119.1 s | 94% |
| Kling 3.0 turbo | **169.7 s** | 134.6 s | **126% — 오히려 느려짐** |
| Kling 3.0 std | 102.6 s | 143.8 s | 71% |
| **대조군** Kling 4.0 flash 10 s | — | **300 s 타임아웃 (실패)** | 1차엔 119.1 s |

**영상 길이는 생성 시간을 좌우하지 않습니다.** 8 s 로 줄여도 시간 문제는 풀리지 않습니다.

⚠️ 이때 "예측 불가" 라고 적었으나 **3차 측정에서 뒤집혔습니다.** 2차의 난조는
8 s 테스트와 대조군을 **동시에 돌린 것**이 원인이었습니다. 아래 3차를 보세요.

### 3차 측정 — **동시 요청이 원인이었다. 1건씩이면 예측 가능하다**

동시 요청을 완전히 배제하고 Kling 4.0 flash 10 s 를 3회 연속 돌렸습니다.

| 회차 | 소요 | 큐 대기 |
|---|---|---|
| 1 | 122.2 s | 8 s |
| 2 | 106.1 s | 4 s |
| 3 | 107.1 s | 4 s |

**3/3 성공. 106~122 s, 편차 16 s.** 1차 단독 측정(119.1 s)까지 합치면 **4회 모두 106~122 s** 입니다.

- **큐 대기는 4~8 s 에 불과합니다.** 나머지 100~114 s 는 모델 연산입니다.
  즉 느린 원인은 큐 적체가 아니라 모델 자체의 처리 시간이고, **계정 티어로 해결될 문제가 아닙니다.**
- 300 s 타임아웃이 난 대조군은 **동시 2건** 조건이었습니다. 동시 요청이 원인이 맞습니다.
- 운영은 관람객 간 2분 간격이라 자연히 1건씩이므로, **운영 조건 = 이 측정 조건** 입니다.

#### 모델별 성격 (전부 순차 측정)
| 모델 | 측정 해상도 | 순차 소요 | 성격 |
|---|---|---|---|
| **Kling 4.0 flash** | 720p (**전용**) | **106~122 s** | 가장 빠르고 안정적 |
| Kling 3.0 turbo | 720p | 134.6 s | 1080p 도 지원 |
| Kling 3.0 std | 720p (전용) | 143.8 s | |
| Kling 4.0 / Wan 3.0 / Seedance 2.5 | 720p | 227~231 s | 순차에서도 느림 = 모델 고유 속도 |
| MAGI-2 | **1080p (전용)** | 300 s 타임아웃 | 720p 선택지 없음. 순차인데도 내내 `queued`, "계정당 동시 1건" 제약 |

> 해상도 지원은 `/estimate` 에 잘못된 값을 보내 enum 오류로 확인했습니다.
> **MAGI-2 만 720p 가 아니라 1080p 기준 숫자**이므로 다른 모델과 같은 조건의 비교가 아닙니다.

#### 설계에 주는 함의
1. **고정 타임라인 설계가 가능합니다.** Kling 4.0 flash 기준 최악 122 s + 후처리 7 s = **약 130 s** 를 가리면 됩니다.
2. 필요한 창은 130 s 입니다. 현재 70 s(광고 60 + 로딩 10)로는 59 s 부족합니다.
   기획안 원안의 **인트로 영상 30~45 s 를 복원**하면 광고 60 + 인트로 45 + 로딩 25 = 130 s 로 맞습니다.
   체험 총 시간은 약 **3분 34초** — 원안 3분 30초와 거의 같아집니다.
3. **절대 동시 요청을 보내지 마세요.** 1건씩이 전제입니다. 관람이 겹치면 큐에 쌓지 말고 폴백으로 보내야 합니다.
4. `video.timeout_s` 300 s 는 너무 깁니다. 측정 최대가 122 s 이므로 **180 s 정도**로 줄여 폴백 전환을 앞당기세요.
5. 표본은 4회입니다. 운영 시간대에 10회 이상으로 최악값을 다시 확인하는 것이 좋습니다.

### 4차 — **운영 조건 실측** (2026-11-30, 9:16 / 8 s / Kling 4.0 flash)

카탈로그 이미지(1080×1920 세로)로 전체 파이프라인을 4회 돌렸습니다. 모두 폴백 없이 완주.

| 회차 | 감정 | 생성 | 후처리 |
|---|---|---|---|
| 1 | calm | 81.5 s | 10.7 s |
| 2 | calm | 78.2 s | 7.3 s |
| 3 | tense | 88.2 s | 10.3 s |
| 4 | joy | 85.9 s | 15.9 s |

**생성 78.2~88.2 s (평균 83.4 s, 편차폭 10 s), 후처리 7.3~15.9 s.**
산출물은 4회 모두 원본 720×1280(9:16) → LED 640×1024(5:8) 22.6 s 로 동일했습니다.

- **레퍼런스 측정(16:9 / 10 s)의 106~122 s 보다 빠르고 편차도 작습니다.** 운영 조건이 더 유리합니다.
- **`aspect_ratio` 는 입력 이미지가 결정합니다.** 스키마 검증이 없어(`bogus` 도 통과) 파라미터로는 제어되지 않고,
  1080×1920 이미지를 넣으니 720×1280 이 나왔습니다. 카탈로그 이미지를 세로로 만들어 두면 자동으로 맞습니다.
- Kling 4.0 flash 는 **720p 전용**이라 해상도 사고가 날 여지가 없습니다.

### Higgsfield 모델 카탈로그 (2026-11-26 전수 조회)

`GET https://api.higgsfield.ai/models` 가 인증만으로 열립니다 (**108개**, image-to-video **24개**).
각 모델의 단가는 `POST /estimate/{slug}` 로 확인합니다. **Seedance 는 이 중 가장 비싼 축입니다.**

| 모델 | slug | 8 s 1편 | 엔딩 이미지 | 비고 |
|---|---|---|---|---|
| Kling 3.0 std | `kling-video/v3.0/std/image-to-video` | **$0.57** | 미검증 | 720p |
| Wan 3.0 | `alibaba/wan-3.0/image-to-video` | $0.60 | ✅ | 720p, 480p 는 $0.30 |
| MAGI-2 | `sand/magi-2/image-to-video` | $0.64 | ✅ | **1080p 전용 · 계정당 동시 1건** |
| Kling 3.0 turbo | `kling-video/v3.0-turbo/image-to-video` | $0.67 | 미검증 | 720p |
| Kling 4.0 flash | `kling-video/v4.0-flash/image-to-video` | $0.75 | 미검증 | 고정 단가 |
| Kling 3.0 pro | `kling-video/v3.0/pro/image-to-video` | $0.77 | 미검증 | 1080p 전용 |
| **Kling 4.0** | `kling-video/v4.0/image-to-video` | **$1.01** | ✅ | 720p (1080p $1.50) |
| Seedance 2.0 | `bytedance/seedance-2.0/image-to-video` | $1.39 | ✅ | 720p |
| **Seedance 2.5** | `bytedance/seedance-2.5/image-to-video` | **$2.12** | ✅ | 720p · 조사 당시 설정 (현재 운영은 Kling 4.0 flash) |

- 그 외: `minimax/h3-lite` $0.20 (480P/768P 만), `minimax/h3-highspeed` $0.32, `pixverse/v6` $0.48,
  `lightricks/ltx-2.5/fast` $0.72. 해상도·길이 허용값이 달라 그대로 비교하기 어렵습니다.
- **⚠️ MAGI-2 는 "1 concurrent generation per account across all MAGI-2 modes"** 입니다.
  다음 관람자 측정과 앞사람 생성이 겹쳐야 하는 운영 구조에서 동시 1건은 큐가 밀리면 바로 병목이 됩니다.
- 일부 모델은 `duration` 이 `[5]`, `[6]` 같은 고정 enum 이거나 `resolution` 표기가 `480P/768P` 로 다릅니다.
  `VideoRequest` 를 그대로 넘기면 스키마 오류가 나므로 provider 단에서 맞춰야 합니다.

> **가격만 비교한 표입니다.** 룩·프롬프트 반응·세로 9:16 처리는 전혀 다릅니다.
> `docs/08` 의 프롬프트는 Seedance 기준으로 작성됐으므로, 모델을 바꾸면 프롬프트도 다시 맞춰야 합니다.

### 모델별 14일 총액 (8 s, 테스트100+샘플8+폴백10, 버퍼15%, 1,400원 환산)

| 모델 | 70명/일 | 85명/일 | 100명/일 |
|---|---|---|---|
| Kling 3.0 std | 101만 | 120만 | 140만 |
| Wan 3.0 | 106만 | 126만 | 147만 |
| MAGI-2 (1080p) | 113만 | 135만 | 156만 |
| Kling 4.0 flash | 133만 | 158만 | 184만 |
| **Kling 4.0 (720p)** | **178만** | **212만** | **246만** |
| Kling 4.0 (1080p) | 266만 | 317만 | 367만 |
| Seedance 2.0 | 245만 | 292만 | 339만 |
| Seedance 2.5 | 374만 | 446만 | 518만 |

**Kling 4.0 은 100명/일에서도 246만원**으로 목표 구간에 들어오고, 720p 네이티브라 업스케일 변수도 없습니다.

### 운영 예산 (14일 팝업, 8 s 클립 기준)

전제: 1인 1편, 하루 100명, 14일, + 사전 테스트 100편 / 샘플 5컷 / 폴백 10편, 버퍼 15%.

| 조합 (8 s) | 1편 | 50명/일 | 70명/일 | 85명/일 | 100명/일 | 업스케일 |
|---|---|---|---|---|---|---|
| 2.5 / 720p | $2.12 | 279만 | 374만 | 446만 | **518만** | 불필요 (x0.89 축소) |
| **2.0 / 720p** | **$1.39** | **183만** | **245만** | **292만** | 339만 | **불필요 (x0.89 축소)** |
| 2.5 / 480p | $0.94 | 124만 | 166만 | 198만 | 230만 | **필요 (x1.33 확대)** |
| 2.0 / 480p | $0.64 | 85만 | 114만 | 135만 | 157만 | **필요 (x1.33 확대)** |

**AI 업스케일을 예산 전제로 삼지 마세요.** 로컬 GPU 사양, 프레임별 처리의 시간적 깜빡임, 추가 처리 시간이 모두 미검증입니다.
720p 를 유지하면 이 변수가 아예 사라집니다 — 그래서 **2.0 / 720p 가 가장 깨끗한 절감 레버**입니다.

**인원을 줄이는 경우** (Higgsfield 720p): 80명 약 421만원 / 70명 약 373만원 / 60명 약 326만원 / **50명 약 278만원**.

#### 480p 로 내리면 LED 에 어떤 영향이 있나
```
생성 480x854 ─ 5:8 crop ─► 480x768 (유지 90%) ─ scale ─► 640x1024 (업스케일 x1.33)
```
720p 는 캔버스로 **축소**(x0.89)되지만 480p 는 **확대**(x1.33)됩니다. 선명도 손해가 생깁니다.
보완책: **로컬 AI 업스케일**(Real-ESRGAN 등)은 오프라인·무료이므로, 비용이 제약이면 이 단계를 `master_clip` 앞에 넣는 것이
가장 합리적인 교환입니다. (아래 "AI 업스케일" 항목의 우선순위가 이 경우 역전됩니다.)

- 생성 **실패와 nsfw 는 환불**되므로 실패율 5% 가 비용을 늘리지 않습니다. 폴백 영상 대체 건은 $0 입니다.
- `generate_audio` 는 가격에 영향이 없습니다 (해상도 × 길이로만 결정).

- ⚠️ `/estimate/` 는 **가격 견적 전용**이며 생성을 수행하지 않습니다. 응답은 요청 파라미터와 무관한 고정 안내문이고,
  **생성 소요 시간에 대한 정보는 주지 않습니다.** 속도는 실제 생성으로만 측정할 수 있습니다.
- 동시 20건. 실패나 nsfw 판정 시 비용은 환불됩니다.
- 출처: https://docs.higgsfield.ai/docs/how-to/sdk , https://open.higgsfield.ai/models/bytedance/seedance-2.5/text-to-video/api-reference

### 대안 호스팅
fal.ai (`bytedance/seedance-2.0/image-to-video`, `end_image_url`, webhook)와 Replicate (`bytedance/seedance-2.0`)에서도 Seedance 를 쓸 수 있습니다. 필요하면 `video/` 에 provider 를 추가하세요 (`VideoProvider.submit/poll` 두 메서드만 구현하면 됩니다).

### 이미지 URL 문제
두 API 모두 공개 이미지 URL 을 받습니다. 시작 이미지 2,400장은 고정 자산이므로 **S3/R2/CDN 에 미리 올려 두고** `video.image_url_base` 에 루트 URL 을 지정하세요 (`catalog.file` 상대 경로가 그대로 붙습니다).

## 이음매 없는 루프
> 운영(mindroom)은 8 s 를 **2회** 재생하고 회차 사이를 페이드아웃/인으로 잇습니다(`postprocess.master_personal`). 아래는 연구용 `luvfume` CLI 의 루프 방식입니다.

8 s 를 여러 번 반복하므로 끝 → 처음 전환이 튀면 바로 눈에 띕니다.
1. **생성 단계**: `loop_seamless_first_last: true` 로 첫 프레임과 마지막 프레임에 같은 원본 이미지를 지정합니다 (Seedance `last_frame`, Higgsfield `end_image_url`). 가장 자연스럽습니다.
2. **후처리 `loop_mode`**
   - `crossfade` (기본): 끝 0.5 s 를 처음 0.5 s 와 섞습니다 → 클립 7.5 s × 4 = 30 s
   - `concat`: 그대로 이어 붙입니다 (1번이 잘 된 경우)
   - `pingpong`: 정방향 + 역방향. 항상 매끄럽지만 입자나 물결이 역행해 보일 수 있습니다

참고로 Seedance 2.5 는 최대 30 s 를 바로 생성할 수 있습니다. 다만 비용이 길이에 비례하고 대기 시간도 늘어나므로 8 s × 4 루프가 기본입니다.

## 후처리 체인 (`video/postprocess.py`, ffmpeg 은 imageio-ffmpeg 번들)
```
gen_raw.mp4 ─ (짧은 변 < 1080 이면 lanczos 업스케일)
            ─ 중앙 crop → 5:8 ─ scale → 640×1024
            ─ eq(contrast, saturation, gamma) ─ vibrance ─ unsharp ─ fps 30
            ─ loop_mode 처리 ─ stream_loop ×4 ─ final.mp4 (H.264, CRF 14)
```
AI 업스케일 (Real-ESRGAN, Topaz 등) 은 LED 캔버스가 작아 우선순위가 낮습니다. 1080p 마스터 품질이 필요할 때 `master_clip` 앞에 단계를 추가하면 됩니다.
