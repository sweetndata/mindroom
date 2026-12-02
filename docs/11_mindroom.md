# 11. mindroom 운영 안내

현장 운영 서버 `mindroom` 을 설치하고, 시험하고, 현장에서 돌리는 방법입니다.
화면·API 형식은 [`12_api.md`](12_api.md), 측정 원리는 [`02_eeg_protocol.md`](02_eeg_protocol.md), 영상 모델·단가는 [`04_video_pipeline.md`](04_video_pipeline.md) 를 보세요.

## 1. 구성

```
                       ┌──────────────── 운영 서버 PC (mindroom) ────────────────┐
 Muse 2 머리띠 ─BLE──► │ 뇌파 수집 ─► 감정 분석 ─► 이미지·프롬프트 선택 ─► 영상 제작 │ ──► Higgsfield (Kling 4.0 flash)
                       │      │                                         │        │
                       │      └─ 실시간 지표 6개        광고 반응 분석   └─ 카드 ──┼──► DNP DS620
                       └──┬───────────────┬────────────────────┬───────────────┘
                 /operator/         /visualizer/            /led/
                  태블릿            55인치 모니터         LED 640×1024
```

- 화면 세 개는 모두 **웹페이지**입니다. 서버 PC 에 모니터와 LED 를 직접 연결해도 되고, 같은 네트워크의 다른 PC 에서 주소로 열어도 됩니다.
- 태블릿은 같은 와이파이에서 `http://<서버 IP>:8600/operator/` 로 접속합니다.

## 2. 설치

```powershell
uv venv $env:USERPROFILE\.venvs\luvfume --python 3.13
uv pip install --python $env:USERPROFILE\.venvs\luvfume\Scripts\python.exe -e ".[dev,print]"
# 실제 장비까지 쓸 PC 는 여기에 muse, higgsfield 를 더합니다
uv pip install --python $env:USERPROFILE\.venvs\luvfume\Scripts\python.exe -e ".[dev,print,muse,higgsfield]"
```
venv 는 반드시 로컬 디스크에 둡니다(공유 드라이브에 두면 numpy 가 뜨지 않습니다).

## 3. 실행 — 두 가지 모드

| | 시뮬레이션 | 실제 |
|---|---|---|
| 실행 | `scripts\run_sim.bat` 또는 `mindroom run --mode sim` | `scripts\run_real.bat` 또는 `mindroom run --mode real` |
| 뇌파 | 합성 신호 (손님마다 무작위) | Muse 2 (끊기면 자동으로 합성 신호) |
| 영상 제작 | "임시 제작 중" 표시 후 이미지로 만든 임시 영상 (비용 0) | Higgsfield / Kling 4.0 flash (편당 약 $0.75) |
| 프린터 | 카드 이미지를 파일로만 저장 | DNP DS620 으로 인쇄 |
| 광고·인트로 | 자동 생성한 임시 영상 (15초 / 8초) | `data/mindroom/media/` 에 넣은 실제 영상 |

부분만 바꿔 시험할 수도 있습니다.
```powershell
mindroom run --mode sim --printer real        # 프린터만 실제로
mindroom run --mode real --video sim          # 머리띠·프린터는 실제, 영상만 임시(비용 없이 리허설)
mindroom run --mode sim --config config/test_soak.yaml   # 시간을 압축해 빠르게 연속 시험
```

화면 열기: `scripts\open_screens.bat` (크롬 창 3개: 운영 페이지, 비주얼라이저 전체화면, LED 전체화면).
접속 키를 쓰는 경우 먼저 `set MINDROOM_KEY=키` 를 해 두면 주소에 붙여 엽니다(키는 영문·숫자·`-`·`_` 만).
**LED 와 비주얼라이저는 반드시 화면에 보이는 창이어야 합니다.** 크롬은 가려지거나 최소화된 창의 영상과 애니메이션을 멈춥니다.
LED·비주얼라이저 창은 영상이 자동 재생되도록 `--autoplay-policy=no-user-gesture-required` 로 띄웁니다.

화면까지 포함한 자동 확인: 서버를 띄운 뒤 `python scripts\capture_screens.py <저장 폴더>` — 손님 한 분의 흐름을 진행시키며 세 화면을 장면마다 찍습니다(`--dev gen_fail`, `--dev eeg_drop` 으로 장애 상황도).

