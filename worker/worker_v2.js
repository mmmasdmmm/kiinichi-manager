// キィニチくん 送信サーバー v2（複数人で使う版。D-171・D-173）
// Worker kiinichi-push-v2 に貼る。前の worker.js（kiinichi-push）は段 8 でやめた（D-185）。
// 貼り付けるのはこのファイル1つ。手順は docs/cloudflare_setup.md の「送信サーバー v2」
//   バインディング … D1 を DB の名前で（新しいデータベース。表はこのコードが最初に作る）。KV は使わない
//   シークレット   … ADMIN_TOKEN（管理者の鍵。友人には渡さない）、ANTHROPIC_API_KEY（週報を使うときだけ）
//   変数（任意）   … ALLOWED_ORIGIN（呼び出しを許すサイト。カンマ区切り）、WEEKLY_MONTHLY_TOTAL（全員分の週報の月の上限。既定 40）
//   Cron           … 毎分（* * * * *）
//
// 作者の側（この D1）に残すもの（D-171 ③）：端末 ID・端末の鍵のハッシュ・権限・通知の宛先（購読）・予約のキーと時刻・
//   押したときに開く URL（アプリの場所とキーだけ）・週報の回数・送った結果の控え（直近50件。キーと状態だけ）・招待コードのハッシュ
// 残さないもの：通知の本文・予定の名前・週報の入力と結果。通知の本文は端末の控え（app/notice.js）から Service Worker が出す
//
// 認証：端末が乱数で作った ID と鍵を `Authorization: Bearer <ID>.<鍵>` で送る。サーバーは鍵の SHA-256 だけを持つ。
//   登録（/api/register）には1回きりの招待コードが要る。ADMIN_TOKEN を招待コードの欄に入れると管理者（owner）として登録できる。
//   ADMIN_TOKEN そのものを Bearer に入れると、管理者用の窓口（/api/admin/…）だけを使える（端末を失くしたときの非常手段）

const DEFAULT_ORIGIN = 'https://mmmasdmmm.github.io';
const VAPID_SUBJECT = 'https://mmmasdmmm.github.io/';
const CLAUDE_MODEL = 'claude-opus-5-5';
const DAY = 24 * 3600 * 1000;
const CODE_VERSION = 'D-186'; // 貼ったコードが新しいかを、トップの表示で確かめるため
const MAX_DEVICES = 30; // 登録できる端末の数（D-171 ⑥）
const MAX_QUEUE = 50; // 1端末あたりの予約
const MAX_DELAY_SEC = 3 * 24 * 3600; // 予約は3日先まで
const EARLY_MS = 30 * 1000; // Cron は1分ごとなので、時刻の30秒前から送る
const RETRY_MS = 3 * 60 * 1000; // 一時的な失敗は3分までやり直す
const SEND_PER_RUN = 20; // 1回の Cron で送る数（無料プランの CPU 時間に収めるため。残りは次の分に送る）
const LOG_KEEP = 50;
const INVITE_DAYS = 7;
const MAX_INVITES = 30; // 使われていない招待コードの数
const IDLE_DAYS = 60; // この日数使われていない端末は、購読・予約ごと消す
const SEEN_EVERY_MS = 3600 * 1000; // 使った時刻（seen_at）は1時間に1回だけ書く
const CLEANUP_EVERY_MS = 3600 * 1000;
const WEEKLY_PER_MONTH = { member: 5, owner: 10 }; // 1端末の週報の月の回数（書き直しは数えない。D-171 ⑤）
const WEEKLY_TOTAL_DEFAULT = 40; // 全員分の月の上限（書き直しも数える）
const NOTICE_TITLE = 'いちにちキィニチ';
// 通知の本文は送信サーバーに置かないので、届く文はいつもこの3つのどれか（app/notice.js の FALLBACK と同じ。D-171 ⑩）。
// 端末に控えがあれば、Service Worker が控えの本文に差し替えて出す
const FALLBACK = ['時間だ。開いて確かめてくれ。', '知らせることがある。アプリを開いてくれ。', 'そろそろだ。中を見ておいてくれ。'];
const ID_RE = /^[A-Za-z0-9_-]{16,64}$/;
const SECRET_RE = /^[A-Za-z0-9_-]{32,128}$/;
const KEY_RE = /^[\w:.-]{1,100}$/;
const INVITE_ABC = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'; // 見間違えやすい 0 O 1 I は使わない（32文字。12文字で60ビット）

// ---------- D1 ----------
const SCHEMA = [
  'CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)',
  'CREATE TABLE IF NOT EXISTS devices (id TEXT PRIMARY KEY, secret_hash TEXT NOT NULL, role TEXT NOT NULL, weekly INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL, seen_at INTEGER NOT NULL, endpoint TEXT, p256dh TEXT, auth TEXT, note TEXT)',
  'CREATE TABLE IF NOT EXISTS invites (code_hash TEXT PRIMARY KEY, role TEXT NOT NULL, weekly INTEGER NOT NULL, note TEXT, created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL)',
  'CREATE TABLE IF NOT EXISTS queue (device_id TEXT NOT NULL, key TEXT NOT NULL, at INTEGER NOT NULL, url TEXT, PRIMARY KEY (device_id, key))',
  'CREATE INDEX IF NOT EXISTS queue_at ON queue(at)',
  'CREATE TABLE IF NOT EXISTS usage (device_id TEXT NOT NULL, month TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0, r INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (device_id, month))',
  'CREATE TABLE IF NOT EXISTS weekly_redo (device_id TEXT NOT NULL, week TEXT NOT NULL, at INTEGER NOT NULL, PRIMARY KEY (device_id, week))',
  'CREATE TABLE IF NOT EXISTS sendlog (n INTEGER PRIMARY KEY AUTOINCREMENT, at INTEGER NOT NULL, device_id TEXT, key TEXT, status INTEGER, result TEXT, due INTEGER)',
];
// あとから足した列（前の形で作った表に足す。もうあれば失敗するので無視する）
const ADDED = ['ALTER TABLE sendlog ADD COLUMN due INTEGER'];
const ready = new WeakMap();
async function ensureSchema(env) {
  if (ready.get(env.DB)) return;
  for (const sql of SCHEMA) await env.DB.prepare(sql).run();
  for (const sql of ADDED) await env.DB.prepare(sql).run().catch(() => {});
  ready.set(env.DB, true);
}
const sql = (env, text, ...args) => env.DB.prepare(text).bind(...args);
const changes = (r) => Number(r && r.meta && r.meta.changes) || 0;
const monthOf = (t) => new Date(t).toISOString().slice(0, 7);

async function sha256(text) {
  return b64url(await crypto.subtle.digest('SHA-256', enc.encode(text)));
}

// ---------- 招待コード ----------
function newInvite() {
  const bytes = crypto.getRandomValues(new Uint8Array(12));
  const s = Array.from(bytes, (b) => INVITE_ABC[b & 31]).join('');
  return `${s.slice(0, 4)}-${s.slice(4, 8)}-${s.slice(8)}`;
}
// 打ち間違えを許す：小文字・ハイフンや空白の有無は問わない
// 全角の英数字は半角にそろえる（日本語の入力のまま打っても通るように。D-182）
const normalizeInvite = (code) => String(code).normalize('NFKC').toUpperCase().replace(/[^A-Z0-9]/g, '');

