// Service Worker の push / notificationclick 処理の検証。sw.js を偽の self の上で実行する。
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const SCOPE = 'https://mmmasdmmm.github.io/x/app/';

// IndexedDB の偽物（sw.js が使う「開く → 読むだけ」の範囲）。notices に控え（キー → 中身）を入れておく。broken なら開けない
function fakeIndexedDB(notices = {}, broken = false) {
  const later = (req, fn) => setTimeout(() => { try { req.result = fn(); req.onsuccess && req.onsuccess(); } catch (e) { req.error = e; req.onerror && req.onerror(); } }, 0);
  return {
    open() {
      const req = {};
      if (broken) { setTimeout(() => { req.error = new Error('broken'); req.onerror && req.onerror(); }, 0); return req; }
      later(req, () => ({
        objectStoreNames: { contains: () => true },
        transaction: () => ({ objectStore: () => ({ get: (key) => { const r = {}; later(r, () => notices[key]); return r; } }) }),
        close() {},
      }));
      return req;
    },
  };
}

// Service Worker の中では、相対の URL は sw.js の場所から数える
class SwRequest extends Request { constructor(u, o) { super(new URL(u, SCOPE + 'sw.js'), o); } }

function loadSw({ windows = [], fetchImpl = () => {}, cachesImpl = {}, timers = {}, notices = {}, idbBroken = false, portraits = null } = {}) {
  const handlers = {};
  const shown = [];
  const opened = [];
  const self = {
    location: new URL(SCOPE + 'sw.js'),
    registration: { scope: SCOPE, showNotification: async (title, opts) => { shown.push({ title, opts }); } },
    clients: {
      matchAll: async () => windows,
      openWindow: async (url) => { opened.push(url); },
      claim: () => {},
    },
    skipWaiting: () => {},
    addEventListener: (type, fn) => { handlers[type] = fn; },
  };
  const ctx = vm.createContext({ self, caches: cachesImpl, fetch: fetchImpl, URL, Request: SwRequest, setTimeout: timers.setTimeout || setTimeout, clearTimeout, indexedDB: fakeIndexedDB(notices, idbBroken), Math });
  // portraits：最初から入っている立ち絵の一覧（portrait-default.js）を差し替える
  const source = (f) => (portraits && f === 'portrait-default.js' ? `const PORTRAIT_DEFAULT = ${JSON.stringify(portraits)};` : readFileSync(new URL('../app/' + f, import.meta.url), 'utf8'));
  ctx.importScripts = (...files) => { for (const f of files) vm.runInContext(source(f), ctx); };
  vm.runInContext(readFileSync(new URL('../app/sw.js', import.meta.url), 'utf8'), ctx);
  return { handlers, shown, opened };
}

function fire(handler, event) {
  let p;
  handler({ ...event, waitUntil: (x) => { p = x; } });
  return p;
}

test('push を受けたらタイトル・本文・タップ先URLつきで通知を出す', async () => {
  const { handlers, shown } = loadSw();
  const payload = { title: 'キィニチくん（検証）', body: '本文', url: SCOPE + 'index.html?source=webpush' };
  await fire(handlers.push, { data: { json: () => payload, text: () => JSON.stringify(payload) } });
  assert.equal(shown.length, 1);
  assert.equal(shown[0].title, 'キィニチくん（検証）');
  assert.equal(shown[0].opts.body, '本文');
  assert.equal(shown[0].opts.data.url, payload.url);
});

test('URLなしの push でも index.html?source=webpush を開く設定になる', async () => {
  const { handlers, shown } = loadSw();
  await fire(handlers.push, { data: { json: () => ({ title: 't' }) } });
  assert.equal(shown[0].opts.data.url, SCOPE + 'index.html?source=webpush');
});

test('通知タップ：開いている画面がなければ新しく開く', async () => {
  const { handlers, opened } = loadSw();
  let closed = false;
  await fire(handlers.notificationclick, { notification: { close: () => { closed = true; }, data: { url: SCOPE + 'index.html?source=webpush' } } });
  assert.ok(closed);
  assert.deepEqual(opened, [SCOPE + 'index.html?source=webpush']);
});