실행 전 점검: `mindroom check --mode real` — 빠진 패키지, 키, 자산, 프린터, 동의서 검토 여부를 표로 보여 줍니다(외부 호출 없음).

## 4. 한 손님의 흐름

| 단계 | 운영자가 하는 일 (태블릿) | 뒤에서 일어나는 일 |
|---|---|---|
| 1 착용 | 머리띠를 씌우고 네 지점이 초록이 되면 **착용 확인** | 평소 상태(기준선) 측정 시작 |
| 2 동의 | 태블릿을 건네 서명을 받음 | 서명은 아직 메모리에만 |
| 3 이름 | 이름 입력 | |
| 4 향 선택 | 고른 향을 누름 → 화면이 **"지금 향을 맡게 해주세요"** 로 바뀌면 바로 시향 | 1.5초 건너뛰고 3초 측정 → 감정 분석 → 이미지·프롬프트 선택 → **영상 제작 시작** |
| 5 재생 | **영상 재생** | LED: 광고 시작. 광고 동안 집중·흥미 등 반응 기록 |
| 6 진행 | 지켜보기 | 광고 → 인트로(어두워짐) → 개인화 영상(서서히 등장, 2회). 개인화 영상이 시작되면 카드 자동 인쇄 |
| 7 마무리 | 카드 전달, 머리띠 회수 → **완료** | 기록 저장. 2분 동안 누르지 않으면 자동으로 첫 화면 |

어느 단계에서든 **처음으로**를 누르면 취소됩니다. 분석이 끝나기 전에 취소하면 아무 기록도 남지 않습니다.

## 5. 문제가 생겼을 때 (자동 대응)

| 상황 | 시스템의 대응 | 운영자가 보는 것 |
|---|---|---|
| 머리띠 연결 실패·끊김 | 합성 신호로 바꿔 계속 진행. 감정 분면도 **지금까지 덜 나온 쪽**으로 배정. 다음 손님 때 다시 연결 시도 | 태블릿 위쪽 빨간 띠 "대체 신호 사용 중" |
| 신호가 계속 나쁨 | 20초 뒤 **그래도 진행** 버튼이 나옴 → 위와 같이 처리 | 착용 화면의 신호등 |
| 영상 제작 실패·지연 | 미리 준비한 예비 영상 중 **가장 덜 나온 것**(같은 향 우선) 재생 | 진행 화면에 "준비된 영상 사용" |
| 제작 실패가 3번 연속 | 10분 동안 제작 요청을 쉬고 예비 영상만 사용 (헛돈·대기 방지) | 영상 제작 배지가 주황색 |
| 인트로가 끝났는데 영상이 아직 | 로딩 영상을 최대 25초 돌린 뒤 예비 영상 | LED 에 로딩 영상 |
| LED 화면이 끊김 | 서버가 시간을 재서 계속 진행, 다시 붙으면 그 위치부터 재생 | LED 연결 배지 |
| 프린터 오류 | 카드 이미지는 저장됨 | 마무리 화면의 **다시 인쇄** |
| 태블릿이 꺼지거나 새로고침 | 같은 단계가 그대로 다시 보임 | — |
| 서버 프로그램이 죽음 | `run_real.bat` 이 3초 뒤 다시 띄움 | 잠시 연결 끊김 표시 |

이미지·프롬프트·오브젝트·예비 영상은 항상 **가장 덜 쓰인 것 우선**으로 고릅니다. 사용 횟수는 `usage.json` 에 남아 서버를 껐다 켜도 이어집니다.

## 6. 자산 넣는 곳

| 무엇 | 위치 | 규격 |
|---|---|---|
| 시작 이미지 | `data/mindroom/images/<향 id>/<느낌>/*.jpg` | 세로 9:16 (1080×1920 권장). 느낌 폴더: `flutter` 설렘 · `comfort` 편안함 · `clarity` 또렷함 · `calm` 차분함 |
| 브랜드 광고 | `data/mindroom/media/ad.mp4` | 세로, 60초 |
| 인트로 | `data/mindroom/media/intro.mp4` | 세로, 45초, 문이 열리며 끝 |
| 로딩 루프 | `data/mindroom/media/loading.mp4` | 세로, 6~10초, 처음과 끝이 이어지게 |
| 예비(폴백) 영상 | `data/mindroom/media/fallback/<향 id>/*.mp4` | 세로 8초. 향마다 2편 이상 |
| 제품·카드 문구 | `assets/products.yaml` | 향 id 가 위 폴더 이름과 같아야 함 |
| 프롬프트 | `assets/prompts.yaml` | 템플릿 30개 + 향별 오브젝트 |
| 동의서 | `assets/consent_ko.yaml` | 법무 검토 후 `legal_reviewed: true` |

