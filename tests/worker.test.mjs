// Worker の検証（Node の WebCrypto で実行）。実際のプッシュサービスには送らず、
// 送信内容を受け取り、ブラウザ側の鍵で復号できること・VAPID署名が正しいことを確かめる。
// 実行: node --test tests/
import test from 'node:test';
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import worker, { _internal } from '../worker/worker.js';

// Cloudflare D1 の最小限の偽物（node:sqlite で実際にSQLを実行する）
function makeD1() {
  const db = new DatabaseSync(':memory:');
  const stmt = (sql, args = []) => ({
    bind: (...a) => stmt(sql, a),
    async all() { return { results: db.prepare(sql).all(...args) }; },
    async first() { return db.prepare(sql).get(...args) ?? null; },
    async run() { db.prepare(sql).run(...args); return { success: true }; },
  });
  return { prepare: (sql) => stmt(sql), async batch(list) { return Promise.all(list.map((x) => x.run())); } };
}

const { b64url, unb64url, hkdf, concat } = _internal;
const enc = new TextEncoder();
const dec = new TextDecoder();

function makeKV() {
  const m = new Map();
  return {
    m,
    async get(k, type) { const v = m.get(k); return v === undefined ? null : type === 'json' ? JSON.parse(v) : v; },
    async put(k, v) { m.set(k, v); },
    async delete(k) { m.delete(k); },
  };
}

// ブラウザ（User Agent）役の鍵と購読情報を作る
async function makeBrowser() {
  const pair = await crypto.subtle.generateKey({ name: 'ECDH', namedCurve: 'P-256' }, true, ['deriveBits']);
  const pub = new Uint8Array(await crypto.subtle.exportKey('raw', pair.publicKey));
  const auth = crypto.getRandomValues(new Uint8Array(16));
  return {
    pair, pub, auth,
    subscription: { endpoint: 'https://web.push.apple.com/QXabc123', keys: { p256dh: b64url(pub), auth: b64url(auth) } },
  };
}

// RFC 8291 の復号（ブラウザ側の処理を再現）
async function decrypt(browser, body) {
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
  assert.equal(plain[plain.length - 1], 2, '最終レコードの区切りがある');
  return JSON.parse(dec.decode(plain.slice(0, -1)));
}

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

