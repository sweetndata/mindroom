# 비주얼라이저 (55인치 뇌파 화면)

- **색·글꼴·크기**: `style.css` 맨 위 `:root` 변수. 6지표 색 `--m-*`, 4분면 색 `--q-*`, 파형 색 `--w-1~4`, 대역 색 `--b-*`, 글자 크기 `--fs-*`.
  크기 단위 `--u` 는 1920×1080 에서 1px (4K 에서 2px, 세로 화면은 폭 1080 기준)이라 해상도가 바뀌어도 비율이 유지됩니다.
- **문구**: `app.js` 맨 위 `TEXT` 객체 한 곳에 모든 한글이 있습니다 (상태 문구, 지표·채널 이름, 공개 연출 한 줄 등).
- **숫자 설정**: `app.js` 의 `CFG` (파형 보이는 길이 `windowS`, 지표 부드러움 `metricTauS`, 공개 연출 유지 `revealHoldS` 등).
- **배치**: `style.css` 의 `#stage` 그리드(가로)와 맨 아래 `@media (orientation: portrait)`(세로).
- **상태별 모양**: `body[data-state=…]`, `body[data-phase=sniffing]`, `body.is-revealed` 선택자로 CSS 에서 바꿉니다.
- 공개 연출(큰 감정 글자)은 시계로 움직이며 CSS 변수 `--rv-*` (0→1) 로 제어됩니다 (`.reveal-*` 규칙).
- **데모**: 서버 없이 `index.html?demo=1` (공용 `api.js` 가 없어도 자동 데모). 모든 상태를 몇 초씩 자동 순환합니다.
  `&state=idle|wearing|consent|measuring|ready|ad|personal|finishing` 으로 고정 (`measuring` = 향 측정 카운트다운 반복,
  `ready` = 공개 연출 → 약 8초 뒤 가라앉은 화면, 20초마다 다시). `&quadrant=flutter|comfort|clarity|calm`, `&name=이름`.
- 캡처 예: `chrome --headless=new --hide-scrollbars --window-size=1920,1080 --virtual-time-budget=4000 --screenshot=out.png "file:///…/index.html?demo=1&state=ready"`
- 실제 운영: 서버의 `/visualizer/` 에서 `/ws/visualizer` 에 붙습니다. 연결이 끊겨도 마지막 값에서 잔잔하게 계속 움직이며 오류 문구는 보이지 않습니다.
- 오른쪽 아래 아주 작은 점 = 신호 원천(초록: 실제, 보라: 합성, 흐림: 연결 없음). 채널 이름 옆 작은 점 = 채널 신호 상태.
