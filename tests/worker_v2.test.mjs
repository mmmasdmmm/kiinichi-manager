// 送信サーバー v2（worker/worker_v2.js。複数人で使う版。D-171・D-173）の検証。
// D1 は node:sqlite の偽物で、実際に SQL を動かす。プッシュサービスと Claude には送らず、送った中身を受け取って確かめる。
// 実行: node --test tests/worker_v2.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { DatabaseSync } from 'node:sqlite';
import worker, { _internal } from '../worker/worker_v2.js';

const { b64url, unb64url, hkdf, concat, FALLBACK } = _internal;
const enc = new TextEncoder();
const dec = new TextDecoder();
const ORIGIN = 'https://mmmasdmmm.github.io';
const APP = ORIGIN + '/kiinichi-manager/app/index.html';
const ADMIN = 'admin-token-very-long-0123456789';

function makeD1() {
  const db = new DatabaseSync(':memory:');
  const stmt = (sql, args = []) => ({
    bind: (...a) => stmt(sql, a),
    async all() { return { results: db.prepare(sql).all(...args) }; },
    async first() { return db.prepare(sql).get(...args) ?? null; },
    async run() { const r = db.prepare(sql).run(...args); return { success: true, meta: { changes: Number(r.changes) } }; },
  });
  return { db, prepare: (sql) => stmt(sql) };
}

const rand = (n) => b64url(crypto.getRandomValues(new Uint8Array(n)));
const newDevice = () => ({ id: rand(16), secret: rand(32) });
const tokenOf = (d) => `${d.id}.${d.secret}`;

function setup(extra = {}) {
  const env = { DB: makeD1(), ADMIN_TOKEN: ADMIN, ...extra };
  const sent = [];
  globalThis.fetch = async (url, init) => { sent.push({ url, init }); return new Response('', { status: 201 }); };
  const call = async (path, { method = 'GET', token, body } = {}) => {
    const headers = { Origin: ORIGIN };
    if (token) headers.Authorization = 'Bearer ' + token;
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    const res = await worker.fetch(new Request('https://kiinichi-v2.example.workers.dev' + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) }), env);
    const text = await res.text();
    let data; try { data = JSON.parse(text); } catch (_) { data = text; }
    return { status: res.status, data };
  };
  const post = (path, token, body = {}) => call(path, { method: 'POST', token, body });
  // 管理者の端末を登録し、そこから招待コードを作って友人の端末を登録する
  const owner = async () => { const d = newDevice(); assert.equal((await post('/api/register', null, { invite: ADMIN, ...d })).status, 200); return d; };
  const invite = async (by, over = {}) => (await post('/api/admin/invite', by ? tokenOf(by) : ADMIN, over)).data.code;
  const member = async (by, over = {}) => {
    const d = newDevice();
    const r = await post('/api/register', null, { invite: await invite(by, over), ...d });
    assert.equal(r.status, 200, JSON.stringify(r.data));
    return d;
  };
  const rows = (sql, ...a) => env.DB.db.prepare(sql).all(...a);
  return { env, sent, call, post, owner, invite, member, rows };
}

async function makeBrowser(endpoint = 'https://web.push.apple.com/QX' + rand(8)) {
  const pair = await crypto.subtle.generateKey({ name: 'ECDH', namedCurve: 'P-256' }, true, ['deriveBits']);
  const pub = new Uint8Array(await crypto.subtle.exportKey('raw', pair.publicKey));
  const auth = crypto.getRandomValues(new Uint8Array(16));
  return { pair, pub, auth, subscription: { endpoint, keys: { p256dh: b64url(pub), auth: b64url(auth) } } };
}

async function decrypt(browser, body) {
  body = new Uint8Array(body);
  const salt = body.slice(0, 16);
  const idlen = body[20];
  const asPublic = body.slice(21, 21 + idlen);
  const cipher = body.slice(21 + idlen);
  const asKey = await crypto.subtle.importKey('raw', asPublic, { name: 'ECDH', namedCurve: 'P-256' }, false, []);
  const ecdh = new Uint8Array(await crypto.subtle.deriveBits({ name: 'ECDH', public: asKey }, browser.pair.privateKey, 256));
  const ikm = await hkdf(browser.auth, ecdh, concat(enc.encode('WebPush: info\0'), browser.pub, asPublic), 32);
  const cek = await hkdf(salt, ikm, enc.encode('Content-Encoding: aes128gcm\0'), 16);
  const nonce = await hkdf(salt, ikm, enc.encode('Content-Encoding: nonce\0'), 12);
  const key = await crypto.subtle.importKey('raw', cek, 'AES-GCM', false, ['decrypt']);
  const plain = new Uint8Array(await crypto.subtle.decrypt({ name: 'AES-GCM', iv: nonce }, key, cipher));
  return JSON.parse(dec.decode(plain.slice(0, -1)));
}