const ORIGIN = 'https://mmmasdmmm.github.io';
function req(path, { method = 'GET', token, body } = {}) {
  const headers = { Origin: ORIGIN };
  if (token) headers.Authorization = 'Bearer ' + token;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  return new Request('https://kiinichi.example.workers.dev' + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
}

function setup() {
  const env = { PUSH_KV: makeKV(), APP_TOKEN: 'secret-token-123' };
  const pushes = [];
  globalThis.fetch = async (url, init) => {
    pushes.push({ url, init });
    return new Response('', { status: 201 });
  };
  return { env, pushes };
}

test('VAPID公開鍵は初回に自動生成され、以後同じ値', async () => {
  const { env } = setup();
  const r1 = await (await worker.fetch(req('/api/vapid-public-key'), env)).json();
  const r2 = await (await worker.fetch(req('/api/vapid-public-key'), env)).json();
  assert.equal(unb64url(r1.publicKey).length, 65);
  assert.equal(r1.publicKey, r2.publicKey);
});

test('合言葉なし・違う合言葉は401、未設定は500', async () => {
  const { env } = setup();
  assert.equal((await worker.fetch(req('/api/status'), env)).status, 401);
  assert.equal((await worker.fetch(req('/api/status', { token: 'wrong' }), env)).status, 401);
  assert.equal((await worker.fetch(req('/api/status', { token: 'x' }), { PUSH_KV: makeKV() })).status, 500);
});

test('CORS: 許可したサイトからの事前確認に応答する', async () => {
  const { env } = setup();
  const res = await worker.fetch(req('/api/send', { method: 'OPTIONS' }), env);
  assert.equal(res.status, 204);
  assert.equal(res.headers.get('Access-Control-Allow-Origin'), ORIGIN);
  assert.match(res.headers.get('Access-Control-Allow-Headers'), /Authorization/);
});

test('CORS: 引っ越しの間は、カンマで区切った複数のサイトを許す（D-152）', async () => {
  const { env } = setup();
  env.ALLOWED_ORIGIN = 'https://new-org.github.io, https://mmmasdmmm.github.io/';
  const res = await worker.fetch(req('/api/send', { method: 'OPTIONS' }), env);
  assert.equal(res.headers.get('Access-Control-Allow-Origin'), ORIGIN); // 前のサイトも許す
  const other = new Request('https://kiinichi.example.workers.dev/api/send', { method: 'OPTIONS', headers: { Origin: 'https://evil.example' } });
  assert.equal((await worker.fetch(other, env)).headers.get('Access-Control-Allow-Origin'), 'https://new-org.github.io'); // 知らないサイトには1つ目を返す
  assert.deepEqual(_internal.origins(env), ['https://new-org.github.io', 'https://mmmasdmmm.github.io']);
  assert.equal(_internal.appUrl(env, 'https://new-org.github.io/kiinichi-manager/app/index.html#home'), 'https://new-org.github.io/kiinichi-manager/app/index.html#home');
  assert.equal(_internal.appUrl(env, 'https://evil.example/x'), undefined);
  assert.deepEqual(_internal.origins({}), [ORIGIN]);
});

test('購読→即時送信：暗号化された本文をブラウザ側の鍵で復号でき、VAPID署名も正しい', async () => {
  const { env, pushes } = setup();
  const browser = await makeBrowser();
  const sub = await worker.fetch(req('/api/subscribe', { method: 'POST', token: env.APP_TOKEN, body: browser.subscription }), env);
  assert.equal(sub.status, 200);
  const res = await worker.fetch(req('/api/send', { method: 'POST', token: env.APP_TOKEN, body: { title: 'タイトル', body: '本文', url: ORIGIN + '/x/app/index.html?source=webpush' } }), env);
  assert.equal(res.status, 200);
  assert.equal(pushes.length, 1);
  const { url, init } = pushes[0];
  assert.equal(url, browser.subscription.endpoint);
  assert.equal(init.headers['Content-Encoding'], 'aes128gcm');
  assert.ok(Number(init.headers.TTL) > 0);
  const msg = await decrypt(browser, init.body);
  assert.deepEqual(msg, { title: 'タイトル', body: '本文', url: ORIGIN + '/x/app/index.html?source=webpush' });
  const vapid = await (await worker.fetch(req('/api/vapid-public-key'), env)).json();
  await verifyVapid(init.headers.Authorization, url, vapid.publicKey);
});

for (const kind of ['d1', 'kv']) {
  test(`予約送信（${kind}）：予定の30秒前より前は送らず、以降のCron実行で1回だけ送る`, async () => {
    const { env, pushes } = setup();
    if (kind === 'd1') env.DB = makeD1();
    const browser = await makeBrowser();
    await worker.fetch(req('/api/subscribe', { method: 'POST', token: env.APP_TOKEN, body: browser.subscription }), env);
    const r = await (await worker.fetch(req('/api/send', { method: 'POST', token: env.APP_TOKEN, body: { delaySeconds: 300 } }), env)).json();
    assert.equal(r.scheduled, true);
    assert.equal(r.queueStore, kind);
    assert.equal(pushes.length, 0);
    const st = await (await worker.fetch(req('/api/status', { token: env.APP_TOKEN }), env)).json();
    assert.equal(st.queue.length, 1);
    assert.deepEqual(await _internal.runDue(env, r.at - 31000), { sent: 0, left: 1 }); // 31秒前はまだ
    assert.deepEqual(await _internal.runDue(env, r.at - 29000), { sent: 1, left: 0 }); // 30秒前以降は送る
    assert.deepEqual(await _internal.runDue(env, r.at + 61000), { sent: 0, left: 0 }); // 二重送信しない
    assert.equal(pushes.length, 1);
    const msg = await decrypt(browser, pushes[0].init.body);
    assert.equal(msg.title, 'キィニチくん（検証）');
  });
}

test('D1：複数の予約は時刻が来たものだけ送り、残りは残す', async () => {
  const { env, pushes } = setup();
  env.DB = makeD1();
  const browser = await makeBrowser();
  await worker.fetch(req('/api/subscribe', { method: 'POST', token: env.APP_TOKEN, body: browser.subscription }), env);
  const a = await (await worker.fetch(req('/api/send', { method: 'POST', token: env.APP_TOKEN, body: { delaySeconds: 60 } }), env)).json();
  await worker.fetch(req('/api/send', { method: 'POST', token: env.APP_TOKEN, body: { delaySeconds: 600 } }), env);
  assert.deepEqual(await _internal.runDue(env, a.at), { sent: 1, left: 1 });
  assert.equal(pushes.length, 1);
});

test('Cron の scheduled ハンドラが予約キューを処理する', async () => {
  const { env, pushes } = setup();
  const browser = await makeBrowser();
  await worker.fetch(req('/api/subscribe', { method: 'POST', token: env.APP_TOKEN, body: browser.subscription }), env);
  await env.PUSH_KV.put('queue', JSON.stringify([{ id: 'a', at: Date.now() - 1, title: 't', body: 'b' }])); // KV代用時
  let p;
  worker.scheduled({}, env, { waitUntil: (x) => { p = x; } });
  await p;
  assert.equal(pushes.length, 1);
});

test('購読がない状態での送信は分かるエラーを返す', async () => {
  const { env } = setup();
  const res = await worker.fetch(req('/api/send', { method: 'POST', token: env.APP_TOKEN, body: {} }), env);
  assert.equal(res.status, 502);
  assert.match((await res.json()).error, /購読がありません/);
});

test('プッシュサービスが410を返したら購読を消す', async () => {
  const { env } = setup();
  const browser = await makeBrowser();
  await worker.fetch(req('/api/subscribe', { method: 'POST', token: env.APP_TOKEN, body: browser.subscription }), env);
  globalThis.fetch = async () => new Response('gone', { status: 410 });
  await worker.fetch(req('/api/send', { method: 'POST', token: env.APP_TOKEN, body: {} }), env);
  assert.equal(await env.PUSH_KV.get('subscription'), null);
});

test('不正な購読情報・3日超の予約は拒否する', async () => {
  const { env } = setup();
  assert.equal((await worker.fetch(req('/api/subscribe', { method: 'POST', token: env.APP_TOKEN, body: { endpoint: 'http://x' } }), env)).status, 400);
  assert.equal((await worker.fetch(req('/api/send', { method: 'POST', token: env.APP_TOKEN, body: { delaySeconds: 4 * 86400 } }), env)).status, 400);
});

for (const kind of ['d1', 'kv']) {
  test(`キー付きの予約（${kind}）：同じキーは上書きし、取り消すと届かない（D-015）`, async () => {
    const { env, pushes } = setup();
    if (kind === 'd1') env.DB = makeD1();
    const browser = await makeBrowser();
    const post = (path, body) => worker.fetch(req(path, { method: 'POST', token: env.APP_TOKEN, body }), env);
    await post('/api/subscribe', browser.subscription);
    const at = Date.now() + 5 * 60000;
    const r1 = await (await post('/api/schedule', { key: 'timer', at, body: '一回目', url: ORIGIN + '/x' })).json();
    assert.deepEqual([r1.ok, r1.key, r1.at, r1.queueStore], [true, 'timer', at, kind]);
    await post('/api/schedule', { key: 'timer', at: at + 60000, body: '二回目' }); // 上書き
    await post('/api/schedule', { key: 'meal_check:2026-11-07', at, body: '別のキー' });
    let st = await (await worker.fetch(req('/api/status', { token: env.APP_TOKEN }), env)).json();
    assert.deepEqual(st.queue.map((q) => q.id).sort(), ['key:meal_check:2026-11-07', 'key:timer']);
    // 取り消し：あれば 1、なければ 0
    assert.equal((await (await post('/api/cancel', { key: 'meal_check:2026-11-07' })).json()).removed, 1);
    assert.equal((await (await post('/api/cancel', { key: 'meal_check:2026-11-07' })).json()).removed, 0);
    assert.deepEqual(await _internal.runDue(env, at + 29000), { sent: 0, left: 1 }); // 上書き前の時刻（at）では送らない。新しい時刻の30秒前から送る
    assert.deepEqual(await _internal.runDue(env, at + 30000), { sent: 1, left: 0 });
    assert.equal(pushes.length, 1);
    const msg = await decrypt(browser, pushes[0].init.body);
    assert.deepEqual([msg.title, msg.body], ['キィニチ', '二回目']);
    // 取り消したものは届かない
    await post('/api/schedule', { key: 'timer', at: Date.now() + 60000, body: '三回目' });
    await post('/api/cancel', { key: 'timer' });
    assert.deepEqual(await _internal.runDue(env, Date.now() + 10 * 60000), { sent: 0, left: 0 });
    assert.equal(pushes.length, 1);
  });
}

test('キー付きの予約：notBefore は予定時刻より前に送らない（タイマーの終了）', async () => {
  const { env, pushes } = setup();
  env.DB = makeD1();
  const browser = await makeBrowser();
  const post = (path, body) => worker.fetch(req(path, { method: 'POST', token: env.APP_TOKEN, body }), env);
  await post('/api/subscribe', browser.subscription);
  const at = Date.now() + 3 * 60000;
  assert.equal((await post('/api/schedule', { key: 'timer', at, notBefore: true, body: '時間だ。' })).status, 200);
  assert.deepEqual(await _internal.runDue(env, at - 1000), { sent: 0, left: 1 }); // 1秒前でも送らない
  assert.deepEqual(await _internal.runDue(env, at), { sent: 1, left: 0 });
  assert.equal(pushes.length, 1);
});

test('キー付きの予約：合言葉が必要で、不正な入力は拒否する', async () => {
  const { env } = setup();
  const post = (body, token = env.APP_TOKEN) => worker.fetch(req('/api/schedule', { method: 'POST', token, body }), env);
  const at = Date.now() + 60000;
  assert.equal((await post({ key: 'timer', at, body: 'x' }, 'wrong')).status, 401);
  assert.equal((await post({ at, body: 'x' })).status, 400); // キーなし
  assert.equal((await post({ key: 'a b', at, body: 'x' })).status, 400); // 使えない文字
  assert.equal((await post({ key: 'timer', at: Date.now() - 1, body: 'x' })).status, 400); // 過去
  assert.equal((await post({ key: 'timer', body: 'x' })).status, 400); // 時刻なし
  assert.equal((await post({ key: 'timer', at: Date.now() + 4 * 86400000, body: 'x' })).status, 400); // 3日超
  assert.equal((await post({ key: 'timer', at })).status, 400); // 本文なし
  assert.equal((await worker.fetch(req('/api/cancel', { method: 'POST', token: env.APP_TOKEN, body: {} }), env)).status, 400);
});

// ---- 送れなかったときの扱い（D-033） ----
async function scheduled2(kind) {
  const { env, pushes } = setup();
  if (kind === 'd1') env.DB = makeD1();
  const browser = await makeBrowser();
  const post = (path, body) => worker.fetch(req(path, { method: 'POST', token: env.APP_TOKEN, body }), env);
  await post('/api/subscribe', browser.subscription);
  const at = Date.now() + 5 * 60000;
  await post('/api/schedule', { key: 'meal_check:2026-11-07', at, body: 'A' });
  await post('/api/schedule', { key: 'timer', at: at + 1000, body: 'B' });
  const status = async () => (await worker.fetch(req('/api/status', { token: env.APP_TOKEN }), env)).json();
  return { env, pushes, post, at, status, browser };
}

for (const kind of ['d1', 'kv']) {
  test(`送信の一時的な失敗（${kind}）：予約を残して次の分にやり直し、3分を過ぎたらあきらめる`, async () => {
    const { env, at, status } = await scheduled2(kind);
    globalThis.fetch = async () => new Response('busy', { status: 503 });
    assert.deepEqual(await _internal.runDue(env, at), { sent: 0, left: 2 });
    assert.deepEqual(await _internal.runDue(env, at + 60000), { sent: 0, left: 2 });
    let ok = 0;
    globalThis.fetch = async () => { ok++; return new Response('', { status: 201 }); };
    assert.deepEqual(await _internal.runDue(env, at + 120000), { sent: 2, left: 0 }); // 回復したら届く
    assert.equal(ok, 2);
    // 3分を過ぎても送れなければ捨てる（何時間も後に「時間だ」が届かないように）
    const s2 = await scheduled2(kind);
    globalThis.fetch = async () => new Response('busy', { status: 503 });
    assert.deepEqual(await _internal.runDue(s2.env, s2.at + 4 * 60000), { sent: 0, left: 0 });
    if (kind === 'd1') {
      const st = await status();
      assert.deepEqual(st.recent.map((x) => x.result.split(':')[0]).sort(), ['retry', 'retry', 'retry', 'retry', 'sent', 'sent']);
    }
  });
}

test('送信中の例外：1件目で通信エラーになっても、2件目を送る。1件目はやり直す', async () => {
  const { env, at } = await scheduled2('d1');
  let n = 0;
  globalThis.fetch = async () => { if (n++ === 0) throw new TypeError('network error'); return new Response('', { status: 201 }); };
  assert.deepEqual(await _internal.runDue(env, at + 1000), { sent: 1, left: 1 });
  assert.deepEqual(await _internal.runDue(env, at + 61000), { sent: 1, left: 0 });
});

test('やり直しの間に同じキーで予約し直したら、新しい予約を残す', async () => {
  const { env, at, post, status } = await scheduled2('d1');
  await post('/api/cancel', { key: 'meal_check:2026-11-07' });
  const realStore = env.DB;
  // 送信に失敗している最中に、アプリが同じキー timer を予約し直した状況を作る
  globalThis.fetch = async () => {
    await realStore.prepare('INSERT OR REPLACE INTO queue (id, at, title, body, url) VALUES (?, ?, ?, ?, ?)').bind('key:timer', at + 600000, 't', '新しい', null).run();
    return new Response('busy', { status: 503 });
  };
  await _internal.runDue(env, at + 1000);
  const st = await status();
  assert.deepEqual(st.queue.map((q) => [q.id, q.at]), [['key:timer', at + 600000]]);
});

test('購読切れ（410）や購読なしは、やり直さずに捨てる', async () => {
  const { env, at, status } = await scheduled2('d1');
  globalThis.fetch = async () => new Response('gone', { status: 410 });
  assert.deepEqual(await _internal.runDue(env, at + 1000), { sent: 0, left: 0 });
  const st = await status();
  assert.equal(st.subscribed, false);
  assert.ok(st.recent.every((x) => x.result.startsWith('dropped')));
});

test('予約の応答に購読の有無が入る（購読がなければアプリが登録し直せる）', async () => {
  const { env } = setup();
  const post = (path, body) => worker.fetch(req(path, { method: 'POST', token: env.APP_TOKEN, body }), env);
  const at = Date.now() + 60000;
  assert.equal((await (await post('/api/schedule', { key: 'timer', at, body: 'x' })).json()).subscribed, false);
  await post('/api/subscribe', (await makeBrowser()).subscription);
  assert.equal((await (await post('/api/schedule', { key: 'timer', at, body: 'x' })).json()).subscribed, true);
});

test('通知の種類（tag）：キー付きの予約はキーの種類、それ以外は付けない', async () => {
  const { env, pushes, at, browser } = await scheduled2('d1');
  await worker.fetch(req('/api/send', { method: 'POST', token: env.APP_TOKEN, body: { delaySeconds: 60 } }), env);
  await _internal.runDue(env, at + 1000);
  const tags = [];
  for (const p of pushes) tags.push((await decrypt(browser, p.init.body)).tag);
  assert.deepEqual(tags.map(String).sort(), ['meal_check', 'timer', 'undefined']);
});

test('内部で失敗しても、理由つきの応答（500・CORSつき）を返す', async () => {
  const { env } = setup();
  env.DB = { prepare: () => { throw new Error('D1_ERROR: quota'); }, batch: async () => { throw new Error('D1_ERROR: quota'); } };
  const res = await worker.fetch(req('/api/schedule', { method: 'POST', token: env.APP_TOKEN, body: { key: 'timer', at: Date.now() + 60000, body: 'x' } }), env);
  assert.equal(res.status, 500);
  assert.equal(res.headers.get('Access-Control-Allow-Origin'), ORIGIN);
  assert.match((await res.json()).error, /内部エラー.*D1_ERROR/);
  // 本文が JSON の null でも 400 で返す
  const { env: env2 } = setup();
  assert.equal((await worker.fetch(req('/api/schedule', { method: 'POST', token: env2.APP_TOKEN, body: null }), env2)).status, 400);
});

// ---- 週次コメント（D-058） ----
function weeklySetup({ key = 'sk-test', reply } = {}) {
  const env = { PUSH_KV: makeKV(), APP_TOKEN: 'secret-token-123', ANTHROPIC_API_KEY: key };
  const calls = [];
  globalThis.fetch = async (url, init) => {
    calls.push({ url, init, body: JSON.parse(init.body) });
    const r = reply || { status: 200, body: { model: 'claude-opus-5-5', stop_reason: 'end_turn', content: [{ type: 'thinking', thinking: '' }, { type: 'text', text: '今週は疲れた日が多かったな。' }] } };
    return new Response(JSON.stringify(r.body), { status: r.status });
  };
  const post = (body, token = env.APP_TOKEN) => worker.fetch(req('/api/weekly', { method: 'POST', token, body }), env);
  return { env, calls, post };
}

test('週次コメント：鍵はサーバーのシークレットから送り、決まった形で Claude を呼ぶ。同じ週は2回作らない', async () => {
  const { calls, post } = weeklySetup();
  const res = await post({ week: '2026-11-09', summary: '11/9(月) 調子：疲れた できたこと：資料' });
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { ok: true, week: '2026-11-09', text: '今週は疲れた日が多かったな。', cached: false });
  assert.equal(calls.length, 1);
  const c = calls[0];
  assert.equal(c.url, 'https://api.anthropic.com/v1/messages');
  assert.equal(c.init.headers['x-api-key'], 'sk-test');
  assert.equal(c.init.headers['anthropic-version'], '2026-10-21');
  assert.equal(c.init.headers['anthropic-beta'], 'server-side-fallback-2026-07-01');
  assert.equal(c.body.model, 'claude-opus-5-5');
  assert.equal(c.body.fallbacks, 'default');
  assert.deepEqual(c.body.output_config, { effort: 'medium' });
  assert.ok(!('temperature' in c.body) && !('thinking' in c.body));
  assert.match(c.body.system, /キィニチ/);
  assert.match(c.body.messages[0].content, /資料/);
  const again = await (await post({ week: '2026-11-09', summary: '別の内容' })).json();
  assert.deepEqual([again.text, again.cached], ['今週は疲れた日が多かったな。', true]);
  assert.equal(calls.length, 1); // 2回目は呼ばない
});

