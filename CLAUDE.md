# mindroom (Luvfume 팝업): 프로젝트 지침

팝업 설치물 「마음의 방」: 머리띠(Muse 2) 착용 → 평소 상태 측정 → 시향(1.5 s 제외 후 3 s 측정) → FAA(valence)·β/α(arousal) → 감정 4분면
→ 향(세계관)·분면에 맞는 이미지·프롬프트를 **덜 쓰인 것 우선**으로 선택 → **Higgsfield / Kling 4.0 flash** i2v 720p 8 s (생성 78~88 s 실측)
→ 8 s × 2회 + 페이드로 구워 P2.5 LED(640×1024 세로)에 재생, DNP 카드 인쇄.
운영은 `src/mindroom`(FastAPI 서버 + `web/` 화면 3종)이 맡고, 측정·분석·영상 코어는 `src/luvfume` 에 있다.

**새 세션은 `docs/00_status.md` 부터 읽으세요.** 그다음 `docs/11_mindroom.md`(운영) → `docs/12_api.md`(화면·API 계약) → `docs/05_open_questions.md`(미결).

## 환경
- 이 폴더는 사내 NAS 의 네트워크 공유입니다. **드라이브 문자는 PC 마다 다릅니다.** **venv 는 `%USERPROFILE%\.venvs\luvfume`** (공유에 두면 numpy DLL 로드 실패).
  실행 파일: `%USERPROFILE%\.venvs\luvfume\Scripts\python.exe` (Python 3.13)
- ffmpeg 는 imageio-ffmpeg 번들 바이너리를 `%LOCALAPPDATA%\luvfume` 에 복사해 씁니다 (`luvfume/video/ffmpeg.py`). 시스템 ffmpeg 는 없습니다.
- **쓰기가 잦은 폴더는 로컬 디스크** (`config/local.yaml`): `paths.sessions_dir`/`cache_dir`/`outputs_dir`, `mindroom.storage.data_dir`. 공유에 두면 후처리가 2배 이상 느려집니다.
- 콘솔 한글 출력: `PYTHONIOENCODING=utf-8`
- 테스트: **`pytest tests`** (루트에서 `pytest` 만 치면 `pytest-cache-files-*` 잔재 때문에 PermissionError). pytest 캐시는 꺼져 있습니다.
- git: 공유 폴더라 소유자 검사에 걸립니다. 전역 설정을 바꾸지 말고 **`git -c safe.directory=* <명령>`** 으로 실행합니다. 원격: `https://github.com/sweetndata/mindroom.git` (비공개).

## 실행
- `mindroom run --mode sim` — 합성 뇌파 + 임시 영상 + 카드 파일 저장 (비용·장비 없음). `--open` 으로 화면 3개.
- `mindroom run --mode real` — Muse 2 + Higgsfield + DNP. 부분 시뮬레이션: `--eeg sim` `--video sim` `--printer sim`.
- `mindroom check --mode real` — 패키지·키·자산·프린터 점검(외부 호출 없음). `mindroom demo-assets` — 임시 자산 생성.
- 화면만: `web/<operator|visualizer|led>/index.html?demo=1` (서버 불필요).

## 규칙
- 파라미터는 코드에 하드코딩하지 말고 `config/default.yaml` 에 둡니다. PC·현장 값은 `config/local.yaml`, 모드 값은 `config/mode_sim.yaml`/`mode_real.yaml`.
  병합 순서: default → local → mode → `--config` → CLI 플래그.
- **화면(`web/`)과 서버는 `docs/12_api.md` 의 계약으로만 만납니다.** 스냅샷·메시지의 필드 이름을 바꾸면 화면이 깨집니다. 필드 추가는 자유.
  `web/` 은 빌드 없는 HTML/CSS/JS 이고 외부 CDN·웹폰트를 쓰지 않습니다(현장 인터넷이 끊겨도 떠야 함). UX 디자이너가 직접 고치는 영역입니다.
- **현장에서 멈추면 안 됩니다.** 모든 단계에 폴백: 뇌파 실패 → 합성 신호, 신뢰도 낮음 → 덜 쓰인 분면, 생성 실패 → 덜 재생된 예비 영상 → Ken Burns, LED·태블릿 끊김 → 서버 타이머.
  한 세션의 예외가 서버를 죽이면 안 됩니다(컨트롤러의 백그라운드 작업은 try/except + `warnings`).
- **선택은 항상 "가장 덜 쓰인 것 우선"** (`mindroom/fair.py`, 횟수는 `<data_dir>/usage.json`). 무작위 선택을 새로 넣지 않습니다.
- **영상 생성 요청은 반드시 1건씩.** 2건 동시면 300 s 초과로 실패합니다. `generation.py` 의 락·토큰·차단기를 우회하지 않습니다.
- **출력 비율은 `aspect_ratio` 가 아니라 입력 이미지가 결정합니다.** 세로 이미지를 넣어야 세로 영상이 나옵니다.
- 원격 API 는 공개 URL 만 받습니다. base64 는 거부되므로 `luvfume/video/upload.py` 가 올리고 캐시합니다.
- 새 영상 API 는 `luvfume/video/base.VideoProvider` 의 `submit`/`poll`(+`cancel`) 을 구현하고 `video/factory.py` 에 등록합니다.
- **개인정보**: 측정 기록(`sessions/<id>/`)에는 익명 ID 만, 이름·서명·카드는 `private/<id>/` 에 분리. `ready` 단계 전에는 디스크에 아무것도 쓰지 않습니다.
  `data/` 는 git 에서 제외합니다. 세션 폴더에서 내려주는 파일은 `personal.mp4` 뿐입니다.
- 테스트는 네트워크 없이(합성 EEG + sim provider) 돌아야 하고 실제 `data/`·`%LOCALAPPDATA%` 를 건드리지 않습니다(`tmp_path`). API 를 실제로 호출하는 테스트는 만들지 않습니다.
- 임시 자산·프롬프트·카드 문구·동의서(`assets/`, `data/mindroom/`)는 자리표시입니다. `draft`/`legal_reviewed` 표시를 지우지 말고, 실물이 오면 교체합니다.
- API 스펙은 2026-11-26 실제 호출로 확인했습니다 (`docs/04`). 모델 목록은 `GET https://api.higgsfield.ai/models`, 단가는 `POST /estimate/{slug}`. 실패하면 먼저 이 두 가지를 확인하세요.