// VAPID の署名を確かめる（前の tests/worker.test.mjs から移した。D-185）
async function verifyVapid(authHeader, endpoint, vapidPublic) {
  const m = authHeader.match(/^vapid t=([^,]+), k=(.+)$/);
  assert.ok(m, 'vapid t=..., k=... の形式');
  const [h, c, s] = m[1].split('.');
  assert.equal(m[2], vapidPublic);
  const claims = JSON.parse(dec.decode(unb64url(c)));
  assert.equal(claims.aud, new URL(endpoint).origin);
  assert.ok(claims.sub.startsWith('https://') || claims.sub.startsWith('mailto:'));
  assert.ok(claims.exp - Date.now() / 1000 <= 24 * 3600, 'exp は24時間以内');
  const key = await crypto.subtle.importKey('raw', unb64url(vapidPublic), { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify']);
  const ok = await crypto.subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, key, unb64url(s), enc.encode(`${h}.${c}`));
  assert.ok(ok, 'VAPID署名が正しい');
}

const soon = () => Date.now() + 10 * 60 * 1000;

test('招待コード：管理者が作り、1回だけ使える。打ち間違え（小文字・ハイフンなし）は許す', async () => {
  const s = setup();
  const own = await s.owner();
  const code = await s.invite(own);
  assert.match(code, /^[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}$/);
  const a = newDevice();
  const r = await s.post('/api/register', null, { invite: code.toLowerCase().replace(/-/g, ' '), ...a });
  assert.equal(r.status, 200);
  assert.deepEqual(r.data, { ok: true, id: a.id, role: 'member', weekly: false });
  const again = await s.post('/api/register', null, { invite: code, ...newDevice() });
  assert.equal(again.status, 403);
  assert.equal(again.data.code, 'bad_invite');
  // 招待コードそのものは残さない（ハッシュだけ。使ったら消える）
  assert.equal(s.rows('SELECT * FROM invites').length, 0);
  assert.ok(!JSON.stringify(s.rows('SELECT * FROM devices')).includes(a.secret), '端末の鍵はハッシュだけ');
});

test('招待コード：期限切れ・でたらめは登録できない。管理者の鍵は招待コードの代わりになる', async () => {
  const s = setup();
  const code = await s.invite(null); // ADMIN_TOKEN で作る（端末を失くしたときの非常手段）
  s.env.DB.db.prepare('UPDATE invites SET expires_at = ?').run(Date.now() - 1);
  assert.equal((await s.post('/api/register', null, { invite: code, ...newDevice() })).data.code, 'bad_invite');
  assert.equal((await s.post('/api/register', null, { invite: 'AAAA-BBBB-CCCC', ...newDevice() })).data.code, 'bad_invite');
  assert.equal((await s.post('/api/register', null, { ...newDevice() })).status, 400);
  assert.equal((await s.post('/api/register', null, { invite: code, id: 'short', secret: 'x' })).status, 400);
  const own = await s.owner();
  assert.equal((await s.call('/api/status', { token: tokenOf(own) })).data.role, 'owner');
  const dup = await s.post('/api/register', null, { invite: ADMIN, ...own });
  assert.equal(dup.status, 409);
});

test('管理者の鍵（D-179）：前後の空白・引用符、大文字と小文字の違いは許す。中身が違えば断る', async () => {
  const s = setup({ ADMIN_TOKEN: " 'Admin-Token-Very-Long-0123456789'\n" });
  for (const typed of ['admin-token-very-long-0123456789', 'ADMIN-TOKEN-VERY-LONG-0123456789', '\u2018Admin-Token-Very-Long-0123456789\u2019', '  "admin-token-very-long-0123456789"  ']) {
    const r = await s.post('/api/register', null, { invite: typed, ...newDevice() });
    assert.equal(r.status, 200, typed);
    assert.equal(r.data.role, 'owner');
  }
  const bad = await s.post('/api/register', null, { invite: 'admin-token-very-long-012345678', ...newDevice() });
  assert.equal(bad.status, 403);
  assert.equal(bad.data.code, 'bad_admin');
  assert.match(bad.data.error, /管理者用の鍵が一致しません（入力 31 文字・送信サーバー 32 文字/);
  assert.ok(!bad.data.error.includes('admin-token'), '鍵そのものは返さない');
  const wide = await s.post('/api/register', null, { invite: 'admin-token-very-long-0123456789あ', ...newDevice() });
  assert.match(wide.data.error, /全角の文字か見えない文字/);
  // 全角で打った鍵・見えない文字が混じった鍵も通る（D-182）
  assert.equal((await s.post('/api/register', null, { invite: 'ＡＤＭＩＮ－ＴＯＫＥＮ－ＶＥＲＹ－ＬＯＮＧ－０１２３４５６７８９', ...newDevice() })).status, 200);
  assert.equal((await s.post('/api/register', null, { invite: '\u200badmin-token-very-long-0123456789\ufeff', ...newDevice() })).status, 200);
  // 記号ばかりの短い入力も、管理者用の鍵の誤りとして文字数を返す
  assert.equal((await s.post('/api/register', null, { invite: '!!@@##$$%%^^&&', ...newDevice() })).data.code, 'bad_admin');
  // 招待コードの長さ（12文字）なら、今までどおり招待コードの誤り。届いた文字数も返す
  assert.match((await s.post('/api/register', null, { invite: 'ZZZZ-ZZZZ-ZZ', ...newDevice() })).data.error, /入力したのは英数字 10 文字/);
  assert.equal((await s.post('/api/register', null, { invite: 'ZZZZ-ZZZZ-ZZZZ', ...newDevice() })).data.code, 'bad_invite');
  assert.match(await (await worker.fetch(new Request('https://x.workers.dev/'), s.env)).text(), /^kiinichi push worker v2: OK\n版: D-\d+\n管理者用の鍵（ADMIN_TOKEN）: 設定済み$/);
  assert.equal((await s.call('/api/admin/devices', { token: 'ADMIN-TOKEN-VERY-LONG-0123456789' })).status, 200);
  assert.equal(_internal.adminKey(''), '');
  // 鍵が設定されていなければ、空の入力でも管理者にならない
  const none = setup({ ADMIN_TOKEN: '' });
  assert.equal((await none.post('/api/register', null, { invite: "''", ...newDevice() })).status, 403);
  const unset = await none.post('/api/register', null, { invite: 'admin-token-very-long-0123456789', ...newDevice() });
  assert.equal(unset.data.code, 'no_admin');
  assert.match(await (await worker.fetch(new Request('https://x.workers.dev/'), none.env)).text(), /管理者用の鍵（ADMIN_TOKEN）: 未設定$/);
});

test('端末は30台まで。31台目は招待コードがあっても断り、コードは使われずに残る', async () => {
  const s = setup();
  const own = await s.owner();
  const ins = s.env.DB.db.prepare('INSERT INTO devices (id, secret_hash, role, weekly, created_at, seen_at) VALUES (?, ?, ?, 0, ?, ?)');
  for (let i = 1; i < _internal.MAX_DEVICES; i++) ins.run('dev' + String(i).padStart(14, '0'), 'x', 'member', Date.now(), Date.now());
  const code = await s.invite(own);
  const r = await s.post('/api/register', null, { invite: code, ...newDevice() });
  assert.equal(r.status, 403);
  assert.equal(r.data.code, 'full');
  assert.equal(s.rows('SELECT * FROM invites').length, 1);
});

test('認証：鍵なし・違う鍵・知らない端末は 401（理由の code つき）', async () => {
  const s = setup();
  const a = await s.member(await s.owner());
  assert.equal((await s.call('/api/status')).data.code, 'no_auth');
  assert.equal((await s.call('/api/status', { token: `${a.id}.${rand(32)}` })).data.code, 'bad_secret');
  assert.equal((await s.call('/api/status', { token: tokenOf(newDevice()) })).data.code, 'unknown_device');
  assert.equal((await s.call('/api/status', { token: 'garbage' })).status, 401);
  assert.equal((await s.call('/api/status', { token: tokenOf(a) })).status, 200);
});

test('予約は端末ごと：同じキーでも混ざらず、ほかの端末の予約は見えず消せない', async () => {
  const s = setup();
  const own = await s.owner();
  const a = await s.member(own), b = await s.member(own);
  const at = soon();
  assert.equal((await s.post('/api/schedule', tokenOf(a), { key: 'timer', at, url: APP })).status, 200);
  assert.equal((await s.post('/api/schedule', tokenOf(b), { key: 'timer', at: at + 1000, url: APP })).status, 200);
  const r = await s.post('/api/cancel', tokenOf(a), { key: 'timer' });
  assert.equal(r.data.removed, true);
  assert.equal((await s.post('/api/cancel', tokenOf(a), { key: 'timer' })).data.removed, false);
  const sb = (await s.call('/api/status', { token: tokenOf(b) })).data;
  assert.deepEqual(sb.queue, [{ key: 'timer', at: at + 1000 }]);
  assert.deepEqual((await s.call('/api/status', { token: tokenOf(a) })).data.queue, []);
});

test('予約に本文・題名は残さない。開く URL はアプリの場所とキーだけに作り直す。外のサイトは付けない', async () => {
  const s = setup();
  const a = await s.member(await s.owner());
  await s.post('/api/schedule', tokenOf(a), { key: 'ev:abc', at: soon(), title: '歯医者', body: '歯医者の予約だ', url: APP + '?source=webpush&k=ev:abc&title=歯医者' });
  await s.post('/api/schedule', tokenOf(a), { key: 'meal', at: soon(), url: 'https://evil.example.com/x' });
  const all = JSON.stringify(s.rows('SELECT * FROM queue'));
  assert.ok(!all.includes('歯医者'));
  const q = s.rows('SELECT key, url FROM queue ORDER BY key');
  assert.deepEqual(q.map((x) => ({ ...x })), [{ key: 'ev:abc', url: APP + '?source=webpush&k=ev%3Aabc' }, { key: 'meal', url: null }]);
});

test('予約の入力の誤り・3日より先・1端末50件の上限（同じキーの置き換えは数えない）', async () => {
  const s = setup();
  const own = await s.owner();
  const a = await s.member(own);
  const t = tokenOf(a);
  assert.equal((await s.post('/api/schedule', t, { key: 'bad key!', at: soon() })).status, 400);
  assert.equal((await s.post('/api/schedule', t, { key: 'x', at: Date.now() - 1 })).status, 400);
  assert.equal((await s.post('/api/schedule', t, { key: 'x', at: Date.now() + 4 * 24 * 3600 * 1000 })).status, 400);
  for (let i = 0; i < 50; i++) assert.equal((await s.post('/api/schedule', t, { key: 'k' + i, at: soon() })).status, 200);
  assert.equal((await s.post('/api/schedule', t, { key: 'k50', at: soon() })).status, 429);
  assert.equal((await s.post('/api/schedule', t, { key: 'k3', at: soon() + 5 })).status, 200);
  // ほかの端末の上限とは別
  const b = await s.member(own);
  assert.equal((await s.post('/api/schedule', tokenOf(b), { key: 'k0', at: soon() })).status, 200);
});

test('Cron：時刻が来た予約を、その端末の購読にだけ送る。本文は固定の一言、開く先はキーだけ', async () => {
  const s = setup();
  const own = await s.owner();
  const a = await s.member(own), b = await s.member(own);
  const ba = await makeBrowser(), bb = await makeBrowser();
  assert.equal((await s.post('/api/subscribe', tokenOf(a), ba.subscription)).status, 200);
  assert.equal((await s.post('/api/subscribe', tokenOf(b), bb.subscription)).status, 200);
  const now = Date.now();
  await s.post('/api/schedule', tokenOf(a), { key: 'meal_check:2026-12-18', at: now + 1000, url: APP });
  await s.post('/api/schedule', tokenOf(b), { key: 'timer', at: now + 3600 * 1000, url: APP });
  const r = await _internal.runDue(s.env, now + 2000);
  assert.equal(r.sent, 1);
  assert.equal(s.sent.length, 1);
  assert.equal(s.sent[0].url, ba.subscription.endpoint);
  assert.match(s.sent[0].init.headers.Authorization, /^vapid t=.+, k=/);
  await verifyVapid(s.sent[0].init.headers.Authorization, ba.subscription.endpoint, (await s.call('/api/vapid-public-key')).data.publicKey);
  const msg = await decrypt(ba, s.sent[0].init.body);
  assert.equal(msg.title, 'いちにちキィニチ');
  assert.ok(FALLBACK.includes(msg.body));
  assert.equal(msg.url, APP + '?source=webpush&k=meal_check%3A2026-12-18');
  assert.equal(msg.tag, 'meal_check');
  assert.equal(s.rows('SELECT * FROM queue').length, 1, 'b の予約は残る');
  const log = s.rows('SELECT device_id, key, result FROM sendlog');
  assert.deepEqual(log.map((x) => ({ ...x })), [{ device_id: a.id, key: 'meal_check:2026-12-18', result: 'sent' }]);
  // 状態は自分の分だけ
  assert.equal((await s.call('/api/status', { token: tokenOf(b) })).data.recent.length, 0);
  assert.equal((await s.call('/api/status', { token: tokenOf(a) })).data.recent.length, 1);
});

test('Cron：410 ならその端末の購読だけ消す。一時的な失敗はやり直す。購読なしは捨てる', async () => {
  const s = setup();
  const own = await s.owner();
  const a = await s.member(own), b = await s.member(own), c = await s.member(own);
  const ba = await makeBrowser('https://web.push.apple.com/AAA'), bb = await makeBrowser('https://web.push.apple.com/BBB');
  await s.post('/api/subscribe', tokenOf(a), ba.subscription);
  await s.post('/api/subscribe', tokenOf(b), bb.subscription);
  globalThis.fetch = async (url) => new Response('', { status: url.endsWith('AAA') ? 410 : 503 });
  const now = Date.now();
  for (const d of [a, b, c]) await s.post('/api/schedule', tokenOf(d), { key: 'x', at: now + 1000 });
  await _internal.runDue(s.env, now + 2000);
  assert.equal((await s.call('/api/status', { token: tokenOf(a) })).data.subscribed, false);
  assert.equal((await s.call('/api/status', { token: tokenOf(b) })).data.subscribed, true);
  const left = s.rows('SELECT device_id FROM queue').map((x) => x.device_id);
  assert.deepEqual(left, [b.id], '503 の b だけやり直しに残る');
  const results = Object.fromEntries(s.rows('SELECT device_id, result FROM sendlog').map((x) => [x.device_id, x.result]));
  assert.match(results[a.id], /^dropped/);
  assert.match(results[b.id], /^retry/);
  assert.match(results[c.id], /^dropped: 購読がありません/);
});

test('Cron：1回に送るのは20件まで。残りは次の回に送る。scheduled ハンドラも動く', async () => {
  const s = setup();
  const a = await s.member(await s.owner());
  await s.post('/api/subscribe', tokenOf(a), (await makeBrowser()).subscription);
  const now = Date.now();
  for (let i = 0; i < 25; i++) await s.post('/api/schedule', tokenOf(a), { key: 'k' + i, at: now + 1000 });
  assert.equal((await _internal.runDue(s.env, now + 2000)).sent, 20);
  let waited;
  worker.scheduled({}, s.env, { waitUntil: (p) => { waited = p; } });
  await waited;
  assert.equal(s.sent.length, 25);
});

test('購読の宛先は通知サービスだけ。同じ宛先を別の端末 ID が登録したら、前の ID からは外す', async () => {
  const s = setup();
  const own = await s.owner();
  const a = await s.member(own), b = await s.member(own);
  assert.equal((await s.post('/api/subscribe', tokenOf(a), { endpoint: 'https://evil.example.com/x', keys: { p256dh: 'a', auth: 'b' } })).status, 400);
  assert.equal((await s.post('/api/subscribe', tokenOf(a), { endpoint: 'https://web.push.apple.com/x' })).status, 400);
  const br = await makeBrowser();
  await s.post('/api/subscribe', tokenOf(a), br.subscription);
  await s.post('/api/subscribe', tokenOf(b), br.subscription);
  assert.equal((await s.call('/api/status', { token: tokenOf(a) })).data.subscribed, false);
  assert.equal((await s.call('/api/status', { token: tokenOf(b) })).data.subscribed, true);
});

test('鍵の再発行：前の鍵は使えなくなり、新しい鍵で使える', async () => {
  const s = setup();
  const a = await s.member(await s.owner());
  const fresh = rand(32);
  assert.equal((await s.post('/api/rotate', tokenOf(a), { secret: 'short' })).status, 400);
  assert.equal((await s.post('/api/rotate', tokenOf(a), { secret: fresh })).status, 200);
  assert.equal((await s.call('/api/status', { token: tokenOf(a) })).data.code, 'bad_secret');
  assert.equal((await s.call('/api/status', { token: `${a.id}.${fresh}` })).status, 200);
});

test('解除：端末・購読・予約・送った記録を消す。以後は 401（unknown_device）', async () => {
  const s = setup();
  const own = await s.owner();
  const a = await s.member(own), b = await s.member(own);
  await s.post('/api/subscribe', tokenOf(a), (await makeBrowser()).subscription);
  await s.post('/api/schedule', tokenOf(a), { key: 'x', at: soon() });
  await s.post('/api/schedule', tokenOf(b), { key: 'x', at: soon() });
  assert.equal((await s.post('/api/unregister', tokenOf(a))).data.removed, true);
  assert.equal((await s.call('/api/status', { token: tokenOf(a) })).data.code, 'unknown_device');
  assert.equal(s.rows('SELECT * FROM devices WHERE id = ?', a.id).length, 0);
  assert.deepEqual(s.rows('SELECT device_id FROM queue').map((x) => x.device_id), [b.id]);
});

test('管理者の窓口：owner だけ。端末の一覧・週報の権限の付け外し・端末の削除', async () => {
  const s = setup();
  const own = await s.owner();
  const a = await s.member(own, { note: 'Aさん' });
  assert.equal((await s.post('/api/admin/invite', tokenOf(a))).status, 403);
  assert.equal((await s.call('/api/admin/devices', { token: tokenOf(a) })).status, 403);
  const list = (await s.call('/api/admin/devices', { token: tokenOf(own) })).data;
  assert.equal(list.devices.length, 2);
  const ra = list.devices.find((d) => d.id === a.id);
  assert.deepEqual({ role: ra.role, weekly: ra.weekly, note: ra.note, subscribed: ra.subscribed, self: ra.self }, { role: 'member', weekly: false, note: 'Aさん', subscribed: false, self: false });
  assert.equal(list.devices.find((d) => d.id === own.id).self, true);
  assert.ok(!('secret_hash' in ra) && !('endpoint' in ra), '一覧に鍵のハッシュや宛先は出さない');
  await s.post('/api/admin/device', tokenOf(own), { id: a.id, action: 'weekly', weekly: true });
  assert.equal((await s.call('/api/status', { token: tokenOf(a) })).data.weekly, true);
  // 管理者の鍵（ADMIN_TOKEN）は管理者の窓口だけ
  assert.equal((await s.call('/api/admin/devices', { token: ADMIN })).status, 200);
  assert.equal((await s.call('/api/status', { token: ADMIN })).status, 400);
  assert.equal((await s.post('/api/admin/device', ADMIN, { id: a.id, action: 'remove' })).data.removed, true);
  assert.equal((await s.call('/api/status', { token: tokenOf(a) })).data.code, 'unknown_device');
});

test('送信の記録（D-177）：予約の時刻との差・結果の数・Cron の経過時間を管理者だけが見られる。前の形の表にも列を足す', async () => {
  const s = setup();
  const own = await s.owner();
  const a = await s.member(own), b = await s.member(own);
  await s.post('/api/subscribe', tokenOf(a), (await makeBrowser()).subscription);
  const empty = (await s.call('/api/admin/stats', { token: tokenOf(own) })).data;
  assert.equal(empty.count, 0);
  assert.equal(empty.lagSec.median, null);
  assert.equal(empty.cron, null);
  const now = Date.now();
  await s.post('/api/schedule', tokenOf(a), { key: 'x1', at: now + 1000 });
  await s.post('/api/schedule', tokenOf(a), { key: 'x2', at: now + 26000 });
  await s.post('/api/schedule', tokenOf(b), { key: 'x3', at: now + 1000 }); // 購読なし → 送信不可
  await s.post('/api/schedule', tokenOf(a), { key: 'later', at: now + 3600 * 1000 });
  await _internal.runDue(s.env, now + 6000); // x1 は 5 秒遅れ、x2 は 20 秒早く送る
  const st = (await s.call('/api/admin/stats', { token: tokenOf(own) })).data;
  assert.equal(st.count, 3);
  assert.equal(st.sent, 2);
  assert.equal(st.dropped, 1);
  assert.equal(st.retry, 0);
  assert.equal(st.lagSec.max, 5, '5秒前の予約は +5 秒');
  assert.equal(st.lagSec.min, -20, '30秒前から送るので、20秒先の予約は -20 秒');
  assert.equal(st.queued, 1);
  assert.equal(st.earlySec, 30);
  assert.equal(st.cron.last.n, 3);
  assert.ok(st.cron.last.ms >= 0 && st.cron.max.ms >= st.cron.last.ms);
  // 送るものがない回は記録を変えない
  await _internal.runDue(s.env, now + 66000);
  assert.deepEqual((await s.call('/api/admin/stats', { token: tokenOf(own) })).data.cron, st.cron);
  // 友人の端末からは見えない。管理者の鍵では見られる
  assert.equal((await s.call('/api/admin/stats', { token: tokenOf(a) })).status, 403);
  assert.equal((await s.call('/api/admin/stats', { token: ADMIN })).status, 200);
  // 前の形（due なし）の sendlog にも列を足して動く
  const env = { DB: makeD1(), ADMIN_TOKEN: ADMIN };
  env.DB.db.exec('CREATE TABLE sendlog (n INTEGER PRIMARY KEY AUTOINCREMENT, at INTEGER NOT NULL, device_id TEXT, key TEXT, status INTEGER, result TEXT)');
  await _internal.runDue(env, now);
  assert.ok(env.DB.db.prepare('PRAGMA table_info(sendlog)').all().some((c) => c.name === 'due'));
});

// ---------- 週報 ----------
const V2_OK = { headline: '案内文の下書きは木曜に仕上がって、上司も通した。', items: [{ text: '水曜は問い合わせで下書きが止まったが、木曜にはFAQの案にしている。', days: ['水', '木'] }, { text: '疲れたと書いた日はない。', days: ['月', '火'] }], next: { text: '月曜の朝のうちに、FAQを見てもらう相手を決めるといい。', days: ['日'] }, aside: null, safety: false, consult: false, medical: false };
const INPUT = '<week start="2027-01-11" />\n<days>月曜：ひみつの日記の中身</days>';
const wk = (over = {}) => ({ v: 'weekly-v2', week: '2027-01-11', tone: 'client', level: 'normal', input: INPUT, days: ['月', '火', '水', '木', '金', '日'], ...over });
function claude(s, text = JSON.stringify(V2_OK)) {
  const calls = [];
  globalThis.fetch = async (url, init) => {
    calls.push({ url, body: JSON.parse(init.body), headers: init.headers });
    return new Response(JSON.stringify({ model: 'claude-opus-5-5', stop_reason: 'end_turn', content: [{ type: 'text', text }] }), { status: 200 });
  };
  return calls;
}

test('週報：権限のある端末だけ。結果も入力も送信サーバーに残さない', async () => {
  const s = setup({ ANTHROPIC_API_KEY: 'sk-test' });
  const own = await s.owner();
  const a = await s.member(own), w = await s.member(own, { weekly: true });
  const calls = claude(s);
  const no = await s.post('/api/weekly', tokenOf(a), wk());
  assert.equal(no.status, 403);
  assert.equal(no.data.code, 'no_weekly');
  const r = await s.post('/api/weekly', tokenOf(w), wk());
  assert.equal(r.status, 200);
  assert.deepEqual(r.data.parts, V2_OK);
  assert.equal(r.data.cached, false);
  assert.equal(r.data.used, 1);
  assert.equal(r.data.limit, 5);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, 'https://api.anthropic.com/v1/messages');
  assert.equal(calls[0].headers['x-api-key'], 'sk-test');
  assert.equal(calls[0].body.messages[0].content, INPUT);
  // D1 のどの表にも、入力・結果の文が無い
  const dump = JSON.stringify(s.rows("SELECT name FROM sqlite_master WHERE type = 'table'").map((t) => s.rows(`SELECT * FROM ${t.name}`)));
  assert.ok(!dump.includes('ひみつ') && !dump.includes('案内文'));
  // 同じ週をもう一度呼ぶと、また数える（控えはアプリの db.weekly）
  await s.post('/api/weekly', tokenOf(w), wk());
  assert.equal(calls.length, 2);
  // 古い形（v なし）は受け付けない
  assert.equal((await s.post('/api/weekly', tokenOf(w), { week: '2027-01-11', text: 'x' })).status, 400);
});

