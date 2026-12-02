# mindroom — Luvfume 팝업 「마음의 방」 운영 서버

향을 맡은 순간의 뇌 반응을 읽어, 그 자리에서 손님만의 영상을 만들어 LED 에 띄우고 카드로 뽑아 주는 설치물의 전체 코드입니다.

```
 머리띠(Muse 2) ─► 평소 상태 측정 ─► 향 맡기(1.5초 뒤 3초 측정) ─► 네 가지 느낌 중 하나
                                                                      │
                 향(세계관) + 느낌에 맞는 그림·프롬프트를 "덜 쓰인 것부터" 선택
                                                                      │
        광고 60초 + 인트로 45초가 나가는 동안  Higgsfield / Kling 4.0 flash 로 8초 영상 제작
                                                                      │
              LED: 광고 → 인트로(어두워짐) → 개인화 영상(서서히 등장 × 2회)  +  카드 자동 인쇄
```

| 화면 | 주소 | 기기 |
|---|---|---|
| 운영 페이지 | `/operator/` | 태블릿 — 직원에게 "지금 할 일"을 한 줄씩 안내 |
| 뇌파 비주얼라이저 | `/visualizer/` | 55인치 모니터 — 실시간 파형과 지표 6개(집중·각성·이완·긍정·졸림·흥미) |
| LED 재생 | `/led/` | LED 640×1024 — 광고·인트로·개인화 영상 |

## 빠른 시작 (장비·비용 없이)

> **venv 는 로컬 디스크에 두세요.** 이 폴더가 네트워크 공유에 있으면 공유 위의 venv 에서는 numpy 가 뜨지 않습니다.

```powershell
uv venv $env:USERPROFILE\.venvs\luvfume --python 3.13
uv pip install --python $env:USERPROFILE\.venvs\luvfume\Scripts\python.exe -e ".[dev,print]"
& $env:USERPROFILE\.venvs\luvfume\Scripts\Activate.ps1

mindroom run --mode sim --open      # 시뮬레이션: 합성 뇌파 + 임시 영상 + 카드는 파일로 저장
```
브라우저에 화면 세 개가 열립니다. 운영 페이지에서 **새 손님 시작**부터 **완료**까지 눌러 보면 전체 흐름이 돕니다.
서버 없이 화면만 보려면 `web/operator/index.html?demo=1`, `web/visualizer/index.html?demo=1`, `web/led/index.html?demo=1` 을 엽니다.

```powershell
pytest tests                         # 네트워크·장비 없이 도는 테스트 (루트에서 pytest 만 치지 말 것)
```

## 실제 실행

```powershell
uv pip install --python $env:USERPROFILE\.venvs\luvfume\Scripts\python.exe -e ".[dev,print,muse,higgsfield]"
mindroom check --mode real           # 빠진 패키지·키·자산·프린터를 점검 (외부 호출 없음)
mindroom run --mode real             # Muse 2 + Higgsfield(Kling 4.0 flash) + DNP DS620
mindroom run --mode real --video sim # 리허설: 영상만 임시로 (비용 0)
```
현장 PC 값(접속 키, 프린터 이름, 저장 위치)은 `config/local.yaml`, API 키는 `.env.local` 에 둡니다. 둘 다 저장소에 올라가지 않습니다.
자세한 절차와 개장 전 점검표: [docs/11_mindroom.md](docs/11_mindroom.md)

## 멈추지 않게 하는 장치

| 상황 | 대응 |
|---|---|
| 머리띠 연결 실패·끊김 | 합성 신호로 바꿔 계속 진행, 다음 손님 때 다시 연결 시도 |
| 대체 신호·신뢰도 낮은 측정 | 느낌(분면)까지 **지금까지 덜 나온 쪽**으로 배정 |
| 이미지·프롬프트·오브젝트 | 언제나 **가장 덜 쓰인 것 우선** (사용 횟수는 파일에 남아 재시작해도 유지) |
| 영상 제작 실패·지연 | 미리 만든 예비 영상 중 **가장 덜 나온 것**(같은 향 우선) |
| LED 화면·태블릿 끊김 | 서버가 시간을 재서 진행, 다시 붙으면 같은 자리로 복귀 |
| 프린터 오류 | 카드 이미지는 저장, 태블릿에서 다시 인쇄 |

## 폴더

```
src/mindroom/            운영 서버 (FastAPI)
  session.py             손님 한 분의 진행 순서 (상태 머신)
  eeg_hub.py metrics.py  뇌파 연속 수집 · 시뮬레이션 폴백 · 실시간 지표 6개 · 광고 반응 분석
  fair.py assets.py      공평 선택(덜 쓰인 것 우선) · 제품/이미지/프롬프트
  generation.py          영상 제작 → 검증 → 실패 시 예비 영상
  playback.py            LED 재생 순서
  printing.py consent.py 출력 카드 · 동의서
  storage/               파일 저장소 (+ Supabase 자리)
src/luvfume/             측정·분석·영상 코어 (EEG 특징, 감정, Higgsfield, ffmpeg 후처리)
web/                     화면 3종 — 빌드 없는 HTML/CSS/JS. 디자이너는 여기만 고치면 됩니다
  shared/ operator/ visualizer/ led/
assets/                  제품·카드 문구, 프롬프트, 동의서 (내용물)
config/                  default.yaml + mode_sim.yaml / mode_real.yaml / local.yaml(PC별)
scripts/                 run_sim.bat · run_real.bat · open_screens.bat
docs/                    설계·운영 문서 (00_status.md 부터)
deliverables/            전달용 PDF (브랜드 담당자용 안내서, 디자이너용 비주얼라이저 가이드)
tests/
```

## 문서

| 문서 | 내용 |
|---|---|
| [docs/00_status.md](docs/00_status.md) | 현재 상태, 함정, 다음 할 일 |
| [docs/11_mindroom.md](docs/11_mindroom.md) | 설치·실행·현장 운영·점검표 |
| [docs/12_api.md](docs/12_api.md) | 화면과 서버가 주고받는 형식 (API · WebSocket) |
| [docs/02_eeg_protocol.md](docs/02_eeg_protocol.md) | 측정 방법과 지표 |
| [docs/04_video_pipeline.md](docs/04_video_pipeline.md) | 영상 모델 측정·단가 |
| [docs/10_brand_checklist.md](docs/10_brand_checklist.md) | 브랜드에서 받아야 하는 것 |

## 연구용 CLI (`luvfume`)

운영 서버와 별개로, 단계별 실험 도구가 남아 있습니다.

| 명령 | 용도 |
|---|---|
| `luvfume led-spec` | LED 캔버스·crop 계산 |
| `luvfume eeg-check --source brainflow` | Muse 2 접촉 품질 확인 |
| `luvfume record` / `luvfume analyze FILE.npz` | 녹화 / 분석 |
| `luvfume generate IMAGE --provider higgsfield` | 영상 1편 생성 시험 (비용 발생) |
| `luvfume postprocess VIDEO` | 색 보정·루프 실험 |

## 주의

- 뇌파는 민감 정보입니다. 측정 기록은 익명 ID 로, 이름·서명은 별도 폴더에 보관합니다. `data/` 는 저장소에 올리지 않습니다.
- 동의서(`assets/consent_ko.yaml`)·카드 문구·프롬프트·임시 영상은 **초안/자리표시**입니다. 실제 운영 전에 교체하세요.
- 감정 결과는 학술적으로 검증된 판독이 아니라 "향에 대한 뇌 반응을 가장 가까운 느낌으로 해석"한 것입니다.