test('通知タップ：開いている画面があれば前面に出して移動する', async () => {
  const calls = [];
  const win = { focus: async () => calls.push('focus'), navigate: async (u) => calls.push('navigate ' + u) };
  const { handlers, opened } = loadSw({ windows: [win] });
  await fire(handlers.notificationclick, { notification: { close() {}, data: { url: SCOPE + 'index.html?source=webpush' } } });
  assert.deepEqual(calls, ['focus', 'navigate ' + SCOPE + 'index.html?source=webpush']);
  assert.deepEqual(opened, []);
});

test('同じサイトのファイルは毎回サーバーに更新を確認して取得する（古い版を出さない）', async () => {
  const calls = [];
  const put = [];
  const fetchImpl = async (url, init) => { calls.push({ url, init }); return { ok: true, clone() { return this; } }; };
  const cachesImpl = { open: async () => ({ put: (req, res) => put.push(req) }), match: async () => null };
  const { handlers } = loadSw({ fetchImpl, cachesImpl });
  let responded;
  handlers.fetch({ request: { method: 'GET', url: SCOPE + 'app.js' }, respondWith: (p) => { responded = p; } });
  await responded;
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, SCOPE + 'app.js');
  assert.equal(calls[0].init.cache, 'no-cache');
});

test('画面を開くときは URL の ? 以降を付けずに取りに行く（予定の名前などを公開元のサーバーに送らない。D-200）', async () => {
  const calls = [];
  const put = [];
  const fetchImpl = async (url) => { calls.push(url); return { ok: true, clone() { return this; } }; };
  const cachesImpl = { open: async () => ({ put: (req) => put.push(req) }), match: async () => null };
  const { handlers } = loadSw({ fetchImpl, cachesImpl });
  const url = SCOPE + 'index.html?source=webpush&trigger=event_before.default&line=0&title=%E6%AD%AF%E5%8C%BB%E8%80%85&record=lunch&day=2026-11-09#timer';
  let responded;
  handlers.fetch({ request: { method: 'GET', mode: 'navigate', url }, respondWith: (p) => { responded = p; } });
  await responded;
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(calls, [SCOPE + 'index.html']);
  assert.deepEqual(put, [SCOPE + 'index.html']); // 端末のキャッシュにも、通知ごとの URL を増やさない
});

test('最初から入っている立ち絵と表情は、入れるときに取っておき、取ってある画像を先に出す（D-222）', async () => {
  const portraits = { base: { src: 'img/portrait/base-1.webp' }, faces: { late: { src: 'img/portrait/late-1.webp' } } };
  const added = [], calls = [];
  let hit = 'CACHED';
  const cachesImpl = { open: async () => ({ addAll: async (list) => added.push(...list.map((r) => r.url)), put() {} }), match: async () => hit };
  const { handlers } = loadSw({ portraits, cachesImpl, fetchImpl: async (req) => { calls.push(req.url || req); return 'NETWORK'; } });
  await fire(handlers.install, {});
  assert.deepEqual(added.filter((u) => u.includes('/portrait/')), [SCOPE + 'img/portrait/base-1.webp', SCOPE + 'img/portrait/late-1.webp']);
  const get = async () => { let r; handlers.fetch({ request: { method: 'GET', url: SCOPE + 'img/portrait/late-1.webp' }, respondWith: (p) => { r = p; } }); return r; };
  assert.equal(await get(), 'CACHED');
  assert.deepEqual(calls, []); // 通信を待たない
  hit = undefined;
  assert.equal(await get(), 'NETWORK'); // まだ取っていなければ通信する
});

test('外部（送信サーバー）へのリクエストには手を出さない', () => {
  let responded = false;
  const { handlers } = loadSw();
  handlers.fetch({ request: { method: 'GET', url: 'https://kiinichi-push.example.workers.dev/api/status' }, respondWith: () => { responded = true; } });
  assert.equal(responded, false);
});

test('通知タップ：navigate が例外なら、画面に URL を postMessage で渡す', async () => {
  const sent = [];
  const win = { focus: async () => {}, navigate: async () => { throw new Error('not allowed'); }, postMessage: (m) => sent.push(m) };
  const { handlers, opened } = loadSw({ windows: [win] });
  await fire(handlers.notificationclick, { notification: { close() {}, data: { url: SCOPE + 'index.html?source=webpush&trigger=a.b&line=0' } } });
  assert.deepEqual(JSON.parse(JSON.stringify(sent)), [{ type: 'open-url', url: SCOPE + 'index.html?source=webpush&trigger=a.b&line=0' }]);
  assert.deepEqual(opened, []);
});