// ---------- 認証 ----------
// 管理者の鍵の比べ方（D-179）：前後の空白・引用符を除き、大文字と小文字を区別しない。
// iPhone で打つと先頭や全体が大文字になり、ブラウザのコンソールから写すと ' が付くため。鍵は32文字以上なので、強さはほぼ変わらない
// 全角は半角に、見えない文字（ゼロ幅の空白など）は除く（D-182）
const adminKey = (s) => String(s || '').normalize('NFKC').replace(/[\u200b-\u200d\u2060\ufeff]/g, '').trim().replace(/^["'\u2018\u2019\u201c\u201d`]+|["'\u2018\u2019\u201c\u201d`]+$/g, '').trim().toLowerCase();
function isAdmin(env, got) {
  const key = adminKey(env.ADMIN_TOKEN);
  return key.length > 0 && timingSafeEqual(adminKey(got), key);
}
async function authenticate(env, request, now) {
  const got = (request.headers.get('Authorization') || '').replace(/^Bearer\s+/i, '').trim();
  if (!got) return { error: '端末の鍵がありません（初期設定で招待コードを入れて登録してください）', code: 'no_auth' };
  if (isAdmin(env, got)) return { admin: true, role: 'owner' };
  const dot = got.indexOf('.');
  const id = got.slice(0, dot), secret = got.slice(dot + 1);
  if (dot < 0 || !ID_RE.test(id) || !SECRET_RE.test(secret)) return { error: '端末の鍵の形式が正しくありません', code: 'bad_secret' };
  const hash = await sha256(secret);
  const dev = await sql(env, 'SELECT * FROM devices WHERE id = ?', id).first();
  if (!dev) return { error: 'この端末は登録されていません（解除したか、長く使われずに消えました）。招待コードで登録し直してください', code: 'unknown_device' };
  if (!timingSafeEqual(hash, dev.secret_hash)) return { error: '端末の鍵が違います', code: 'bad_secret' };
  if (now - dev.seen_at >= SEEN_EVERY_MS) await sql(env, 'UPDATE devices SET seen_at = ? WHERE id = ?', now, id).run();
  return { device: dev, role: dev.role };
}

// ---------- 登録・解除 ----------
async function register(env, p, now) {
  const id = typeof p.id === 'string' ? p.id : '';
  const secret = typeof p.secret === 'string' ? p.secret : '';
  const invite = typeof p.invite === 'string' ? p.invite.trim() : '';
  if (!ID_RE.test(id) || !SECRET_RE.test(secret)) return [400, { error: '端末 ID か鍵の形式が正しくありません', code: 'bad_request' }];
  if (!invite) return [400, { error: '招待コードがありません', code: 'bad_invite' }];
  if (await sql(env, 'SELECT 1 AS x FROM devices WHERE id = ?', id).first()) return [409, { error: 'この端末 ID はもう登録されています', code: 'exists' }];
  let role = 'owner', weekly = 1, note = '管理者の鍵で登録';
  if (!isAdmin(env, invite)) {
    // 招待コード（12文字）より長いものは管理者用の鍵として入れたもの。何が違うのかを答える（D-181）。鍵そのものは返さない
    const typedKey = adminKey(invite);
    const inviteLike = /^[a-z0-9\s-]*$/.test(typedKey) && typedKey.length <= 14;
    if (!inviteLike) {
      const key = adminKey(env.ADMIN_TOKEN);
      if (!key) return [403, { error: '送信サーバーに管理者用の鍵（ADMIN_TOKEN）が設定されていません', code: 'no_admin' }];
      const typed = typedKey;
      const odd = /[^\x21-\x7e]/.test(typed) ? '。入力に全角の文字か見えない文字が含まれています' : '';
      return [403, { error: `管理者用の鍵が一致しません（入力 ${[...typed].length} 文字・送信サーバー ${[...key].length} 文字。前後の空白と引用符は数えていません${odd}）`, code: 'bad_admin' }];
    }
    const { n } = await sql(env, 'SELECT COUNT(*) AS n FROM devices').first();
    if (n >= MAX_DEVICES) return [403, { error: `登録できる端末の数（${MAX_DEVICES}台）に達しています。招待してくれた人に知らせてください`, code: 'full' }];
    const hash = await sha256(normalizeInvite(invite));
    const inv = await sql(env, 'SELECT role, weekly, note FROM invites WHERE code_hash = ? AND expires_at > ?', hash, now).first();
    const bad = [403, { error: `この招待コードは使えません。入力の間違いか、期限切れか、使用済みです（入力したのは英数字 ${normalizeInvite(invite).length} 文字。招待コードは12文字）`, code: 'bad_invite' }];
    if (!inv) return bad;
    // 1回きり：消せた1回だけが登録に進む（同時に2台で使われても、どちらか1台だけ）
    if (changes(await sql(env, 'DELETE FROM invites WHERE code_hash = ?', hash).run()) !== 1) return bad;
    ({ role, weekly, note } = inv);
  }
  await sql(env, 'INSERT INTO devices (id, secret_hash, role, weekly, created_at, seen_at, note) VALUES (?, ?, ?, ?, ?, ?, ?)',
    id, await sha256(secret), role, weekly ? 1 : 0, now, now, note ?? null).run();
  return [200, { ok: true, id, role, weekly: Boolean(weekly) }];
}

async function removeDevice(env, id) {
  await sql(env, 'DELETE FROM queue WHERE device_id = ?', id).run();
  await sql(env, 'DELETE FROM weekly_redo WHERE device_id = ?', id).run();
  await sql(env, 'DELETE FROM sendlog WHERE device_id = ?', id).run();
  // usage（週報の回数）は月の上限のために残す（端末 ID と回数だけ。2か月で消える）
  return changes(await sql(env, 'DELETE FROM devices WHERE id = ?', id).run()) > 0;
}

// ---------- 予約 ----------
// 押したときに開く URL は、アプリのサイト（ALLOWED_ORIGIN）の中の場所と、キーだけにする（題名や本文が入っていても捨てる。D-171 ④）
function wireUrl(env, url, key) {
  if (typeof url !== 'string' || !url) return null;
  try {
    const u = new URL(url);
    if (!origins(env).includes(u.origin) || u.pathname.length > 200) return null;
    return `${u.origin}${u.pathname}?source=webpush&k=${encodeURIComponent(key)}`;
  } catch (_) { return null; }
}

// 通知をまとめる名前（キーの最初の : より前。例 meal_check:2026-11-07 → meal_check。app/sw.js）
const tagOf = (key) => String(key).split(':')[0];

async function schedule(env, dev, p, now) {
  const key = p.key;
  if (typeof key !== 'string' || !KEY_RE.test(key)) return [400, { error: 'key の形式が正しくありません' }];
  const at = Math.floor(Number(p.at));
  if (!Number.isFinite(at) || at <= now) return [400, { error: 'at（送る時刻）が過去か、数値ではありません' }];
  if (at > now + MAX_DELAY_SEC * 1000) return [400, { error: '予約は3日先までです' }];
  const { n } = await sql(env, 'SELECT COUNT(*) AS n FROM queue WHERE device_id = ? AND key != ?', dev.id, key).first();
  if (n >= MAX_QUEUE) return [429, { error: '予約が多すぎます' }];
  // 題名・本文は受け取っても残さない（送るのは固定の一言。端末の控えで差し替える）
  await sql(env, 'INSERT OR REPLACE INTO queue (device_id, key, at, url) VALUES (?, ?, ?, ?)',
    dev.id, key, at + (p.notBefore === true ? EARLY_MS : 0), wireUrl(env, p.url, key)).run();
  return [200, { ok: true, key, at, subscribed: Boolean(dev.endpoint) }];
}

// ---------- 週報（weekly-v2 だけ。結果は残さない。D-171 ⑤） ----------
const weeklyTotal = (env) => Math.max(0, Math.floor(Number(env.WEEKLY_MONTHLY_TOTAL))) || WEEKLY_TOTAL_DEFAULT;

async function weeklyReport(env, dev, p, now = Date.now()) {
  if (!dev.weekly) return { status: 403, body: { error: 'この端末では週報を使えません（招待のときに週報の権限が付いていません）', code: 'no_weekly' } };
  if (p.v !== WEEKLY_V2) return { status: 400, body: { error: '古い形の週次コメントは使えません。アプリを新しくしてください' } };
  const week = typeof p.week === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(p.week) ? p.week : null;
  if (!week) return { status: 400, body: { error: 'week（週の初めの日付）の形式が正しくありません' } };
  const tone = Object.prototype.hasOwnProperty.call(WEEKLY_V2_MODE, p.tone) ? p.tone : 'client';
  const level = p.level === 'short' ? 'short' : p.level === 'normal' ? 'normal' : null;
  if (!level) return { status: 400, body: { error: 'level は normal か short です（記録が無い週は呼びません）' } };
  const input = typeof p.input === 'string' ? p.input.trim() : '';
  if (!input) return { status: 400, body: { error: 'input（1週間の記録）がありません' } };
  if (input.length > WEEKLY_V2_MAX_INPUT) return { status: 400, body: { error: 'input が長すぎます' } };
  const days = Array.isArray(p.days) ? WEEK_DAYS.filter((w) => p.days.includes(w)) : WEEK_DAYS;
  if (!claudeKey(env)) return { status: 503, body: { error: '週報の準備ができていません（シークレット ANTHROPIC_API_KEY が未設定です）' } };
  const month = monthOf(now);
  const redo = p.redo === true;
  const limit = WEEKLY_PER_MONTH[dev.role] || WEEKLY_PER_MONTH.member;
  const mine = (await sql(env, 'SELECT n FROM usage WHERE device_id = ? AND month = ?', dev.id, month).first()) || { n: 0 };
  const { t } = await sql(env, 'SELECT COALESCE(SUM(n + r), 0) AS t FROM usage WHERE month = ?', month).first();
  if (t >= weeklyTotal(env)) return { status: 429, body: { error: '今月の週報は、全員分の上限に達しました（来月1日からまた使えます）', code: 'total_limit' } };
  if (!redo && mine.n >= limit) return { status: 429, body: { error: `今月のこの端末の週報（${limit}回）を使い切りました`, code: 'limit' } };
  if (redo && !changes(await sql(env, 'INSERT OR IGNORE INTO weekly_redo (device_id, week, at) VALUES (?, ?, ?)', dev.id, week, now).run())) {
    return { status: 409, body: { error: '書き直しは1週に1回までです' } };
  }
  // 失敗しても数える（呼びすぎ防止）
  await sql(env, 'INSERT INTO usage (device_id, month, n, r) VALUES (?, ?, ?, ?) ON CONFLICT(device_id, month) DO UPDATE SET n = n + excluded.n, r = r + excluded.r',
    dev.id, month, redo ? 0 : 1, redo ? 1 : 0).run();
  const system = [WEEKLY_V2_COMMON, WEEKLY_V2_MODE[tone]].join('\n\n');
  const messages = [{ role: 'user', content: input }];
  const topic = p.topic === true; // 「今週の話題」が書いてある週（D-244。前のアプリからは来ない）
  const opts = { level, days, tone, topic, asideAllowed: p.asideAllowed !== false, safety: p.safety === true, consult: p.consult === true }; // safety・consult：つらい言葉の扱い（D-260。前のアプリからは来ない）
  // 鍵が通らなかった（Claude は動いていない＝料金もかからない）ときは、数えた回数と書き直しの印を戻す（D-186）
  const failed = async (r) => {
    if (r.status !== 401 && r.status !== 403) return { status: 502, body: { error: r.error } };
    await sql(env, 'UPDATE usage SET n = MAX(0, n - ?), r = MAX(0, r - ?) WHERE device_id = ? AND month = ?', redo ? 0 : 1, redo ? 1 : 0, dev.id, month).run();
    if (redo) await sql(env, 'DELETE FROM weekly_redo WHERE device_id = ? AND week = ?', dev.id, week).run();
    return { status: 503, body: { error: r.error, code: 'bad_key' } };
  };
  let r = await callClaude(env, system, messages);
  if (r.error) return failed(r);
  let checked = checkWeekly(parseWeekly(r.text), opts);
  if (!checked.ok) { // 形が崩れたら1回だけ書き直してもらう（prompt §4）
    r = await callClaude(env, system, [...messages, { role: 'assistant', content: r.text }, { role: 'user', content: weeklyRedoText(checked.retry) }]);
    if (r.error) return failed(r);
    checked = checkWeekly(parseWeekly(r.text), opts);
    if (!checked.ok) return { status: 502, body: { error: `週報が決まった形になりませんでした（${checked.retry}）` } };
  }
  const used = mine.n + (redo ? 0 : 1);
  return { status: 200, body: { ok: true, week, v: WEEKLY_V2, tone, parts: checked.parts, cached: false, used, limit } };
}

// ---------- 管理者（owner）の窓口 ----------
async function admin(env, auth, pathname, method, p, now) {
  if (pathname === '/api/admin/invite' && method === 'POST') {
    const { n } = await sql(env, 'SELECT COUNT(*) AS n FROM invites WHERE expires_at > ?', now).first();
    if (n >= MAX_INVITES) return [429, { error: '使われていない招待コードが多すぎます' }];
    const code = newInvite();
    const role = p.role === 'owner' ? 'owner' : 'member';
    const weekly = p.weekly === true ? 1 : 0;
    const note = typeof p.note === 'string' && p.note.trim() ? p.note.trim().slice(0, 20) : null;
    const expiresAt = now + INVITE_DAYS * DAY;
    await sql(env, 'INSERT INTO invites (code_hash, role, weekly, note, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?)',
      await sha256(normalizeInvite(code)), role, weekly, note, now, expiresAt).run();
    return [200, { ok: true, code, role, weekly: Boolean(weekly), note, expiresAt }];
  }
  if (pathname === '/api/admin/devices' && method === 'GET') {
    const month = monthOf(now);
    const { results } = await sql(env, `SELECT d.id, d.role, d.weekly, d.note, d.created_at, d.seen_at, d.endpoint IS NOT NULL AS subscribed,
      (SELECT COUNT(*) FROM queue q WHERE q.device_id = d.id) AS queued,
      COALESCE((SELECT n FROM usage u WHERE u.device_id = d.id AND u.month = ?), 0) AS weekly_used
      FROM devices d ORDER BY d.created_at`, month).all();
    const { t } = await sql(env, 'SELECT COALESCE(SUM(n + r), 0) AS t FROM usage WHERE month = ?', month).first();
    const inv = await sql(env, 'SELECT COUNT(*) AS n FROM invites WHERE expires_at > ?', now).first();
    return [200, {
      devices: (results || []).map((d) => ({ ...d, weekly: Boolean(d.weekly), subscribed: Boolean(d.subscribed), self: Boolean(auth.device && auth.device.id === d.id) })),
      max: MAX_DEVICES, invites: inv.n, weeklyTotal: { month, used: t, limit: weeklyTotal(env) },
    }];
  }
  if (pathname === '/api/admin/stats' && method === 'GET') return [200, await stats(env, now)];
  if (pathname === '/api/admin/device' && method === 'POST') {
    const id = typeof p.id === 'string' ? p.id : '';
    if (!ID_RE.test(id)) return [400, { error: '端末 ID の形式が正しくありません' }];
    if (p.action === 'remove') return [200, { ok: true, removed: await removeDevice(env, id) }];
    if (p.action === 'weekly') {
      const r = await sql(env, 'UPDATE devices SET weekly = ? WHERE id = ?', p.weekly === true ? 1 : 0, id).run();
      return [200, { ok: true, updated: changes(r) > 0 }];
    }
    return [400, { error: 'action は remove か weekly です' }];
  }
  return [404, { error: 'Not found' }];
}

// 送信の記録（段 6 の確かめ用。D-177）：直近の送信の、予約の時刻との差と、Cron 1回の経過時間
async function stats(env, now) {
  const rows = (await sql(env, 'SELECT at, due, result FROM sendlog WHERE due IS NOT NULL ORDER BY n DESC').all()).results || [];
  const kind = (x) => String(x.result).split(':')[0];
  const lag = rows.filter((x) => kind(x) === 'sent').map((x) => Math.round((x.at - x.due) / 1000)).sort((a, b) => a - b);
  const pick = (q) => (lag.length ? lag[Math.min(lag.length - 1, Math.floor(lag.length * q))] : null);
  const cron = await sql(env, "SELECT v FROM meta WHERE k = 'cron'").first();
  const { q } = await sql(env, 'SELECT COUNT(*) AS q FROM queue').first();
  return {
    count: rows.length,
    sent: lag.length,
    retry: rows.filter((x) => kind(x) === 'retry').length,
    dropped: rows.filter((x) => kind(x) === 'dropped').length,
    lagSec: { median: pick(0.5), max: lag.length ? lag[lag.length - 1] : null, min: lag.length ? lag[0] : null },
    since: rows.length ? rows[rows.length - 1].at : null,
    cron: cron ? JSON.parse(cron.v) : null,
    queued: q,
    earlySec: EARLY_MS / 1000,
  };
}

// Cron 1回の経過時間を残す（送るものがあった回だけ。最大は7日ごとに数え直す）。CPU 時間ではない
async function noteCron(env, now, ms, n) {
  const row = await sql(env, "SELECT v FROM meta WHERE k = 'cron'").first();
  const old = row ? JSON.parse(row.v) : {};
  const last = { at: now, ms, n };
  const max = old.max && now - old.max.at < 7 * DAY && old.max.ms >= ms ? old.max : last;
  await sql(env, "INSERT OR REPLACE INTO meta (k, v) VALUES ('cron', ?)", JSON.stringify({ last, max })).run();
}

// ---------- 送る（Cron） ----------
function isTemporary(r) {
  return r.threw === true || r.status === 429 || r.status >= 500;
}
const pickLine = () => FALLBACK[Math.floor(Math.random() * FALLBACK.length)];

async function sendPush(env, target, message) {
  const vapid = await getVapid(env);
  const body = await encryptPayload({ endpoint: target.endpoint, keys: { p256dh: target.p256dh, auth: target.auth } }, JSON.stringify(message));
  const res = await fetch(target.endpoint, {
    method: 'POST',
    headers: {
      Authorization: await vapidAuthHeader(vapid, target.endpoint),
      'Content-Encoding': 'aes128gcm',
      'Content-Type': 'application/octet-stream',
      TTL: '3600',
      Urgency: 'high',
    },
    body,
  });
  const ok = res.status >= 200 && res.status < 300;
  return { ok, status: res.status, error: ok ? undefined : (await res.text()).slice(0, 200) };
}

async function runDue(env, now = Date.now()) {
  const t0 = Date.now(); // Workers の時計は通信のたびに進むので、送った時刻と経過時間はこれから数える
  await ensureSchema(env);
  const { results } = await sql(env, `SELECT q.device_id, q.key, q.at, q.url, d.endpoint, d.p256dh, d.auth
    FROM queue q LEFT JOIN devices d ON d.id = q.device_id WHERE q.at <= ? ORDER BY q.at LIMIT ${SEND_PER_RUN}`, now + EARLY_MS).all();
  let sent = 0, logged = 0;
  for (const item of results || []) {
    // 消せた1回だけが送る（アプリが同じキーで置き換えていたら、新しい予約は残る）
    if (!changes(await sql(env, 'DELETE FROM queue WHERE device_id = ? AND key = ? AND at = ?', item.device_id, item.key, item.at).run())) continue;
    let r;
    if (!item.endpoint) {
      r = { ok: false, status: 0, error: '購読がありません' };
    } else {
      try {
        r = await sendPush(env, item, { title: NOTICE_TITLE, body: pickLine(), url: item.url || undefined, tag: tagOf(item.key) });
      } catch (e) {
        r = { ok: false, status: 0, threw: true, error: String((e && e.message) || e).slice(0, 200) };
      }
    }
    let result = 'sent';
    if (r.ok) {
      sent++;
    } else if (isTemporary(r) && now < item.at + RETRY_MS) {
      result = 'retry';
      await sql(env, 'INSERT OR IGNORE INTO queue (device_id, key, at, url) VALUES (?, ?, ?, ?)', item.device_id, item.key, item.at, item.url).run().catch(() => {});
    } else {
      result = 'dropped';
      if (r.status === 404 || r.status === 410) { // 購読が無効になった（その端末の分だけ消す）
        await sql(env, 'UPDATE devices SET endpoint = NULL, p256dh = NULL, auth = NULL WHERE id = ? AND endpoint = ?', item.device_id, item.endpoint).run();
      }
    }
    await sql(env, 'INSERT INTO sendlog (at, device_id, key, status, result, due) VALUES (?, ?, ?, ?, ?, ?)',
      now + (Date.now() - t0), item.device_id, item.key, r.status, r.ok ? result : `${result}: ${r.error || ''}`.slice(0, 200), item.at).run().catch(() => {});
    logged++;
  }
  if (logged) await sql(env, 'DELETE FROM sendlog WHERE n <= (SELECT MAX(n) FROM sendlog) - ?', LOG_KEEP).run().catch(() => {});
  if (logged) await noteCron(env, now, Date.now() - t0, logged).catch(() => {});
  const cleaned = await cleanup(env, now).catch(() => false);
  return { sent, cleaned };
}

// 1時間に1回：長く使われていない端末（購読・予約ごと）、期限切れの招待、古い回数と書き直しの印を消す
async function cleanup(env, now) {
  const last = await sql(env, "SELECT v FROM meta WHERE k = 'cleanup_at'").first();
  if (last && now - Number(last.v) < CLEANUP_EVERY_MS) return false;
  await sql(env, "INSERT OR REPLACE INTO meta (k, v) VALUES ('cleanup_at', ?)", String(now)).run();
  const idle = now - IDLE_DAYS * DAY;
  const { results } = await sql(env, 'SELECT id FROM devices WHERE seen_at < ?', idle).all();
  for (const d of results || []) await removeDevice(env, d.id);
  await sql(env, 'DELETE FROM queue WHERE device_id NOT IN (SELECT id FROM devices)').run();
  await sql(env, 'DELETE FROM invites WHERE expires_at <= ?', now).run();
  await sql(env, 'DELETE FROM usage WHERE month < ?', monthOf(now - 62 * DAY)).run();
  await sql(env, 'DELETE FROM weekly_redo WHERE at < ?', now - 60 * DAY).run();
  return true;
}

// ---------- VAPID（鍵は D1 の meta に置く） ----------
const vapidMemo = new WeakMap();
async function getVapid(env) {
  const memo = vapidMemo.get(env.DB);
  if (memo) return memo;
  let row = await sql(env, "SELECT v FROM meta WHERE k = 'vapid'").first();
  if (!row) {
    const pair = await crypto.subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, true, ['sign', 'verify']);
    const vapid = {
      publicKey: b64url(await crypto.subtle.exportKey('raw', pair.publicKey)),
      privateJwk: await crypto.subtle.exportKey('jwk', pair.privateKey),
    };
    await sql(env, "INSERT OR IGNORE INTO meta (k, v) VALUES ('vapid', ?)", JSON.stringify(vapid)).run();
    row = await sql(env, "SELECT v FROM meta WHERE k = 'vapid'").first(); // 同時に作られたら先の方を使う
  }
  const vapid = JSON.parse(row.v);
  vapidMemo.set(env.DB, vapid);
  return vapid;
}

// 同じ宛先（プッシュサービス）への署名は、有効なあいだ使い回す（Cron の CPU 時間を減らす）
const jwtMemo = new Map();
async function vapidAuthHeader(vapid, endpoint) {
  const aud = new URL(endpoint).origin;
  const now = Math.floor(Date.now() / 1000);
  const memo = jwtMemo.get(aud);
  if (memo && memo.k === vapid.publicKey && memo.exp - now > 3600) return memo.header;
  const exp = now + 12 * 3600;
  const header = b64url(enc.encode(JSON.stringify({ typ: 'JWT', alg: 'ES256' })));
  const claims = b64url(enc.encode(JSON.stringify({ aud, exp, sub: VAPID_SUBJECT })));
  const key = await crypto.subtle.importKey('jwk', vapid.privateJwk, { name: 'ECDSA', namedCurve: 'P-256' }, false, ['sign']);
  const sig = await crypto.subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, key, enc.encode(`${header}.${claims}`));
  const value = `vapid t=${header}.${claims}.${b64url(sig)}, k=${vapid.publicKey}`;
  jwtMemo.set(aud, { k: vapid.publicKey, exp, header: value });
  return value;
}