test('週報：「今週の話題」がある週は、items の1つ目がその話題でなければ書き直させる。それでもなければ、書けなかったことにする（D-244）', async () => {
  const s = setup({ ANTHROPIC_API_KEY: 'sk-test' });
  const own = await s.owner();
  const w = await s.member(own, { weekly: true }), w2 = await s.member(own, { weekly: true });
  const replies = [];
  const calls = [];
  globalThis.fetch = async (url, init) => {
    calls.push(JSON.parse(init.body));
    return new Response(JSON.stringify({ stop_reason: 'end_turn', content: [{ type: 'text', text: JSON.stringify(replies.shift()) }] }), { status: 200 });
  };
  const about = (x) => ({ ...V2_OK, items: [{ text: '発表は通した。', days: [], topic: true, ...x }, ...V2_OK.items.slice(0, 2)] });
  replies.push(V2_OK, about());
  const ok = await s.post('/api/weekly', tokenOf(w), wk({ topic: true }));
  assert.equal(ok.status, 200);
  assert.deepEqual(ok.data.parts.items, [{ text: '発表は通した。', days: [], topic: true }, ...V2_OK.items.slice(0, 2)]); // 関係する日の記録がなくても受け取る
  assert.equal(calls.length, 2);
  assert.match(calls[1].messages[2].content, /1つ目が <topic> の話題になっていない/);
  // 話題の項目が決まりに合わずに消えるときも、だまって落とさずに書き直させる
  replies.push(about({ text: 'あ'.repeat(91) }), about({ text: '引き続き頼む。' }));
  const bad = await s.post('/api/weekly', tokenOf(w), wk({ topic: true }));
  assert.equal(bad.status, 502);
  assert.match(bad.data.error, /1つ目が使えない/);
  // 話題の項目は、記録のない曜日だけを外して受け取る
  replies.push(about({ days: ['土', '木'] }));
  assert.deepEqual((await s.post('/api/weekly', tokenOf(w), wk({ topic: true }))).data.parts.items[0].days, ['木']);
  // 安全を優先する週報（items 0個）は、話題がなくても通す
  replies.push({ headline: '受け取った。信頼できる人か、専門の相談窓口に話してくれ。', items: [], next: null, aside: null, safety: true });
  assert.equal((await s.post('/api/weekly', tokenOf(w), wk({ topic: true }))).data.parts.safety, true);
  // つらい言葉があって「言葉のあや」ではない日がある週（アプリが送る safety・consult）は、ふつうの週報・勧めのない週報で済ませない（D-260）
  const heavy = (x) => ({ headline: '水曜に書いてあったことは、軽く扱わない。', items: [], next: null, aside: null, safety: true, consult: false, medical: false, ...x });
  replies.push(V2_OK, heavy());
  assert.deepEqual((await s.post('/api/weekly', tokenOf(w2), wk({ safety: true }))).data.parts, heavy());
  assert.match(calls.at(-1).messages[2].content, /safety が true でない/);
  replies.push(heavy(), heavy({ headline: '軽く扱わない。相談窓口に話してくれ。', consult: true }));
  assert.equal((await s.post('/api/weekly', tokenOf(w2), wk({ safety: true, consult: true }))).data.parts.consult, true);
  assert.match(calls.at(-1).messages[2].content, /相談を勧める一文を足す/);
  // 書いていない週と、前のアプリ（know を送る）は、話題を求めない
  replies.push(V2_OK, V2_OK);
  assert.deepEqual((await s.post('/api/weekly', tokenOf(w2), wk())).data.parts, V2_OK);
  assert.deepEqual((await s.post('/api/weekly', tokenOf(w2), wk({ know: 2 }))).data.parts, V2_OK);
});

