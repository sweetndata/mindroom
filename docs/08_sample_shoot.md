# 08. 샘플 영상 5컷 작업지시서

목적: 영상 퀄리티는 이미 승인되었으므로, 남은 승인 포인트인 **"향조별 베이스 + 감정별 차별화"** 만 입증한다.
근거와 감정 체계는 `docs/07_combinations.md`.

## 1. 실행 전 채워야 할 4가지

| # | 항목 | 현재 | 필요한 것 |
|---|---|---|---|
| 1 | ~~Higgsfield 모델 경로~~ | **확인 완료** | 운영 모델은 `kling-video/v4.0-flash/image-to-video` (`config/sample_shoot_kling40flash.yaml`). `sample_shoot.yaml` 은 비교용 Seedance 2.5 설정 |
| 2 | ~~API 키~~ | **설정 완료** | `.env.local` 의 `HF_KEY` 로 인증 통과 확인. 단 **잔액 0 (`not_enough_credits`) 이라 충전 필요** |
| 3 | 시작 이미지 5장 | 저장소에 없음 | 컨셉안에서 아래 기준으로 선정. `data/images/` 에 **서로 다른 파일명**으로 저장 (출력 폴더가 파일명 기준이라 겹치면 덮어씀) |
| 4 | 이미지 공개 URL | 미설정 | Higgsfield 는 공개 URL 필수. 5장을 CDN/S3 에 올리고 루트를 `video.image_url_base` 에 지정 |

## 2. 실험 설계

5컷이 두 가지 대조를 동시에 만든다.

- **S1 ~ S4**: 세계관 고정(EAU SWAMP), 감정만 변화 → *같은 향조 베이스가 유지되면서 감정별로 달라지는가*
- **S1 vs S5**: 감정 고정(설렘), 세계관만 변화 → *향조가 바뀌면 베이스가 확실히 달라지는가*

S5 의 페이싱 문구는 S1 과 **동일하게** 두었다. 변수를 세계관 하나로 묶기 위해서다.

시작 이미지는 감정별로 다른 컷을 쓴다 (실제 운영 동작과 동일). 고객이 보는 것은 "같은 세계관의 다른 이미지"이므로,
이미지가 달라도 세계관 톤이 유지되는지가 바로 입증 대상이다.

## 3. 5컷 사양

오브젝트 슬롯 2개는 **역할이 다르다**: 슬롯1 = 생물, 슬롯2 = 환경 요소. (질문지 결과의 어휘를 그대로 사용)

| # | 세계관 | 감정 | 시작 이미지 선정 기준 | 슬롯1 (생물) | 슬롯2 (환경) |
|---|---|---|---|---|---|
| S1 | EAU SWAMP | **설렘** (V+A+) | 빛이 들어오는 밝은 컷 | 사슴 deer | 떠오르는 빛 입자 |
| S2 | EAU SWAMP | **편안함** (V+A−) | 오두막 창 불빛이 있는 따뜻한 컷 | 다람쥐 squirrel | 잔물결 |
| S3 | EAU SWAMP | **또렷함** (V−A+) | 대비가 강하고 선명한 컷 | 올빼미 owl | 흐르는 안개 |
| S4 | EAU SWAMP | **차분함** (V−A−) | 안개가 짙고 가라앉은 컷 | 반딧불 fireflies | 갈대 |
| S5 | CLOUD COAST | **설렘** (V+A+) | 밝고 트인 해변 컷 | 얼룩말 zebra | 파라솔 |

## 4. 프롬프트 전문

`--prompt` 로 넘기는 텍스트다. 뒤에 `config.video.prompt_style`(고채도·LED 톤)과 `Seamless loop, no cuts.` 가 자동으로 붙는다.

> **페이싱을 프롬프트 안에 직접 쓴 이유**: `build_prompt` 의 pace 문구는 `intensity` 로 정해지는데
> `luvfume generate` 는 이 값을 넘기지 않아 항상 `fluid, expressive` 가 붙는다. 차분한 컷에서 어긋나므로
> 프롬프트 앞부분에 페이싱을 명시해 덮어쓴다.

**S1 — EAU SWAMP / 설렘**
```
Mist lifts off violet swamp water as warm light breaks between tall bare trees; the surface catches bright sparkles. A deer steps lightly along the wooden boardwalk while glowing motes drift upward. Rising, lively pace with a gentle upward camera rise
```

**S2 — EAU SWAMP / 편안함**
```
A stilt cabin window glows warm amber over still violet water, mist settled low and soft. A squirrel rests on the railing as slow ripples spread outward. Calm, unhurried pace with an almost static camera
```

**S3 — EAU SWAMP / 또렷함**
```
Sharp moonlight cuts through fast moving fog between black tree trunks, water rippling with crisp defined edges. An owl turns its head on a high branch as wind driven fog streaks past. Alert, crisp pace with a slow deliberate dolly
```

**S4 — EAU SWAMP / 차분함**
```
Dense still fog hangs over deep indigo water, a single lantern burning on an empty boat. Fireflies hover almost motionless among perfectly still reeds. Very slow, quiet pace with a barely moving camera
```