test('週次コメント：前の週のひとことへの返事があれば、プロンプトに添える（長さは切り詰める）', async () => {
  const { calls, post } = weeklySetup();
  await post({ week: '2026-11-16', summary: 'x', previous: { comment: '先週のコメント', reply: '  もう少し短く書いてほしい  ' } });
  const content = calls[0].body.messages[0].content;
  assert.match(content, /前の週にあなたが書いたひとこと：先週のコメント/);
  assert.match(content, /それへの利用者の返事：もう少し短く書いてほしい\n/);
  await post({ week: '2026-11-23', summary: 'x', previous: { comment: 'c'.repeat(700), reply: 'r'.repeat(400) } });
  const long = calls[1].body.messages[0].content;
  assert.ok(long.includes('c'.repeat(600)) && !long.includes('c'.repeat(601)));
  assert.ok(long.includes('r'.repeat(300)) && !long.includes('r'.repeat(301)));
  await post({ week: '2026-11-30', summary: 'x', previous: { comment: 'c', reply: '   ' } }); // 空の返事は添えない
  await post({ week: '2026-12-07', summary: 'x' });
  assert.ok(!/前の週/.test(calls[2].body.messages[0].content) && !/前の週/.test(calls[3].body.messages[0].content));
});

test('週次コメント：合言葉・鍵なし・入力の誤り・断られた・月の上限', async () => {
  let s = weeklySetup();
  assert.equal((await s.post({ week: '2026-11-09', summary: 'x' }, 'wrong')).status, 401);
  assert.equal((await s.post({ week: '11/9', summary: 'x' })).status, 400);
  assert.equal((await s.post({ week: '2026-11-09', summary: '' })).status, 400);
  assert.equal((await s.post({ week: '2026-11-09', summary: 'x'.repeat(12001) })).status, 400);
  assert.equal(s.calls.length, 0);
  s = weeklySetup({ key: '' });
  const nokey = await s.post({ week: '2026-11-09', summary: 'x' });
  assert.equal(nokey.status, 503);
  assert.match((await nokey.json()).error, /ANTHROPIC_API_KEY/);
  s = weeklySetup({ reply: { status: 200, body: { stop_reason: 'refusal', content: [] } } });
  assert.equal((await s.post({ week: '2026-11-09', summary: 'x' })).status, 502);
  assert.equal(await s.env.PUSH_KV.get('weekly:2026-11-09'), null); // 断られた分は控えない
  s = weeklySetup({ reply: { status: 529, body: { error: { message: 'overloaded' } } } });
  assert.match((await (await s.post({ week: '2026-11-09', summary: 'x' })).json()).error, /overloaded/);
  s = weeklySetup();
  for (let i = 0; i < 10; i++) assert.equal((await s.post({ week: `2026-${String(i + 1).padStart(2, '0')}-0${(i % 7) + 1}`, summary: 'x' })).status, 200);
  const over = await s.post({ week: '2026-12-28', summary: 'x' });
  assert.equal(over.status, 429); // 月10回まで（D-148。書き直しの分を足した）
  assert.equal(s.calls.length, 10);
});