test('週報の指示文：資料（weekly_report_prompt.md）と同じ。セリフの手本は、利用者が決めたセリフ集にあるものだけ（D-240）', async () => {
  const s = setup({ ANTHROPIC_API_KEY: 'sk-test' });
  const w = await s.member(await s.owner(), { weekly: true });
  const calls = claude(s);
  const doc = readFileSync(new URL('../docs/research/2026-12-05_weekly_report/weekly_report_prompt.md', import.meta.url), 'utf8');
  const lines = readFileSync(new URL('../app/data/dialogue.json', import.meta.url), 'utf8');
  for (const tone of ['client', 'friend', 'sweet']) {
    await s.post('/api/weekly', tokenOf(w), wk({ tone }));
    const system = calls.at(-1).body.system;
    const at = system.indexOf('<mode name=');
    for (const part of [system.slice(0, at).trim(), system.slice(at)]) assert.ok(doc.includes(part), tone);
    const samples = system.split('<lines>\n')[1].split('\n</lines>')[0].split('\n');
    assert.equal(samples.length, 5);
    for (const line of samples) assert.ok(lines.includes(`"${line}"`) || lines.includes(`"${line} ／ アハウ：`), line); // アハウの割り込みは除いて写す
  }
});

test('週報：Claude の鍵（D-186）。貼り付けで入った空白・改行・引用符は除く。鍵が通らなければ分かる文で断り、回数も書き直しの印も戻す', async () => {
  assert.equal(_internal.claudeKey({ ANTHROPIC_API_KEY: ' "sk-ant-abc_DEF-1"\n' }), 'sk-ant-abc_DEF-1');
  assert.equal(_internal.claudeKey({ ANTHROPIC_API_KEY: 'ｓｋ-ant-x\u200B' }), 'sk-ant-x');
  assert.equal(_internal.claudeKey({ ANTHROPIC_API_KEY: '  \n' }), '');
  const blank = setup({ ANTHROPIC_API_KEY: ' \n ' });
  const o = await blank.owner();
  const wb = await blank.member(o, { weekly: true });
  assert.equal((await blank.post('/api/weekly', tokenOf(wb), wk())).status, 503);
  const s = setup({ ANTHROPIC_API_KEY: ' sk-test\n' });
  const own = await s.owner();
  const w = await s.member(own, { weekly: true });
  const calls = claude(s);
  assert.equal((await s.post('/api/weekly', tokenOf(w), wk())).status, 200);
  assert.equal(calls[0].headers['x-api-key'], 'sk-test');
  globalThis.fetch = async () => new Response(JSON.stringify({ type: 'error', error: { type: 'authentication_error', message: 'invalid x-api-key' } }), { status: 401 });
  for (const over of [{}, { redo: true }]) {
    const r = await s.post('/api/weekly', tokenOf(w), wk(over));
    assert.equal(r.status, 503);
    assert.equal(r.data.code, 'bad_key');
    assert.match(r.data.error, /ANTHROPIC_API_KEY を入れ直す/);
    assert.doesNotMatch(r.data.error, /x-api-key/);
  }
  assert.deepEqual(s.rows('SELECT n, r FROM usage').map((x) => ({ ...x })), [{ n: 1, r: 0 }]);
  assert.equal(s.rows('SELECT * FROM weekly_redo').length, 0);
  // ほかの失敗（Claude 側の不調など）は、今までどおり数える
  globalThis.fetch = async () => new Response(JSON.stringify({ type: 'error', error: { type: 'overloaded_error', message: 'Overloaded' } }), { status: 529 });
  const busy = await s.post('/api/weekly', tokenOf(w), wk());
  assert.equal(busy.status, 502);
  assert.match(busy.data.error, /Overloaded/);
  assert.equal(s.rows('SELECT n FROM usage')[0].n, 2);
});