**S5 — CLOUD COAST / 설렘**
```
White clouds roll across pale beige sand like ocean waves under a bright clear sky after rain. A zebra stands at the cloud's edge while white parasols catch the breeze. Rising, lively pace with a gentle upward camera rise
```

## 5. 실행

`image_url_base` 와 잔액을 채운 뒤 **2단계로** 실행한다.
**1단계** 속도 측정 7종($6.36, 2회씩이면 $12.72) → 모델 선정 → **2단계** S2~S5 네 건.

```
luvfume --config config/sample_shoot.yaml generate data/images/eau_swamp_s1.jpg --prompt "<S1 프롬프트>"
```

결과는 `outputs/gen_<파일명>_higgsfield/` 에 두 개가 나온다.

| 파일 | 내용 | 용도 |
|---|---|---|
| `gen_raw.mp4` | 생성 원본 (720p 9:16, 8 s) | 생성 품질 확인 |
| `final.mp4` | LED 후처리본 (5:8 crop + 고채도 그레이딩 + 3회 반복 = 24 s, 640×1024) | **현장에서 실제로 보이는 화면** |

## 5-0. 테스트 기준 자산 (2026-11-26 확정)

**항상 레퍼런스 이미지를 기준으로 먼저 테스트한다.** 기준 자산은 저장소에 고정해 둔다.

| 파일 | 내용 |
|---|---|
| `data/refs/fleur_forest_01_open.webp` | 시작 프레임 (1280×720, 16:9) |
| `data/refs/fleur_forest_02_end.webp` | 엔딩 프레임 (1280×720, 16:9) |
| `data/refs/fleur_forest_prompt.txt` | 프롬프트 전문 (단일 10 s 트래블링 샷, FLEUR FOREST) |

```
luvfume --config config/sample_shoot_kling30std.yaml generate data/refs/fleur_forest_01_open.webp --end-image data/refs/fleur_forest_02_end.webp --raw-prompt data/refs/fleur_forest_prompt.txt --duration 10 --aspect-ratio 16:9 --no-postprocess --out outputs/ref_kling30std
```

- `--raw-prompt` 는 **프롬프트를 그대로** 보낸다. 기본 경로의 `build_prompt` 는 스타일과
  `Seamless loop, no cuts.` 를 덧붙이는데, 이 프롬프트는 루프가 아니라 **다른 엔딩 프레임으로 끝나는 1-shot** 이라 충돌한다.
- `--end-image` 로 시작과 다른 엔딩 프레임을 지정한다 (`end_image_url`).
- `--duration` / `--aspect-ratio` / `--resolution` 은 설정값을 그 자리에서 덮어쓴다.
  이 프롬프트는 **10 s / 16:9** 기준이라 설정의 8 s / 9:16 과 다르다.
- `--no-postprocess` 는 LED crop/보정을 건너뛴다. 16:9 를 5:8 로 자르면 비교에 의미가 없다.

### ⚠️ 비율이 LED 와 맞지 않는다
레퍼런스는 **가로 16:9**, LED 캔버스는 **세로 5:8 (640×1024)** 이다.
16:9 영상을 5:8 로 crop 하면 **가로의 35% 만 남는다** (1280×720 → 450×720).
토끼와 구도가 잘려 나가므로, 이 자산으로 뽑은 결과는 **룩·모션 검증용**이고 LED 최종 산출물이 아니다.
LED 용으로 쓰려면 세로 레퍼런스가 따로 필요하다 (→ `docs/05` 미결).

### 이미지 호스팅 — 해결됨
Higgsfield 는 **공개 HTTP(S) URL 만** 받고 base64 data URI 는 명시적으로 거부한다
(`base64 data URLs are not supported, pass an HTTP(S) URL instead`).
공식 SDK 의 `upload_file(path) -> url` 이 CloudFront URL 을 돌려주므로 **S3/R2 를 따로 붙일 필요가 없다.**
`video.image_url_base` 가 비어 있으면 파이프라인이 자동으로 업로드하고
`cache_dir/uploaded_urls.json` 에 (경로·크기·mtime) 기준으로 캐시한다 — 같은 이미지는 다시 올리지 않는다.
2,400장 운영 시에는 미리 한 번 올려 두거나 `image_url_base` 방식을 쓰면 된다.

## 5-1. 1단계 — 모델 선정 (속도 기준)

**전제 (2026-11-26 확정): 관람은 한 번에 한 명씩, 생성은 1분 내외여야 한다.**
→ 1순위 기준은 **속도**, 2순위가 가격입니다. 화질은 그 다음입니다.

### 시간 예산

```
t=0  자극 + 광고영상 60 s 시작
     ├─ 0~10 s   감정 확정
     ├─ 10 s~    생성 (측정 대상)
     └─ 생성 후  후처리 → 로딩영상(약 10 s) 뒤 재생
```

사용 가능한 창은 **광고 60 s + 로딩 10 s = 70 s** 이고, 여기서 후처리 시간을 빼야 합니다.