// ---- 週報 weekly-v2（D-148。docs/research/2026-12-05_weekly_report/） ----
const V2_OK = { headline: '案内文の下書きは木曜に仕上がって、上司も通した。', items: [{ text: '水曜は問い合わせで下書きが止まったが、木曜にはFAQの案にしている。', days: ['水', '木'] }, { text: '疲れたと書いた日はない。', days: ['月', '火'] }], next: { text: '月曜の朝のうちに、FAQを見てもらう相手を決めるといい。', days: ['日'] }, aside: null, safety: false };
const claudeText = (text) => ({ status: 200, body: { model: 'claude-opus-5-5', stop_reason: 'end_turn', content: [{ type: 'text', text }] } });
function v2Setup(replies) {
  const s = weeklySetup();
  let i = 0;
  globalThis.fetch = async (url, init) => {
    s.calls.push({ url, init, body: JSON.parse(init.body) });
    const r = replies[Math.min(i++, replies.length - 1)];
    return new Response(JSON.stringify(r.body), { status: r.status });
  };
  return s;
}
const v2 = (over = {}) => ({ v: 'weekly-v2', week: '2027-01-11', tone: 'client', level: 'normal', input: '<week start="2027-01-11" />\n<days>…</days>', days: ['月', '火', '水', '木', '金', '日'], ...over });