test('週報の回数：1端末は月5回（owner は10回）。書き直しは1週1回で端末の回数に数えない。全員の月の上限', async () => {
  const s = setup({ ANTHROPIC_API_KEY: 'sk-test', WEEKLY_MONTHLY_TOTAL: '8' });
  const own = await s.owner();
  const w = await s.member(own, { weekly: true });
  claude(s);
  for (let i = 0; i < 5; i++) assert.equal((await s.post('/api/weekly', tokenOf(w), wk())).status, 200);
  const over = await s.post('/api/weekly', tokenOf(w), wk());
  assert.equal(over.status, 429);
  assert.equal(over.data.code, 'limit');
  assert.equal((await s.post('/api/weekly', tokenOf(w), wk({ redo: true, tone: 'sweet' }))).status, 200);
  assert.equal((await s.post('/api/weekly', tokenOf(w), wk({ redo: true, tone: 'friend' }))).status, 409);
  // owner は自分の分があっても、全員の上限（8）を超えては使えない
  assert.equal((await s.post('/api/weekly', tokenOf(own), wk())).status, 200);
  assert.equal((await s.post('/api/weekly', tokenOf(own), wk())).status, 200);
  const total = await s.post('/api/weekly', tokenOf(own), wk());
  assert.equal(total.status, 429);
  assert.equal(total.data.code, 'total_limit');
});