향 id: `peach_hills`, `fleur_forest`, `eau_swamp`, `cloud_coast`, `rose_garden`, `world_06`(미정).
임시 자산은 `mindroom demo-assets` 로 만듭니다(이미 있으면 건너뜀, `--force` 로 다시).
`data/mindroom/` 은 저장소(git)에 올라가지 않습니다.

## 7. 현장 PC 설정 (`config/local.yaml`)

PC 마다 다른 값은 여기에 둡니다. 저장소에 올라가지 않습니다.
```yaml
mindroom:
  server:
    access_key: "현장에서-정한-키"      # 태블릿 첫 접속 때 한 번 입력. 비우면 누구나 접속 가능
  printer:
    name: "DP-DS620"                    # 제어판 > 프린터에 보이는 이름 그대로
  storage:
    data_dir: "C:/mindroom-data"        # 기록 저장 위치 (로컬 디스크 권장)
    mirror_dir: "//NAS/mindroom"        # 있으면 손님이 끝날 때마다 복사 (실패해도 진행)
    retention_days: 30
eeg:
  brainflow:
    serial_number: ""                   # 머리띠가 여러 대면 "Muse-XXXX"
```
Higgsfield 키는 `.env.local` 의 `HF_KEY=<key-id>:<key-secret>` 입니다(저장소에 올라가지 않음).

## 8. 저장되는 것

```
<data_dir>/
  usage.json                       사용 횟수 (공평 선택용)
  sessions/<세션 ID>/              익명 기록 — 이름 없음
    session.json                   향, 감정, 고른 이미지·프롬프트, 영상 출처, 광고 반응, 시각
    eeg_raw.npz  personal.mp4
  private/<세션 ID>/               이름·서명 — 분리 보관
    person.json  signature.png  card.png
```
- 세션 ID 는 시각으로 만든 익명 번호입니다.
- 보관 기간(`retention_days`)이 지난 기록은 서버를 켤 때 지웁니다.
- Supabase 연동은 자리만 있습니다(`src/mindroom/storage/supabase.py`). 지금은 파일로 저장합니다.

## 9. 개장 전 점검표

- [ ] `mindroom check --mode real` 에 빨간 항목이 없다
- [ ] `config/local.yaml` 에 `access_key`, 프린터 이름, 저장 위치를 넣었다
- [ ] 광고·인트로·예비 영상·이미지를 실제 자산으로 바꿨다 (전부 세로)
- [ ] 동의서 법무 검토 완료, `legal_reviewed: true`
- [ ] LED 송출 화면이 640×1024 로 정확히 매핑된다 (`/led/` 를 띄워 모서리 확인)
- [ ] `--mode real --video sim` 으로 리허설 3회: 머리띠 연결, 인쇄, LED 전환 확인
- [ ] 머리띠 전원을 꺼서 "대체 신호" 로 넘어가는지, 다음 손님 때 다시 붙는지 확인
- [ ] 인터넷을 끊어 예비 영상으로 넘어가는지 확인
- [ ] 머리띠 충전·소독 용품, 인화지·리본 여분

## 10. 알아 둘 한계

- 향 반응 측정이 3초로 짧아 통계적 신뢰도가 높지 않습니다. 결과는 "가장 가까운 느낌으로 해석"이며, 신뢰도가 낮으면 덜 쓰인 분면으로 넘깁니다.
- 평소 상태를 재는 동안 손님이 서명하고 말하기 때문에 움직임이 섞입니다. 필요하면 `mindroom.eeg.rest_before_stimulus_s` 를 5~10 으로 올려 시향 직전에 "정면을 봐 주세요" 구간을 넣을 수 있습니다(손님당 그만큼 길어짐). 현장 시험 후 결정하세요.
- 영상 제작은 **한 번에 한 편**입니다. 손님 간격이 3분 이상이면 자연히 지켜집니다.
- 임시 이미지·프롬프트·카드 문구·동의서는 모두 교체 대상입니다.
