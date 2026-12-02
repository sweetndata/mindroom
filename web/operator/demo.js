/* 운영 화면 데모 데이터 (?demo=1). 서버 없이 모든 단계·phase 를 한 번씩 보여 준다.
 * window.MR_DEMO = { config, samples:[{label, snap, toast?}] }. 계약 4장 스냅샷 형식 그대로. */
(function (global) {
  'use strict';

  var products = [
    { id: 'peach_hills', name: 'ECRIN', name_ko: '에끄랑', world: 'PEACH HILLS', color: '#FF9EB0', tagline: '핑크빛 복숭아 언덕', placeholder: false },
    { id: 'fleur_forest', name: 'LA FLEURS', name_ko: '라 플레르', world: 'FLEUR FOREST', color: '#4FB286', tagline: '거대한 튤립이 자라는 숲', placeholder: false },
    { id: 'eau_swamp', name: 'BERRYBAIE EAU', name_ko: '베리베이 오', world: 'EAU SWAMP', color: '#7A3B8F', tagline: '보랏빛 안개가 내린 습지', placeholder: false },
    { id: 'cloud_coast', name: 'BLANC LE NOIR', name_ko: '블랑 르 누아', world: 'CLOUD COAST', color: '#E7C9A0', tagline: '구름이 내려앉은 해안', placeholder: false },
    { id: 'rose_garden', name: 'PLUIE DE ROSE', name_ko: '플뤼 드 로즈', world: 'ROSE GARDEN', color: '#D2264F', tagline: '비에 젖은 장미 정원', placeholder: false },
    { id: 'world_06', name: '(미정)', name_ko: '여섯 번째 향', world: '(미정)', color: '#B9A9C4', tagline: '', placeholder: true }
  ];

  var config = {
    mode: 'sim',
    products: products,
    quadrants: [
      { id: 'flutter', label_ko: '설렘', color: '#E2507A' },
      { id: 'comfort', label_ko: '편안함', color: '#E9A93B' },
      { id: 'clarity', label_ko: '또렷함', color: '#2FA893' },
      { id: 'calm', label_ko: '차분함', color: '#6B3FA0' }
    ],
    metrics: [
      { id: 'focus', label_ko: '집중' }, { id: 'arousal', label_ko: '각성' }, { id: 'relax', label_ko: '이완' },
      { id: 'valence', label_ko: '긍정' }, { id: 'drowsy', label_ko: '졸림' }, { id: 'interest', label_ko: '흥미' }
    ],
    consent: {
      version: 'draft-2026-12-02',
      legal_reviewed: false,
      title: '뇌 반응 측정 및 개인정보 수집·이용 동의서',
      body: '「마음의 방」 체험에 참여해 주셔서 감사합니다.\n' +
        '체험을 위해 아래 정보를 수집·이용하고자 합니다. 내용을 읽고 동의 여부를 선택해 주세요.\n\n' +
        '1. 수집하는 정보\n · 이름(또는 별명): 출력 카드에 표시하기 위해 사용합니다.\n' +
        ' · 뇌 반응 측정값(EEG): 머리띠 형태의 측정기로 얻는 뇌파 신호와 그 분석 결과입니다.\n' +
        ' · 선택한 향, 체험 일시, 서명\n\n' +
        '2. 이용 목적\n · 향에 대한 반응을 분석해 개인 맞춤 영상과 출력 카드를 만들어 드립니다.\n · 체험 운영 기록 및 품질 개선\n\n' +
        '3. 보관 기간\n · 체험일로부터 30일간 보관한 뒤 지체 없이 파기합니다.\n · 이름·서명은 뇌 반응 측정값과 분리해 보관합니다.\n\n' +
        '4. 동의를 거부할 권리\n · 동의하지 않으실 수 있으며, 이 경우 체험 참여가 제한됩니다.\n · 뇌 반응 측정값은 건강 상태의 진단 목적으로 사용하지 않습니다.\n\n' +
        '5. 문의: (브랜드 담당 부서 / 연락처 — 확정 후 기재)',
      items: [
        { id: 'privacy', required: true, text: '(필수) 개인정보(이름, 서명, 체험 일시) 수집·이용에 동의합니다.' },
        { id: 'eeg', required: true, text: '(필수) 뇌 반응 측정값(EEG)의 수집·이용에 동의합니다.' },
        { id: 'research', required: false, text: '(선택) 이름을 제외한 측정 결과를 광고 효과 분석 등 통계 자료로 활용하는 데 동의합니다.' }
      ]
    },
    timings: { baseline_min_s: 10, stimulus_skip_s: 1.5, measure_s: 3, ad_s: 15, intro_s: 8, finish_timeout_s: 120 },
    led: { canvas: [640, 1024] },
    auth_required: false
  };

  var STEP = { idle: 0, wearing: 1, consent: 2, name: 3, product: 4, measuring: 4, ready: 5, ad: 6, intro: 6, loading: 6, personal: 6, finishing: 7 };

  function chan(status, std) { return { status: status, std_uv: std }; }
  function goodEeg() {
    return {
      origin: 'sim', fallback_reason: null, ok: true,
      channels: { TP9: chan('good', 11.2), AF7: chan('good', 9.8), AF8: chan('good', 10.4), TP10: chan('good', 12.1) },
      baseline_s: 12.4, baseline_ready: true, wear_override_allowed: false
    };
  }
  function devices(over) {
    var d = { printer: { ok: true, message: null }, generator: { breaker_open: false, cooldown_remaining_s: 0 }, led_clients: 1 };
    for (var k in (over || {})) d[k] = over[k];
    return d;
  }
  var SID = '20261202_153000_123';
  var eau = products[2];
  var productInfo = { id: eau.id, name: eau.name, name_ko: eau.name_ko, world: eau.world, color: eau.color };

  function S(state, phase, o) {
    o = o || {};
    var idle = state === 'idle';
    var s = {
      session_id: idle ? null : SID, state: state, phase: phase, step: STEP[state], steps_total: 7,
      started_at: idle ? null : '2026-12-02T15:30:00+09:00', state_since: '2026-12-02T15:30:10+09:00', mode: 'sim',
      name: null, product: null,
      eeg: goodEeg(),
      countdown: null, emotion: null,
      generation: { status: 'idle', source: null, elapsed_s: null, message: null },
      playback: { item: 'idle', remaining_s: null, total_s: null },
      print: { status: 'idle', message: null, preview_url: null },
      devices: devices(),
      warnings: []
    };
    for (var k in o) s[k] = o[k];
    return s;
  }

  var emotion = { quadrant: 'flutter', label_ko: '설렘', valence: 0.42, arousal: 0.31, confidence: 'normal', source: 'eeg' };

  function cardSvg() {
    var svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 620 922">' +
      '<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#9a5aa8"/><stop offset="1" stop-color="#f3d7e4"/></linearGradient></defs>' +
      '<rect width="620" height="922" fill="#fff"/><rect width="620" height="520" fill="url(#g)"/>' +
      '<circle cx="372" cy="250" r="26" fill="#E2507A" stroke="#fff" stroke-width="6"/>' +
      '<text x="310" y="600" font-size="26" text-anchor="middle" fill="#66566b" font-family="sans-serif">무의식 속 향기의 감정</text>' +
      '<text x="310" y="680" font-size="64" font-weight="700" text-anchor="middle" fill="#E2507A" font-family="sans-serif">설렘</text>' +
      '<text x="310" y="760" font-size="30" text-anchor="middle" fill="#2a1730" font-family="sans-serif">BERRYBAIE EAU</text>' +
      '<text x="310" y="880" font-size="22" text-anchor="middle" fill="#66566b" font-family="sans-serif">홍길동 님 · 2026.12.02 15:30 · No.0007</text></svg>';
    return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
  }

  var samples = [];
  function add(label, snap, toast) { samples.push({ label: label, snap: snap, toast: toast || null }); }

  add('0 대기', S('idle', 'waiting'));

  var badEeg = goodEeg();
  badEeg.ok = false;
  badEeg.channels = { TP9: chan('good', 12.0), AF7: chan('flat', 0.4), AF8: chan('noisy', 88.0), TP10: chan('no-data', null) };
  badEeg.baseline_s = 0; badEeg.baseline_ready = false;
  add('1 착용 · 신호 불량', S('wearing', 'checking', { eeg: badEeg }));

  var overEeg = JSON.parse(JSON.stringify(badEeg));
  overEeg.wear_override_allowed = true;
  add('1 착용 · 불량 + 진행 허용', S('wearing', 'checking', { eeg: overEeg }));

  add('1 착용 · 신호 양호', S('wearing', 'checking'));
  add('2 동의서', S('consent', 'signing'));
  add('3 이름', S('name', 'typing'));
  add('4 제품 선택', S('product', 'choosing', { name: '홍길동' }));

  var base = { name: '홍길동', product: productInfo };
  add('4 측정 · 기준선 대기', S('measuring', 'waiting_baseline', {
    name: base.name, product: base.product, countdown: { label: 'baseline_wait', remaining_s: 4, total_s: 10 } }));
  add('4 측정 · 휴지', S('measuring', 'resting', {
    name: base.name, product: base.product, countdown: { label: 'rest', remaining_s: 3, total_s: 5 } }));
  add('4 측정 · 시향', S('measuring', 'sniffing', {
    name: base.name, product: base.product, countdown: { label: 'sniff', remaining_s: 3.2, total_s: 4.5 } }));
  add('4 측정 · 분석', S('measuring', 'analyzing', { name: base.name, product: base.product }));

  add('5 준비 · 제작 중', S('ready', 'generating', {
    name: base.name, product: base.product, emotion: emotion,
    generation: { status: 'running', source: null, elapsed_s: 34.2, message: '임시 제작 중' } }));
  add('5 준비 · 제작 완료', S('ready', 'generated', {
    name: base.name, product: base.product, emotion: emotion,
    generation: { status: 'ready', source: 'generated', elapsed_s: 81.0, message: null },
    print: { status: 'idle', message: null, preview_url: null } }));
  add('5 준비 · 폴백 영상', S('ready', 'fallback', {
    name: base.name, product: base.product, emotion: { quadrant: 'calm', label_ko: '차분함', valence: -0.4, arousal: -0.5, confidence: 'low', source: 'fair_fallback' },
    generation: { status: 'fallback', source: 'fallback', elapsed_s: 120.0, message: '준비된 영상으로 대체' } }));

  var gen = { status: 'ready', source: 'generated', elapsed_s: 81.0, message: null };
  function playing(state, item, rem, total, print) {
    return S(state, 'playing', {
      name: base.name, product: base.product, emotion: emotion, generation: gen,
      playback: { item: item, remaining_s: rem, total_s: total },
      print: print || { status: 'idle', message: null, preview_url: null } });
  }
  add('6 광고', playing('ad', 'ad', 41, 60));
  add('6 인트로', playing('intro', 'intro', 20, 45));
  add('6 로딩 (영상 대기)', playing('loading', 'loading', 12, 25));
  add('6 개인화 영상 · 인쇄 중', playing('personal', 'personal', 9.5, 16.4, { status: 'printing', message: null, preview_url: cardSvg() }));

  add('7 마무리', S('finishing', 'handover', {
    name: base.name, product: base.product, emotion: emotion, generation: gen,
    playback: { item: 'end', remaining_s: null, total_s: null },
    countdown: { label: 'finish', remaining_s: 96, total_s: 120 },
    print: { status: 'sim_saved', message: '시뮬레이션: 파일로 저장됨', preview_url: cardSvg() } }));

  // 예외 상황 샘플
  var fbEeg = goodEeg();
  fbEeg.origin = 'sim_fallback'; fbEeg.fallback_reason = 'stall';
  add('예외 · 대체 신호(sim_fallback)', S('measuring', 'sniffing', {
    name: base.name, product: base.product, eeg: fbEeg, countdown: { label: 'sniff', remaining_s: 2.4, total_s: 4.5 } }));

  add('예외 · 영상 차단기 열림', S('ready', 'generating', {
    name: base.name, product: base.product, emotion: emotion,
    generation: { status: 'running', source: null, elapsed_s: 8.0, message: '임시 제작 중' },
    devices: devices({ generator: { breaker_open: true, cooldown_remaining_s: 437 } }) }));

  add('예외 · 프린터 오류', S('finishing', 'handover', {
    name: base.name, product: base.product, emotion: emotion, generation: gen,
    countdown: { label: 'finish', remaining_s: 80, total_s: 120 },
    print: { status: 'failed', message: '프린터 용지 없음', preview_url: cardSvg() },
    devices: devices({ printer: { ok: false, message: '프린터 용지 없음' }, led_clients: 0 }),
    warnings: ['printer: 용지 없음'] }));

  add('예외 · API 오류 토스트', S('wearing', 'checking', { eeg: badEeg }),
    { error: 'signal_not_ready', message: '신호가 아직 불안정합니다. 머리띠를 다시 확인해 주세요.', state: 'wearing' });

  global.MR_DEMO = { config: config, samples: samples };
})(window);
