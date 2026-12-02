# 운영(태블릿) 화면

빌드 없이 파일만 고치면 됩니다. 서버 없이 `index.html?demo=1` (`&i=번호` 로 특정 샘플) 로 모든 단계를 볼 수 있습니다.

- **문구**: 고정 문구는 `index.html` 안, 상태에 따라 바뀌는 문구는 `app.js` 맨 위 `TEXT` 객체에 있습니다.
- **색**: 공통 색·글꼴·둥글기는 `../shared/tokens.css` 의 `--mr-*`, 이 화면 전용 연한 색·간격·버튼 높이는 `style.css` 맨 위 `:root` 의 `--op-*`.
- **레이아웃**: `style.css` 의 `.stage`(본문) · `.view`(단계 화면) · `.actions`(아래 버튼줄). 세로 배치는 `@media (orientation: portrait)` 블록.
- **단계별 화면**: `index.html` 의 `<section class="view" data-view="...">` 하나가 한 화면입니다(idle·wearing·consent·name·product·ready·playing·finishing).
- **손님에게 넘기는 동의서 단계**에서 숨길 요소에는 `op-only` 클래스를 붙이세요.
- 화면은 서버 스냅샷으로만 그립니다(`app.js` 의 `render()`). 새로고침해도 같은 단계가 나옵니다. 데모 샘플은 `demo.js`.
- 터치 대상은 48px 이상, 주 버튼은 64px 이상 유지해 주세요.