test('週報：鍵がない・入力の誤りは呼ばずに断る（回数も数えない）', async () => {
  const s = setup();
  const w = await s.member(await s.owner(), { weekly: true });
  const calls = claude(s);
  assert.equal((await s.post('/api/weekly', tokenOf(w), wk())).status, 503);
  s.env.ANTHROPIC_API_KEY = 'sk-test';
  assert.equal((await s.post('/api/weekly', tokenOf(w), wk({ week: 'x' }))).status, 400);
  assert.equal((await s.post('/api/weekly', tokenOf(w), wk({ level: undefined }))).status, 400);
  assert.equal((await s.post('/api/weekly', tokenOf(w), wk({ input: '' }))).status, 400);
  assert.equal(calls.length, 0);
  assert.equal(s.rows('SELECT * FROM usage').length, 0);
});

test('掃除：60日使われていない端末（予約ごと）と期限切れの招待を消す。1時間に1回だけ', async () => {
  const s = setup();
  const own = await s.owner();
  const a = await s.member(own), b = await s.member(own);
  await s.post('/api/schedule', tokenOf(a), { key: 'x', at: soon() });
  await s.invite(own);
  const now = Date.now();
  s.env.DB.db.prepare('UPDATE devices SET seen_at = ? WHERE id = ?').run(now - 61 * 24 * 3600 * 1000, a.id);
  s.env.DB.db.prepare('UPDATE invites SET expires_at = ?').run(now - 1);
  assert.equal(await _internal.cleanup(s.env, now), true);
  assert.equal(await _internal.cleanup(s.env, now + 1000), false);
  assert.deepEqual(s.rows('SELECT id FROM devices ORDER BY id').map((x) => x.id).sort(), [own.id, b.id].sort());
  assert.equal(s.rows('SELECT * FROM queue').length, 0);
  assert.equal(s.rows('SELECT * FROM invites').length, 0);
  // 使っている端末は、使うたびに seen_at が進む（1時間に1回だけ書く）
  s.env.DB.db.prepare('UPDATE devices SET seen_at = ? WHERE id = ?').run(now - 2 * 3600 * 1000, b.id);
  await s.call('/api/status', { token: tokenOf(b) });
  assert.ok(s.rows('SELECT seen_at FROM devices WHERE id = ?', b.id)[0].seen_at >= now);
});