test('週報 v2：共通の指示＋話し方ごとの指示で呼び、決まった形（parts）を返す。週・話し方・版ごとに控える', async () => {
  const s = v2Setup([claudeText('```json\n' + JSON.stringify(V2_OK) + '\n```')]);
  const res = await s.post(v2());
  assert.equal(res.status, 200);
  const body = await res.json();
  assert.deepEqual(body, { ok: true, week: '2027-01-11', v: 'weekly-v2', tone: 'client', parts: V2_OK, cached: false });
  const c = s.calls[0].body;
  assert.match(c.system, /<reading>/);
  assert.match(c.system, /<mode name="依頼人">/);
  assert.ok(!/<mode name="友人">/.test(c.system));
  assert.equal(c.messages.length, 1);
  assert.equal(c.messages[0].content, v2().input); // 入力はアプリが作った形のまま
  assert.equal(c.model, 'claude-opus-5-5');
  assert.ok(await s.env.PUSH_KV.get('weekly:2027-01-11:client:weekly-v2'));
  assert.equal((await (await s.post(v2())).json()).cached, true);
  assert.equal(s.calls.length, 1);
  await s.post(v2({ tone: 'sweet' })); // 話し方が違えば別に作る
  assert.equal(s.calls.length, 2);
  assert.match(s.calls[1].body.system, /<mode name="甘やかし">/);
});

