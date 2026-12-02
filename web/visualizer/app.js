/* =====================================================================
   마음의 방 — 뇌파 비주얼라이저 (web/visualizer/app.js)
   구성:  1. TEXT (모든 한글 문구)   2. CFG (숫자 설정)
          3. 데이터 처리 (메시지 → model / wave 버퍼)   4. 데모 데이터 생성기
          5. 그리기 (DOM 만들기 + 매 프레임 캔버스·링)   6. 시작
   데이터 쪽은 화면을 직접 건드리지 않고, 그리기 쪽은 model 만 읽는다.
   ===================================================================== */
(function () {
  'use strict';

  /* ===================================================================
     1. TEXT — 화면의 모든 한글 문구 (디자이너가 여기만 고치면 됨)
     =================================================================== */
  var TEXT = {
    brand: '마음의 방',
    eyebrow: '마음의 방 · 지금 이 순간의 뇌파',
    headline: {
      idle: '뇌파를 기다리는 중',
      wearing: '신호 확인 중',
      baseline: '평소 상태를 읽는 중',          // consent · name · product
      rest: '잠시 편안히 계세요',               // measuring: waiting_baseline · resting
      sniffing: '향기에 대한 반응을 읽는 중',
      analyzing: '분석 중',
      ready: '당신의 향기 감정',
      watching: '영상 감상 중 — 실시간 반응',    // ad · intro · loading
      personal: '{name} 님만의 영상',
      personalNoName: '당신만의 영상',
      finishing: '감사합니다'
    },
    pill: '{name} 님 · {product}',
    zone: { wave: '실시간 뇌파', bands: '뇌파의 리듬', rings: '지금 나의 상태', ringsNote: '위쪽 눈금 = 평소', plane: '마음의 위치' },
    lanes: { TP9: '왼쪽 귀', AF7: '왼쪽 이마', AF8: '오른쪽 이마', TP10: '오른쪽 귀' },
    metrics: { focus: '집중', arousal: '각성', relax: '이완', valence: '긍정', drowsy: '졸림', interest: '흥미' },
    baselineMark: '평소',
    nearBaseline: '평소와 비슷',
    bands: { delta: '델타', theta: '세타', alpha: '알파', beta: '베타' },
    bandSymbols: { delta: 'δ', theta: 'θ', alpha: 'α', beta: 'β' },
    bandSlow: '느린 파',
    bandFast: '빠른 파',
    quadrants: { flutter: '설렘', comfort: '편안함', clarity: '또렷함', calm: '차분함' },
    quadrantLines: {
      flutter: '향을 맡는 순간, 마음이 먼저 두근거렸어요',
      comfort: '향을 맡는 순간, 긴장이 스르르 풀렸어요',
      clarity: '향을 맡는 순간, 감각이 또렷하게 깨어났어요',
      calm: '향을 맡는 순간, 마음이 고요히 가라앉았어요'
    },
    planeAxisX: '긍정 →',
    planeAxisY: '↑ 각성',
    readNow: '지금 마음은',
    readResult: '향기 감정',
    readIdle: '평소의 자리',
    stimMarker: '향',
    revealEyebrow: '당신의 향기 감정',
    steps: ['착용', '평소 상태', '향 반응', '분석', '영상'],
    countdown: { baseline_wait: '곧 시작', rest: '편안히', sniff: '향 반응 측정', finish: '마무리' },
    seconds: '초',
    demo: { name: '서연' }
  };

  /* ===================================================================
     2. CFG — 숫자 설정
     =================================================================== */
  var CFG = {
    fs: 64,                 // 파형 표본/초 (계약)
    bufSize: 2048,          // 채널당 링 버퍼 (2의 거듭제곱, 32 s)
    windowS: 5,             // 화면에 보이는 파형 길이 (초)
    latencyS: 0.35,         // 재생 위치를 최신 표본보다 이만큼 늦게 (끊김 흡수)
    catchUpGain: 0.5,       // 재생 위치 보정 세기 (/s)
    metricTauS: 0.4,        // 지표 부드럽게 (시간 상수)
    bandTauS: 0.5,
    gainTauS: 1.6,          // 파형 자동 증폭 변화 속도
    ambientAfterS: 0.45,    // 이 시간 표본이 없으면 잔잔한 파형으로 이어 그림
    prefillS: 8,            // 시작할 때 버퍼를 미리 채우는 길이
    revealHoldS: 6.5,       // 공개 연출에서 큰 글자가 머무는 시간
    trailLen: 64,           // 감정 평면 점의 꼬리 길이 (점 개수)
    trailEveryS: 0.06,
    dprMax: 2
  };
  var CHANNELS = ['TP9', 'AF7', 'AF8', 'TP10'];
  var METRICS = ['focus', 'arousal', 'relax', 'valence', 'drowsy', 'interest'];
  var HERO_METRICS = { focus: true, interest: true };   // 영상 감상 중 강조
  var BANDS = ['delta', 'theta', 'alpha', 'beta'];
  var QUADS = ['flutter', 'comfort', 'clarity', 'calm'];
  var I_VALENCE = 3, I_AROUSAL = 1;

  function qs(name) {
    try { return new URLSearchParams(location.search).get(name); } catch (e) { return null; }
  }
  function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }
  function num(v) { return typeof v === 'number' && isFinite(v); }
  function fmt(tpl, map) { return tpl.replace(/\{(\w+)\}/g, function (_, k) { return map[k] == null ? '' : map[k]; }); }

  /* ===================================================================
     3. 데이터 처리 — 서버(또는 데모)의 메시지를 model 과 wave 버퍼에 담는다
     =================================================================== */
  var model = {
    state: 'idle', phase: 'waiting',
    name: null, product: null, emotion: null,
    countdown: null, countdownAt: 0,
    origin: null, connected: false,
    quality: { TP9: null, AF7: null, AF8: null, TP10: null },
    metrics: new Float64Array([50, 50, 50, 50, 50, 50]),   // 목표값 (그리기 쪽이 부드럽게 따라감)
    metricsLast: new Float64Array([50, 50, 50, 50, 50, 50]),// 마지막으로 받은 실제 값
    bands: new Float64Array([0.22, 0.26, 0.32, 0.20]),
    lastSampleAt: -1e9,
    stimAbs: -1,            // 향 맡은 순간의 표본 번호 (파형 위 표시)
    version: 0,             // 상태가 바뀔 때마다 +1 (그리기 쪽이 감지)
    qualityVersion: 0
  };
  var wave = {
    buf: CHANNELS.map(function () { return new Float32Array(CFG.bufSize); }),
    mask: CFG.bufSize - 1,
    received: 0,            // 지금까지 받은 표본 수 (절대 번호)
    playhead: 0,            // 화면 오른쪽 끝에 그릴 표본 위치 (소수)
    last: new Float32Array(4)
  };

  function now() { return performance.now(); }

  function setStatePhase(state, phase) {
    if (typeof state !== 'string') return;
    var p = typeof phase === 'string' ? phase : model.phase;
    if (state === model.state && p === model.phase) return;
    var wasSniff = model.state === 'measuring' && model.phase === 'sniffing';
    model.state = state; model.phase = p;
    if (state === 'measuring' && p === 'sniffing' && !wasSniff) model.stimAbs = wave.received;
    model.version++;
  }

  function pushSample(c, v) { wave.buf[c][wave.received & wave.mask] = v; wave.last[c] = v; }

  function pushChunk(channels) {
    var n = 0, c, arr;
    for (c = 0; c < 4; c++) { arr = channels[CHANNELS[c]]; if (arr && arr.length > n) n = arr.length; }
    if (n > 640) n = 640;
    for (var i = 0; i < n; i++) {
      for (c = 0; c < 4; c++) {
        arr = channels[CHANNELS[c]];
        var v = arr && i < arr.length ? arr[i] : wave.last[c];
        pushSample(c, num(v) ? v : wave.last[c]);
      }
      wave.received++;
    }
    if (n > 0) model.lastSampleAt = now();
  }

  function handleFrame(f) {
    setStatePhase(f.state, f.phase);
    if (typeof f.origin === 'string') model.origin = f.origin;
    if (f.wave && f.wave.channels) pushChunk(f.wave.channels);
    if (f.metrics) {
      for (var i = 0; i < 6; i++) {
        var v = f.metrics[METRICS[i]];
        if (num(v)) { model.metrics[i] = clamp(v, 0, 100); model.metricsLast[i] = model.metrics[i]; }
      }
    }
    if (f.bands) {
      var s = 0, b, vals = model.bands;
      for (b = 0; b < 4; b++) s += num(f.bands[BANDS[b]]) ? Math.max(0, f.bands[BANDS[b]]) : 0;
      if (s > 0) for (b = 0; b < 4; b++) vals[b] = (num(f.bands[BANDS[b]]) ? Math.max(0, f.bands[BANDS[b]]) : 0) / s;
    }
    if (f.quality) {
      for (var c = 0; c < 4; c++) {
        var q = f.quality[CHANNELS[c]] || null;
        if (q !== model.quality[CHANNELS[c]]) { model.quality[CHANNELS[c]] = q; model.qualityVersion++; }
      }
    }
  }

  function handleState(d) {
    var changed = false;
    if ('name' in d && d.name !== model.name) { model.name = d.name || null; changed = true; }
    if ('product' in d) {
      var pid = d.product ? (d.product.id || d.product.name) : null;
      var old = model.product ? (model.product.id || model.product.name) : null;
      if (pid !== old) changed = true;
      model.product = d.product || null;
    }
    if ('emotion' in d) {
      var eq = d.emotion ? d.emotion.quadrant : null, oq = model.emotion ? model.emotion.quadrant : null;
      if (eq !== oq) changed = true;
      model.emotion = d.emotion || null;
    }
    if ('countdown' in d) {
      var cd = d.countdown;
      if (cd && num(cd.remaining_s)) {
        // 같은 측정이 다시 시작되면(남은 시간이 늘어나면) 향 표시를 새로 찍는다
        if (model.countdown && model.countdown.label === 'sniff' && cd.label === 'sniff' &&
            cd.remaining_s > model.countdown.remaining_s - (now() - model.countdownAt) / 1000 + 1) {
          model.stimAbs = wave.received;
        }
        model.countdown = { label: cd.label || null, remaining_s: cd.remaining_s, total_s: num(cd.total_s) && cd.total_s > 0 ? cd.total_s : cd.remaining_s };
        model.countdownAt = now();
      } else if (model.countdown) { model.countdown = null; changed = true; }
    }
    if (d.eeg && typeof d.eeg.origin === 'string') model.origin = d.eeg.origin;
    if (changed) model.version++;
    setStatePhase(d.state, d.phase);
  }

  function onMessage(msg) {
    if (!msg || typeof msg !== 'object') return;
    if (msg.type === 'frame') handleFrame(msg);
    else if (msg.type === 'state' && msg.data) handleState(msg.data);
  }
  function onStatus(s) { model.connected = s === 'open'; }

  /* 신호가 끊겼을 때(또는 시작 전) 마지막 값에서 잔잔하게 이어 가는 파형·지표 */
  var ambient = { acc: 0, t: 0, amp: 6 };
  function ambientSample(c) {
    var t = ambient.t, a = ambient.amp;
    return a * (0.9 * Math.sin(2 * Math.PI * 9.6 * t + c * 1.3) * (0.7 + 0.3 * Math.sin(t * 0.7 + c)) +
                0.35 * Math.sin(2 * Math.PI * 19 * t + c * 2.1) +
                0.5 * Math.sin(2 * Math.PI * 1.2 * t + c)) + (Math.random() - 0.5) * a * 0.5;
  }
  function pushAmbient(nSamples) {
    for (var i = 0; i < nSamples; i++) {
      ambient.t += 1 / CFG.fs;
      for (var c = 0; c < 4; c++) pushSample(c, ambientSample(c));
      wave.received++;
    }
  }
  function tickData(tNow, dt) {
    if (tNow - model.lastSampleAt > CFG.ambientAfterS * 1000) {
      ambient.acc += dt * CFG.fs;
      var n = Math.floor(ambient.acc);
      if (n > 0) { ambient.acc -= n; pushAmbient(Math.min(n, 32)); }
      var ts = tNow / 1000;
      for (var i = 0; i < 6; i++) model.metrics[i] = clamp(model.metricsLast[i] + 2.2 * Math.sin(ts * 0.31 + i * 1.7), 0, 100);
    } else {
      ambient.acc = 0;
    }
  }

  /* ===================================================================
     4. 데모 — 서버 없이 계약과 똑같은 모양의 메시지를 만들어 onMessage 로 넣는다
     =================================================================== */
  function startDemo() {
    var pinned = qs('state');
    var quadParam = qs('quadrant');
    var firstQuad = QUADS.indexOf(quadParam) >= 0 ? quadParam : 'flutter';
    var name = qs('name') || TEXT.demo.name;
    var product = { id: 'eau_swamp', name: 'BERRYBAIE EAU', name_ko: '베리베이 오', world: 'EAU SWAMP', color: '#B06AC8' };
    var SNIFF = 4.5;

    // [state, phase, 초, countdown]
    var CYCLE = [
      ['idle', 'waiting', 6], ['wearing', 'checking', 4], ['consent', 'signing', 3], ['name', 'typing', 2.5],
      ['product', 'choosing', 2.5], ['measuring', 'waiting_baseline', 3, 'baseline_wait'],
      ['measuring', 'sniffing', SNIFF, 'sniff'], ['measuring', 'analyzing', 2.5],
      ['ready', 'generating', 11], ['ad', 'playing', 8], ['intro', 'playing', 4], ['loading', 'playing', 2],
      ['personal', 'playing', 8], ['finishing', 'handover', 6, 'finish']
    ];
    var PINS = {
      idle: [['idle', 'waiting', 1e9]], wearing: [['wearing', 'checking', 1e9]],
      consent: [['consent', 'signing', 1e9]], name: [['name', 'typing', 1e9]], product: [['product', 'choosing', 1e9]],
      measuring: [['measuring', 'sniffing', SNIFF, 'sniff']],
      ready: [['ready', 'generating', 20], ['measuring', 'analyzing', 1.5]],
      ad: [['ad', 'playing', 1e9]], intro: [['intro', 'playing', 1e9]], loading: [['loading', 'playing', 1e9]],
      personal: [['personal', 'playing', 1e9]], finishing: [['finishing', 'handover', 1e9, 'finish']]
    };
    var seq = PINS[pinned] || CYCLE;
    var isPinned = !!PINS[pinned];

    // 분면별 지표 반응 (집중, 각성, 이완, 긍정, 졸림, 흥미)
    var RESP = {
      flutter: [6, 15, -6, 16, -8, 18],
      comfort: [-4, -13, 16, 15, 4, 6],
      clarity: [18, 14, -8, -13, -10, 4],
      calm:    [-4, -14, 12, -12, 10, -6]
    };
    var WATCH = [10, 4, -2, 3, -6, 15];
    var EMO = { flutter: [0.42, 0.31], comfort: [0.38, -0.33], clarity: [-0.35, 0.36], calm: [-0.4, -0.3] };

    var segI = 0, segT = 0, t = 0, cycle = 0, sampleAcc = 0, tick = 0;
    var resp = new Float64Array(6), env = 0;
    var phases = [Math.random() * 6, Math.random() * 6, Math.random() * 6, Math.random() * 6];
    var blinkNext = 3, blinkT = -1;

    function quadNow() { return QUADS[(QUADS.indexOf(firstQuad) + cycle) % 4]; }
    function seg() { return seq[segI]; }
    function hasName(st) { return ['measuring', 'ready', 'ad', 'intro', 'loading', 'personal', 'finishing'].indexOf(st) >= 0; }
    function hasProduct(st) { return st === 'product' || hasName(st); }

    function lively() {   // 0 = 잔잔, 1 = 가장 활발
      var s = seg();
      if (s[1] === 'sniffing') return 1;
      if (s[0] === 'idle') return 0.15;
      if (s[0] === 'ready' || s[1] === 'analyzing') return 0.65;
      return 0.45;
    }

    function sample(c, tt) {
      var L = lively();
      var ear = c === 0 || c === 3;
      var aAmp = (ear ? 11 : 15) * (1.05 - 0.35 * L) * (0.75 + 0.25 * Math.sin(tt * 0.45 + phases[c]));
      var bAmp = (ear ? 3 : 4.5) * (0.7 + 1.4 * L) * (0.8 + 0.2 * Math.sin(tt * 1.3 + c));
      var v = aAmp * Math.sin(2 * Math.PI * (9.8 + 0.4 * Math.sin(tt * 0.2 + c)) * tt + phases[c]) +
              bAmp * Math.sin(2 * Math.PI * 20.5 * tt + phases[c] * 2) +
              0.3 * bAmp * Math.sin(2 * Math.PI * 27 * tt + c) +
              7 * Math.sin(2 * Math.PI * 1.1 * tt + phases[c] * 3) * (0.6 + 0.4 * L) +
              4 * Math.sin(2 * Math.PI * 5.5 * tt + c * 0.7) +
              (Math.random() + Math.random() + Math.random() - 1.5) * (2 + 2 * L);
      if (!ear && blinkT >= 0 && blinkT < 0.32) v += 70 * Math.sin(Math.PI * blinkT / 0.32) * (c === 1 ? 1 : 0.9);
      return v;
    }

    function makeWave(nS) {
      var ch = { TP9: [], AF7: [], AF8: [], TP10: [] };
      for (var i = 0; i < nS; i++) {
        var tt = t + i / CFG.fs;
        if (blinkT >= 0) { blinkT += 1 / CFG.fs; if (blinkT > 0.4) blinkT = -1; }
        else if (tt > blinkNext && seg()[0] !== 'idle') { blinkT = 0; blinkNext = tt + 4 + Math.random() * 6; }
        for (var c = 0; c < 4; c++) ch[CHANNELS[c]].push(Math.round(sample(c, tt) * 10) / 10);
      }
      return ch;
    }

    function metricsNow() {
      var s = seg(), st = s[0], ph = s[1];
      var target = 0, src = RESP[quadNow()];
      if (ph === 'sniffing') target = Math.min(1, segT / 2.2);
      else if (ph === 'analyzing' || st === 'ready') target = 0.8;
      var watch = st === 'ad' || st === 'intro' || st === 'loading' || st === 'personal';
      env += (target - env) * 0.12;
      var out = {};
      for (var i = 0; i < 6; i++) {
        var goal = src[i] * env + (watch ? WATCH[i] * (0.7 + 0.3 * Math.sin(t * 0.5 + i)) : 0);
        resp[i] += (goal - resp[i]) * 0.1;
        var calmK = st === 'idle' ? 0.5 : 1;
        var v = 50 + resp[i] + calmK * (5 * Math.sin(t * (0.21 + i * 0.037) + i * 2.1) + 3 * Math.sin(t * (0.67 + i * 0.05) + i)) +
                (Math.random() - 0.5) * 5 * calmK;
        if (METRICS[i] === 'drowsy' && st !== 'idle') v -= 12;
        out[METRICS[i]] = Math.round(clamp(v, 2, 98));
      }
      return out;
    }

    function bandsNow() {
      var L = lively(), j = function () { return 1 + (Math.random() - 0.5) * 0.12; };
      var d = (0.20 + 0.03 * Math.sin(t * 0.3)) * j(), th = (0.24 + 0.03 * Math.sin(t * 0.23 + 1)) * j();
      var a = (0.36 - 0.12 * L + 0.04 * Math.sin(t * 0.4)) * j(), b = (0.17 + 0.16 * L) * j();
      var s = d + th + a + b;
      return { delta: +(d / s).toFixed(3), theta: +(th / s).toFixed(3), alpha: +(a / s).toFixed(3), beta: +(b / s).toFixed(3) };
    }

    function stateMsg() {
      var s = seg(), st = s[0], q = quadNow();
      var cd = null;
      if (s[3]) {
        var total = s[3] === 'finish' ? 120 : s[2];
        cd = { label: s[3], remaining_s: Math.max(0, +(total - segT).toFixed(2)), total_s: total };
      }
      var emo = null;
      if (['ready', 'ad', 'intro', 'loading', 'personal', 'finishing'].indexOf(st) >= 0) {
        emo = { quadrant: q, label_ko: TEXT.quadrants[q], valence: EMO[q][0], arousal: EMO[q][1], confidence: 'normal', source: 'eeg' };
      }
      return { type: 'state', data: {
        state: st, phase: s[1], step: 0, name: hasName(st) ? name : null,
        product: hasProduct(st) ? product : null, emotion: emo, countdown: cd,
        playback: null, eeg: { origin: 'sim', ok: true } } };
    }

    function frameMsg(nS) {
      var s = seg(), q = { TP9: 'good', AF7: 'good', AF8: 'good', TP10: 'good' };
      if (s[0] === 'wearing' && segT < 2.2) q.TP10 = 'noisy';
      return { type: 'frame', t: +t.toFixed(2), origin: 'sim', state: s[0], phase: s[1],
               wave: { fs: CFG.fs, channels: makeWave(nS) }, bands: bandsNow(), metrics: metricsNow(), quality: q };
    }

    function step(dt) {
      segT += dt;
      var changed = false;
      if (segT >= seg()[2]) {
        segT = 0; segI = (segI + 1) % seq.length; changed = true;
        if (segI === 0 && !isPinned) cycle++;
      }
      sampleAcc += dt * CFG.fs;
      var nS = Math.floor(sampleAcc); sampleAcc -= nS;
      onMessage(frameMsg(nS));
      t += nS / CFG.fs;
      tick++;
      if (changed || tick % 10 === 0) onMessage(stateMsg());
    }

    // 버퍼를 미리 채워 첫 화면부터 파형이 가득 차 있게 한다
    var pre = Math.round(CFG.prefillS * CFG.fs);
    if (isPinned && pinned === 'measuring') { segT = 2.6; env = 1; for (var k = 0; k < 6; k++) resp[k] = RESP[firstQuad][k]; }
    if (isPinned && pinned === 'ready') { env = 0.8; for (var k2 = 0; k2 < 6; k2++) resp[k2] = RESP[firstQuad][k2] * 0.8; }
    onMessage(stateMsg());
    var preCh = makeWave(pre); t += pre / CFG.fs;
    onMessage({ type: 'frame', t: t, origin: 'sim', state: seg()[0], phase: seg()[1], wave: { fs: CFG.fs, channels: preCh },
                bands: bandsNow(), metrics: metricsNow(), quality: { TP9: 'good', AF7: 'good', AF8: 'good', TP10: 'good' } });
    if (isPinned && pinned === 'measuring') model.stimAbs = wave.received - Math.round(segT * CFG.fs);
    view.snapToModel();
    setInterval(function () { step(0.1); }, 100);
  }

  /* ===================================================================
     5. 그리기 — model 을 읽어 화면을 그린다
     =================================================================== */
  var $ = function (id) { return document.getElementById(id); };
  var cssVar = function (name, fallback) {
    var v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return v || fallback;
  };

  var view = (function () {
    var body = document.body;
    var els = {};
    var colors = {};
    var shown = { metrics: new Float64Array([50, 50, 50, 50, 50, 50]), bands: new Float64Array([0.25, 0.25, 0.25, 0.25]) };
    var ringParts = [], bandParts = [], laneDots = [], stepEls = [], quadEls = {};
    var lastNum = new Int16Array([-1, -1, -1, -1, -1, -1]), lastDelta = new Int16Array([999, 999, 999, 999, 999, 999]);
    var lastBandPct = new Int16Array([-1, -1, -1, -1]);
    var seenVersion = -1, seenQuality = -1;
    var energy = 0.5;          // 0 잔잔 ~ 1 활발 (파형 굵기·밝기)
    var reveal = { phase: 'off', at: 0, quad: null };

    /* ---------- DOM 만들기 (TEXT 로 채움) ---------- */
    function build() {
      $('eyebrow').textContent = TEXT.eyebrow;
      $('title-wave').textContent = TEXT.zone.wave;
      $('title-bands').textContent = TEXT.zone.bands;
      $('title-rings').textContent = TEXT.zone.rings;
      $('note-rings').textContent = TEXT.zone.ringsNote;
      $('title-plane').textContent = TEXT.zone.plane;
      $('band-slow').textContent = TEXT.bandSlow;
      $('band-fast').textContent = TEXT.bandFast;
      $('brand').textContent = TEXT.brand;
      $('axis-x').textContent = TEXT.planeAxisX;
      $('axis-y').textContent = TEXT.planeAxisY;
      $('reveal-eyebrow').textContent = TEXT.revealEyebrow;

      var lanes = $('lanes');
      CHANNELS.forEach(function (ch, i) {
        var li = document.createElement('li'); li.className = 'lane';
        li.innerHTML = '<span class="lane-label" style="--lc: var(--w-' + (i + 1) + ')"><b></b><span></span><i class="qdot"></i></span>';
        li.querySelector('span span').textContent = TEXT.lanes[ch];
        laneDots.push(li.querySelector('.qdot'));
        lanes.appendChild(li);
      });

      var bg = $('bands-grid');
      BANDS.forEach(function (b) {
        var d = document.createElement('div'); d.className = 'band'; d.style.setProperty('--bc', 'var(--b-' + b + ')');
        d.innerHTML = '<div class="band-top"><span class="band-sym"></span><span class="band-name"></span><span class="band-val"></span></div>' +
                      '<div class="band-track"><i class="band-fill"></i></div>';
        d.querySelector('.band-sym').textContent = TEXT.bandSymbols[b];
        d.querySelector('.band-name').textContent = TEXT.bands[b];
        bandParts.push({ fill: d.querySelector('.band-fill'), val: d.querySelector('.band-val') });
        bg.appendChild(d);
      });

      var rings = $('rings');
      METRICS.forEach(function (m) {
        var d = document.createElement('div'); d.className = 'ring' + (HERO_METRICS[m] ? ' is-hero' : '');
        d.style.setProperty('--c', 'var(--m-' + m + ')');
        // 270° 호: 왼쪽 아래(0) → 위(50 = 평소) → 오른쪽 아래(100)
        d.innerHTML =
          '<svg viewBox="0 -34 200 234" aria-hidden="true">' +
          '<text class="r-base" x="100" y="-10"></text>' +
          '<line class="r-tick" x1="100" y1="2" x2="100" y2="26"/>' +
          '<circle class="r-track" cx="100" cy="100" r="84" pathLength="360" stroke-dasharray="270 360" transform="rotate(135 100 100)"/>' +
          '<circle class="r-level" cx="100" cy="100" r="84" pathLength="360" stroke-dasharray="135 360" transform="rotate(135 100 100)"/>' +
          '<circle class="r-dev" cx="100" cy="100" r="84" pathLength="360" stroke-dasharray="0 360" transform="rotate(135 100 100)"/>' +
          '<g class="r-dot-g" transform="rotate(270 100 100)"><circle class="r-dot" cx="184" cy="100" r="9"/></g>' +
          '<text class="r-num" x="100" y="96">50</text>' +
          '<text class="r-delta" x="100" y="140"></text>' +
          '</svg><div class="ring-label"></div>';
        d.querySelector('.r-base').textContent = TEXT.baselineMark;
        d.querySelector('.ring-label').textContent = TEXT.metrics[m];
        ringParts.push({ level: d.querySelector('.r-level'), dev: d.querySelector('.r-dev'), dot: d.querySelector('.r-dot-g'),
                         num: d.querySelector('.r-num'), delta: d.querySelector('.r-delta') });
        rings.appendChild(d);
      });

      var steps = $('prog-steps');
      TEXT.steps.forEach(function (s) {
        var li = document.createElement('li'); li.className = 'prog-step';
        li.innerHTML = '<i></i><span></span>'; li.querySelector('span').textContent = s;
        stepEls.push(li); steps.appendChild(li);
      });

      Array.prototype.forEach.call(document.querySelectorAll('.q'), function (el) {
        var q = el.getAttribute('data-q'); el.textContent = TEXT.quadrants[q]; quadEls[q] = el;
      });

      els.headline = $('headline'); els.headlineText = $('headline-text'); els.headlineResult = $('headline-result');
      els.pill = $('pill'); els.pillText = $('pill-text'); els.pillDot = $('pill-dot');
      els.countArc = $('count-arc'); els.countNum = $('count-num'); els.sniffNum = $('sniff-num');
      els.progFill = $('prog-fill'); els.progCount = $('prog-count');
      els.readCap = $('read-cap'); els.readWord = $('read-word'); els.readLine = $('read-line');
      els.reveal = $('reveal'); els.revealLabel = $('reveal-label'); els.revealLine = $('reveal-line');
      els.origin = $('origin-dot');
      sniffRipples = Array.prototype.slice.call(document.querySelectorAll('.sniff-mark .ripple'));
      revealRipples = Array.prototype.slice.call(document.querySelectorAll('.reveal-ripples i'));
    }
    var sniffRipples = [], revealRipples = [];

    function readColors() {
      colors.wave = [cssVar('--w-1', '#b9a1f0'), cssVar('--w-2', '#f18fb1'), cssVar('--w-3', '#f6b896'), cssVar('--w-4', '#9fc3ec')];
      colors.ink = cssVar('--viz-ink', '#f1e6ee');
      colors.accent = cssVar('--viz-accent', '#e2507a');
      colors.font = cssVar('--viz-font', 'sans-serif');
      colors.q = {
        flutter: cssVar('--q-flutter', '#e2507a'), comfort: cssVar('--q-comfort', '#e9a93b'),
        clarity: cssVar('--q-clarity', '#2fa893'), calm: cssVar('--q-calm', '#6b3fa0')
      };
    }

    /* ---------- 캔버스 크기 ---------- */
    function Surface(canvas) {
      this.canvas = canvas; this.ctx = canvas.getContext('2d'); this.w = 1; this.h = 1; this.dpr = 1; this.dirty = true;
      var self = this;
      if (window.ResizeObserver) new ResizeObserver(function () { self.dirty = true; }).observe(canvas);
      window.addEventListener('resize', function () { self.dirty = true; });
    }
    Surface.prototype.fit = function () {
      if (!this.dirty) return false;
      this.dirty = false;
      var dpr = Math.min(CFG.dprMax, window.devicePixelRatio || 1);
      var w = Math.max(1, Math.round(this.canvas.clientWidth * dpr)), h = Math.max(1, Math.round(this.canvas.clientHeight * dpr));
      if (w !== this.canvas.width || h !== this.canvas.height) { this.canvas.width = w; this.canvas.height = h; }
      this.w = w; this.h = h; this.dpr = dpr;
      return true;
    };

    var waveS, planeS;
    var waveGrads = [], waveGlowGrads = [], stimGrad = null;
    var gains = new Float64Array([1, 1, 1, 1]), means = new Float64Array(4);
    var unit = 1;   // CSS --u 를 장치 픽셀로
    function cssUnit() {   // style.css 의 --u 와 같은 계산 (1920×1080 에서 1)
      var w = window.innerWidth || 1920, h = window.innerHeight || 1080;
      return h > w ? Math.min(w / 1080, h / 1920) : Math.min(w / 1920, h / 1080);
    }

    function rebuildWaveGradients() {
      var ctx = waveS.ctx, w = waveS.w;
      waveGrads.length = 0; waveGlowGrads.length = 0;
      for (var c = 0; c < 4; c++) {
        var g = ctx.createLinearGradient(0, 0, w, 0);
        g.addColorStop(0, 'rgba(0,0,0,0)'); g.addColorStop(0.12, 'rgba(0,0,0,0)'); g.addColorStop(0.32, colors.wave[c]); g.addColorStop(1, colors.wave[c]);
        waveGrads.push(g);
        var gg = ctx.createLinearGradient(0, 0, w, 0);
        gg.addColorStop(0, 'rgba(0,0,0,0)'); gg.addColorStop(0.5, colors.wave[c]); gg.addColorStop(1, colors.wave[c]);
        waveGlowGrads.push(gg);
      }
      stimGrad = ctx.createLinearGradient(0, 0, 0, waveS.h);
      stimGrad.addColorStop(0, colors.accent); stimGrad.addColorStop(1, 'rgba(226,80,122,0)');
    }

    /* ---------- 파형 그리기 ---------- */
    function drawWave(dt) {
      if (waveS.fit()) { unit = cssUnit() * waveS.dpr; rebuildWaveGradients(); }
      var ctx = waveS.ctx, w = waveS.w, h = waveS.h, dpr = waveS.dpr;
      var fs = CFG.fs, win = CFG.windowS * fs;
      ctx.clearRect(0, 0, w, h);

      // 재생 위치: 최신 표본보다 latency 만큼 뒤에서 일정 속도로 흐르고, 오차는 천천히 보정
      var target = wave.received - CFG.latencyS * fs;
      var err = target - wave.playhead;
      if (err > fs * 1.5 || err < -fs * 1.5) wave.playhead = target;
      else wave.playhead += dt * fs + err * Math.min(1, dt * CFG.catchUpGain);
      if (wave.playhead > wave.received - 1) wave.playhead = wave.received - 1;
      var ph = wave.playhead;

      var right = w - 26 * dpr, left = 0;
      var pps = (right - left) / win;
      var laneH = h / 4;
      var k0 = Math.max(Math.ceil(ph - win) - 1, wave.received - CFG.bufSize + 1, 0);
      var k1 = Math.floor(ph);
      var frac = ph - k1;
      var mask = wave.mask;

      // 1초 눈금 (파형과 함께 흐름)
      ctx.lineWidth = Math.max(1, dpr);
      ctx.strokeStyle = 'rgba(241,230,238,0.045)';
      ctx.beginPath();
      for (var s = Math.ceil((ph - win) / fs) * fs; s <= ph; s += fs) {
        var gx = right - (ph - s) * pps; ctx.moveTo(gx, 0); ctx.lineTo(gx, h);
      }
      ctx.stroke();
      // 채널 가운데 선
      ctx.strokeStyle = 'rgba(241,230,238,0.06)';
      ctx.beginPath();
      for (var l = 0; l < 4; l++) { var ly = laneH * (l + 0.5); ctx.moveTo(0, ly); ctx.lineTo(right, ly); }
      ctx.stroke();

      // 향 맡은 순간 표시
      if (model.stimAbs >= 0) {
        var sx = right - (ph - model.stimAbs) * pps;
        if (sx > left && sx <= right + 1) {
          ctx.save();
          ctx.globalAlpha = 0.85;
          ctx.strokeStyle = stimGrad; ctx.lineWidth = 2 * dpr; ctx.setLineDash([6 * dpr, 7 * dpr]);
          ctx.beginPath(); ctx.moveTo(sx, 34 * unit); ctx.lineTo(sx, h); ctx.stroke();
          ctx.setLineDash([]);
          ctx.fillStyle = colors.accent;
          ctx.font = '500 ' + Math.round(22 * unit) + 'px ' + colors.font;
          ctx.textAlign = 'center'; ctx.textBaseline = 'top';
          ctx.fillText(TEXT.stimMarker, sx, 6 * unit);
          ctx.restore();
        }
      }

      var gainK = 1 - Math.exp(-dt / CFG.gainTauS);
      var lw = (2 + 1.4 * energy) * Math.max(dpr, unit);
      ctx.lineJoin = 'round'; ctx.lineCap = 'round';
      for (var c = 0; c < 4; c++) {
        var buf = wave.buf[c];
        var cy = laneH * (c + 0.5), amp = laneH * 0.46;
        // 평균·세기 (자동 증폭)
        var sum = 0, sq = 0, n = 0, k, v;
        for (k = k0; k <= k1; k++) { v = buf[k & mask]; sum += v; n++; }
        var mean = n ? sum / n : 0;
        for (k = k0; k <= k1; k++) { v = buf[k & mask] - mean; sq += v * v; }
        var rms = n ? Math.sqrt(sq / n) : 1;
        means[c] += (mean - means[c]) * Math.min(1, gainK * 3);
        var gTarget = amp * (0.34 + 0.08 * energy) / Math.max(rms, 4);
        gains[c] += (gTarget - gains[c]) * gainK;
        var g = gains[c], m = means[c];

        ctx.beginPath();
        var x, y, first = true;
        for (k = k0; k <= k1; k++) {
          x = right - (ph - k) * pps;
          v = (buf[k & mask] - m) * g;
          y = cy - amp * Math.tanh(v / amp);
          if (first) { ctx.moveTo(x, y); first = false; } else ctx.lineTo(x, y);
        }
        if (k1 + 1 < wave.received) {
          var va = buf[k1 & mask], vb = buf[(k1 + 1) & mask];
          v = ((va + (vb - va) * frac) - m) * g;
          y = cy - amp * Math.tanh(v / amp);
          ctx.lineTo(right, y);
        }
        // 빛 번짐 + 본선
        ctx.globalAlpha = 0.10 + 0.16 * energy;
        ctx.strokeStyle = waveGlowGrads[c]; ctx.lineWidth = lw * 4.5; ctx.stroke();
        ctx.globalAlpha = 0.55 + 0.45 * energy;
        ctx.strokeStyle = waveGrads[c]; ctx.lineWidth = lw; ctx.stroke();
        // 펜 끝
        ctx.globalAlpha = 1;
        ctx.fillStyle = colors.wave[c];
        ctx.beginPath(); ctx.arc(right, y, lw * 2.1, 0, 6.2832); ctx.fill();
        ctx.globalAlpha = 0.18 + 0.2 * energy;
        ctx.beginPath(); ctx.arc(right, y, lw * 6, 0, 6.2832); ctx.fill();
      }
      ctx.globalAlpha = 1;
      // "지금" 세로선
      ctx.fillStyle = 'rgba(241,230,238,' + (0.06 + 0.1 * energy).toFixed(3) + ')';
      ctx.fillRect(right - 0.5 * dpr, 0, Math.max(1, dpr), h);
    }

    /* ---------- 감정 평면 ---------- */
    var trail = new Float32Array(CFG.trailLen * 2), trailN = 0, trailHead = 0, trailAcc = 0;
    var quadW = { flutter: 0, comfort: 0, clarity: 0, calm: 0 };
    var liveQuad = null;
    var dotX = 0, dotY = 0;
    function quadOf(x, y) { return y >= 0 ? (x >= 0 ? 'flutter' : 'clarity') : (x >= 0 ? 'comfort' : 'calm'); }
    function mapMetric(v) { return Math.tanh((v - 50) / 22); }

    function drawPlane(dt, tNow) {
      planeS.fit();
      var ctx = planeS.ctx, w = planeS.w, h = planeS.h, dpr = planeS.dpr;
      ctx.clearRect(0, 0, w, h);
      var cx = w / 2, cy = h / 2, R = Math.min(w, h) * 0.42;
      var nx = mapMetric(shown.metrics[I_VALENCE]), ny = mapMetric(shown.metrics[I_AROUSAL]);
      dotX = nx; dotY = ny;

      // 현재 분면 (축 근처에서는 바꾸지 않음)
      var margin = 0.06;
      if (Math.abs(nx) > margin && Math.abs(ny) > margin) liveQuad = quadOf(nx, ny);
      else if (!liveQuad) liveQuad = quadOf(nx, ny);
      var activeQ = reveal.quad && reveal.phase !== 'off' ? reveal.quad : liveQuad;

      // 분면 빛
      var k = 1 - Math.exp(-dt / 0.6);
      for (var i = 0; i < 4; i++) {
        var q = QUADS[i];
        quadW[q] += ((q === activeQ ? 1 : 0) - quadW[q]) * k;
        var qx = (q === 'flutter' || q === 'comfort') ? cx : 0;
        var qy = (q === 'flutter' || q === 'clarity') ? 0 : cy;
        ctx.globalAlpha = 0.035 + 0.13 * quadW[q] * (reveal.phase !== 'off' && q === activeQ ? 1.6 : 1);
        ctx.fillStyle = colors.q[q];
        ctx.fillRect(qx, qy, w / 2, h / 2);
      }
      ctx.globalAlpha = 1;

      // 축과 동심원
      ctx.strokeStyle = 'rgba(241,230,238,0.14)'; ctx.lineWidth = Math.max(1, dpr);
      ctx.beginPath(); ctx.moveTo(cx, 0); ctx.lineTo(cx, h); ctx.moveTo(0, cy); ctx.lineTo(w, cy); ctx.stroke();
      ctx.strokeStyle = 'rgba(241,230,238,0.06)';
      ctx.beginPath(); ctx.arc(cx, cy, R * 0.5, 0, 6.2832); ctx.stroke();
      ctx.beginPath(); ctx.arc(cx, cy, R, 0, 6.2832); ctx.stroke();
      // 평소 (가운데)
      ctx.fillStyle = 'rgba(241,230,238,0.35)';
      ctx.beginPath(); ctx.arc(cx, cy, 3 * dpr, 0, 6.2832); ctx.fill();

      var px = cx + nx * R, py = cy - ny * R;

      // 꼬리
      trailAcc += dt;
      if (trailAcc >= CFG.trailEveryS) {
        trailAcc = 0;
        trail[trailHead * 2] = nx; trail[trailHead * 2 + 1] = ny;
        trailHead = (trailHead + 1) % CFG.trailLen; if (trailN < CFG.trailLen) trailN++;
      }
      var col = colors.q[liveQuad] || colors.ink;
      ctx.strokeStyle = col; ctx.lineWidth = 2.5 * dpr; ctx.lineCap = 'round';
      for (var j = 1; j < trailN; j++) {
        var a = (trailHead - trailN + j - 1 + CFG.trailLen * 2) % CFG.trailLen;
        var b = (a + 1) % CFG.trailLen;
        ctx.globalAlpha = 0.5 * j / trailN;
        ctx.beginPath();
        ctx.moveTo(cx + trail[a * 2] * R, cy - trail[a * 2 + 1] * R);
        ctx.lineTo(cx + trail[b * 2] * R, cy - trail[b * 2 + 1] * R);
        ctx.stroke();
      }

      // 결과 표시 (ready 이후)
      var emo = model.emotion;
      if (emo && num(emo.valence) && num(emo.arousal) && reveal.phase !== 'off') {
        var ex = cx + clamp(emo.valence, -1, 1) * R, ey = cy - clamp(emo.arousal, -1, 1) * R;
        var pulse = 0.5 + 0.5 * Math.sin(tNow / 600);
        ctx.globalAlpha = 0.9;
        ctx.strokeStyle = colors.q[emo.quadrant] || colors.ink; ctx.lineWidth = 2.5 * dpr;
        ctx.beginPath(); ctx.arc(ex, ey, (14 + 6 * pulse) * Math.max(dpr, unit), 0, 6.2832); ctx.stroke();
        ctx.globalAlpha = 0.25 * (1 - pulse);
        ctx.beginPath(); ctx.arc(ex, ey, (30 + 16 * pulse) * Math.max(dpr, unit), 0, 6.2832); ctx.stroke();
      }

      // 점
      var s = Math.max(dpr, unit);
      ctx.globalAlpha = 0.22; ctx.fillStyle = col;
      ctx.beginPath(); ctx.arc(px, py, 26 * s, 0, 6.2832); ctx.fill();
      ctx.globalAlpha = 0.4;
      ctx.beginPath(); ctx.arc(px, py, 14 * s, 0, 6.2832); ctx.fill();
      ctx.globalAlpha = 1; ctx.fillStyle = colors.ink;
      ctx.beginPath(); ctx.arc(px, py, 7 * s, 0, 6.2832); ctx.fill();
      ctx.globalAlpha = 1;

      for (var qi = 0; qi < 4; qi++) {
        var qq = QUADS[qi], on = qq === activeQ;
        if (quadEls[qq].__on !== on) { quadEls[qq].__on = on; quadEls[qq].classList.toggle('is-on', on); }
      }
    }

    /* ---------- 링·막대 ---------- */
    function drawRings(dt) {
      var k = 1 - Math.exp(-dt / CFG.metricTauS);
      for (var i = 0; i < 6; i++) {
        var v = shown.metrics[i] += (model.metrics[i] - shown.metrics[i]) * k;
        var p = clamp(v, 0, 100) * 2.7;               // 0..270°
        var base = 135, lo = Math.min(base, p), len = Math.abs(p - base);
        var r = ringParts[i];
        r.level.setAttribute('stroke-dasharray', p.toFixed(1) + ' 360');
        r.dev.setAttribute('stroke-dasharray', len.toFixed(1) + ' 360');
        r.dev.setAttribute('stroke-dashoffset', (-lo).toFixed(1));
        r.dot.setAttribute('transform', 'rotate(' + (135 + p).toFixed(1) + ' 100 100)');
        var n = Math.round(v);
        if (n !== lastNum[i]) { lastNum[i] = n; r.num.textContent = n; }
        var d = Math.round(v - 50);
        if (d !== lastDelta[i]) {
          lastDelta[i] = d;
          r.delta.textContent = Math.abs(d) < 3 ? TEXT.nearBaseline : (d > 0 ? '▲ ' + d : '▼ ' + (-d));
        }
      }
    }
    function drawBands(dt) {
      var k = 1 - Math.exp(-dt / CFG.bandTauS);
      for (var b = 0; b < 4; b++) {
        var v = shown.bands[b] += (model.bands[b] - shown.bands[b]) * k;
        bandParts[b].fill.style.transform = 'scaleX(' + clamp(v / 0.55, 0.02, 1).toFixed(3) + ')';
        var pct = Math.round(v * 100);
        if (pct !== lastBandPct[b]) { lastBandPct[b] = pct; bandParts[b].val.textContent = pct + '%'; }
      }
    }

    /* ---------- 상태 문구·진행 ---------- */
    function headlineFor() {
      var st = model.state, ph = model.phase, H = TEXT.headline;
      switch (st) {
        case 'idle': return H.idle;
        case 'wearing': return H.wearing;
        case 'consent': case 'name': case 'product': return H.baseline;
        case 'measuring':
          if (ph === 'sniffing') return H.sniffing;
          if (ph === 'analyzing') return H.analyzing;
          return H.rest;
        case 'ready': return H.ready;
        case 'ad': case 'intro': case 'loading': return H.watching;
        case 'personal': return model.name ? fmt(H.personal, { name: model.name }) : H.personalNoName;
        case 'finishing': return H.finishing;
        default: return H.idle;
      }
    }
    function stepIndex() {
      var st = model.state, ph = model.phase;
      if (st === 'idle') return -1;
      if (st === 'wearing') return 0;
      if (st === 'consent' || st === 'name' || st === 'product') return 1;
      if (st === 'measuring') return ph === 'sniffing' ? 2 : ph === 'analyzing' ? 3 : 1;
      if (st === 'finishing') return 5;
      return 4;
    }

    var swapTimer = 0, currentHeadline = null;
    function setHeadline(text) {
      if (text === currentHeadline) return;
      var first = currentHeadline === null;
      currentHeadline = text;
      if (first) { els.headlineText.textContent = text; return; }
      els.headline.classList.add('is-swapping');
      clearTimeout(swapTimer);
      swapTimer = setTimeout(function () { els.headlineText.textContent = currentHeadline; els.headline.classList.remove('is-swapping'); }, 420);
    }

    var readTimer = 0, currentRead = null;
    function setRead(cap, word, line, color) {
      var key = cap + '|' + word + '|' + line + '|' + color;
      if (key === currentRead) return;
      var first = currentRead === null;
      currentRead = key;
      var apply = function () {
        els.readCap.textContent = cap; els.readWord.textContent = word; els.readLine.textContent = line;
        els.readWord.style.setProperty('--rc', color || 'var(--viz-ink)');
        els.readWord.style.setProperty('--rg', color ? color : 'transparent');
        els.readWord.classList.remove('is-swapping');
      };
      if (first) { apply(); return; }
      els.readWord.classList.add('is-swapping');
      clearTimeout(readTimer); readTimer = setTimeout(apply, 380);
    }

    function applyState() {
      body.setAttribute('data-state', model.state);
      body.setAttribute('data-phase', model.phase);
      setHeadline(headlineFor());

      var parts = [];
      if (model.name) parts.push(model.name);
      var prodName = model.product ? (model.product.name || model.product.name_ko) : null;
      if (model.name && prodName) els.pillText.textContent = fmt(TEXT.pill, { name: model.name, product: prodName });
      else if (model.name) els.pillText.textContent = fmt(TEXT.pill.split('·')[0].trim(), { name: model.name });
      else if (prodName) els.pillText.textContent = prodName;
      els.pill.hidden = !(model.name || prodName);
      els.pillDot.style.background = (model.product && model.product.color) || '';
      els.pillDot.style.color = (model.product && model.product.color) || '';

      var idx = stepIndex();
      for (var i = 0; i < stepEls.length; i++) {
        stepEls[i].classList.toggle('is-done', i < idx);
        stepEls[i].classList.toggle('is-now', i === idx);
      }

      // 공개 연출
      var q = model.emotion && QUADS.indexOf(model.emotion.quadrant) >= 0 ? model.emotion.quadrant : null;
      var revealStates = { ready: 1, ad: 1, intro: 1, loading: 1, personal: 1, finishing: 1 };
      if (model.state === 'ready' && q && (reveal.phase === 'off' || reveal.quad !== q)) startReveal(q);
      else if (q && revealStates[model.state] && reveal.phase === 'off') settleNow(q);
      else if (!revealStates[model.state] || !q) stopReveal();
      els.headlineResult.textContent = q ? (model.emotion.label_ko || TEXT.quadrants[q]) : '';
      els.headlineResult.style.display = model.state === 'ready' ? '' : 'none';
    }

    function setQuadColor(q) {
      var c = colors.q[q];
      document.documentElement.style.setProperty('--q', c);
    }
    function startReveal(q) {
      reveal.phase = 'show'; reveal.at = performance.now(); reveal.quad = q;
      setQuadColor(q);
      els.revealLabel.textContent = (model.emotion && model.emotion.label_ko) || TEXT.quadrants[q];
      els.revealLine.textContent = TEXT.quadrantLines[q] || '';
      els.reveal.classList.add('is-on');
      body.classList.remove('is-revealed');
      tickReveal(reveal.at);
    }
    function settleNow(q) {
      reveal.phase = 'settled'; reveal.quad = q; setQuadColor(q);
      els.reveal.classList.remove('is-on');
      body.classList.add('is-revealed');
    }
    function stopReveal() {
      if (reveal.phase === 'off') return;
      reveal.phase = 'off'; reveal.quad = null;
      els.reveal.classList.remove('is-on');
      body.classList.remove('is-revealed');
    }
    // 공개 연출은 CSS 애니메이션 대신 시계로 진행한다 (화면 캡처·느린 PC 에서도 같은 모습)
    function ease(x) { x = clamp(x, 0, 1); return 1 - Math.pow(1 - x, 3); }
    function tickReveal(tNow) {
      if (reveal.phase !== 'show' && reveal.phase !== 'settling') return;
      var e = (tNow - reveal.at) / 1000, hold = CFG.revealHoldS, st = els.reveal.style;
      st.setProperty('--rv-wash', ease(e / 1.7).toFixed(4));
      st.setProperty('--rv-eyebrow', ease((e - 0.35) / 0.9).toFixed(4));
      st.setProperty('--rv-label', ease((e - 0.6) / 1.6).toFixed(4));
      st.setProperty('--rv-line', ease((e - 1.5) / 1.0).toFixed(4));
      st.setProperty('--rv-out', clamp((e - hold) / 1.8, 0, 1).toFixed(4));
      ripples(revealRipples, e, 4.2);
      if (reveal.phase === 'show' && e > hold) {
        reveal.phase = 'settling';
        body.classList.add('is-revealed');
      } else if (reveal.phase === 'settling' && e > hold + 1.9) {
        reveal.phase = 'settled';
        els.reveal.classList.remove('is-on');
      }
    }
    // 퍼지는 고리: 시계 기준으로 크기·투명도를 정한다
    function ripples(list, e, period) {
      for (var i = 0; i < list.length; i++) {
        var p = ((e / period + i / list.length) % 1 + 1) % 1;
        var o = p < 0.15 ? p / 0.15 * 0.9 : 0.9 * (1 - (p - 0.15) / 0.85);
        list[i].style.transform = 'scale(' + (0.45 + 2.35 * ease(p * 1.1)).toFixed(3) + ')';
        list[i].style.opacity = o.toFixed(3);
      }
    }

    var lastCountInt = -1, lastProgText = '';
    function tickCountdown(tNow) {
      var cd = model.countdown, rem = 0, frac = 0;
      if (cd) {
        rem = Math.max(0, cd.remaining_s - (tNow - model.countdownAt) / 1000);
        frac = cd.total_s > 0 ? clamp(1 - rem / cd.total_s, 0, 1) : 0;
      }
      // 큰 카운트다운 (향 측정)
      if (model.phase === 'sniffing') {
        var ci = Math.max(1, Math.ceil(rem - 0.001));
        if (!cd) ci = '';
        if (ci !== lastCountInt) { lastCountInt = ci; els.countNum.textContent = ci; els.sniffNum.textContent = ci; }
        els.countArc.setAttribute('stroke-dasharray', ((1 - frac) * 100).toFixed(2) + ' 100');
      }
      // 진행 선
      var idx = stepIndex(), part = 0;
      if (cd && (cd.label === 'sniff' || cd.label === 'baseline_wait' || cd.label === 'rest')) part = frac * 0.9;
      var fill = idx < 0 ? 0 : clamp((Math.min(idx, 4) + (idx >= 5 ? 0 : part)) / 4, 0, 1);
      els.progFill.style.transform = 'scaleX(' + fill.toFixed(4) + ')';
      var txt = '';
      if (cd && TEXT.countdown[cd.label]) txt = TEXT.countdown[cd.label] + '|' + Math.ceil(rem - 0.001);
      if (txt !== lastProgText) {
        lastProgText = txt;
        if (!txt) els.progCount.textContent = '';
        else {
          var p = txt.split('|');
          els.progCount.innerHTML = '';
          els.progCount.appendChild(document.createTextNode(p[0]));
          var b = document.createElement('b'); b.textContent = p[1] + TEXT.seconds; els.progCount.appendChild(b);
        }
      }
    }

    function updateRead() {
      var q;
      if (reveal.phase !== 'off' && reveal.quad) {
        q = reveal.quad;
        setRead(TEXT.readResult, (model.emotion && model.emotion.label_ko) || TEXT.quadrants[q], TEXT.quadrantLines[q], colors.q[q] === colors.q.calm ? cssVar('--q-calm-text', colors.q.calm) : colors.q[q]);
      } else if (model.state === 'idle') {
        setRead(TEXT.readNow, TEXT.readIdle, '', null);
      } else {
        q = liveQuad || 'comfort';
        setRead(TEXT.readNow, TEXT.quadrants[q], '', q === 'calm' ? cssVar('--q-calm-text', colors.q.calm) : colors.q[q]);
      }
    }

    function applyQuality() {
      for (var c = 0; c < 4; c++) {
        var q = model.quality[CHANNELS[c]];
        laneDots[c].setAttribute('data-q', q || 'none');
      }
    }

    /* ---------- 매 프레임 ---------- */
    var lastT = 0, readAt = -1e9;
    function frame() {
      var tNow = performance.now();   // rAF 의 시각 대신 같은 시계를 씀 (메시지 시각과 일치)
      var dt = lastT ? (tNow - lastT) / 1000 : 1 / 60;
      if (dt > 0.1) dt = 0.1; if (dt <= 0) dt = 1 / 240;
      lastT = tNow;

      tickData(tNow, dt);
      if (model.version !== seenVersion) { seenVersion = model.version; applyState(); }
      if (model.qualityVersion !== seenQuality) { seenQuality = model.qualityVersion; applyQuality(); }

      var eTarget = model.state === 'idle' ? 0.2 : model.phase === 'sniffing' ? 1 : (model.state === 'finishing' ? 0.35 : 0.55);
      energy += (eTarget - energy) * (1 - Math.exp(-dt / 0.8));

      drawWave(dt);
      drawRings(dt);
      drawBands(dt);
      drawPlane(dt, tNow);
      tickReveal(tNow);
      tickCountdown(tNow);
      if (model.phase === 'sniffing') ripples(sniffRipples, tNow / 1000, 3);
      if (tNow - readAt > 250) { readAt = tNow; updateRead(); }   // 시계 기준 (프레임 수와 무관)

      var o = model.connected || isDemo ? (model.origin || 'sim') : 'off';
      if (els.origin.__o !== o) { els.origin.__o = o; els.origin.setAttribute('data-o', o); }

      requestAnimationFrame(frame);
    }

    function init() {
      build();
      readColors();
      waveS = new Surface($('wave-canvas'));
      planeS = new Surface($('plane-canvas'));
      // 버퍼를 잔잔한 파형으로 미리 채움 (서버가 늦게 붙어도 빈 화면이 없게)
      pushAmbient(Math.round(CFG.prefillS * CFG.fs));
      snapToModel();
      requestAnimationFrame(frame);
    }
    function snapToModel() {
      wave.playhead = wave.received - CFG.latencyS * CFG.fs;
      for (var i = 0; i < 6; i++) shown.metrics[i] = model.metrics[i];
      for (var b = 0; b < 4; b++) shown.bands[b] = model.bands[b];
      var nx = mapMetric(model.metrics[I_VALENCE]), ny = mapMetric(model.metrics[I_AROUSAL]);
      for (var t = 0; t < CFG.trailLen; t++) { trail[t * 2] = nx; trail[t * 2 + 1] = ny; }
      trailN = 1; trailHead = 1;
      if (model.phase === 'sniffing' || model.state !== 'idle') energy = model.phase === 'sniffing' ? 1 : 0.55;
    }
    return { init: init, snapToModel: snapToModel };
  })();

  /* ===================================================================
     6. 시작 — ?demo=1 이거나 공용 api.js 가 없으면 데모
     =================================================================== */
  var isDemo = qs('demo') === '1' || !window.MR || typeof window.MR.connectWs !== 'function';
  view.init();
  if (isDemo) startDemo();
  else window.MR.connectWs('visualizer', onMessage, onStatus);
})();
