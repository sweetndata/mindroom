/* mindroom LED 재생 화면 (640x1024). 계약: .omc/plans/mindroom-plan.md §6 /ws/led, §7.4 */
(function () {
  'use strict';

  // ---- 튜닝값 (UX 디자이너용). 곡선은 style.css 의 --led-ease ----
  const CFG = {
    loadTimeoutS: 20,        // 이 시간 안에 재생이 시작되지 않으면 error + 검정
    tickMs: 100,             // fade_out 시작 시점 감시 주기
    cleanupPadMs: 60,        // 페이드인 끝난 뒤 이전 레이어를 치우기까지 여유
    idleReloadH: 6,          // idle/black/end 로 명령 없이 이 시간 지나면 새로고침
    idleKinds: ['idle', 'black', 'end'],
    stageW: 640, stageH: 1024,
  };
  // 데모 전용 (서버·영상 파일 없이 순서 시연)
  const DEMO = {
    fadeInS: 0.4, logLines: 9,
    steps: [  // dur = 길이(초). loop/end 항목은 dur 뒤에 데모 서버가 다음으로 넘김
      { kind: 'idle',     dur: 2, loop: true, fi: 0.4, fo: 0 },
      { kind: 'ad',       dur: 4, loop: false, fi: 0.4, fo: 0 },
      { kind: 'intro',    dur: 4, loop: false, fi: 0.4, fo: 1.5 },
      { kind: 'loading',  dur: 3, loop: true, fi: 0.4, fo: 0 },
      { kind: 'personal', dur: 6, loop: false, fi: 0.4, fo: 0 },
      { kind: 'end',      dur: 3, loop: false, fi: 0.4, fo: 0 },
    ],
    hue: { idle: 210, ad: 330, intro: 40, loading: 160, personal: 280 },
  };

  const qs = new URLSearchParams(location.search);
  const DEMO_MODE = qs.get('demo') === '1' || !window.MR;

  // ---- 무대 스케일 (창에 맞춰 중앙, 검정 레터박스) ----
  const stage = document.getElementById('stage');
  function fit() {
    const w = window.innerWidth, h = window.innerHeight;
    const s = Math.min(w / CFG.stageW, h / CFG.stageH);
    const x = Math.round((w - CFG.stageW * s) / 2), y = Math.round((h - CFG.stageH * s) / 2);
    stage.style.setProperty('--s', String(s));
    stage.style.setProperty('--x', x + 'px');
    stage.style.setProperty('--y', y + 'px');
  }
  window.addEventListener('resize', fit);
  fit();

  function setOpacity(el, v, secs) {
    el.style.transition = secs > 0 ? 'opacity ' + secs + 's var(--led-ease)' : 'none';
    el.style.opacity = String(v);
  }
  function num(v, d) { v = Number(v); return isFinite(v) && v > 0 ? v : (d || 0); }

  // ---- 플레이어: <video> / <img> / 데모(canvas) 가 같은 인터페이스를 가진다 ----
  // start(url,{offset,loop,muted}) -> Promise(첫 재생 시작) · time · duration · seek(t) · resume() · release()
  // 콜백: onended(), onfail(err)
  class VideoPlayer {
    constructor(el) {
      this.el = el; this.active = false; this.onended = null; this.onfail = null; this._rej = null;
      el.addEventListener('ended', () => { if (this.active && !el.loop && this.onended) this.onended(); });
      el.addEventListener('error', () => {
        const e = el.error;
        this._fail(new Error('media error' + (e ? ' code=' + e.code + (e.message ? ' ' + e.message : '') : '')));
      });
    }
    get time() { return this.el.currentTime; }
    get duration() { return this.el.duration; }
    _fail(err) {
      if (this._rej) this._rej(err);
      else if (this.active && this.onfail) this.onfail(err);
    }
    seek(t) {
      const v = this.el; let s = t > 0 ? t : 0; const d = v.duration;
      if (isFinite(d) && d > 0) s = v.loop ? s % d : Math.min(s, Math.max(0, d - 0.05));
      if (s > 0 || v.currentTime > 0.05) { try { v.currentTime = s; } catch (e) { /* 메타데이터 전 */ } }
    }
    resume() {
      const v = this.el;
      if (v.paused || v.ended) v.play().catch(e => this._fail(new Error('play() rejected: ' + (e && e.message || e))));
    }
    start(url, o) {
      this.release();
      const v = this.el; this.active = true;
      return new Promise((resolve, reject) => {
        let done = false;
        const timer = setTimeout(() => finish(new Error('load timeout')), CFG.loadTimeoutS * 1000);
        const onMeta = () => {
          this.seek(o.offset);
          v.play().catch(e => finish(new Error('play() rejected: ' + (e && e.message || e))));
        };
        const onPlaying = () => finish();
        const finish = (err) => {
          if (done) return; done = true; clearTimeout(timer);
          v.removeEventListener('loadedmetadata', onMeta); v.removeEventListener('playing', onPlaying);
          this._rej = null; err ? reject(err) : resolve();
        };
        this._rej = finish;
        v.addEventListener('loadedmetadata', onMeta);
        v.addEventListener('playing', onPlaying);
        v.muted = o.muted; v.loop = o.loop; v.src = url; v.load();
      });
    }
    release() {
      const v = this.el; this.active = false;
      if (this._rej) this._rej(new Error('aborted'));
      v.pause(); v.removeAttribute('src'); v.load();   // 이전 영상 메모리 해제
      setOpacity(v, 0, 0);
    }
  }

  class ImagePlayer {
    constructor(el) { this.el = el; this.active = false; this.onended = null; this.onfail = null; }
    get time() { return 0; }
    get duration() { return NaN; }
    seek() {} resume() {}
    start(url) {
      this.release(); this.active = true; const im = this.el;
      return new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error('load timeout')), CFG.loadTimeoutS * 1000);
        im.onload = () => { clearTimeout(timer); resolve(); };
        im.onerror = () => { clearTimeout(timer); reject(new Error('image load failed')); };
        im.src = url;
      });
    }
    release() {
      this.active = false; const im = this.el; im.onload = im.onerror = null;
      im.removeAttribute('src'); setOpacity(im, 0, 0);
    }
  }

  // 데모 전용: 영상 파일 대신 색 패널 + 초 카운터를 canvas 에 그린다. url = "demo:<kind>:<dur>"
  class DemoPlayer {
    constructor(el) {
      this.el = el; el.width = 320; el.height = 512; this.ctx = el.getContext('2d');
      this.active = false; this.onended = null; this.onfail = null;
      this.kind = ''; this.dur = 1; this.loop = false; this.base = 0; this.t0 = 0; this.playing = false;
      this._end = null; this._raf = 0;
    }
    get duration() { return this.dur; }
    get time() {
      if (!this.playing) return this.base;
      const t = this.base + (performance.now() - this.t0) / 1000;
      return this.loop ? t % this.dur : Math.min(t, this.dur);
    }
    _arm() {
      clearTimeout(this._end);
      if (this.loop) return;
      this._end = setTimeout(() => {
        if (!this.active) return; this.base = this.dur; this.playing = false; this.draw();
        if (this.onended) this.onended();
      }, Math.max(0, (this.dur - this.time) * 1000));
    }
    seek(t) {
      const s = t > 0 ? t : 0; this.base = this.loop ? s % this.dur : Math.min(s, this.dur);
      this.t0 = performance.now(); if (this.playing) this._arm();
    }
    resume() { if (!this.playing) { this.playing = true; this.t0 = performance.now(); this._arm(); this._loop(); } }
    start(url, o) {
      this.release(); this.active = true;
      const p = url.split(':'); this.kind = p[1]; this.dur = Number(p[2]) || 4; this.loop = !!o.loop;
      this.base = 0; this.draw();
      return new Promise(resolve => setTimeout(() => {   // 짧은 가짜 로딩
        if (!this.active) return resolve();
        this.seek(o.offset); this.playing = true; this._arm(); this._loop(); resolve();
      }, 60));
    }
    _loop() {
      cancelAnimationFrame(this._raf);
      const f = () => { if (!this.active || !this.playing) return; this.draw(); this._raf = requestAnimationFrame(f); };
      this._raf = requestAnimationFrame(f);
    }
    draw() {
      const c = this.ctx, W = 320, H = 512, t = this.time, p = t / this.dur, hue = DEMO.hue[this.kind] || 0;
      const g = c.createLinearGradient(0, 0, 0, H);
      g.addColorStop(0, 'hsl(' + hue + ',75%,35%)'); g.addColorStop(1, 'hsl(' + (hue + 50) + ',80%,18%)');
      c.fillStyle = g; c.fillRect(0, 0, W, H);
      c.fillStyle = 'hsl(' + hue + ',90%,70%)';
      c.beginPath(); c.arc(W / 2 + Math.sin(t * 2.2) * 90, H * 0.68, 26, 0, 7); c.fill();
      c.fillStyle = '#fff'; c.textAlign = 'center';
      c.font = 'bold 40px sans-serif'; c.fillText(this.kind.toUpperCase(), W / 2, 150);
      c.font = '22px sans-serif'; c.fillText(t.toFixed(1) + ' / ' + this.dur.toFixed(1) + ' s' + (this.loop ? '  (loop)' : ''), W / 2, 200);
      c.fillStyle = 'rgba(255,255,255,.55)'; c.fillRect(20, H - 70, (W - 40) * p, 8);
      if (this.kind === 'intro') {   // 문이 열리는 흉내
        c.fillStyle = '#111'; const dw = (W / 2) * (1 - p); c.fillRect(0, 0, dw, H); c.fillRect(W - dw, 0, dw, H);
      }
    }
    release() {
      this.active = false; this.playing = false; clearTimeout(this._end); cancelAnimationFrame(this._raf);
      setOpacity(this.el, 0, 0);
    }
  }

  // ---- 플레이어 풀 ----
  let videos, imgPlayer;
  if (DEMO_MODE) {
    for (const id of ['v0', 'v1']) {   // <video> 를 같은 자리의 canvas 로 교체
      const old = document.getElementById(id), cv = document.createElement('canvas');
      cv.id = id; old.replaceWith(cv);
    }
    videos = [new DemoPlayer(document.getElementById('v0')), new DemoPlayer(document.getElementById('v1'))];
  } else {
    videos = [new VideoPlayer(document.getElementById('v0')), new VideoPlayer(document.getElementById('v1'))];
  }
  imgPlayer = new ImagePlayer(document.getElementById('im'));
  const allPlayers = [videos[0], videos[1], imgPlayer];

  // ---- 송신 ----
  let conn = null, demoHook = null;
  function send(o) {
    if (demoHook) demoHook(o);
    else if (conn) { try { conn.send(o); } catch (e) { /* 끊김: 재연결 후 서버가 재전송 */ } }
  }

  // ---- 재생 엔진 ----
  let cur = null;      // {seq,kind,url,item,player,state,fadeOut,fading,endedSent}
  let shown = null;    // 지금 화면에 보이는(또는 페이드 중인) 플레이어
  let tok = 0;         // 최신 명령 토큰: 오래된 비동기 콜백 무시용
  let lastCmd = Date.now();

  function mediaUrl(u) {
    if (/^(data|blob|demo):/.test(u)) return u;
    return (window.MR && typeof MR.withKey === 'function') ? MR.withKey(u) : u;
  }
  function pickVideo() { return videos.find(p => p !== shown) || videos[0]; }

  function bind(player, token, seq) {
    player.onended = () => {
      if (token !== tok || !cur || cur.endedSent) return;
      cur.endedSent = true;
      if (cur.fadeOut > 0 && !cur.fading) setOpacity(player.el, 0, 0);
      send({ type: 'ended', seq });
    };
    player.onfail = (err) => fail(token, seq, err);
  }

  function fail(token, seq, err) {
    if (token !== tok) return;
    if (cur) cur.state = 'error';
    allPlayers.forEach(p => p.release());   // 깨진 미디어 아이콘 대신 검정
    shown = null;
    send({ type: 'error', seq, message: String(err && err.message || err) });
  }

  function toBlack(seq, item, token) {
    const fi = num(item.fade_in_s);
    cur = { seq, kind: item.kind, url: null, item, player: null, state: 'black', fadeOut: 0, fading: false, endedSent: false };
    allPlayers.forEach(p => { if (p === shown || p.active) setOpacity(p.el, 0, fi); });
    setTimeout(() => {
      if (token !== tok) return;
      allPlayers.forEach(p => p.release()); shown = null;
    }, fi * 1000 + CFG.cleanupPadMs);
    send({ type: 'started', seq });
  }

  function reveal(token, seq) {
    const c = cur, player = c.player, fi = num(c.item.fade_in_s);
    const others = allPlayers.filter(p => p !== player);
    others.forEach(p => { p.el.style.zIndex = '1'; });
    player.el.style.zIndex = '2';
    setOpacity(player.el, 0, 0); void player.el.offsetWidth;
    setOpacity(player.el, 1, fi);
    shown = player; c.state = 'playing';
    send({ type: 'started', seq });
    setTimeout(() => { if (token === tok) others.forEach(p => p.release()); }, fi * 1000 + CFG.cleanupPadMs);
  }

  function applyPlay(msg) {
    lastCmd = Date.now();
    const token = ++tok, seq = msg.seq;
    try {
      const item = Object.assign({ kind: 'black', url: null, loop: false, fade_in_s: 0, fade_out_s: 0, offset_s: 0, muted: true }, msg.item || {});
      const offset = num(item.offset_s), fadeOut = num(item.fade_out_s), loop = !!item.loop;
      if (item.kind === 'black' || !item.url) { toBlack(seq, item, token); return; }

      // 같은 seq 재전송(hello 후 서버 재동기화): 다시 로드하지 않고 offset 으로 이동
      if (cur && cur.seq === seq && cur.url === item.url && cur.state === 'playing' &&
          cur.player !== imgPlayer && cur.loop === loop) {
        const p = cur.player;
        Object.assign(cur, { item, fadeOut, fading: false, endedSent: false });
        bind(p, token, seq);
        setOpacity(p.el, 1, 0);
        p.seek(offset); p.resume();
        send({ type: 'started', seq });
        return;
      }

      const isImg = item.kind === 'end';
      const player = isImg ? imgPlayer : pickVideo();
      cur = { seq, kind: item.kind, url: item.url, item, player, state: 'loading', fadeOut, fading: false, endedSent: false, loop };
      bind(player, token, seq);
      player.start(mediaUrl(item.url), { offset, loop, muted: item.muted !== false })
        .then(() => { if (token === tok) reveal(token, seq); })
        .catch(err => fail(token, seq, err));
    } catch (e) {
      fail(token, seq, e);
    }
  }

  // fade_out_s: 끝나기 fade_out_s 전부터 검정으로 (loop 항목은 해당 없음).
  // 보험: 'ended' 이벤트가 안 오는 환경(헤드리스 등)에서도 재생 위치가 끝에 닿으면 ended 를 보낸다(중복은 endedSent 로 차단).
  setInterval(() => {
    const c = cur;
    if (!c || c.state !== 'playing' || c.loop || c.player === imgPlayer) return;
    const d = c.player.duration;
    if (!isFinite(d) || d <= 0) return;
    const rem = d - c.player.time;
    if (c.fadeOut > 0 && !c.fading && rem <= c.fadeOut) { c.fading = true; setOpacity(c.player.el, 0, Math.max(0.05, rem)); }
    if (rem <= 0.02 && c.player.onended) c.player.onended();
  }, CFG.tickMs);

  function onMessage(m) {
    if (typeof m === 'string') { try { m = JSON.parse(m); } catch (e) { return; } }
    if (m && m.type === 'play') applyPlay(m);
  }
  window.LED = { onMessage, applyPlay };   // 점검·시험용

  // 6시간 이상 idle/black 로 명령이 없으면 새로고침 (장시간 메모리 정리)
  if (!DEMO_MODE) {
    setInterval(() => {
      const idle = !cur || CFG.idleKinds.indexOf(cur.kind) >= 0;
      if (idle && Date.now() - lastCmd > CFG.idleReloadH * 3600e3) location.reload();
    }, 60e3);
  }

  // ---- 라이브 연결 ----
  if (!DEMO_MODE) {
    const sendHello = () => { if (conn) { try { conn.send({ type: 'hello' }); } catch (e) { /* 무시 */ } } else Promise.resolve().then(sendHello); };
    conn = MR.connectWs('led', onMessage, st => { if (st === 'open') sendHello(); });
  }

  // ---- 데모: 같은 applyPlay 로 순서 시연 (idle→광고→인트로→로딩→개인화→end→idle) ----
  function startDemo() {
    const T0 = performance.now(), log = [];
    const cap = document.createElement('div'); cap.id = 'demo-caption';
    if (qs.get('caption') !== '0') stage.appendChild(cap);
    const steps = DEMO.steps.map(s => Object.assign({}, s, {
      url: s.kind === 'end'
        ? 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="640" height="1024"><rect width="640" height="1024" fill="#243b53"/><text x="320" y="480" font-size="56" font-family="sans-serif" font-weight="bold" fill="#fff" text-anchor="middle">END</text><text x="320" y="540" font-size="24" font-family="sans-serif" fill="#9fb3c8" text-anchor="middle">(demo image)</text></svg>')
        : 'demo:' + s.kind + ':' + s.dur,
    }));
    const total = steps.reduce((a, s) => a + s.dur, 0);
    let seq = 0, idx = 0, timer = 0, cseq = 0;
    const stamp = () => ((performance.now() - T0) / 1000).toFixed(1).padStart(5) + 's ';
    function say(s) { log.push(stamp() + s); if (log.length > DEMO.logLines) log.shift(); }
    function render() {
      const c = cur, p = c && c.player;
      const now = c ? c.kind + ' seq=' + c.seq + (c.state === 'black' ? ' (black)' : p && isFinite(p.duration) ? '  ' + p.time.toFixed(1) + '/' + p.duration.toFixed(1) + 's' : '') : '-';
      cap.textContent = 'DEMO  now: ' + now + '\n' + log.join('\n');
    }
    demoHook = function (o) { say('screen -> ' + JSON.stringify(o)); if (o.type === 'ended') advance(o.seq); render(); };
    function advance(sq) { if (sq === cseq) playStep((idx + 1) % steps.length, 0); }
    function playStep(i, offset) {
      const s = steps[i]; idx = i; cseq = ++seq; clearTimeout(timer);
      const msg = { type: 'play', seq: cseq, item: { kind: s.kind, url: s.url, loop: s.loop, fade_in_s: s.fi, fade_out_s: s.fo, offset_s: offset, muted: true } };
      say('server -> play ' + s.kind + ' seq=' + cseq + (offset ? ' offset=' + offset.toFixed(1) : '') + (s.fo ? ' fade_out=' + s.fo : ''));
      onMessage(msg); render();
      const sq = cseq, remain = Math.max(0, s.dur - offset);
      // loop·end 항목은 ended 가 없으므로 서버 타이머로, 나머지는 ended 를 받고 (안 오면 길이+2 s 뒤) 진행
      timer = setTimeout(() => advance(sq), (remain + (s.loop || s.kind === 'end' ? 0 : 2)) * 1000);
    }
    let t = Number(qs.get('t')) || 0, i = 0;
    t = t % total;
    while (t >= steps[i].dur) { t -= steps[i].dur; i++; }
    playStep(i, t);
    setInterval(render, 250);
  }
  if (DEMO_MODE) startDemo();
})();