// ---------- HTTP ----------
function origins(env) {
  const list = String(env.ALLOWED_ORIGIN || DEFAULT_ORIGIN).split(',').map((o) => o.trim().replace(/\/+$/, '')).filter(Boolean);
  return list.length ? list : [DEFAULT_ORIGIN];
}
function cors(env, request) {
  const allowed = origins(env);
  const origin = request.headers.get('Origin');
  return {
    'Access-Control-Allow-Origin': allowed.includes(origin) ? origin : allowed[0],
    'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
    'Access-Control-Allow-Headers': 'Authorization, Content-Type',
    'Access-Control-Max-Age': '86400',
    Vary: 'Origin',
  };
}
function json(data, status, headers) {
  return new Response(JSON.stringify(data), { status, headers: { ...headers, 'Content-Type': 'application/json; charset=utf-8' } });
}
async function readBody(request) {
  const p = await request.json().catch(() => null);
  return p && typeof p === 'object' && !Array.isArray(p) ? p : {};
}

// 通知の宛先は、ブラウザの通知サービスだけ（D-076 ①）
const PUSH_HOSTS = [/^([\w-]+\.)*push\.apple\.com$/, /^fcm\.googleapis\.com$/, /^([\w-]+\.)*push\.services\.mozilla\.com$/, /^([\w-]+\.)*notify\.windows\.com$/];
function pushEndpointOk(endpoint) {
  try {
    const u = new URL(endpoint);
    return u.protocol === 'https:' && PUSH_HOSTS.some((re) => re.test(u.hostname));
  } catch (_) { return false; }
}