test('週報 v2：形が崩れたら1回だけ書き直してもらう。それでもだめなら 502 で控えない。回数は1回だけ数える', async () => {
  let s = v2Setup([claudeText('週報です。'), claudeText(JSON.stringify(V2_OK))]);
  const ok = await s.post(v2());
  assert.equal(ok.status, 200);
  assert.equal(s.calls.length, 2);
  const m = s.calls[1].body.messages;
  assert.deepEqual(m.map((x) => x.role), ['user', 'assistant', 'user']);
  assert.match(m[2].content, /前の出力は決まった形になっていなかった（理由：JSON として読めない）/);
  assert.equal(await s.env.PUSH_KV.get('weekly-count:' + new Date().toISOString().slice(0, 7)), '1');
  s = v2Setup([claudeText(JSON.stringify({ ...V2_OK, headline: 'あ'.repeat(71) }))]);
  const bad = await s.post(v2());
  assert.equal(bad.status, 502);
  assert.match((await bad.json()).error, /headline が70字を超えている/);
  assert.equal(s.calls.length, 2);
  assert.equal(await s.env.PUSH_KV.get('weekly:2027-01-11:client:weekly-v2'), null);
});

test('週報 v2：書き直し（redo）は1週1回まで。記録が無い週（level なし）・入力なしは受け付けない', async () => {
  const s = v2Setup([claudeText(JSON.stringify(V2_OK))]);
  assert.equal((await s.post(v2())).status, 200);
  assert.equal((await s.post(v2({ tone: 'friend', redo: true }))).status, 200);
  const again = await s.post(v2({ tone: 'sweet', redo: true }));
  assert.equal(again.status, 409);
  assert.equal((await s.post(v2({ tone: 'friend', redo: true }))).status, 200); // 作った話し方はそのまま返す
  assert.equal(s.calls.length, 2);
  assert.equal((await s.post(v2({ level: 'none' }))).status, 400);
  assert.equal((await s.post(v2({ input: '' }))).status, 400);
  assert.equal((await s.post(v2({ input: 'x'.repeat(16001) }))).status, 400);
});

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
  assert.deepEqual(checkWeekly(base({ items: [item('あ'.repeat(66)), item('い'.repeat(65))] })).parts.items.map((x) => x.text.length), [65]);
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
  // 添え：前の週に添えがあった（asideAllowed: false）・40字を超えたら出さない
  assert.equal(checkWeekly(base({ aside: '本音だ。' }), { asideAllowed: false }).parts.aside, null);
  assert.equal(checkWeekly(base({ aside: 'あ'.repeat(41) })).parts.aside, null);
  assert.equal(checkWeekly(base({ aside: '本音だ。' })).parts.aside, '本音だ。');
  // 安全：来週へ・添えは出さない。項目は1つまで
  r = checkWeekly(base({ safety: true, aside: '本音だ。' }));
  assert.deepEqual([r.parts.safety, r.parts.next, r.parts.aside, r.parts.items.length], [true, null, null, 1]);
});

