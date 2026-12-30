// 送信サーバーとのつなぎ。ユーザーが画面で入れたものは、この端末のブラウザ内（localStorage）にだけ保存する。コードやリポジトリには書かない。
// 注意：iPhoneでは Safari とホーム画面のアプリで保存場所が別なので、それぞれで入力が必要。
//
// 送信サーバーは招待制の kiinichi-push-v2 だけ（D-171・D-173。前の kiinichi-push と合言葉は段 8 でやめた。D-185）。
// 端末が乱数で作った ID と鍵で呼ぶ（Bearer <ID>.<鍵>）。登録には招待コードが要る（管理者は管理者用の鍵）。
// 端末の ID と鍵は push.device にだけ置き、引っ越しのファイルには入れない（D-171 ⑦）
const Settings = (() => {
  const KEYS = { device: 'push.device' };
  // もう使わない保存（前の送信サーバーの URL・合言葉・どちらを使うかの印）は消す。合言葉を端末に残したままにしない（D-185）
  for (const old of ['phase0.workerUrl', 'workerUrl.v2', 'phase0.appToken', 'push.server']) {
    try { localStorage.removeItem(old); } catch (_) {}
  }
  // 送信サーバーのURLは秘密ではないのでコードに書く（D-014）。鍵は書かない
  const V2_URL = 'https://kiinichi-push-v2.numwm.workers.dev';
  const DEFAULTS = { device: '' };
  function get(name) {
    try { return localStorage.getItem(KEYS[name]) || DEFAULTS[name]; } catch (_) { return DEFAULTS[name]; }
  }
  function set(name, value) {
    try { localStorage.setItem(KEYS[name], value); } catch (_) {}
  }
  function remove(name) {
    try { localStorage.removeItem(KEYS[name]); } catch (_) {}
  }
  // 管理者の送信サーバーを全員で使う（自分の送信サーバーの URL を入れる欄はやめた。D-175）
  function workerUrl() { return V2_URL; }
  function device() {
    try {
      const d = JSON.parse(get('device') || 'null');
      return d && typeof d.id === 'string' && typeof d.secret === 'string' ? d : null;
    } catch (_) { return null; }
  }
  function setDevice(d) { if (d) set('device', JSON.stringify(d)); else remove('device'); }
  // 通知・週報の呼び出しに使える鍵があるか
  function ready() { return Boolean(device()); }
  // 週報を作ってよいか：週報の権限がある端末で、送るものに同意したあと（D-171 ⑤）。
  // 送るものを増やしたら CONSENT を上げる。前の内容に同意した端末（true・2）にも、もう一度確認する（D-240・D-260）
  const CONSENT = 3;
  function weekly() {
    const d = device();
    if (!d || !d.weekly) return 'none';
    return d.consent === CONSENT ? 'ok' : 'consent';
  }
  function consentWeekly() { const d = device(); if (d) setDevice({ ...d, consent: CONSENT }); }

  function authHeader() {
    const d = device();
    if (!d) throw new Error('この端末は送信サーバーに登録されていません。招待コードで登録してください');
    return 'Bearer ' + d.id + '.' + d.secret;
  }

  async function api(path, options = {}) {
    const base = options.base || workerUrl();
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
      if (options.auth !== false && res.status === 401 && data.code === 'unknown_device') {
        setDevice(null);
        window.dispatchEvent(new Event('pushdevicelost'));
      }
      throw err;
    }
    return data;
  }

  // ---------- 登録・鍵の作り直し・解除 ----------
  function randomKey(bytes) {
    const b = crypto.getRandomValues(new Uint8Array(bytes));
    return btoa(String.fromCharCode(...b)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }
  // 送信サーバーか端末が変わった：声掛け・タイマーの予約を新しい送信サーバーに入れ直す（notify.js・timer.js が聞く）
  function announce() { window.dispatchEvent(new Event('pushserverchange')); }

  // 招待コードで登録する
  async function register(invite) {
    const base = V2_URL;
    const code = String(invite || '').trim();
    if (!code) throw new Error('招待コードを入力してください');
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
  return { workerUrl, api, device, ready, weekly, consentWeekly, register, refresh, rotate, unregister, announce, V2_URL };
})();
