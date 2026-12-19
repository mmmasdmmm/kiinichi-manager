// 送信サーバーとのつなぎ。ユーザーが画面で入れたものは、この端末のブラウザ内（localStorage）にだけ保存する。コードやリポジトリには書かない。
// 注意：iPhoneでは Safari とホーム画面のアプリで保存場所が別なので、それぞれで入力が必要。
//
// 送信サーバーは2つある（D-171 ⑨・D-173）：
//   v1 … 今の kiinichi-push。合言葉（APP_TOKEN）で呼ぶ。管理者だけ。保存キーの名前（phase0.*）は検証のときのまま
//   v2 … 複数人で使う kiinichi-push-v2。端末が乱数で作った ID と鍵で呼ぶ（Bearer <ID>.<鍵>）。登録には招待コードが要る
// どちらを使うかは push.server（'v1' / 'v2'。なければ v1＝前からの人）。v2 の端末の ID と鍵は push.device にだけ置き、引っ越しのファイルには入れない（D-171 ⑦）
const Settings = (() => {
  const KEYS = { workerUrl: 'workerUrl.v2', appToken: 'phase0.appToken', server: 'push.server', device: 'push.device' };
  // 送信サーバーの URL を変えた（D-035）。端末に残っている以前の URL は使わず、消す（残っていると古い送信先に送り続けるため）
  try { localStorage.removeItem('phase0.workerUrl'); } catch (_) {}
  // 送信サーバーのURLは秘密ではないのでコードに書く（D-014）。合言葉・鍵は書かない
  const V2_URL = 'https://kiinichi-push-v2.numwm.workers.dev';
  const DEFAULTS = { workerUrl: 'https://kiinichi-push.numwm.workers.dev', appToken: '', server: '', device: '' };
  function get(name) {
    try { return localStorage.getItem(KEYS[name]) || DEFAULTS[name]; } catch (_) { return DEFAULTS[name]; }
  }
  function set(name, value) {
    try { localStorage.setItem(KEYS[name], value); } catch (_) {}
  }
  function remove(name) {
    try { localStorage.removeItem(KEYS[name]); } catch (_) {}
  }
  const trimUrl = (u) => String(u || '').trim().replace(/\/+$/, '');

  function server() { return get('server') === 'v2' ? 'v2' : 'v1'; }
  // 招待制は管理者の送信サーバーを全員で使う（自分の送信サーバーの URL を入れる欄はやめた。D-175）
  function workerUrl() { return server() === 'v2' ? V2_URL : trimUrl(get('workerUrl')); }
  function device() {
    try {
      const d = JSON.parse(get('device') || 'null');
      return d && typeof d.id === 'string' && typeof d.secret === 'string' ? d : null;
    } catch (_) { return null; }
  }
  function setDevice(d) { if (d) set('device', JSON.stringify(d)); else remove('device'); }
  // 通知・週報の呼び出しに使える鍵があるか
  function ready() { return server() === 'v2' ? Boolean(device()) : Boolean(get('appToken').trim()); }
  // 週報を作ってよいか：v1 は合言葉があれば。v2 は週報の権限がある端末で、送るものに同意したあと（D-171 ⑤）
  function weekly() {
    if (server() === 'v1') return ready() ? 'ok' : 'none';
    const d = device();
    if (!d || !d.weekly) return 'none';
    return d.consent ? 'ok' : 'consent';
  }
  function consentWeekly() { const d = device(); if (d) setDevice({ ...d, consent: true }); }

  // input 要素と設定を結びつける
  function bind(inputId, name) {
    const el = document.getElementById(inputId);
    el.value = get(name);
    el.addEventListener('change', () => set(name, el.value.trim()));
  }

  function authHeader() {
    if (server() === 'v2') {
      const d = device();
      if (!d) throw new Error('この端末は送信サーバーに登録されていません（招待コードで登録してください）');
      return 'Bearer ' + d.id + '.' + d.secret;
    }
    const token = get('appToken').trim();
    if (!token) throw new Error('合言葉を入力してください');
    return 'Bearer ' + token;
  }

  async function api(path, options = {}) {
    const base = options.base || workerUrl();
    if (!/^https:\/\//.test(base)) throw new Error('送信サーバーのURL（https://…workers.dev）を入力してください');
    const headers = { ...(options.headers || {}) };
    if (options.auth !== false) headers.Authorization = options.authorization || authHeader();
    if (options.body !== undefined) headers['Content-Type'] = 'application/json';
    const res = await fetch(base + path, {
      method: options.method || 'GET',
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(data.error || 'HTTP ' + res.status);
      err.status = res.status;
      err.code = data.code;
      // 送信サーバーに端末が無い（解除した・長く使わず消えた・管理者が消した）：鍵を忘れ、登録し直してもらう
      if (server() === 'v2' && options.auth !== false && res.status === 401 && data.code === 'unknown_device') {
        setDevice(null);
        window.dispatchEvent(new Event('pushdevicelost'));
      }
      throw err;
    }
    return data;
  }

  // ---------- v2：登録・鍵の作り直し・解除 ----------
  function randomKey(bytes) {
    const b = crypto.getRandomValues(new Uint8Array(bytes));
    return btoa(String.fromCharCode(...b)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }
  // 送信サーバーか端末が変わった：声掛け・タイマーの予約を新しい送信サーバーに入れ直す（notify.js・timer.js が聞く）
  function announce() { window.dispatchEvent(new Event('pushserverchange')); }

  // 招待コードで登録し、この端末を v2 にする
  async function register(invite) {
    const base = V2_URL;
    const code = String(invite || '').trim();
    if (!code) throw new Error('招待コードを入れてください');
    const id = randomKey(16), secret = randomKey(32);
    let r;
    try {
      r = await api('/api/register', { method: 'POST', auth: false, base, body: { invite: code, id, secret } });
    } catch (e) {
      // 招待コード（12文字）より長いものは管理者用の鍵として入れたもの。どちらが違うのか分かるように言い分ける（D-179）
      if (e.code === 'bad_invite' && code.replace(/[\s-]/g, '').length > 16) {
        const err = new Error('管理者用の鍵が一致しません。送信サーバーに設定した文字列と同じか確認してください');
        err.code = e.code; err.status = e.status;
        throw err;
      }
      throw e;
    }
    setDevice({ id, secret, role: r.role === 'owner' ? 'owner' : 'member', weekly: r.weekly === true });
    set('server', 'v2');
    return r; // 声掛けの予約のし直し（announce）は、通知を登録したあとに呼ぶ側が行う
  }
  // 送信サーバーの状態で、端末の権限（週報・管理者）を新しくする
  function refresh(st) {
    const d = device();
    if (!d || !st || st.id !== d.id) return;
    const next = { ...d, role: st.role === 'owner' ? 'owner' : 'member', weekly: st.weekly === true };
    if (next.role !== d.role || next.weekly !== d.weekly) { setDevice(next); window.dispatchEvent(new Event('pushrolechange')); }
  }
  async function rotate() {
    const d = device();
    if (!d) throw new Error('この端末は登録されていません');
    const secret = randomKey(32);
    await api('/api/rotate', { method: 'POST', body: { secret } });
    setDevice({ ...d, secret });
  }
  async function unregister() {
    try {
      await api('/api/unregister', { method: 'POST', body: {} });
    } catch (e) {
      if (e.code !== 'unknown_device') throw e; // もう消えていたら、この端末の鍵を忘れるだけ
    }
    setDevice(null);
    announce();
  }
  // 前の送信サーバー（合言葉）に戻す・移る。v2 の鍵は消さない（もう一度切り替えられる）。予約のし直しは通知を登録したあとに announce で
  function useV1() { set('server', 'v1'); }
  function useV2() { set('server', 'v2'); }

  return { get, set, bind, workerUrl, api, server, device, ready, weekly, consentWeekly, register, refresh, rotate, unregister, useV1, useV2, announce, V2_URL };
})();