// ---- 話し方（D-082）と H-026 ①の守り（D-076） ----
test('週次コメント：話し方（tone）ごとに Claude への指示を変える。知らない値・なしは依頼人版', async () => {
  const { calls, post } = weeklySetup();
  await post({ week: '2026-11-02', summary: 'x' });
  await post({ week: '2026-11-09', summary: 'x', tone: 'friend' });
  await post({ week: '2026-11-16', summary: 'x', tone: 'sweet' });
  await post({ week: '2026-11-23', summary: 'x', tone: 'boss' });
  const sys = calls.map((c) => c.body.system);
  assert.match(sys[0], /依頼した依頼人/);
  assert.match(sys[1], /親しい友人/);
  assert.match(sys[2], /気を許している相手/);
  assert.match(sys[2], /告白・性的な言い方/);
  assert.match(sys[3], /依頼した依頼人/);
  for (const s of sys) {
    assert.match(s, /キィニチ/);
    assert.match(s, /専門の相談窓口/); // どの版でも安全の決まりは同じ
    assert.match(s, /200字/);
  }
});

test('購読の宛先は通知サービスだけ（Apple・Google・Mozilla・Windows）', async () => {
  const { env } = setup();
  const browser = await makeBrowser();
  const sub = (endpoint) => worker.fetch(req('/api/subscribe', { method: 'POST', token: env.APP_TOKEN, body: { ...browser.subscription, endpoint } }), env);
  for (const ok of ['https://web.push.apple.com/QX1', 'https://api.push.apple.com/x', 'https://fcm.googleapis.com/fcm/send/abc', 'https://updates.push.services.mozilla.com/wpush/v2/x', 'https://wns2-par02p.notify.windows.com/w/?token=x']) {
    assert.equal((await sub(ok)).status, 200, ok);
  }
  for (const ng of ['https://evil.example/x', 'https://push.apple.com.evil.example/x', 'https://evilpush.apple.com.example/x', 'http://web.push.apple.com/x', 'not a url']) {
    assert.equal((await sub(ng)).status, 400, ng);
  }
});