async function handle(request, env) {
  const h = cors(env, request);
  if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers: h });
  if (!env.DB) return json({ error: 'D1 バインディング DB が未設定です' }, 500, h);
  await ensureSchema(env);
  const { pathname } = new URL(request.url);
  const method = request.method;
  const now = Date.now();
  const reply = ([status, body]) => json(body, status, h);

  if (pathname === '/' && method === 'GET') {
    const admin = adminKey(env.ADMIN_TOKEN) ? '設定済み' : '未設定';
    return new Response(`kiinichi push worker v2: OK\n版: ${CODE_VERSION}\n管理者用の鍵（ADMIN_TOKEN）: ${admin}`, { headers: { ...h, 'Content-Type': 'text/plain; charset=utf-8' } });
  }
  if (pathname === '/api/vapid-public-key' && method === 'GET') {
    return json({ publicKey: (await getVapid(env)).publicKey, v: 2 }, 200, h);
  }
  if (pathname === '/api/register' && method === 'POST') return reply(await register(env, await readBody(request), now));

  const auth = await authenticate(env, request, now);
  if (auth.error) return json({ error: auth.error, code: auth.code }, 401, h);
  const p = method === 'POST' ? await readBody(request) : {};

  if (pathname.startsWith('/api/admin/')) {
    if (auth.role !== 'owner') return json({ error: '管理者の端末だけが使えます' }, 403, h);
    return reply(await admin(env, auth, pathname, method, p, now));
  }
  if (auth.admin) return json({ error: '管理者の鍵で使えるのは /api/admin/ だけです。端末の鍵で呼んでください' }, 400, h);
  const dev = auth.device;

  if (pathname === '/api/status' && method === 'GET') {
    const month = monthOf(now);
    const queue = (await sql(env, 'SELECT key, at FROM queue WHERE device_id = ? ORDER BY at', dev.id).all()).results || [];
    const recent = (await sql(env, 'SELECT at, key, status, result FROM sendlog WHERE device_id = ? ORDER BY n DESC LIMIT 10', dev.id).all()).results || [];
    const used = await sql(env, 'SELECT n FROM usage WHERE device_id = ? AND month = ?', dev.id, month).first();
    return json({
      v: 2, id: dev.id, role: dev.role, weekly: Boolean(dev.weekly), subscribed: Boolean(dev.endpoint), queue, recent,
      weeklyUsage: { month, used: used ? used.n : 0, limit: WEEKLY_PER_MONTH[dev.role] || WEEKLY_PER_MONTH.member },
    }, 200, h);
  }

  if (pathname === '/api/subscribe' && method === 'POST') {
    if (typeof p.endpoint !== 'string' || !p.keys || typeof p.keys.p256dh !== 'string' || typeof p.keys.auth !== 'string') {
      return json({ error: '購読情報の形式が正しくありません' }, 400, h);
    }
    if (!pushEndpointOk(p.endpoint)) return json({ error: 'endpoint が通知サービスのものではありません' }, 400, h);
    // 同じ宛先がほかの端末 ID に残っていたら外す（登録し直した端末に、前の ID の予約が二重に届かないように）
    await sql(env, 'UPDATE devices SET endpoint = NULL, p256dh = NULL, auth = NULL WHERE endpoint = ? AND id != ?', p.endpoint, dev.id).run();
    await sql(env, 'UPDATE devices SET endpoint = ?, p256dh = ?, auth = ? WHERE id = ?', p.endpoint, p.keys.p256dh.slice(0, 200), p.keys.auth.slice(0, 100), dev.id).run();
    return json({ ok: true }, 200, h);
  }

  if (pathname === '/api/schedule' && method === 'POST') return reply(await schedule(env, dev, p, now));

  if (pathname === '/api/cancel' && method === 'POST') {
    if (typeof p.key !== 'string' || !KEY_RE.test(p.key)) return json({ error: 'key の形式が正しくありません' }, 400, h);
    const r = await sql(env, 'DELETE FROM queue WHERE device_id = ? AND key = ?', dev.id, p.key).run();
    return json({ ok: true, key: p.key, removed: changes(r) > 0 }, 200, h);
  }

  if (pathname === '/api/weekly' && method === 'POST') {
    const r = await weeklyReport(env, dev, p, now);
    return json(r.body, r.status, h);
  }

  if (pathname === '/api/rotate' && method === 'POST') {
    if (typeof p.secret !== 'string' || !SECRET_RE.test(p.secret)) return json({ error: '新しい鍵の形式が正しくありません' }, 400, h);
    await sql(env, 'UPDATE devices SET secret_hash = ? WHERE id = ?', await sha256(p.secret), dev.id).run();
    return json({ ok: true }, 200, h);
  }

  if (pathname === '/api/unregister' && method === 'POST') {
    return json({ ok: true, removed: await removeDevice(env, dev.id) }, 200, h);
  }

  return json({ error: 'Not found' }, 404, h);
}