| 작업 디스크 | 후처리 | **생성에 허용되는 시간** |
|---|---|---|
| 로컬 디스크 | 7.0 s | **약 63 s** |
| 네트워크 공유 | 16.6 s | 약 53 s |

→ **`outputs` 와 `data/sessions` 를 로컬 디스크로 옮기면 생성에 10 s 를 더 쓸 수 있습니다.** "1분 내외" 목표에 직결됩니다.

### 카탈로그에 속도 정보는 없다
`GET /models` 의 필드는 `slug / title / description / base_credits / input_schema / operation_type / output_type` 뿐이고,
**생성 소요 시간 메타데이터가 없습니다.** `/estimate` 도 가격만 돌려줍니다. **측정 외에 방법이 없습니다.**

### 측정 대상 7종

모두 **같은 이미지·프롬프트·8 s** 로 돌리고, **경과 시간을 기록**합니다.
`luvfume generate` 는 폴링마다 `  <status> <경과>s` 를 출력하므로 별도 계측이 필요 없습니다.

| 모델 | 설정 | 해상도 | 1편 | 속도 신호 | 14일/100명 |
|---|---|---|---|---|---|
| Seedance 2.5 | `sample_shoot.yaml` | 720p | $2.12 | — | 518만 |
| Kling 4.0 | `sample_shoot_kling40.yaml` | 720p | $1.01 | — | 246만 |
| **Kling 4.0 flash** | `sample_shoot_kling40flash.yaml` | 720p | $0.75 | **flash** | 184만 |
| **Kling 3.0 turbo** | `sample_shoot_kling30turbo.yaml` | 720p | $0.67 | **turbo** | 164만 |
| MAGI-2 | `sample_shoot_magi2.yaml` | **1080p** | $0.64 | — | 156만 |
| Wan 3.0 | `sample_shoot_wan30.yaml` | 720p | $0.60 | — | 147만 |
| Kling 3.0 std | `sample_shoot_kling30std.yaml` | 720p | $0.57 | — | 140만 |

**1회씩 $6.36. 큐 변동이 있으므로 2회씩 측정을 권합니다 ($12.72).**

```
luvfume --config config/sample_shoot_kling40flash.yaml generate data/images/eau_swamp_s1.jpg  --out outputs/m_kling40flash  --prompt "<S1 프롬프트>"
```
(설정과 `--out` 만 바꿔 7번 반복)

### 메모
- **MAGI-2 의 "계정당 동시 1건" 제약은 이제 문제가 아닙니다.** 관람이 한 번에 한 명씩이기 때문입니다.
  1080p 전용이라 LED 캔버스(640×1024)로는 **축소**되어 업스케일 손실도 없습니다.
- `kling-video/v2.5-turbo/standard` 는 설명에 "fast generation" 이 있지만 `duration` 이 `[5, 10]` 고정이라
  8 s 비교에서 제외했습니다. 5 s × 5회 재생으로 바꿀 각오가 있다면 후보가 될 수 있습니다.
- 7종 모두 **우리 `HiggsfieldProvider.build_body` 를 그대로 받는 것**을 사전 확인했습니다. provider 수정 불필요.

### 판정
1. **생성 60 s 이하** — 통과 못 하면 탈락 (후처리까지 창에 못 들어감)
2. 통과한 것 중 **룩이 세계관에 맞는지** (`final.mp4` 로 판단)
3. 그 중 **가장 싼 것**

## 5-2. 2단계 — 차별화 세트 (선정된 모델로)

선정 모델로 **S2~S5** 를 뽑습니다 (S1 은 1단계에서 이미 나옴). 3장 표의 감정 4분면 대조가 목적입니다.
비용은 선정 모델 단가 × 4 이며, 최저가 선정 시 $2.3 수준입니다.

프롬프트 5종은 **Seedance 기준으로 작성**했습니다. 다른 모델이 선정되면 오브젝트(사슴·빛 입자) 반영도를 보고
프롬프트를 다시 맞춰야 할 수 있습니다 — 1단계에서 같이 확인하세요.

## 6. 제시 방법

- **반드시 두 버전을 같이** 보여준다. crop 과 그레이딩을 거치면 생성 원본과 송출 화면이 꽤 다르다.
- S1~S4 를 나란히 놓아 감정별 차이를, S1/S5 를 나란히 놓아 세계관 차이를 보이게 배치한다.
- 세계관은 일부러 **EAU SWAMP(어두운 배경 + 고채도, LED 최적)** 와 **CLOUD COAST(파스텔, LED 에서 가장 탁해짐)** 를 골랐다.
  가장 불리한 케이스를 먼저 보여주는 편이 나중에 말이 바뀌는 것보다 낫다.
- 1080p 로 예쁘게 뽑아 보여주지 않는다. 본 운영은 720p(또는 비용 결정에 따라 480p) / 8 s 다.

## 7. 확인할 것

- 9:16 세로 입력이 이 모델에서 제대로 처리되는지 (`docs/04` 미확인 항목)
- 상하 5% crop 에서 피사체가 잘리지 않는지
- CLOUD COAST 의 밝은 영역이 LED 그레이딩 후 날아가지 않는지 (`postprocess.grade.saturation` 조정 여부 판단)
