/* mindroom 공용 헬퍼 — 일반 스크립트(모듈 아님). 전역 window.MR 을 정의한다.
 * 계약: .omc/plans/mindroom-plan.md 7.4. 빌드 없음, 외부 의존 없음. */
(function (global) {
  'use strict';

  function qs(name) {
    try { return new URLSearchParams(global.location.search).get(name); }
    catch (e) { return null; }
  }

  /* ---- 접근 키 (localStorage mr_key) ---- */
  var KEY_NAME = 'mr_key';
  function storeGet() { try { return global.localStorage.getItem(KEY_NAME) || ''; } catch (e) { return ''; } }
  function storeSet(v) {
    try {
      if (v) global.localStorage.setItem(KEY_NAME, v); else global.localStorage.removeItem(KEY_NAME);
    } catch (e) { /* 저장 불가 환경: 메모리만 */ memKey = v || ''; }
  }
  var memKey = '';
  var key = {
    get: function () {
      var fromUrl = qs('key');
      if (fromUrl) { storeSet(fromUrl); memKey = fromUrl; return fromUrl; }
      return storeGet() || memKey;
    },
    set: function (v) { memKey = v || ''; storeSet(v || ''); }
  };

  function withKey(url) {
    var k = key.get();
    if (!k || !url) return url;
    return url + (url.indexOf('?') >= 0 ? '&' : '?') + 'key=' + encodeURIComponent(k);
  }

  /* ---- HTTP ---- */
  function request(method, path, body) {
    var headers = { 'Accept': 'application/json' };
    var k = key.get();
    if (k) headers['X-Mindroom-Key'] = k;
    var opts = { method: method, headers: headers, cache: 'no-store' };
    if (body !== undefined && body !== null) {
      headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    return fetch(path, opts).then(function (res) {
      return res.text().then(function (text) {
        var data = null;
        if (text) { try { data = JSON.parse(text); } catch (e) { data = null; } }
        if (res.ok) return data;
        throw {
          status: res.status,
          error: (data && data.error) || 'http_' + res.status,
          message: (data && data.message) || ('요청 실패 (' + res.status + ')'),
          state: data && data.state
        };
      });
    }, function () {
      throw { status: 0, error: 'network', message: '서버에 연결할 수 없습니다', state: null };
    });
  }
  var api = {
    get: function (path) { return request('GET', path); },
    post: function (path, body) { return request('POST', path, body); }
  };

  /* ---- WebSocket: 1 s 간격 자동 재연결 ---- */
  function connectWs(channel, onMessage, onStatus) {
    var ws = null, closed = false, timer = null;
    function url() {
      var proto = global.location.protocol === 'https:' ? 'wss:' : 'ws:';
      var u = proto + '//' + global.location.host + '/ws/' + channel;
      var k = key.get();
      return k ? u + '?key=' + encodeURIComponent(k) : u;
    }
    function status(s) { if (onStatus) { try { onStatus(s); } catch (e) { /* ignore */ } } }
    function open() {
      if (closed) return;
      try { ws = new WebSocket(url()); } catch (e) { retry(); return; }
      ws.onopen = function () { status('open'); };
      ws.onmessage = function (ev) {
        var msg;
        try { msg = JSON.parse(ev.data); } catch (e) { return; }
        if (onMessage) { try { onMessage(msg); } catch (e) { if (global.console) console.error(e); } }
      };
      ws.onclose = function () { ws = null; status('closed'); retry(); };
      ws.onerror = function () { try { ws.close(); } catch (e) { /* ignore */ } };
    }
    function retry() {
      if (closed || timer) return;
      timer = setTimeout(function () { timer = null; open(); }, 1000);
    }
    open();
    return {
      send: function (obj) {
        if (ws && ws.readyState === 1) { ws.send(typeof obj === 'string' ? obj : JSON.stringify(obj)); return true; }
        return false;
      },
      close: function () {
        closed = true;
        if (timer) { clearTimeout(timer); timer = null; }
        if (ws) { try { ws.close(); } catch (e) { /* ignore */ } }
      }
    };
  }

  global.MR = { api: api, connectWs: connectWs, key: key, withKey: withKey, qs: qs };
})(window);