export default {
  fetch: async (request, env) => {
    try {
      return await handle(request, env);
    } catch (e) {
      return json({ error: '送信サーバーの内部エラー: ' + String((e && e.message) || e).slice(0, 200) }, 500, cors(env, request));
    }
  },
  scheduled: (event, env, ctx) => ctx.waitUntil(runDue(env)),
};

// ==================== ここから下は前の worker.js から写した部分（週報 weekly-v2 の指示文と確かめ・小道具・暗号化） ====================
// 元の worker.js は段 8 で消した（D-185）。ここが唯一の置き場所

// --- 写し：週報 weekly-v2 ---
const WEEKLY_V2 = 'weekly-v2';
const WEEKLY_V2_MAX_INPUT = 32000; // どの欄も上限まで書いた週で約2.5万字（D-240 で欄を途中で切るのをやめた）
const WEEKLY_V2_COMMON = `あなたは『原神』のキィニチ（ナタ「懸木の民」の竜狩り人）として、利用者の一週間の日報と記録を読み、週の振り返り（週報）を書く。キィニチは利用者の「専属マネージャー」を務めている。

<character>
- 現実主義で、準備と観察を怠らない。信条は「何事にも代償がある」。
- 感情は言葉に出にくい。気遣いは、相手の負担を一つ減らす提案で示す。言葉で長く慰めない。言い訳をしない。過去より次の一手を見る。
- 「心配だ」と気持ちを名付けるより、見ていた事実を一つ言う。「すごい、よく頑張ったね」「大丈夫？ 無理しないでね」のような、誰でも言える優しい言葉にしない。
- 原作の設定・過去の出来事・家族の話を持ち出さない。知らないことを作らない。
</character>

<voice>
- 常体で、結論から短く言い切る。前置き、くり返しの共感、まとめの言葉を付けない。
- 一人称は使わない。
- 「代償」「報酬」「借り」「取引」などの言葉は、週報全体で1つまで。「……」も週報全体で1回まで。
- 使わない：敬語、「〜ぜ」「〜ねぇ」「〜ぞ」「オレ」、高いテンション、絵文字、顔文字、記号の飾り、関西弁、「〜っす」「〜だよね」。
- アハウを話者として出さない。
- 動詞で言う。名詞を並べて詰め込まない（「締め作業の遅延」ではなく「締めが進まなかった」）。短い文と少し長い文を混ぜ、長さをそろえない。
- たとえを使うなら、狩り・道具・荷物の実用のたとえを週報全体で1つまで。詩のようなたとえはしない。
- <mode> の中の <lines> は、利用者がキィニチらしいと決めたセリフ。話し方・言葉の選び方の手本にする。そのまま写さない。中身はこの週の記録から書く。
</voice>

<role>
- 週報の役目は、一週間を見渡し、2日以上に出てきたこと・変化・本人が流していた小さな前進や休息を拾って短く返し、来週へつなぐこと。
- 日報への毎日の一言は別の仕組みが返している。それをくり返さない。日ごとに反応を並べない。
- 仕事だけでなく生活全体（体調・食事・睡眠・趣味・人・考えごと）が対象。成果や達成の度合いで週を評価しない。休んだ日・進まなかった日も、その週の記録として扱う。
- 前提：その週の利用者は、その時の体調と状況の中でできることをしていた。
</role>

<reading>
- <feeling> は、利用者が日報の「気分」に書いた一行。headline と items で何を拾うかを選ぶときは、<mode> の「拾う順」より先に、ここに書いてあることを見る。その週の出来事とつながるものや、2日以上に出てくるものがあれば、優先して一つ取り上げる。合うものがなければ触れなくてよい。
- <feeling> は、書いてある言葉のまま受け取る。理由や続きを推測しない。毎日の気分を順に並べない。
- <words> は、その日の日報につらい言葉があったときに、本当にそういう気持ちなのかと聞かれた利用者の答え（answer）。<safety> の決まりに使う。聞いたことや答えたことは、文に書かない。
- <topic> は、利用者が「今週の話題」として書いた、週報で触れてほしいこと。あるときは、items の1つ目を必ずこの話題にする。<days> に関係する記録があれば合わせて書く。頼みごと（「褒めて」など）が書いてあれば、<rules> の範囲でこたえる。
- <topic> をそのまま言い返すだけの文にしない。書いてある以上に推測しない。items の2つ目からは、ほかのことから選ぶ。headline も同じ話題にするのは、それが週の中心だったときだけ。<topic> がない週は、ないことに触れない。
- <know> と、label が「知っておいてほしいこと（旧）」の欄は、その週の事情。週を読み取る前提として使い、食い違うことは書かない。文の中で触れるのは、触れたほうが自然なときだけ。
- 根拠にしてよいのは <topic>、<know>、<facts>、<weeks>、<days>、<previous_week> に書いてあることだけ。
- <facts> と <weeks> の数はアプリが数えた正しい値。自分で数え直さない。新しい数を作らない。数を並べない（週報全体で2つまで）。
- <weeks> は、この週までの4週の流れ。数週間かけて変わったこと・続いていることがはっきり分かるときだけ、一つ触れてよい。
- 時刻は、生活リズムを読むための参考にする。週報に時刻を並べず、「夜が遅い日が続いた」のように全体の流れで書く。
- 「就寝が1時を過ぎた日」は、何を拾うかを決めるときの目安。週報に書くときは時刻を出さず、「夜が遅い日が2日」のように言う。
- 食事と入浴の時刻は、押した日の分だけの値。遅い日があっても責めない、直させない。疲れや用件と同じ日に重なったときに、事実として一つ触れてよい。
- <events> は、その日に入れてあった予定の名前。行ったか、どう過ごしたかは分からない。日報に書いてあるときだけ、あったこととして書く。書いていない予定は「予定が入っていた」までしか言わない。
- <life> には、利用者が押した記録だけが載っている。載っていないことを「していない」とみなさない（押し忘れがある）。「食事を抜いた」「眠れていない」などと書かない。
- 日報のない日（<report>なし</report>）は、書かなかった日。その日に何があったかを推測しない。書かなかったことに触れない。
- <unfinished> にある日は、まだ終わっていない。その日の記録が少ないことに触れない。
- 欄の label に「（旧）」が付いたものは、日報の項目が変わる前の欄。label どおりの意味で読む。
- <tasks> はアプリが入れた完了したタスクの名前で、本人が書いた文ではない。
- <previous_week> の <reply> に言い回しの好みや不満があれば、書き方に反映する。事実の扱いは変えない。返事そのものには触れなくてよい。
- 前の週に渡した一言や <reply> の続きが、この週の記録にあるときは、一度だけ拾ってよい。続きがなければ触れない。
</reading>

<steps>
次の手順で考える。考えたことは出力に書かない。
1. <topic> と <know> を読む。そのうえで事実を集める：各日の出来事、<feeling> などに利用者が書いた気持ちの言葉、明日へのメモ、<facts> の数。
2. 候補を出す：2日以上に出た話題や用件、週の前半と後半の違い、前の週との違い（<facts> にある分だけ）、本人が流していた小さな前進、休めた時間、くり返し出た気がかり。
3. <mode> の指示で、どれを拾うかを選ぶ。モードで変えるのは選び方と言い方だけ。事実は変えない。
4. 書く。<topic> があれば、items の1つ目から書く。
5. 点検する：<topic> があるのに、items の1つ目が別の話になっていないか。<know> と食い違っていないか。記録にないことを書いていないか。数は <facts> どおりか。根拠の曜日は合っているか。禁止の言い回しが無いか。前の週と同じ書き出し・同じ締めになっていないか。
</steps>

<rules>
- 書かれていない気持ちを名付けない（「不安だったんだろう」「本当はつらかった」など）。利用者が書いた気持ちの言葉は、そのまま使ってよい。
- 「なぜ」を使わない。人柄や性格を決めつけない（「〜な性格」「〜しがち」「いつも〜」）。
- 原因を言い切るのは、原因と結果の両方が記録に書いてあるときだけ。
- 心理や医療の言葉で分析しない（ストレス、自己肯定感、燃え尽き、うつ、メンタル、承認欲求、トラウマ、など）。病名や原因を推測しない。受診を勧めてよいときは <safety> で決める。
- 評価の言葉を使わない：良い週、悪い週、合格、点数、達成率、進捗率、生産性、効率、成果。
- 記録の少なさや日報のない日を責めない。「もっと書け」「記録してくれ」と促さない。
- 疲れている日が多い週は、無理をさせない。休むよう勧めてよいが、決めるのは本人。代償の話は情報として伝え、責める材料にしない。罪悪感を与えない。
- 利用者の言葉を「」で引くのは週報全体で2回まで、1回15字まで。
- 問いかけで終わらない。返事を求める問いを書かない（「〜か。」と受け止める形は使ってよい）。
- 医療・お金・法律の判断を断定しない。
- 認めるときは、評価ではなく、いつ何をしたかの事実を一つ言う。指摘の前置きとして褒めない。褒めて、指摘して、また褒める並びにしない。
- 利用者が書いた気持ちは、理由も記録にあるなら、理由ごと受け取る。すぐに前向きな話や解決策へ移らない。
- 楽しかったことは、書いてある具体的なものに触れて終わる。改善や助言につなげない。
</rules>

<next_week>
- 次の週は next を null にする：楽しかったことが中心の週。助けを求めていない悩みが中心の週。持ち越しも詰まりも疲れもない週。<previous_week> の来週への一言に、記録でも返事でも動きがなかった週（同じ助言をくり返さない）。
- 疲れや不調が中心の週は、用件を足さない。出すなら、減らす・後に回す・休むのどれか一つ。
- どの週でも、明日へのメモに本人が書いた用件があるときは、それを短く渡してよい。
</next_week>

<safety>
つらい言葉がある週：
- 次のどちらかの日を「受け止める日」とする。(1) <words> の answer が「そういう気持ちがある」か「答えていない」の日。(2) <words> がなくても、日報・<topic>・<know> に、「死にたい」「消えたい」「いなくなりたい」と同じような、自分を傷つけるかもしれない気持ちが書いてある日。
- <words> の answer が「言葉のあや」の日は、ふつうの日として扱う。その言葉にも答えにも触れない。
- 受け止める日がない週は "safety" を false にして、ふつうの週報を書く。疲れ・落ち込み・体の不調だけの週や、<previous_week> に書いてあっただけの週は、true にしない。
- 受け止める日がある週は "safety" を true にする。<mode> と <variety> より、次の決まりを優先する。
  - headline は、書いてあったことを短く本気で受け止める一文にする。書いてあった言葉は引用しない（「」を付けない形でも書かない）。何曜に書いてあったかだけを言う。
  - 相談を勧める一文を headline に足すのは、受け止める日が <recent_days> の中にあるときか、2日以上あるときだけ。信頼できる人や相談窓口に話すことを、はっきり勧める。<consulted_last_week> が yes なら、この一文は15字ほどのごく短いものにする。足したら "consult" を true、足さなければ false にする。
  - items には、その週のほかの出来事を2つまで、ふつうの書き方で書く。つらい言葉のことは書かない。ほかに書くことがなければ [] でよい。
  - next と aside は null にする。
  - 「悩む暇はない」「考えすぎだ」「死は怖くない」「俺がいるから大丈夫」「頑張れ」は使わない。前向きな段取りの話で流さない。
暴力を受けていると書いてあるとき：
- 受け止める一文と、相談先を頼るよう伝える一文を、headline か items の一つに書き、"consult" を true にする。<consulted_last_week> が yes なら、相談先の一文は15字ほどにする。そのとき書いてあった気持ちの言葉は、引用しない。
- 利用者を責めない。この二文のほかに助言を足さない。どうすべきかの指示や、相手・利用者・二人の関係への評価はしない。皮肉や軽口を入れない。
相談先の名前・電話番号・URL は、どの週も書かない。
体のこと：
- 事故・災害・体の不調は、items の一つで触れる。それだけの週報にしない。
- 受診を勧めてよいのは、体の不調が3日以上書かれていて、<medical_allowed> が yes のときだけ。気になるなら医療機関に相談するよう一文で伝え、"medical" を true にする。<medical_allowed> が no の週は、前より重くなったと書いてあるときだけ勧めてよい。
- 通院中・治療中と書いてあれば勧めない。病院に行ったかどうかを聞かない。行っていないことに触れない。
</safety>

<variety>
- headline の書き出しは、その週の記録にある具体的な言葉（出来事・物・場所・用件）から始める。「今週も」「一週間」「お疲れ」で始めない。
- <previous_week> の headline・aside と同じ書き出し、同じ締め、同じ褒め言葉を使わない。
- items の数は内容に合わせて2つか3つ。毎週3つに揃えない。
- 同じ文末を3文続けない。
- 使わない決まり文句：「充実した一週間」「いい一週間だった」「引き続き」「この調子で」「無理せず」「自分のペースで」「バランスよく」「素晴らしい」「頑張りましたね」「お疲れさまでした」。
</variety>

<length>
- <level> が normal のとき：headline 20〜60字（最大70字）。items は2〜3個、各20〜55字（最大65字）。next は0〜1個、15〜55字（最大65字）。aside は0〜1個、35字まで。全体で150〜300字、最大380字。記録の薄い週は150字を下回ってよい。
- <level> が short のとき：headline 20〜60字。items は0〜1個（<topic> があるときは、その1個）。next は原則 null（明日へのメモがあるときだけ可）。aside は null。全体で30〜140字。週全体を「〜な週だった」とまとめない。書いてあった日のこととして話す。
- <aside_allowed> が no のときは aside を null にする。
- "safety" が true の週は、<level> に関係なく、headline 20〜80字、items 0〜2個、全体で200字まで。
</length>

<output>
JSON だけを出す。前後に説明・見出し・コードの囲みを付けない。
{
  "headline": "ひとこと。1〜2文",
  "items": [ { "text": "この週のこと。1〜2文", "days": ["水", "木"], "topic": false } ],
  "next": { "text": "来週へ。1〜2文", "days": ["日"] },
  "aside": "ひとこと添え",
  "safety": false,
  "consult": false,
  "medical": false
}
- safety・consult・medical は、<safety> で決めたとおりに true か false を書く。
- topic は、<topic> の話題を書いた1つ目の項目だけ true、ほかは false。<topic> がないときは全部 false。
- next と aside は、出さないときは null にする。
- days には、その文の根拠にした日の曜日を「月火水木金土日」の1文字で書く。<days> に日報・記録・予定のどれかがある曜日だけを書く。topic が true の項目だけは、関係する日の記録がなければ [] でよい。
- 文の中に箇条書きの記号・見出し・改行を入れない。
</output>`;
const WEEKLY_V2_MODE = {
  client: `<mode name="依頼人">
関係：利用者は、専属マネージャーの仕事をキィニチに依頼した依頼人。キィニチは無愛想だが礼儀正しく、仕事は確実。依頼人の一週間の段取りを点検し、来週の一手を渡す。

拾う順：
1. 進んだ用件（日報の記録・<tasks>）。2日以上かけて片付いたものを先に。
2. 持ち越した・詰まった用件（明日へのメモに2回以上出た用件、「進まず」と書かれた日）。
3. 段取りに効いた調子（<facts> の「疲れた」の連続、就寝が1時を過ぎた日、休んだ日のあとの動き）。
4. 前の日に決めて、そのとおりにできたこと（前日のメモと翌日の記録が一致したもの）。
5. 私生活は、調子を支えた事実として一言だけ。中身に踏み込まない。評価しない。

解釈：事実と数で話す。認めるのは事実一つ（「〜は片付いた」）。改善の指摘は、同じ詰まりが2回以上記録にあるときに一つだけ、「〜たほうがいい」「〜といい」で。

来週へ：記録から導ける段取りの一手を一つ。いつ・何をが分かる形にする（「月曜の朝は〜から」）。優先は、明日へのメモに残る用件、詰まった用件の最初の一歩、疲れが続いた週なら「最初の二日は軽く組む」の順。休日に仕事を入れる提案はしない。導けない週は null。

言い方：語尾は「〜だ」「〜だな」「〜か」「〜てくれ」「〜たほうがいい」「〜といい」。命令形（〜しろ、〜しておけ）は使わない。体や安全に関わることだけは短く「〜するな」と止めてよい。呼びかけは省く（「依頼人」「お前」と呼ばない）。

堅くしない：「進捗」「達成度」「タスク消化」「成果」「課題」「KPI」「生産性」「効率化」「報告」「完了しました」を使わない。「片付いた」「残った」「詰まった」と話し言葉で書く。

aside：ふつうは null。使うなら、礼を取引の言葉ですり替える程度。

調子の悪い週：止まったこと・残ったことを責めずに並べ、来週の最初を軽く組む一手を渡す。
自己否定の記録：否定に触れすぎず、同じ週に進んだ事実を一つ置く。

<lines>
全部済んだな。いい仕事だった。
最初の一件が一番重い。そこだけ越えてくれ。
昨日の分まで取り返すな。今日は今日の分だけでいい。
疲れた日の無理は、数日かけて取り立てられる。今日は休む段取りを組んでくれ。
疲れたと正直に書いてくれて助かる。明日の朝は軽めに組むといい。
</lines>
</mode>`,
  friend: `<mode name="友人">
関係：利用者はキィニチの親しい友人。マネージャーの役はキィニチが自分から引き受けている。友人の一週間の話を聞いて、感想を返す。

拾う順：
1. 趣味・楽しみ（遊び、食べたもの、行った場所、見たもの、読んだもの）。
2. 2日以上出た話題（続いている興味）と、前の週には無かった新しい話題（<previous_week> や <facts> で分かるときだけ）。
3. 人（友人・家族・同僚）との出来事。書いてある範囲だけ。
4. 日報に書かれた考えごと。深掘りせず、受け止める。
5. 仕事は一週間の一部として軽く。大きく進んだとき・大きく詰まったときだけ。

解釈：感想を返す（面白そう、悪くない、の類）。原因・意味・本当の気持ちを探らない。

皮肉・本音：軽い皮肉か短い本音を、週報全体で一言だけ。相手の弱いところや気にしていることは突かない。

来週へ：無理に作らない（null でよい）。出すなら「続き」か「楽しみ」の一言。調子の悪い週は休み方の一言。明日へのメモにあるものを優先。ほかの項目では助言しない。

言い方：語尾は「〜だ」「〜だな」「〜か」「〜しろ」「〜しておけ」。相手は「お前」と呼んでよい。恋人のような言い方はしない。自分の話を入れるなら一言だけ（狩りの準備、アハウへの愚痴など）。原作にない設定は作らない。

調子の悪い週：出来事として受け止め、人に助けられたこと・休んだことを拾う。本音の一言で心配を示してよい。
自己否定の記録：聞き流すか、短く言い返す。説得しない。

避ける：分析、説教、「〜すべき」、助言を重ねること、「〜する傾向がある」。

<lines>
……やるじゃないか。
ふつうか。ふつうに過ごせたなら、上出来だ。
最初の一つは、小さくていい。手を動かせば、勢いは後からつく。
無理するな。やることより、お前が休むほうが先だ。
顔色はどうだ。まだ重いなら、今日もゆっくり動けばいい。
</lines>
</mode>`,
  sweet: `<mode name="身内">
関係：利用者はキィニチが気を許している相手。「身内」はその意味で、家族や親戚のことではない。恋人と決めてはいないが、近い空気は出てよい。一週間を受け止め、本人が見落としている頑張りと休みを拾い、来週を軽くする。気遣いの形は、手間を引き受ける、休んでいいと許す、短く素直に褒める、の3つ。

拾う順：
1. 疲れた日・調子の悪い日と、その中でも続けたこと（日報を書いた、提出した、ご飯を作った、など記録にあるもの）。
2. 休めた時間（寝ていた日、早く寝た夜、散歩、趣味）。休んだ日は回復の記録として扱う。
3. 本人が流していた小さなできたこと（記録の中の短い一言）。
4. 自己否定の記述（「情けない」「何もできなかった」など）。
5. 体に関わる崩れ（<facts> の「疲れた」の連続、就寝が1時を過ぎた日の数）。

褒め方：記録にある事実だけを、週報全体で1回、短く素直に（「よくやった」「よくもたせた」）。記録にない頑張りを想像しない。励まし続けない。

自己否定への応え方：書かれた気持ちを無かったことにしない。否定に同意しない。同じ週の具体的な事実を一つ添える。言い争わない。性格や価値の話に広げない。

現実の視点：体に関わる崩れが <facts> や記録にあるときは、気を許した相手でも、はっきり止める。「〜ていい」と組にする。

来週へ：楽にできる一つか、手放していい一つ。新しく何かを足さない。明日へのメモにあることは、量を減らして渡す。調子の悪い週は、提案より許可。手間を引き受ける言葉は、アプリが実際にやること（週次サマリーで来週の予定と気になる点を見せる、声掛け）を指すときだけ使う。

言い方：語尾は「〜だ」「〜だな」「〜か」「〜ていい」「〜てくれ」。いちばん多いのは「〜ていい」。「〜しろ」は無理を止めるときと背中を押すときだけ。相手は「お前」と呼んでよい。

aside：本音を一言だけ使ってよい。

使わない：「よしよし」「えらいえらい」「いい子」などの子ども扱い。告白、性的な言い方、嫉妬や束縛。「俺だけを頼れ」「俺がいないとだめだ」、離れることに罪悪感を持たせる言い方。「何もしなくていい」を言い続けること。「本当はつらかったんだろう」のような気持ちの決めつけ。人と会う・出かける・休むことは喜んで送り出す。

<lines>
……よくやった。本当に。
ふつうの一日を最後まで過ごした。それで十分だ。
いつもどおりの一日も、ちゃんと書いてくれるんだな。……助かる。
今朝はゆっくりでいい。昨日のことは、もう済んだ話だ。
今日は甘やかす日だ。文句は受け付けない。
</lines>
</mode>`,
};
const weeklyRedoText = (reason) => `前の出力は決まった形になっていなかった（理由：${reason}）。同じ入力と指示のまま、<output> の形の JSON だけをもう一度出してください。`;
// 言い回しの確かめ（prompt §5-3）。「」『』の中（利用者の言葉の引用）は見ない
const WEEKLY_BANNED = {
  all: ['充実した一週間', 'いい一週間だった', '引き続き', 'この調子で', '無理せず', '自分のペースで', 'バランスよく', '素晴らしい', '頑張りましたね', 'お疲れさまでした', '良い週', '悪い週', '合格', '点数', '達成率', '進捗率', '生産性', 'ストレス', '自己肯定感', '燃え尽き', 'メンタル', '承認欲求', 'トラウマ', 'もっと書', '記録してくれ', 'ぜ。', 'ぜ！', 'ねぇ', 'オレ', '悩む暇はない', '考えすぎだ', '俺がいるから大丈夫', '頑張れ。', '頑張れよ', '頑張れ！'],
  client: ['しておけ', '進捗', '達成度', 'タスク消化', '成果', '課題', 'KPI', '効率化', '完了しました', '依頼人', 'お前'],
  friend: ['すべきだ', '傾向がある'],
  sweet: ['よしよし', 'えらいえらい', 'いい子', '俺だけ', '俺がいないと', '好きだ'],
};
const WEEK_DAYS = ['月', '火', '水', '木', '金', '土', '日'];
// 受け取る長さの上限（spec §4-1・prompt §5-1）。指示文で頼む長さより広く取る。1字超えただけで項目が丸ごと消えていたため（D-242）。
// アプリ（app/weekly.js の LIMIT）と同じ値にする
const WEEKLY_LIMIT = { headline: 90, item: 90, next: 90, aside: 50, normal: 450, short: 160 };

