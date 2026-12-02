# 공용 파일

- `api.js` — 일반 스크립트(모듈 아님). `<script src="/shared/api.js">` 로 불러오면 전역 `window.MR` 이 생깁니다.
  `MR.api.get/post(path[, body])`(실패 시 `{status, error, message, state}` 로 reject) · `MR.connectWs(channel, onMessage, onStatus?)`
  (자동 재연결 1초, `{send, close}` 반환) · `MR.key.get/set` · `MR.withKey(url)` · `MR.qs(name)`.
- `tokens.css` — 색·글꼴 변수 `--mr-*`. 값만 바꾸세요(이름은 계약으로 고정). 어두운 화면은 자기 CSS 에서 덮어씁니다.
- 외부 CDN·웹폰트를 쓰지 않습니다(현장 인터넷이 끊겨도 떠야 합니다).