test('通知タップ：navigate が null なら、画面に URL を postMessage で渡す', async () => {
  const sent = [];
  const win = { focus: async () => {}, navigate: async () => null, postMessage: (m) => sent.push(m) };
  const { handlers } = loadSw({ windows: [win] });
  await fire(handlers.notificationclick, { notification: { close() {}, data: { url: SCOPE + 'index.html?source=webpush' } } });
  assert.deepEqual(JSON.parse(JSON.stringify(sent)), [{ type: 'open-url', url: SCOPE + 'index.html?source=webpush' }]);
});

test('回線が極端に遅いときは、待たずにキャッシュを返し、遅れて届いた応答はキャッシュに入れる（D-033）', async () => {
  const put = [];
  let arrive;
  const fetchImpl = () => new Promise((resolve) => { arrive = () => resolve({ ok: true, clone() { return this; } }); });
  const cachesImpl = { open: async () => ({ put: (req) => put.push(req) }), match: async () => 'CACHED' };
  let timeout;
  const timers = { setTimeout: (fn, ms) => { timeout = { fn, ms }; return 1; } };
  const { handlers } = loadSw({ fetchImpl, cachesImpl, timers });
  let responded, kept;
  handlers.fetch({ request: { method: 'GET', url: SCOPE + 'app.js' }, respondWith: (p) => { responded = p; }, waitUntil: (p) => { kept = p; } });
  assert.ok(timeout.ms >= 2000 && timeout.ms <= 3000, '待つのは2〜3秒');
  timeout.fn(); // 時間切れ
  assert.equal(await responded, 'CACHED');
  arrive(); // 遅れて届く
  await kept;
  await new Promise((r) => setImmediate(r));
  assert.equal(put.length, 1);
});

test('回線が遅くてもキャッシュにないファイルは、ネットワークの応答を待つ', async () => {
  let arrive;
  const res = { ok: true, clone() { return this; } };
  const fetchImpl = () => new Promise((resolve) => { arrive = () => resolve(res); });
  const cachesImpl = { open: async () => ({ put() {} }), match: async () => undefined };
  let timeout;
  const { handlers } = loadSw({ fetchImpl, cachesImpl, timers: { setTimeout: (fn) => { timeout = fn; return 1; } } });
  let responded;
  handlers.fetch({ request: { method: 'GET', url: SCOPE + 'new.js' }, respondWith: (p) => { responded = p; } });
  timeout();
  await new Promise((r) => setImmediate(r));
  arrive();
  assert.equal(await responded, res);
});

test('通信できないときはキャッシュを返す', async () => {
  const fetchImpl = async () => { throw new TypeError('offline'); };
  const cachesImpl = { open: async () => ({ put() {} }), match: async () => 'CACHED' };
  const { handlers } = loadSw({ fetchImpl, cachesImpl });
  let responded;
  handlers.fetch({ request: { method: 'GET', url: SCOPE + 'app.js' }, respondWith: (p) => { responded = p; } });
  assert.equal(await responded, 'CACHED');
});

test('アプリの外の URL が届いても、通知はアプリのホームを開く設定になる（D-075）', async () => {
  const { handlers, shown } = loadSw();
  const outside = [
    'https://evil.example/login',
    'https://mmmasdmmm.github.io/other-repo/index.html',
    SCOPE + '../../other/index.html',
    'javascript:alert(1)',
    'http://mmmasdmmm.github.io/x/app/index.html',
  ];
  for (const url of outside) await fire(handlers.push, { data: { json: () => ({ title: 't', body: 'b', url }) } });
  assert.deepEqual(shown.map((x) => x.opts.data.url), outside.map(() => SCOPE + 'index.html?source=webpush'));
});

test('アプリの中の URL は、そのまま開く（相対の書き方も scope の下として読む）', async () => {
  const { handlers, shown } = loadSw();
  await fire(handlers.push, { data: { json: () => ({ title: 't', url: SCOPE + 'index.html?source=webpush&trigger=timer_done.work&line=0#timer' }) } });
  await fire(handlers.push, { data: { json: () => ({ title: 't', url: 'index.html?source=webpush#timer' }) } });
  assert.deepEqual(shown.map((x) => x.opts.data.url), [
    SCOPE + 'index.html?source=webpush&trigger=timer_done.work&line=0#timer',
    SCOPE + 'index.html?source=webpush#timer',
  ]);
});