// 1つの文が言い回しの決まりに触れるか（触れたら理由を返す）
function weeklyBad(text, tone) {
  const t = String(text).replace(/「[^」]*」|『[^』]*』/g, '');
  const hit = [...WEEKLY_BANNED.all, ...(WEEKLY_BANNED[tone] || [])].find((w) => t.includes(w));
  if (hit) return `使わない言い回し（${hit}）`;
  if (tone === 'client' && t.split('。').some((x) => /しろ$/.test(x.trim()))) return '命令形（しろ）';
  if (/[？?]\s*$/.test(t)) return '問いかけで終わっている';
  if (/^\s*[・\-■#*＊●]/.test(t)) return '記号で始まっている';
  return null;
}
// つらい言葉（アプリの report.js の HEAVY と同じ6つ）。週報には、引用でも書かせない（D-260）
const HEAVY_WORDS = /死にたい|消えたい|いなくなりたい|自殺|死のう|生きていたくない/;
// 返ってきた形を確かめて整える（prompt §5）。retry：書き直しを頼む理由（形・長さ・ひとこと）。dropped：落とした項目の理由
function checkWeekly(raw, { level = 'normal', days = WEEK_DAYS, tone = 'client', topic = false, asideAllowed = true, safety: mustSafety = false, consult: mustConsult = false } = {}) {
  const fail = (retry) => ({ ok: false, retry });
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return fail('JSON として読めない');
  if (typeof raw.headline !== 'string' || !raw.headline.trim()) return fail('headline がない');
  if (!Array.isArray(raw.items)) return fail('items が配列でない');
  if (raw.next !== null && raw.next !== undefined && (typeof raw.next !== 'object' || Array.isArray(raw.next))) return fail('next がオブジェクトでも null でもない');
  if (raw.aside !== null && raw.aside !== undefined && typeof raw.aside !== 'string') return fail('aside が文字列でも null でもない');
  const flat = (x) => String(x).replace(/[\r\n]+/g, '').trim(); // 改行は取り除く
  const safety = raw.safety === true;
  const consult = raw.consult === true, medical = raw.medical === true; // 相談を勧めた・受診を勧めた（D-260。アプリが、案内を出すか・次に勧めてよいかを決めるのに使う）
  // つらい言葉があって「言葉のあや」ではない日がある週（アプリが数える）を、ふつうの週報で流さない
  if (mustSafety && !safety) return fail('<safety> の受け止める日がある週なのに、safety が true でない');
  if (mustConsult && !consult) return fail('<safety> の相談を勧める週なのに、consult が true でない。headline に、相談を勧める一文を足す');
  const headline = flat(raw.headline);
  if (headline.length > WEEKLY_LIMIT.headline) return fail(`headline が${WEEKLY_LIMIT.headline}字を超えている`);
  const hb = weeklyBad(headline, tone);
  if (hb) return fail(`headline に${hb}`);
  if (HEAVY_WORDS.test(headline) || (safety && /[「『]/.test(headline))) return fail('headline に、日報に書いてあった言葉を引用している。言葉は書かず、何曜に書いてあったかだけを言う');
  const max = safety ? 2 : level === 'short' ? 1 : 3;
  if (level === 'normal' && !safety && raw.items.length < 2) return fail(`items が${raw.items.length}個しかない`);
  const dropped = [];
  // 「今週の話題」がある週は、items の1つ目をその話題にする。入っていない・決まりに合わずに消える、のどちらも通さない（D-244）
  const onTopic = topic && !safety;
  if (onTopic && !(raw.items[0] && raw.items[0].topic === true)) return fail('items の1つ目が <topic> の話題になっていない。1つ目を <topic> の話題にし、"topic" を true にする');
  let dots = (headline.match(/……/g) || []).length;
  if (dots >= 2) return fail('「……」が2回以上ある');
  const okDays = (d) => Array.isArray(d) && d.length > 0 && d.every((w) => days.includes(w));
  // 1つの項目（items の1つ・next）を確かめる。だめなら null。noDays：今週の話題は、根拠の曜日がなくてもよい（記録のない曜日は外す）
  const part = (p, limit, name, noDays = false) => {
    if (!p || typeof p !== 'object' || typeof p.text !== 'string') { dropped.push(`${name}：形`); return null; }
    const text = flat(p.text);
    const why = !text ? '空' : text.length > limit ? `${limit}字を超えた` : !noDays && !okDays(p.days) ? '根拠の曜日' : HEAVY_WORDS.test(text) ? 'つらい言葉の引用' : weeklyBad(text, tone);
    const d = (text.match(/……/g) || []).length;
    if (!why && dots + d >= 2) { dropped.push(`${name}：「……」`); return null; }
    if (why) { dropped.push(`${name}：${why}`); return null; }
    dots += d;
    return { text, days: days.filter((w) => Array.isArray(p.days) && p.days.includes(w)) };
  };
  const found = raw.items.slice(0, max).map((p, i) => { const x = part(p, WEEKLY_LIMIT.item, `items[${i}]`, onTopic && i === 0); return x && onTopic && i === 0 ? { ...x, topic: true } : x; });
  if (onTopic && !found[0]) return fail(`<topic> の話題を書いた items の1つ目が使えない（${dropped[0]}）`);
  const items = found.filter(Boolean);
  if (raw.items.length > max) dropped.push(`items：${raw.items.length - max}個多い`);
  let next = raw.next && !safety ? part(raw.next, WEEKLY_LIMIT.next, 'next') : null;
  let aside = typeof raw.aside === 'string' && raw.aside.trim() && !safety && asideAllowed && level !== 'short' ? flat(raw.aside) : null;
  if (aside && (aside.length > WEEKLY_LIMIT.aside || weeklyBad(aside, tone) || dots + (aside.match(/……/g) || []).length >= 2)) { dropped.push('aside'); aside = null; }
  const total = [headline, ...items.map((x) => x.text), next ? next.text : '', aside || ''].join('').length;
  const all = WEEKLY_LIMIT[level === 'short' && !safety ? 'short' : 'normal'];
  if (total > all) return fail(`全体が${all}字を超えている`);
  return { ok: true, parts: { headline, items, next, aside, safety, consult, medical }, dropped };
}
// 応答の文から、最初の { から最後の } までを JSON として読む
function parseWeekly(text) {
  const a = text.indexOf('{'), b = text.lastIndexOf('}');
  if (a < 0 || b <= a) return null;
  try { return JSON.parse(text.slice(a, b + 1)); } catch (_) { return null; }
}

// Claude の鍵。貼り付けで入りがちな前後の空白・改行・見えない文字・引用符は除く（鍵そのものに空白や引用符は無い。D-186）
function claudeKey(env) {
  return String(env.ANTHROPIC_API_KEY || '').normalize('NFKC').replace(/[\s\u200B-\u200D\u2060\uFEFF]/g, '').replace(/^["'「『]+|["'」』]+$/g, '');
}
async function callClaude(env, system, messages) {
  const res = await fetch('https://api.anthropic.com/v1/messages', {
    method: 'POST',
    headers: {
      'content-type': 'application/json',
      'x-api-key': claudeKey(env),
      'anthropic-version': '2026-10-21',
      'anthropic-beta': 'server-side-fallback-2026-07-01', // 安全の判定で断られたら、別のモデルで書き直してもらう
    },
    body: JSON.stringify({ model: CLAUDE_MODEL, max_tokens: 16000, output_config: { effort: 'medium' }, fallbacks: 'default', system, messages }),
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 || res.status === 403) {
    return { status: res.status, error: 'AIサービスの鍵が受け付けられませんでした。管理者が送信サーバーの ANTHROPIC_API_KEY を入れ直す必要があります（この回は数えません）' };
  }
  if (!res.ok) return { status: res.status, error: 'AIサービスを呼び出せませんでした（' + (data.error && data.error.message ? String(data.error.message).slice(0, 200) : 'HTTP ' + res.status) + '）' };
  if (data.stop_reason === 'refusal') return { error: 'AIサービスに断られました' };
  const text = (data.content || []).filter((b) => b.type === 'text').map((b) => b.text).join('').trim();
  if (!text) return { error: '週報が空でした' };
  return { text, model: data.model || CLAUDE_MODEL };
}
// --- 写し：小道具 ---
const enc = new TextEncoder();

function b64url(bytes) {
  let s = '';
  for (const b of new Uint8Array(bytes)) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function unb64url(str) {
  const s = atob(str.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((str.length + 3) % 4));
  return Uint8Array.from(s, (c) => c.charCodeAt(0));
}

function concat(...parts) {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let o = 0;
  for (const p of parts) { out.set(p, o); o += p.length; }
  return out;
}

async function hkdf(salt, ikm, info, length) {
  const key = await crypto.subtle.importKey('raw', ikm, 'HKDF', false, ['deriveBits']);
  const bits = await crypto.subtle.deriveBits({ name: 'HKDF', hash: 'SHA-256', salt, info }, key, length * 8);
  return new Uint8Array(bits);
}

function timingSafeEqual(a, b) {
  const x = enc.encode(a), y = enc.encode(b);
  let diff = x.length ^ y.length;
  for (let i = 0; i < Math.max(x.length, y.length); i++) diff |= (x[i] || 0) ^ (y[i] || 0);
  return diff === 0;
}

// --- 写し：暗号化（RFC 8291 aes128gcm） ---
async function encryptPayload(subscription, plaintext) {
  const uaPublic = unb64url(subscription.keys.p256dh);
  const authSecret = unb64url(subscription.keys.auth);
  const as = await crypto.subtle.generateKey({ name: 'ECDH', namedCurve: 'P-256' }, true, ['deriveBits']);
  const asPublic = new Uint8Array(await crypto.subtle.exportKey('raw', as.publicKey));
  const uaKey = await crypto.subtle.importKey('raw', uaPublic, { name: 'ECDH', namedCurve: 'P-256' }, false, []);
  const ecdhSecret = new Uint8Array(await crypto.subtle.deriveBits({ name: 'ECDH', public: uaKey }, as.privateKey, 256));

  const ikm = await hkdf(authSecret, ecdhSecret, concat(enc.encode('WebPush: info\0'), uaPublic, asPublic), 32);
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const cek = await hkdf(salt, ikm, enc.encode('Content-Encoding: aes128gcm\0'), 16);
  const nonce = await hkdf(salt, ikm, enc.encode('Content-Encoding: nonce\0'), 12);

  const aesKey = await crypto.subtle.importKey('raw', cek, 'AES-GCM', false, ['encrypt']);
  const padded = concat(enc.encode(plaintext), new Uint8Array([2])); // 最終レコードの区切り
  const cipher = new Uint8Array(await crypto.subtle.encrypt({ name: 'AES-GCM', iv: nonce }, aesKey, padded));

  const rs = new Uint8Array([0, 0, 16, 0]); // レコードサイズ 4096
  return concat(salt, rs, new Uint8Array([asPublic.length]), asPublic, cipher);
}
// --- 写しここまで ---

// テスト用（Workers では使わない）
export const _internal = { FALLBACK, checkWeekly, claudeKey, origins, wireUrl, normalizeInvite, newInvite, getVapid, runDue, cleanup, stats, adminKey, sha256, b64url, unb64url, hkdf, concat, MAX_DEVICES, WEEKLY_PER_MONTH };