test('通知を押して開く URL は、このアプリのサイトの中だけ。外なら付けずに送る', async () => {
  const { env, pushes } = setup();
  const browser = await makeBrowser();
  await worker.fetch(req('/api/subscribe', { method: 'POST', token: env.APP_TOKEN, body: browser.subscription }), env);
  await worker.fetch(req('/api/send', { method: 'POST', token: env.APP_TOKEN, body: { body: 'x', url: 'https://evil.example/login' } }), env);
  await worker.fetch(req('/api/send', { method: 'POST', token: env.APP_TOKEN, body: { body: 'y', url: ORIGIN + '/kiinichi-manager/app/index.html#timer' } }), env);
  const msgs = [];
  for (const p of pushes) msgs.push(await decrypt(browser, new Uint8Array(p.init.body)));
  assert.equal(msgs[0].url, undefined);
  assert.equal(msgs[1].url, ORIGIN + '/kiinichi-manager/app/index.html#timer');
  const at = Date.now() + 120000;
  await worker.fetch(req('/api/schedule', { method: 'POST', token: env.APP_TOKEN, body: { key: 'timer', at, body: 'z', url: 'javascript:alert(1)' } }), env);
  const queued = (await env.PUSH_KV.get('queue', 'json')).find((q) => q.id === 'key:timer');
  assert.equal(queued.url, undefined);
});

test('VAPID の鍵は一度読んだら覚えておき、KV を読み直さない', async () => {
  const { env } = setup();
  let reads = 0;
  const get = env.PUSH_KV.get.bind(env.PUSH_KV);
  env.PUSH_KV.get = (k, t) => { if (k === 'vapid') reads++; return get(k, t); };
  const a = await (await worker.fetch(req('/api/vapid-public-key'), env)).json();
  const b = await (await worker.fetch(req('/api/vapid-public-key'), env)).json();
  const c = await (await worker.fetch(req('/api/vapid-public-key'), env)).json();
  assert.equal(a.publicKey, b.publicKey);
  assert.equal(b.publicKey, c.publicKey);
  assert.ok(reads <= 1, `KV の読み取りは1回まで（${reads}回）`);
});