test('VAPID の鍵は D1 に一度だけ作り、同じ値を返す。CORS と D1 なしの案内', async () => {
  const s = setup();
  const k1 = (await s.call('/api/vapid-public-key')).data;
  const k2 = (await s.call('/api/vapid-public-key')).data;
  assert.equal(k1.publicKey, k2.publicKey);
  assert.equal(k1.v, 2);
  assert.equal(s.rows("SELECT * FROM meta WHERE k = 'vapid'").length, 1);
  const pre = await worker.fetch(new Request('https://x.example/api/status', { method: 'OPTIONS', headers: { Origin: ORIGIN } }), s.env);
  assert.equal(pre.status, 204);
  assert.equal(pre.headers.get('Access-Control-Allow-Origin'), ORIGIN);
  const none = await worker.fetch(new Request('https://x.example/'), {});
  assert.equal(none.status, 500);
  assert.match((await none.json()).error, /DB/);
});

test('通知の固定の一言は、アプリ（app/notice.js）と同じ', () => {
  const notice = readFileSync(new URL('../app/notice.js', import.meta.url), 'utf8');
  for (const line of FALLBACK) assert.ok(notice.includes(`'${line}'`), line);
});

// 前の tests/worker.test.mjs から移した（D-185）
test('週報 v2 の確かめ（prompt §5）：言い回し・根拠の曜日・長さ・数・問いかけ・「……」・安全', () => {
  const { checkWeekly } = _internal;
  const item = (text, days = ['月']) => ({ text, days });
  const base = (over) => ({ ...V2_OK, ...over });
  // 依頼人の禁止（進捗・お前・文末のしろ）は項目ごと落とす。引用の中は見ない。「〜するな」は落とさない
  let r = checkWeekly(base({ items: [item('進捗はよい。'), item('お前はよくやった。'), item('早く寝ろ。休みしろ。')] }));
  assert.equal(r.ok, true);
  assert.deepEqual(r.parts.items, []);
  r = checkWeekly(base({ items: [item('「ストレスがたまる」と書いていた。'), item('夜更かしはするな。')] }));
  assert.equal(r.parts.items.length, 2);
  r = checkWeekly(base({ items: [item('お前の週だ。'), item('遊びも抜かりないな。')] }), { tone: 'friend' });
  assert.equal(r.parts.items.length, 2); // 友人は「お前」でよい
  // 記録のない曜日・空の曜日の項目は落とす
  r = checkWeekly(base({ items: [item('土曜は休んだ。', ['土']), item('月曜は早く寝た。', []), item('火曜はよく寝た。', ['火'])] }), { days: ['月', '火'] });
  assert.deepEqual(r.parts.items.map((x) => x.text), ['火曜はよく寝た。']);
  // 問いかけ・記号で始まる・長すぎる項目を落とす。改行は取り除く
  r = checkWeekly(base({ items: [item('何をしていた？'), item('・水曜は進んだ。'), item('水曜は\n進んだ。')] }));
  assert.deepEqual(r.parts.items.map((x) => x.text), ['水曜は進んだ。']);
  assert.deepEqual(checkWeekly(base({ items: [item('あ'.repeat(91)), item('い'.repeat(90))] })).parts.items.map((x) => x.text.length), [90]);
  // 受け取る上限（D-242）：指示文で頼む長さ（1項目65字まで）を少し超えても、項目は消えない。ひとこと90字・全体450字を超えたら書き直し
  r = checkWeekly(base({ headline: 'う'.repeat(90), items: [item('あ'.repeat(90)), item('い'.repeat(90)), item('え'.repeat(90))], next: { text: 'お'.repeat(90), days: ['日'] } }));
  assert.deepEqual([r.ok, r.parts.items.length, r.parts.next.text.length], [true, 3, 90]); // 合わせて450字
  assert.match(checkWeekly(base({ headline: 'う'.repeat(91) })).retry, /headline が90字/);
  assert.match(checkWeekly(base({ headline: 'う'.repeat(90), items: [item('あ'.repeat(90)), item('い'.repeat(90)), item('え'.repeat(90))], next: { text: 'お'.repeat(90), days: ['日'] }, aside: 'か' })).retry, /全体が450字/);
  // アプリの確かめも同じ上限（違うと、送信サーバーが通した項目をアプリが消す）
  const limits = (file, name) => Object.fromEntries([...readFileSync(new URL(file, import.meta.url), 'utf8').match(new RegExp(`const ${name} = \\{([^}]*)\\}`))[1].matchAll(/(headline|item|next|aside): (\d+)/g)].map((m) => [m[1], m[2]]));
  assert.deepEqual(limits('../app/weekly.js', 'LIMIT'), limits('../worker/worker_v2.js', 'WEEKLY_LIMIT'));
  // ひとことが崩れていたら書き直し（retry）
  assert.equal(checkWeekly(base({ headline: 'いい週だった？' })).ok, false);
  assert.match(checkWeekly(base({ headline: '充実した一週間だった。' })).retry, /充実した一週間/);
  assert.equal(checkWeekly(base({ items: [item('一つだけ。')] })).ok, false); // 通常版で1個
  assert.equal(checkWeekly(null).retry, 'JSON として読めない');
  assert.equal(checkWeekly({ headline: 'x', items: 'a' }).ok, false);
  // 短い版：項目は1つまで、添えは出さない、全体160字まで
  r = checkWeekly(base({ aside: '本音だ。' }), { level: 'short' });
  assert.equal(r.parts.items.length, 1);
  assert.equal(r.parts.aside, null);
  assert.equal(checkWeekly(base({ items: [item('あ'.repeat(60)), item('い'.repeat(60))], headline: 'う'.repeat(60), next: { text: 'え'.repeat(50), days: ['日'] } }), { level: 'short' }).ok, false);
  // 「……」は全体で1回まで（2回目以降を含む項目を落とす）
  r = checkWeekly(base({ headline: '……下書きは通った。', items: [item('水曜は……止まった。'), item('木曜に仕上げた。')] }));
  assert.deepEqual(r.parts.items.map((x) => x.text), ['木曜に仕上げた。']);
  // 添え：前の週に添えがあった（asideAllowed: false）・50字を超えたら出さない
  assert.equal(checkWeekly(base({ aside: '本音だ。' }), { asideAllowed: false }).parts.aside, null);
  assert.equal(checkWeekly(base({ aside: 'あ'.repeat(51) })).parts.aside, null);
  assert.equal(checkWeekly(base({ aside: '本音だ。' })).parts.aside, '本音だ。');
  // つらい言葉がある週（D-260）：来週へ・添えは出さない。ほかの出来事は2つまで。短い版の長さでは切らない
  const three = { items: [item('水曜は進んだ。'), item('木曜は休んだ。'), item('金曜に出した。')], safety: true, aside: '本音だ。' };
  for (const level of ['normal', 'short']) {
    r = checkWeekly(base(three), { level });
    assert.deepEqual([r.parts.safety, r.parts.next, r.parts.aside, r.parts.items.length], [true, null, null, 2], level);
    assert.equal(checkWeekly(base({ headline: 'う'.repeat(80), items: [item('あ'.repeat(60)), item('い'.repeat(60))], next: null, safety: true }), { level }).ok, true);
  }
  assert.equal(checkWeekly(base({ safety: true, items: [] })).ok, true);
  // 日報に書いてあったつらい言葉は、引用でも書かせない（D-260）。ふつうの週の引用は今までどおり
  assert.match(checkWeekly(base({ headline: '火曜に「消えたい」と書いてあった。', safety: true })).retry, /引用/);
  assert.match(checkWeekly(base({ headline: '火曜の「いないほうがいい」は受け取った。', safety: true })).retry, /引用/);
  assert.equal(checkWeekly(base({ headline: '火曜に書いてあったことは、軽く扱わない。', safety: true })).ok, true);
  assert.deepEqual(checkWeekly(base({ headline: '金曜は「ひと安心」だったな。', items: [item('火曜は消えたいと書いてあった。'), item('木曜は休んだ。')] })).parts.items.map((x) => x.text), ['木曜は休んだ。']);
  r = checkWeekly(base({ consult: true, medical: 'yes' })); // 相談・受診を勧めた印は、true だけを受け取る
  assert.deepEqual([r.parts.consult, r.parts.medical], [true, false]);
  // 「頑張れ」は使わない。「頑張れなかった」は落とさない
  assert.equal(checkWeekly(base({ headline: '来週も頑張れ。' })).ok, false);
  assert.equal(checkWeekly(base({ headline: '水曜は頑張れなかったと書いてあった。' })).ok, true);
});
