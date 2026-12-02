/* mindroom 운영(태블릿) 화면.
 * 원칙: 서버 스냅샷이 유일한 진실. 화면은 최신 스냅샷으로만 그린다.
 * 클라이언트에 남는 것은 "아직 보내지 않은 입력"(체크·서명·이름·고른 향)뿐.
 * 문구는 아래 TEXT 와 index.html 에 모여 있다. */
(function () {
  'use strict';

  var TEXT = {
    eegOrigin: { real: '뇌파 실제', sim: '뇌파 시뮬레이션', sim_fallback: '대체 신호' },
    /* 대체 신호로 넘어간 이유 (서버의 eeg.fallback_reason → 직원용 설명). 목록에 없으면 표시하지 않는다 */
    fallbackReason: {
      connecting: '머리띠에 연결하는 중',
      connect_timeout: '머리띠를 찾지 못했어요 — 전원·블루투스 확인',
      stall: '신호가 끊겼어요 — 머리띠 전원·거리 확인',
      wear_override: '신호가 약해 그대로 진행했어요',
      reconnect_deferred: '다음 손님 때 다시 연결합니다',
      injected: '시험용 장애 주입'
    },
    generator: { ok: '영상 제작 정상', breaker: '영상 제작 차단', cooldown: '복구까지' },
    printer: { ok: '프린터 정상', bad: '프린터 이상', sim: '프린터' },
    usage: { ok: '사용 기록 정상', bad: '사용 기록 이상' },
    eegDegraded: '머리띠 신호 불안정',
    led: { ok: 'LED 연결', none: 'LED 연결 없음' },
    channel: {
      names: { TP9: '왼쪽 귀', AF7: '왼쪽 이마', AF8: '오른쪽 이마', TP10: '오른쪽 귀' },
      status: { good: '좋음', noisy: '신호 불안정', flat: '닿지 않음', 'no-data': '신호 없음' }
    },
    steps: ['착용', '동의', '이름', '향 선택', '재생', '진행', '마무리'],
    wear: {
      ok: '네 곳이 모두 초록색이에요. 착용 확인을 눌러 주세요.',
      bad: '빨간색·주황색 곳을 눌러 밀착시키거나 머리띠 위치를 조정해 주세요.',
      overrideHint: '신호가 계속 좋아지지 않으면 "그래도 진행"으로 넘어갈 수 있어요. (대체 신호로 진행됩니다)'
    },
    consentHint: { sign: '서명을 해 주세요.', check: '필수 항목에 모두 체크해 주세요.', both: '필수 항목에 체크하고 서명해 주세요.', ok: '' },
    required: '필수',
    productConfirm: function (p) { return p.name_ko + ' 향으로 시작할까요?'; },
    placeholderTag: '임시',
    measure: {
      waiting_baseline: { title: '잠시만요', sub: '평소 상태를 읽고 있어요. 향은 아직 맡지 마세요.', unit: '초' },
      resting: { title: '편안히 계세요', sub: '곧 향을 맡게 됩니다.', unit: '초' },
      sniffing: { title: '지금 향을 맡게 해주세요', sub: '', unit: '' },
      analyzing: { title: '분석하고 있어요', sub: '잠시만 기다려 주세요.', unit: '' }
    },
    generation: {
      idle: '대기 중', running: '영상을 만드는 중', ready: '영상 준비 완료', fallback: '준비된 영상으로 대체'
    },
    emotionLow: '신호가 약해 보정된 결과예요.',
    readyNoteRunning: '제작이 끝나지 않아도 재생할 수 있어요. 광고가 나오는 동안 계속 만듭니다.',
    playItems: { ad: '광고', intro: '인트로', loading: '잠시만요', personal: '개인화 영상' },
    playTitle: { ad: '광고가 재생되고 있어요', intro: '곧 개인화 영상이 시작돼요', loading: '영상을 불러오는 중이에요', personal: '개인화 영상이 재생되고 있어요' },
    remaining: function (s) { return '남은 시간 ' + fmtTime(s); },
    print: {
      idle: '인쇄 대기', rendering: '카드를 만드는 중', printing: '인쇄 중', done: '인쇄 완료',
      failed: '인쇄 실패', sim_saved: '시뮬레이션 — 파일로 저장했어요'
    },
    printLabel: '출력', genLabel: '제작',
    finishRemaining: function (s) { return fmtTime(s) + ' 뒤 처음 화면으로 돌아갑니다'; },
    toastNetwork: '서버에 연결할 수 없습니다',
    demoToast: '데모 모드 — 실제로는 동작하지 않아요',
    cooldownUnit: function (s) { return fmtTime(s); }
  };

  /* ---------- 준비 ---------- */
  var MRlib = window.MR || {
    qs: function (n) { try { return new URLSearchParams(location.search).get(n); } catch (e) { return null; } },
    withKey: function (u) { return u; }, key: { get: function () { return ''; }, set: function () {} }
  };
  var DEMO = MRlib.qs('demo') === '1' && window.MR_DEMO;
  var demoIndex = 0;

  var snap = null;            // 최신 스냅샷 (유일한 진실)
  var snapAt = 0;             // 수신 시각 (카운트다운 보간용)
  var config = null;
  var connected = true;
  var busy = false;
  var formSid = undefined;    // 입력 폼이 속한 세션
  var pickedProduct = null;
  var ws = null;

  var $ = function (id) { return document.getElementById(id); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  var QUAD = { flutter: '#E2507A', comfort: '#E9A93B', clarity: '#2FA893', calm: '#6B3FA0' };

  function fmtTime(s) {
    s = Math.max(0, Math.ceil(s || 0));
    var m = Math.floor(s / 60), r = s % 60;
    return m > 0 ? m + '분 ' + (r < 10 ? '0' : '') + r + '초' : r + '초';
  }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }
  function liveRemaining(c) {
    if (!c || typeof c.remaining_s !== 'number') return 0;
    var elapsed = DEMO ? 0 : (performance.now() - snapAt) / 1000;
    return Math.max(0, c.remaining_s - elapsed);
  }

  /* ---------- 토스트·대화상자 ---------- */
  function toast(msg, kind) {
    var t = el('div', 'toast toast--' + (kind || 'bad'), msg);
    t.setAttribute('role', 'alert');
    $('toasts').appendChild(t);
    setTimeout(function () { t.classList.add('toast--out'); }, 5000);
    setTimeout(function () { if (t.parentNode) t.parentNode.removeChild(t); }, 5500);
  }
  function openDialog(dlg, onClose) {
    dlg.onclose = function () { onClose(dlg.returnValue); dlg.returnValue = ''; };
    if (typeof dlg.showModal === 'function') dlg.showModal(); else dlg.setAttribute('open', '');
  }

  /* ---------- 서버 통신 ---------- */
  function applySnap(s, fromServer) {
    if (!s) return;
    snap = s; snapAt = performance.now();
    render();
  }
  function handleError(err) {
    if (err && err.status === 401) {
      toast(err.message || '접근 키가 필요합니다');
      askKey();
      return;
    }
    toast((err && err.message) || TEXT.toastNetwork);
    if (!DEMO && err && err.state) {
      MR.api.get('/api/session').then(applySnap, function () {});
    }
  }
  function askKey() {
    $('key-input').value = '';
    openDialog($('dlg-key'), function (v) {
      if (v !== 'yes') return;
      MR.key.set($('key-input').value.trim());
      if (ws) ws.close();
      boot();
    });
  }

  function act(path, body, opts) {
    if (DEMO) { demoAct(path); return Promise.resolve(); }
    if (busy) return Promise.resolve();
    busy = true; document.body.classList.add('is-busy');
    return MR.api.post(path, body).then(function (s) { applySnap(s); }, handleError)
      .then(function () { busy = false; document.body.classList.remove('is-busy'); });
  }

  /* ---------- 데모 ---------- */
  function demoShow(i, withToast) {
    var n = MR_DEMO.samples.length;
    demoIndex = ((i % n) + n) % n;
    var smp = MR_DEMO.samples[demoIndex];
    $('demo-label').textContent = demoIndex + '/' + (n - 1) + ' · ' + smp.label;
    try { history.replaceState(null, '', '?demo=1&i=' + demoIndex); } catch (e) { /* file:// 등 */ }
    applySnap(JSON.parse(JSON.stringify(smp.snap)));
    if (smp.toast && withToast !== false) toast(smp.toast.message);
  }
  function demoAct(path) {
    if (/cancel$/.test(path)) { demoShow(0); return; }
    if (/reprint$/.test(path)) { toast(TEXT.demoToast, 'warn'); return; }
    demoShow(demoIndex + 1);
  }

  /* ---------- 렌더 ---------- */
  var VIEW_OF = {
    idle: 'idle', wearing: 'wearing', consent: 'consent', name: 'name', product: 'product', measuring: 'product',
    ready: 'ready', ad: 'playing', intro: 'playing', loading: 'playing', personal: 'playing', finishing: 'finishing'
  };

  function render() {
    renderConnection();
    if (!snap) { setView('boot'); return; }

    if (snap.session_id !== formSid) { resetForms(); formSid = snap.session_id; }

    var view = VIEW_OF[snap.state] || 'boot';
    setView(view);
    document.body.dataset.state = snap.state;
    document.body.classList.toggle('is-handover', snap.state === 'consent');

    renderSteps();
    renderBadges();
    renderWarnStrip();
    $('btn-cancel').hidden = snap.state === 'idle';
    var w = $('warnings');
    var ws_ = snap.warnings || [];
    w.hidden = !ws_.length;
    w.textContent = ws_.length ? ws_.join(' · ') : '';

    if (view === 'idle') renderIdle();
    if (view === 'wearing') renderWearing();
    if (view === 'consent') renderConsent();
    if (view === 'name') renderName();
    if (view === 'product') renderProduct();
    if (view === 'ready') renderReady();
    if (view === 'playing') renderPlaying();
    if (view === 'finishing') renderFinishing();
    updateLive();
  }

  function setView(v) {
    document.body.dataset.view = v;
    $$('.view').forEach(function (s) { s.hidden = s.getAttribute('data-view') !== v; });
  }

  function renderConnection() {
    $('conn-banner').hidden = DEMO || connected;
  }

  function renderSteps() {
    var ol = $('steps');
    if (!ol.children.length) {
      TEXT.steps.forEach(function (name, i) {
        var li = el('li', 'step');
        li.appendChild(el('span', 'step__n', String(i + 1)));
        li.appendChild(el('span', 'step__name', name));
        ol.appendChild(li);
      });
    }
    var cur = snap ? snap.step : 0;
    $$('.step', ol).forEach(function (li, i) {
      var n = i + 1;
      li.classList.toggle('is-done', n < cur);
      li.classList.toggle('is-current', n === cur);
      if (n === cur) li.setAttribute('aria-current', 'step'); else li.removeAttribute('aria-current');
    });
  }

  function badge(text, tone, title) {
    var li = el('li', 'badge badge--' + tone);
    li.appendChild(el('span', 'badge__dot'));
    li.appendChild(el('span', 'badge__text', text));
    if (title) li.title = title;
    return li;
  }
  function deviceBadges() {
    var out = [];
    var eeg = snap.eeg || {}, dev = snap.devices || {};
    var o = eeg.origin;
    out.push(badge(TEXT.eegOrigin[o] || ('뇌파 ' + o), o === 'real' ? 'ok' : (o === 'sim' ? 'info' : 'bad')));
    if (eeg.degraded) out.push(badge(TEXT.eegDegraded, 'warn'));
    var g = dev.generator || {};
    if (g.breaker_open) out.push(badge(TEXT.generator.breaker + ' · ' + TEXT.generator.cooldown + ' ' + fmtTime(g.cooldown_remaining_s), 'bad'));
    else out.push(badge(TEXT.generator.ok, 'ok'));
    var p = dev.printer || {};
    out.push(badge(p.ok === false ? TEXT.printer.bad + (p.message ? ' · ' + p.message : '') : TEXT.printer.ok, p.ok === false ? 'bad' : 'ok'));
    var u = dev.usage || {};
    out.push(badge(u.ok === false ? TEXT.usage.bad : TEXT.usage.ok, u.ok === false ? 'bad' : 'ok', u.message || ''));
    var n = dev.led_clients || 0;
    out.push(badge(n > 0 ? TEXT.led.ok + ' ' + n : TEXT.led.none, n > 0 ? 'ok' : 'warn'));
    return out;
  }
  function renderBadges() {
    var ul = $('badges');
    ul.textContent = '';
    deviceBadges().forEach(function (b) { ul.appendChild(b); });
  }

  function renderWarnStrip() {
    var on = snap && snap.eeg && snap.eeg.origin === 'sim_fallback';
    $('warn-strip').hidden = !on;
    document.body.classList.toggle('has-warn', !!on);
    var why = on ? TEXT.fallbackReason[String(snap.eeg.fallback_reason || '').split(':')[0]] : '';
    $('warn-reason').textContent = why ? '· ' + why : '';
  }

  /* 0. 대기 */
  function renderIdle() {
    var ul = $('idle-devices');
    ul.textContent = '';
    deviceBadges().forEach(function (b) { b.classList.add('badge--big'); ul.appendChild(b); });
  }

  /* 1. 착용 */
  function renderWearing() {
    var eeg = snap.eeg || {}, ch = eeg.channels || {};
    var ul = $('electrodes');
    if (!ul.children.length) {
      ['TP9', 'AF7', 'AF8', 'TP10'].forEach(function (id) {
        var li = el('li', 'electrode');
        li.dataset.ch = id;
        li.appendChild(el('span', 'electrode__lamp'));
        li.appendChild(el('span', 'electrode__id', id));
        li.appendChild(el('span', 'electrode__where', TEXT.channel.names[id]));
        li.appendChild(el('span', 'electrode__status'));
        ul.appendChild(li);
      });
    }
    $$('.electrode', ul).forEach(function (li) {
      var st = (ch[li.dataset.ch] || {}).status || 'no-data';
      li.dataset.status = st;
      $$('.electrode__status', li)[0].textContent = TEXT.channel.status[st] || st;
    });
    var canOverride = !eeg.ok && !!eeg.wear_override_allowed;
    $('btn-wear').disabled = !eeg.ok;
    $('btn-wear-override').hidden = !canOverride;
    $('wear-hint').textContent = eeg.ok ? TEXT.wear.ok : (canOverride ? TEXT.wear.overrideHint : TEXT.wear.bad);
    $('wear-hint').dataset.tone = eeg.ok ? 'ok' : 'warn';
  }

  /* 2. 동의서 */
  var sig = { ctx: null, ink: false, drawing: false, last: null, w: 0, h: 0 };

  function renderConsent() {
    var c = config && config.consent;
    if (!c) { $('consent-body').textContent = '동의서를 불러오는 중…'; return; }
    $('consent-title').textContent = c.title || '동의서';
    $('consent-draft').hidden = !!c.legal_reviewed;
    if ($('consent-body').dataset.ver !== c.version) {
      $('consent-body').textContent = c.body || '';
      $('consent-body').dataset.ver = c.version;
      var ul = $('consent-items');
      ul.textContent = '';
      (c.items || []).forEach(function (it) {
        var li = el('li');
        var label = el('label', 'check');
        var cb = el('input');
        cb.type = 'checkbox'; cb.value = it.id; cb.dataset.required = it.required ? '1' : '0';
        cb.addEventListener('change', updateConsentButton);
        label.appendChild(cb);
        label.appendChild(el('span', 'check__box'));
        label.appendChild(el('span', 'check__text', it.text));
        if (it.required) label.appendChild(el('span', 'tag tag--req', TEXT.required));
        li.appendChild(label);
        ul.appendChild(li);
      });
    }
    sizeSignature();
    updateConsentButton();
  }
  function consentState() {
    var boxes = $$('#consent-items input[type=checkbox]');
    var reqOk = boxes.every(function (b) { return b.dataset.required !== '1' || b.checked; });
    return { reqOk: reqOk, signed: sig.ink, agreed: boxes.filter(function (b) { return b.checked; }).map(function (b) { return b.value; }) };
  }
  function updateConsentButton() {
    var s = consentState();
    $('btn-consent').disabled = !(s.reqOk && s.signed);
    $('consent-hint').textContent = s.reqOk && s.signed ? TEXT.consentHint.ok
      : (!s.reqOk && !s.signed ? TEXT.consentHint.both : (!s.reqOk ? TEXT.consentHint.check : TEXT.consentHint.sign));
    $('sig-placeholder').hidden = sig.ink;
  }
  function sizeSignature() {
    var cv = $('sig');
    var r = cv.getBoundingClientRect();
    if (!r.width || !r.height) return;
    var dpr = window.devicePixelRatio || 1;
    var w = Math.round(r.width * dpr), h = Math.round(r.height * dpr);
    if (cv.width === w && cv.height === h && sig.ctx) return;
    var keep = null;
    if (sig.ink && sig.ctx) { keep = document.createElement('canvas'); keep.width = cv.width; keep.height = cv.height; keep.getContext('2d').drawImage(cv, 0, 0); }
    cv.width = w; cv.height = h;
    sig.ctx = cv.getContext('2d');
    sig.ctx.lineCap = 'round'; sig.ctx.lineJoin = 'round';
    sig.ctx.lineWidth = Math.max(3, 3.5 * dpr);
    sig.ctx.strokeStyle = '#1d1022';
    if (keep) sig.ctx.drawImage(keep, 0, 0, w, h);
  }
  function sigPoint(ev) {
    var r = $('sig').getBoundingClientRect();
    var dpr = $('sig').width / r.width;
    return { x: (ev.clientX - r.left) * dpr, y: (ev.clientY - r.top) * dpr };
  }
  function initSignature() {
    var cv = $('sig');
    cv.addEventListener('pointerdown', function (ev) {
      ev.preventDefault();
      sizeSignature();
      try { cv.setPointerCapture(ev.pointerId); } catch (e) { /* ignore */ }
      sig.drawing = true; sig.last = sigPoint(ev);
      // 점 하나도 서명으로 인정되도록 작은 점을 찍는다
      sig.ctx.beginPath(); sig.ctx.arc(sig.last.x, sig.last.y, sig.ctx.lineWidth / 2, 0, 6.2832);
      sig.ctx.fillStyle = '#1d1022'; sig.ctx.fill();
    });
    cv.addEventListener('pointermove', function (ev) {
      if (!sig.drawing) return;
      ev.preventDefault();
      var evs = ev.getCoalescedEvents ? ev.getCoalescedEvents() : [ev];
      if (!evs.length) evs = [ev];
      evs.forEach(function (e) {
        var p = sigPoint(e);
        sig.ctx.beginPath(); sig.ctx.moveTo(sig.last.x, sig.last.y); sig.ctx.lineTo(p.x, p.y); sig.ctx.stroke();
        sig.last = p;
      });
      if (!sig.ink) { sig.ink = true; updateConsentButton(); }
    });
    function end(ev) { if (sig.drawing) { sig.drawing = false; if (!sig.ink) { sig.ink = true; updateConsentButton(); } } }
    cv.addEventListener('pointerup', end);
    cv.addEventListener('pointercancel', end);
    cv.addEventListener('pointerleave', function () { sig.drawing = false; });
    $('btn-sig-clear').addEventListener('click', clearSignature);
    window.addEventListener('resize', function () { if (snap && snap.state === 'consent') sizeSignature(); });
  }
  function clearSignature() {
    var cv = $('sig');
    if (sig.ctx) sig.ctx.clearRect(0, 0, cv.width, cv.height);
    sig.ink = false; sig.drawing = false;
    updateConsentButton();
  }

  /* 3. 이름 */
  function renderName() {
    updateNameButton();
  }
  function updateNameButton() {
    var v = $('name-input').value.trim();
    $('btn-name').disabled = !(v.length >= 1 && v.length <= 20);
  }

  /* 4. 제품 선택 / 측정 */
  function buildProducts() {
    var ul = $('product-grid');
    if (!config || !config.products) return;
    var sig_ = config.products.map(function (p) { return p.id; }).join();
    if (ul.dataset.sig === sig_) return;
    ul.dataset.sig = sig_;
    ul.textContent = '';
    config.products.forEach(function (p) {
      var li = el('li');
      var b = el('button', 'product' + (p.placeholder ? ' is-placeholder' : ''));
      b.type = 'button';
      b.style.setProperty('--p-color', p.color || '#b9a9c4');
      b.appendChild(el('span', 'product__swatch'));
      b.appendChild(el('span', 'product__ko', p.name_ko));
      b.appendChild(el('span', 'product__en', p.name));
      b.appendChild(el('span', 'product__world', p.world));
      if (p.placeholder) b.appendChild(el('span', 'tag tag--ph', TEXT.placeholderTag));
      b.addEventListener('click', function () { pickProduct(p); });
      li.appendChild(b);
      ul.appendChild(li);
    });
  }
  function pickProduct(p) {
    if (busy) return;
    pickedProduct = p;
    $('dlg-product-title').textContent = TEXT.productConfirm(p);
    openDialog($('dlg-product'), function (v) {
      if (v === 'yes' && pickedProduct) act('/api/session/product', { product_id: pickedProduct.id });
      pickedProduct = null;
    });
  }
  function renderProduct() {
    var measuring = snap.state === 'measuring';
    $('product-choose').hidden = measuring;
    $('product-measure').hidden = !measuring;
    if (!measuring) { buildProducts(); return; }
    var ph = snap.phase;
    var t = TEXT.measure[ph] || { title: '', sub: '', unit: '' };
    var p = snap.product;
    var chip = $('measure-product');
    chip.textContent = p ? p.name_ko + ' · ' + p.world : '';
    chip.style.setProperty('--p-color', (p && p.color) || '#b9a9c4');
    chip.hidden = !p;
    $('measure-title').textContent = t.title;
    $('measure-sub').textContent = t.sub;
    $('measure-sub').hidden = !t.sub;
    $('product-measure').dataset.phase = ph;
    $('ring').hidden = ph === 'analyzing';
    $('spinner').hidden = ph !== 'analyzing';
  }

  /* 5. 재생 준비 */
  function quadColor(id) {
    var q = config && config.quadrants && config.quadrants.filter(function (x) { return x.id === id; })[0];
    return (q && q.color) || QUAD[id] || '#6a2a6c';
  }
  function renderReady() {
    var e = snap.emotion;
    $('emotion-card').style.setProperty('--q-color', e ? quadColor(e.quadrant) : '#6a2a6c');
    $('emotion-name').textContent = e ? e.label_ko : '-';
    $('emotion-note').textContent = e && e.confidence === 'low' ? TEXT.emotionLow : '';
    var g = snap.generation || {};
    var st = g.status || 'idle';
    $('gen-status').textContent = TEXT.generation[st] || st;
    $('gen-status').dataset.status = st;
    $('gen-bar').hidden = st !== 'running';
    var note = [];
    if (g.message && g.message !== TEXT.generation[st]) note.push(g.message);
    if (st === 'running' && typeof g.elapsed_s === 'number') note.push(Math.round(g.elapsed_s) + '초 경과');
    var line = note.join(' · ');
    if (st === 'running') line += (line ? '\n' : '') + TEXT.readyNoteRunning;
    $('gen-note').textContent = line;
  }

  /* 6. 진행 중 */
  var PLAY_ORDER = ['ad', 'intro', 'loading', 'personal'];
  function renderPlaying() {
    var cur = snap.state;
    var ol = $('play-items');
    ol.textContent = '';
    var ci = PLAY_ORDER.indexOf(cur);
    PLAY_ORDER.forEach(function (k, i) {
      if (k === 'loading' && cur !== 'loading') return;   // 잠시만요는 실제로 대기할 때만 보인다
      var li = el('li', 'play-item ' + (i < ci ? 'is-done' : (i === ci ? 'is-current' : '')));
      li.appendChild(el('span', 'play-item__mark', i < ci ? '✓' : ''));
      li.appendChild(el('span', 'play-item__name', TEXT.playItems[k]));
      if (i === ci) li.setAttribute('aria-current', 'step');
      ol.appendChild(li);
    });
    $('playing-title').textContent = TEXT.playTitle[cur] || '';
    var ul = $('play-status');
    ul.textContent = '';
    ul.appendChild(statusChip(TEXT.genLabel, genText(), (snap.generation || {}).status === 'running' ? 'warn' : 'ok'));
    ul.appendChild(statusChip(TEXT.printLabel, printText(), printTone()));
  }
  function genText() {
    var g = snap.generation || {};
    return TEXT.generation[g.status || 'idle'] || g.status;
  }
  function printText() {
    var p = snap.print || {};
    var t = TEXT.print[p.status || 'idle'] || p.status;
    return p.message && p.status === 'failed' ? t + ' · ' + p.message : t;
  }
  function printTone() {
    var s = (snap.print || {}).status;
    return s === 'failed' ? 'bad' : (s === 'done' || s === 'sim_saved' ? 'ok' : (s === 'printing' || s === 'rendering' ? 'warn' : 'info'));
  }
  function statusChip(label, text, tone) {
    var li = el('li', 'chip chip--' + tone);
    li.appendChild(el('span', 'chip__label', label));
    li.appendChild(el('span', 'chip__text', text));
    return li;
  }

  /* 7. 마무리 */
  function renderFinishing() {
    var p = snap.print || {};
    var ps = $('print-status');
    ps.textContent = TEXT.printLabel + ' · ' + printText();
    ps.dataset.tone = printTone();
    var url = p.preview_url;
    var fig = $('card-figure'), img = $('card-img');
    fig.hidden = !url;
    if (url) {
      var full = url.indexOf('data:') === 0 ? url : MRlib.withKey(url);
      if (img.getAttribute('src') !== full) img.setAttribute('src', full);
    }
    $('btn-reprint').disabled = !url;
  }

  /* 매 0.2초: 카운트다운·진행 막대 보간 */
  var RING_C = 2 * Math.PI * 88;
  function updateLive() {
    if (!snap) return;
    var c = snap.countdown;
    if (snap.state === 'measuring' && c) {
      var rem = liveRemaining(c);
      var total = c.total_s || 1;
      $('ring-arc').style.strokeDasharray = (RING_C * Math.min(1, rem / total)).toFixed(1) + ' ' + RING_C.toFixed(1);
      var unit = (TEXT.measure[snap.phase] || {}).unit || '';
      $('ring-num').textContent = String(Math.ceil(rem));
      $('ring').setAttribute('aria-label', Math.ceil(rem) + '초');
      $('ring-num').dataset.unit = unit;
    } else if (snap.state === 'measuring') {
      $('ring-arc').style.strokeDasharray = '0 ' + RING_C.toFixed(1);
      $('ring-num').textContent = '';
    }
    if (VIEW_OF[snap.state] === 'playing') {
      var pb = snap.playback || {};
      var r = liveRemaining(pb);
      var pct = pb.total_s ? Math.round((1 - r / pb.total_s) * 100) : 0;
      $('play-bar').style.width = (snap.state === 'loading' || !pb.total_s ? 100 : pct) + '%';
      $('play-progress').classList.toggle('is-indeterminate', snap.state === 'loading' || !pb.total_s);
      $('play-progress').setAttribute('aria-valuenow', String(pct));
      $('play-remaining').textContent = pb.total_s ? TEXT.remaining(r) : '';
    }
    if (snap.state === 'finishing') {
      $('finish-remaining').textContent = c && c.label === 'finish' ? TEXT.finishRemaining(liveRemaining(c)) : '';
    }
    // 차단기 남은 시간
    var g = snap.devices && snap.devices.generator;
    if (g && g.breaker_open && !DEMO) {
      var left = Math.max(0, g.cooldown_remaining_s - (performance.now() - snapAt) / 1000);
      $$('.badge--bad .badge__text').forEach(function (n) {
        if (n.textContent.indexOf(TEXT.generator.breaker) === 0) n.textContent = TEXT.generator.breaker + ' · ' + TEXT.generator.cooldown + ' ' + fmtTime(left);
      });
    }
  }

  function resetForms() {
    $$('#consent-items input[type=checkbox]').forEach(function (b) { b.checked = false; });
    $$('#finish-checklist input').forEach(function (b) { b.checked = false; });
    $('name-input').value = '';
    clearSignature();
    pickedProduct = null;
  }

  /* ---------- 이벤트 ---------- */
  function bind() {
    initSignature();

    document.addEventListener('click', function (ev) {
      var b = ev.target.closest && ev.target.closest('[data-act]');
      if (!b || b.disabled) return;
      var a = b.getAttribute('data-act');
      if (a === 'start') act('/api/session/start');
      else if (a === 'wear-confirm') act('/api/session/wear-confirm', { override: false });
      else if (a === 'wear-override') act('/api/session/wear-confirm', { override: true });
      else if (a === 'consent') {
        var s = consentState();
        act('/api/session/consent', { agreed: s.agreed, signature_png: $('sig').toDataURL('image/png') });
      }
      else if (a === 'name') act('/api/session/name', { name: $('name-input').value.trim() });
      else if (a === 'play') act('/api/session/play');
      else if (a === 'reprint') act('/api/print/reprint');
      else if (a === 'finish') act('/api/session/finish');
    });

    $('btn-cancel').addEventListener('click', function () {
      openDialog($('dlg-cancel'), function (v) { if (v === 'yes') act('/api/session/cancel'); });
    });
    $('name-input').addEventListener('input', updateNameButton);
    $('name-input').addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter' && !$('btn-name').disabled) { ev.preventDefault(); $('name-input').blur(); $('btn-name').click(); }
    });
  }

  /* ---------- 시작 ---------- */
  function loadConfig() {
    if (config) return;
    MR.api.get('/api/config').then(function (c) { config = c; if (snap) render(); }, function (e) {
      if (e && e.status === 401) return;
      setTimeout(loadConfig, 3000);
    });
  }
  function boot() {
    loadConfig();
    MR.api.get('/api/session').then(applySnap, function (e) {
      if (e && e.status === 401) { handleError(e); return; }
      if (!snap) { toast((e && e.message) || TEXT.toastNetwork); }
    });
    ws = MR.connectWs('operator', function (m) {
      if (m && m.type === 'state') applySnap(m.data);
    }, function (s) {
      var was = connected;
      connected = s === 'open';
      renderConnection();
      if (connected && !was) loadConfig();
    });
  }

  function startDemo() {
    config = MR_DEMO.config;
    $('demo-bar').hidden = false;
    document.body.classList.add('is-demo');
    $('demo-prev').addEventListener('click', function () { demoShow(demoIndex - 1); });
    $('demo-next').addEventListener('click', function () { demoShow(demoIndex + 1); });
    document.addEventListener('keydown', function (ev) {
      if (/INPUT|TEXTAREA/.test((ev.target || {}).tagName || '')) return;
      if (ev.key === 'ArrowRight') demoShow(demoIndex + 1);
      if (ev.key === 'ArrowLeft') demoShow(demoIndex - 1);
    });
    var i = parseInt(MRlib.qs('i') || '0', 10);
    demoShow(isNaN(i) ? 0 : i);
  }

  bind();
  renderSteps();
  setInterval(updateLive, 200);
  if (DEMO) startDemo(); else { setView('boot'); boot(); }
})();