test('通知タップ：通知に残っている URL がアプリの外なら、アプリのホームを開く（D-075）', async () => {
  const { handlers, opened } = loadSw();
  await fire(handlers.notificationclick, { notification: { close() {}, data: { url: 'https://evil.example/' } } });
  const calls = [];
  const win = { focus: async () => {}, navigate: async (u) => { calls.push(u); return {}; } };
  const second = loadSw({ windows: [win] });
  await fire(second.handlers.notificationclick, { notification: { close() {}, data: { url: 'https://evil.example/' } } });
  assert.deepEqual(opened, [SCOPE + 'index.html?source=webpush']);
  assert.deepEqual(calls, [SCOPE + 'index.html?source=webpush']);
});

test('通知の種類（tag）：届いた種類を使い、なければ共通の名前（D-033）', async () => {
  const { handlers, shown } = loadSw();
  await fire(handlers.push, { data: { json: () => ({ title: 't', body: 'b', tag: 'timer' }) } });
  await fire(handlers.push, { data: { json: () => ({ title: 't', body: 'b' }) } });
  assert.deepEqual(shown.map((x) => x.opts.tag), ['timer', 'kiinichi']);
});

// ---------- 通知の本文の控え（D-171 ④⑩） ----------
const pushOf = (payload) => ({ data: { json: () => payload, text: () => JSON.stringify(payload) } });
const FALLBACK = ['時間だ。開いて確かめてくれ。', '知らせることがある。アプリを開いてくれ。', 'そろそろだ。中を見ておいてくれ。'];

test('キー（k）つきの通知は、端末の控えの題名・本文・開く先で出す（送信サーバーの汎用の一言は使わない）', async () => {
  const saved = { at: 1, title: 'いちにちキィニチ', body: '「歯医者」まであと10分だ。', url: SCOPE + 'index.html?source=webpush&trigger=event_before.default&line=0&title=%E6%AD%AF%E5%8C%BB%E8%80%85' };
  const { handlers, shown } = loadSw({ notices: { 'event:2026-11-09:abc': saved } });
  await fire(handlers.push, pushOf({ title: 'いちにちキィニチ', body: FALLBACK[0], url: SCOPE + 'index.html?source=webpush&k=event%3A2026-11-09%3Aabc', tag: 'event' }));
  assert.equal(shown.length, 1);
  assert.equal(shown[0].title, 'いちにちキィニチ');
  assert.equal(shown[0].opts.body, '「歯医者」まであと10分だ。');
  assert.equal(shown[0].opts.data.url, saved.url);
  assert.equal(shown[0].opts.tag, 'event');
});

test('控えがなければ、固定の3つの一言のどれかで必ず出す（開く先はキーだけの URL）', async () => {
  for (const idbBroken of [false, true]) {
    const { handlers, shown } = loadSw({ idbBroken });
    const url = SCOPE + 'index.html?source=webpush&k=meal%3A2026-11-09%3Alunch';
    await fire(handlers.push, pushOf({ title: 'いちにちキィニチ', body: 'x', url, tag: 'meal' }));
    assert.equal(shown.length, 1, String(idbBroken));
    assert.ok(FALLBACK.includes(shown[0].opts.body), shown[0].opts.body);
    assert.equal(shown[0].opts.data.url, url);
  }
});

test('控えのキーが見つからない一言は、3つからランダムに選ぶ', async () => {
  const seen = new Set();
  for (let i = 0; i < 60 && seen.size < 3; i++) {
    const { handlers, shown } = loadSw();
    await fire(handlers.push, pushOf({ title: 'いちにちキィニチ', body: 'x', url: SCOPE + 'index.html?source=webpush&k=timer' }));
    seen.add(shown[0].opts.body);
  }
  assert.deepEqual([...seen].sort(), [...FALLBACK].sort());
});

test('控えの開く先がアプリの外なら、アプリのホームを開く（D-075 のまま）', async () => {
  const { handlers, shown } = loadSw({ notices: { timer: { at: 1, title: 'いちにちキィニチ', body: '時間だ。', url: 'https://evil.example/' } } });
  await fire(handlers.push, pushOf({ title: 'いちにちキィニチ', body: 'x', url: SCOPE + 'index.html?source=webpush&k=timer' }));
  assert.equal(shown[0].opts.body, '時間だ。');
  assert.equal(shown[0].opts.data.url, SCOPE + 'index.html?source=webpush');
});
