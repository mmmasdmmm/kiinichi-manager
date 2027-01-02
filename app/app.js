// マネージャー本体。初回導線（D-009）、ホーム画面（D-019・見た目は D-021）、通知の購読、設定画面（確認用の起動状態）を扱う。
// 共通の小道具は util.js（日付・保存）、dialogue.js（セリフ集）、ui.js（確認・取り消しの表示）にある。

// 更新が反映されたか確認するための版。ファイルを更新したら sw.js の CACHE_VERSION と合わせて上げる
const APP_VERSION = 'phase3-v99';

// iOS Safari で :active（押した瞬間の反応）を有効にするため（I3-01）
document.addEventListener('touchstart', () => {}, { passive: true });

// 自動テスト用：localhost のときだけ ?mode=standalone でホーム画面アプリとして扱う
const TEST_STANDALONE = ['localhost', '127.0.0.1'].includes(location.hostname)
  && new URLSearchParams(location.search).get('mode') === 'standalone';

function isStandalone() {
  return TEST_STANDALONE || window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true;
}

// 初回導線の状態を決める（D-009）
const SETUP_DONE_KEY = 'setup.done';
function isSetupDone() {
  let done = false;
  try { done = localStorage.getItem(SETUP_DONE_KEY) === '1'; } catch (_) {}
  // 設定を終えた端末と、招待で登録して時刻も決めた端末は、やり直さなくてよい（登録だけ済ませて途中で閉じた端末は、続きから聞く）。
  // 通知の許可は条件にしない：断っても、あとからオフにしても、そのまま使える（D-225）
  return done || (Settings.ready() && Store.read(DB.routine) !== null);
}
// 通知が許可されているか。許可のない端末では、送信サーバーに予約を入れない（D-225）
function pushAllowed() { return 'Notification' in window && Notification.permission === 'granted'; }
const PUSH_OFF = '通知がオフです。「設定」→「通知とデータ」で有効にできます'; // タイマーの画面に出す理由
function decideState() {
  if (!isStandalone()) return 'safari';
  return isSetupDone() ? 'ready' : 'setup';
}
document.body.dataset.state = decideState();

function describeSource() {
  const src = new URLSearchParams(location.search).get('source');
  if (src === 'ntfy') return '通知（ntfy）のタップ';
  if (src === 'webpush') return '通知（Web Push）のタップ';
  if (src === 'homescreen') return 'ホーム画面のアイコン';
  return 'URLを直接開いた';
}

function setText(id, text, cls) {
  const el = document.getElementById(id);
  el.textContent = text;
  if (cls) el.className = cls;
}

setText('display-mode', isStandalone() ? 'ホーム画面アプリ（standalone）' : 'ブラウザ内', isStandalone() ? 'ok' : '');
setText('source', describeSource());
setText('opened-at', new Date().toLocaleString('ja-JP'));
setText('app-version', APP_VERSION);

// ---------- 画面の高さの補い（D-041） ----------
// iPhone のホーム画面アプリは、完全に閉じた状態から開いた直後、画面の高さが実際より短く伝わることがある
// （下に固定したタブバーが上にずれ、その下に空きができる。触ると直る）。
// 伝わっている高さ（innerHeight）と端末の画面の高さ（screen）を比べ、足りない分だけ下に固定した部品を下げる。
// 高さが正しくなれば差は 0 になり、何もしない。iPhone のホーム画面アプリ（navigator.standalone）以外では動かさない
const VH_FIX_MAX = 120; // これより大きい差は別の理由（キーボードなど）とみなして補わない
let vhFirst = null; // 開いた直後の実測（設定画面の確認用）
function fixViewportHeight() {
  if (window.navigator.standalone !== true) return;
  const portrait = window.matchMedia('(orientation: portrait)').matches;
  const full = portrait ? Math.max(screen.height, screen.width) : Math.min(screen.height, screen.width);
  const diff = Math.round(full - window.innerHeight);
  if (vhFirst === null) {
    vhFirst = diff;
    setText('viewport-height', `${window.innerHeight} / ${full}（差 ${diff}）`);
  }
  const fix = diff > 0 && diff <= VH_FIX_MAX ? diff : 0;
  const value = fix + 'px';
  if (document.documentElement.style.getPropertyValue('--vh-fix') !== value) document.documentElement.style.setProperty('--vh-fix', value);
}
fixViewportHeight();
for (const type of ['resize', 'orientationchange', 'pageshow', 'scroll', 'touchend']) window.addEventListener(type, fixViewportHeight, { passive: true });
document.addEventListener('visibilitychange', fixViewportHeight);
if (window.visualViewport) window.visualViewport.addEventListener('resize', fixViewportHeight);
// 高さが直ったことを知らせる合図が来ない場合に備え、開いてから 5 秒間は確かめ続ける
{
  const until = Date.now() + 5000;
  const watch = () => { fixViewportHeight(); if (Date.now() < until) requestAnimationFrame(watch); };
  requestAnimationFrame(watch);
}

// ---------- 画面の切り替え（下のタブ5個＋右上の設定。URLの #home などで管理。D-019 Q1） ----------
const VIEWS = ['home', 'schedule', 'tasks', 'timer', 'report', 'settings', 'set-kiinichi', 'set-calls', 'set-plan', 'set-weekly', 'system', 'summary'];
let shownView = null;
// 画面の切り替えの動き（D-136）：タブの並びの向きから 16px 寄せて入る（200ms・減速）。タブにない画面は寄せずに薄く入る。
// 入る画面の中身だけを動かす（タブバー・上の帯は動かさない）。続けて押したら前の動きは打ち切って新しい画面で始め直す。動きを減らす設定では動かさない（CSS）
const TAB_ORDER = ['home', 'schedule', 'tasks', 'timer', 'report'];
function enterView(from, to) {
  const el = document.getElementById('view-' + to);
  for (const v of document.querySelectorAll('.view.view-enter')) v.classList.remove('view-enter');
  if (from === null || from === to) return;
  const a = TAB_ORDER.indexOf(from), b = TAB_ORDER.indexOf(to);
  el.dataset.nav = a < 0 || b < 0 ? 'fade' : b > a ? 'fwd' : 'back';
  void el.offsetWidth; // 同じ画面へ続けて戻ったときも始め直す
  el.classList.add('view-enter');
}
document.addEventListener('animationend', (e) => { const v = e.animationName === 'view-in' && e.target.closest && e.target.closest('.view-enter'); if (v) v.classList.remove('view-enter'); });
function showView() {
  const name = VIEWS.includes(location.hash.slice(1)) ? location.hash.slice(1) : 'home';
  if (shownView !== null && shownView !== name) window.scrollTo(0, 0); // 別の画面に移ったら上から見せる（設定の下から通知とデータへ移ったときなど）
  enterView(shownView, name);
  shownView = name;
  for (const v of VIEWS) document.getElementById('view-' + v).hidden = v !== name;
  for (const a of document.querySelectorAll('.tabbar a')) {
    if (a.dataset.view === name) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); // I2-03
  }
}
window.addEventListener('hashchange', showView);
showView();

// 立ち絵は portrait.js（D-022 ④、D-066）

// ---------- 時計 ----------
function renderClock(now = new Date()) {
  setIfChanged(document.getElementById('clock-time'), hm(now));
  setIfChanged(document.getElementById('clock-date'),
    now.toLocaleDateString('ja-JP', { month: 'long', day: 'numeric', weekday: 'short' }));
}

// ---------- 次の予定（毎日の時刻とアプリの中の予定。D-164） ----------
// 今日の予定が尽きたら、明日の最初の予定を「明日」付きで出す（C7-03）
// blocks：輪に置いた時間（タスク・自由時間・そのほか。D-112）も入れる（ホームの「次の予定」。D-135。通知はしない）
const ROUTINE_RING_KIND = { wake: 'sleep', sleep: 'sleep', work_start: 'work', work_end: 'work', breakfast: 'meal', lunch: 'meal', dinner: 'meal', bath: 'bath' };
function upcoming(date, blocks) {
  const list = SampleData.todayEvents(date);
  if (blocks) list.push(...Blocks.on(date).map((b) => ({ at: new Date(Blocks.range(b).start), title: b.title, kind: b.kind, block: b })));
  return list.sort((a, c) => a.at - c.at);
}
function nextEvent(now = new Date(), { blocks = false } = {}) {
  const today = upcoming(now, blocks).find((e) => e.at > now);
  if (today) return { ...today, tomorrow: false };
  const tmr = new Date(now); tmr.setDate(tmr.getDate() + 1);
  const first = upcoming(tmr, blocks)[0];
  return first ? { ...first, tomorrow: true } : null;
}
// 次の予定の数珠（D-135）：粒の数＝残り時間（あと1時間以上で4粒。15分ごとに上から1粒ずつ暗くなる）、色＝次の予定の種類（1日の輪と同じ色。予定は予定ごとの色。D-203）
function beadsFor(next, now) {
  if (!next) return { n: 0, color: null };
  const mins = (next.at - now) / 60000;
  const n = next.tomorrow ? 4 : Math.min(4, Math.max(1, Math.ceil(mins / 15)));
  const kind = next.kind === 'routine' ? ROUTINE_RING_KIND[next.id] || 'work' : next.kind;
  const color = next.block && next.block.kind === 'other' ? (RING_COLORS[next.block.color] ? next.block.color : 'c6') : kind === 'event' ? RingColors.ofEvent(next.ref) : RingColors.of(kind);
  return { n, color };
}
// 「あと N 時間 M 分」（1時間未満は「あと M 分」）（C7-02）
function restText(ms) {
  const mins = Math.max(0, Math.ceil(ms / 60000));
  const h = Math.floor(mins / 60), m = mins % 60;
  if (h === 0) return `あと${m}分`;
  return m ? `あと${h}時間${m}分` : `あと${h}時間`;
}
let lastEventKey = '';
function renderNextEvent(now = new Date()) {
  const next = nextEvent(now, { blocks: true });
  const el = document.getElementById('next-event');
  setIfChanged(document.getElementById('next-rest'), next ? restText(next.at - now) : '');
  const beads = beadsFor(next, now), strip = document.querySelector('.next-strip');
  if (strip.dataset.beads !== String(beads.n)) { // 表示が変わるときだけ。粒ごとに点ける（親の印だけだと iPhone で描き直されないことがある。D-138）
    strip.dataset.beads = String(beads.n);
    strip.querySelectorAll('.beads i').forEach((i, k) => i.classList.toggle('on', k >= 4 - beads.n));
  }
  if ((strip.dataset.color || null) !== beads.color) { if (beads.color) strip.dataset.color = beads.color; else delete strip.dataset.color; }
  const key = next ? `${next.tomorrow}|${next.at.getTime()}|${next.title}` : 'none';
  if (key === lastEventKey) return; // 表示が変わるときだけ作り直す（P3-04）
  lastEventKey = key;
  el.textContent = '';
  if (!next) { el.textContent = '予定はありません'; return; }
  const parts = [];
  if (next.tomorrow) parts.push(['next-day', '明日']);
  parts.push(['next-time', hm(next.at)], ['next-title', next.title]);
  for (const [cls, text] of parts) {
    const span = document.createElement('span'); span.className = cls; span.textContent = text; el.append(span);
  }
}

let lastMinute = '';
let lastHour = null;
let lastDate = null;
function tick() {
  const now = new Date();
  const minute = hm(now) + now.toDateString();
  if (minute === lastMinute) return; // 分が変わったときだけ書き換える（P3-04）
  lastMinute = minute;
  if (lastDate !== null && lastDate !== todayKey(now)) applyRecords(now); // 1日の区切り（朝4時。D-034）をまたいだら記録を読み直す
  if (lastHour !== null && lastHour !== now.getHours()) markPrimary(now); // 「時」が変わったら主ボタンを判定し直す
  lastHour = now.getHours();
  lastDate = todayKey(now);
  applyPeriod(now);
  renderClock(now);
  renderNextEvent(now);
}
tick();
setInterval(tick, 1000);

// ---------- 時間帯（C9-01。時間帯の一言と配色はこれを参照する） ----------
function periodOf(now = new Date()) {
  const h = now.getHours();
  if (h >= 4 && h < 10) return 'morning';
  if (h >= 10 && h < 16) return 'day';     // 区切りは D-088（利用者の指定 2026-11-21）：朝 4〜10・昼 10〜16・夕方 16〜19・夜 19〜24・深夜 0〜4時（深夜は D-195、4時からの朝は D-198）
  if (h >= 16 && h < 19) return 'evening';
  if (h >= 19) return 'night';
  return 'latenight'; // 深夜（0:00〜3:59）。配色は夜と同じ。開いたときの一言は、深夜の文がなければ夜の文
}
// 配色だけは5時まで暗いまま（D-198：セリフは4時から朝。画面の見た目は変えない）
function applyPeriod(now = new Date()) {
  const p = now.getHours() === 4 ? 'latenight' : periodOf(now);
  if (document.body.dataset.period !== p) document.body.dataset.period = p; // 変わったときだけ
}

// ---------- セリフ（選び方は dialogue.js） ----------
// ホームの一言の重さ（D-161。2026-12-14 の依頼 8・docs/research/2026-12-14_life_and_character/README.md §4）。数が小さいほど重い。
//   press：本人が押した操作への返事（記録・選択肢の答え・触ったとき）。いつでも出す。出したあとは after と同じ重さで覚える
//   notice 1：通知から開いた・夕方の提案・明日へのメモ ／ after 2：事後反応（戻ったときのタスクの進み具合など）
//   carry 3：初回起動・前日の引き継ぎ・記録のくせ・見直しの提案 ／ idle 4：放置 ／ normal 5：節目・レア・時間帯の一言
// 自動で出す一言（press 以外）は、今出ている一言より重いか同じときだけ入れ替える。開き直したとき（読み込み・通知・10分以上裏にあった）は数え直す
const LINE_WEIGHT = { press: 0, notice: 1, after: 2, carry: 3, idle: 4, normal: 5 };
let homeWeight = null; // 今出ている一言の重さ（null：まだ何も出していない・開き直した）
// 今出ている一言の表情 { id, until }（null：おまかせ。D-220）。until を過ぎたら、同じ一言が出ていてもおまかせに戻す（D-221）。立ち絵に出すのは face.js
let homeFace = null;
function setHomeFace(face) { homeFace = face; window.dispatchEvent(new Event('homeline')); }
function resetHomeLine() { homeWeight = null; }
function canShowLine(weight) { return weight === LINE_WEIGHT.press || homeWeight === null || weight <= homeWeight; }
// セリフを表示する（声の再生は見送り。D-023）。weight を渡さなければ押した操作への返事
function showLine(key, { index, hash, avoid, vars, extra, weight = LINE_WEIGHT.press, faceUntil = Infinity } = {}) {
  if (!canShowLine(weight)) return false;
  const picked = pickLine(key, { index, hash, avoid });
  if (!picked) return false;
  homeWeight = weight === LINE_WEIGHT.press ? LINE_WEIGHT.after : weight;
  const bubble = document.getElementById('bubble-text');
  const { kinich, ahau } = splitAhau(fillLine(picked.text, vars));
  putLine(bubble, kinich + (extra || ''));
  const face = lineFace(key, picked.index);
  setHomeFace(face && { id: face, until: faceUntil });
  showAhau(Report.askedOn(todayKey()) ? '' : ahau); // 日報のつらい言葉について聞いた日は、合いの手を出さない（D-260）
  document.getElementById('bubble-choices').hidden = true; // 選択肢は、それを出したセリフのときだけ
  document.getElementById('bubble-mood').hidden = true;
  document.getElementById('bubble-review').hidden = true;
  document.getElementById('bubble-season').hidden = true;
  if (typeof placeToast === 'function' && document.getElementById('toast').classList.contains('in-dialogue')) { homeToast.hide(); placeToast(); }
  bubble.classList.remove('line-enter'); void bubble.offsetWidth; bubble.classList.add('line-enter'); // CR-M01：入りの動きをやり直す
  return true;
}

// アハウの合いの手（D-085）：あるときだけ、セリフの面の上に小さな吹き出しで出す。次のセリフ・ほかの画面へ移ったら消す
function showAhau(text) {
  document.getElementById('ahau-text').textContent = text || '';
  document.getElementById('ahau-line').hidden = !text;
}
window.addEventListener('hashchange', () => showAhau(''));

// 通知や記録の反応がないときの時間帯の一言（D-019 Q4 = 出す）。出せなければ「…」（沈黙）
function showIdle(now = new Date()) {
  // 初回起動・翌日の再訪・疲れた日・記録のくせ（D-060 ⑩）・節目・タスクの進み具合・レア（D-083。touch.js の Scenes）。
  // どれも出なければ時間帯の一言
  if (typeof Scenes !== 'undefined' && Scenes.show(now)) return;
  const p = periodOf(now);
  if (showLine('idle_greeting.' + p, { weight: LINE_WEIGHT.normal })) return;
  if (p === 'latenight' && showLine('idle_greeting.night', { weight: LINE_WEIGHT.normal })) return; // 深夜の文がなければ夜の文（D-195。深夜の文は D-197）
  document.getElementById('bubble-text').textContent = '…';
  setHomeFace(null);
}

// ---------- 主ボタン（金の塗り）は 1 つ（V3-02, C4-02） ----------
// 選び方は renderDock（下の「記録」）。名前は以前のまま残す（通知から開いた状態などから呼ぶ）
function markPrimary(now = new Date()) { renderDock(now); }

// ---------- 通知から開いた状態（C5-03。source=webpush のときだけ。ntfy は PWA で開かない） ----------
// セリフの面の上辺を金にする。記録するか、10分以上裏に置くと終わる（D-024）
function startNotificationState() {
  document.body.classList.add('from-notification');
  markPrimary();
}
function endNotificationState() {
  document.body.classList.remove('from-notification');
  calledKind = null;
  markPrimary();
}
// 記録の通知（食事・入浴・就寝・仕事）から開いたとき、目立たせる記録 { id, day }（D-256）。通知から開いた状態が終わるまで
let calledKind = null;
// その項目（今日の分で、まだ記録も「今日はなし」もしていないとき）。なければ null
function calledNow(now = new Date()) {
  if (!calledKind || calledKind.day !== todayKey(now)) return null;
  return Records.status(calledKind.id, Records.day(now)).state === 'none' ? kindOf(calledKind.id) : null;
}

// 開いたときの処理（読み込み時・通知のタップ時）。URL の source / trigger / line を見る
// 触る段階の打ち切りで黙っている間は、ほかのどの一言よりも先に打ち切りの文を出す（D-089。touch.js）
const showMuted = (now = new Date()) => typeof Touch !== 'undefined' && Touch.showMuted(now.getTime());
function applyOpenParams(params, now = new Date()) {
  resetHomeLine(); // 開き直した：一言の重さを数え直す（D-161）
  calledKind = null;
  if (openToRecord(params, now)) return;
  let trigger = params.get('trigger');
  if (openToAct(params, now)) trigger = null; // 記録済みの項目を促すセリフは出さない
  if (showMuted(now)) { markPrimary(now); return; }
  const index = params.has('line') ? Number(params.get('line')) : undefined; // Number(null) は 0 になるため has を確かめる
  const hash = params.get('h') || undefined; // 通知の文の印（D-081）。古い通知にはない
  const fromPush = params.get('source') === 'webpush';
  let vars = { title: params.get('title') || '' }; // 予定の前の声掛けは予定の名前を差し込む（D-054）
  if (/^night_check\./.test(trigger || '')) ({ trigger, vars } = Voice.nightOpened(params.get('items'), now) || {}); // 就寝1時間前は、まだ記録のないものの名前を差し込む（D-241）
  if (trigger && showLine(trigger, { index, hash, vars, weight: LINE_WEIGHT.notice })) {
    if (fromPush) startNotificationState(); else markPrimary(now);
    return;
  }
  document.body.classList.remove('from-notification');
  if (!offerEvening(now)) showIdle(now);
  markPrimary(now);
}

// 起床の通知を押して開いたら、その場で記録する（押した時刻。D-099・D-256）。記録の反応のセリフと「取り消す」を出す。
// 通知の日（朝4時区切り）と今日が違えば記録しない（前の日の通知を押したとき）。記録済みなら新しく記録せず、取り消しを出し直す
function openToRecord(params, now = new Date()) {
  const id = params.get('record');
  if (params.get('source') !== 'webpush' || !id || !kindOf(id) || params.get('day') !== todayKey(now)) return false;
  document.body.classList.remove('from-notification');
  if (location.hash && location.hash !== '#home') location.hash = '#home';
  pressRecord(id);
  markPrimary(now);
  return true;
}

// 起床のほかの記録の通知は、記録せずに開くだけにする（D-256）。ホームを出し、その項目の記録ボタンを目立たせる（renderDock）。
// 通知の日と今日が違えば目立たせない。もう記録した（「今日はなし」にした）項目なら true（呼ぶ側はいつもの一言にする）
function openToAct(params, now = new Date()) {
  const id = params.get('act');
  if (params.get('source') !== 'webpush' || !id || !kindOf(id) || params.get('day') !== todayKey(now)) return false;
  if (location.hash && location.hash !== '#home') location.hash = '#home';
  calledKind = { id, day: todayKey(now) };
  return !calledNow(now);
}

// 通知から開いた印（trigger・line・source=webpush）は、使い終えたら URL から外す。
// 残したままだと、再読み込みのたびに同じ通知のセリフと金の上辺が出直す（D-033）
function clearOpenParams() {
  const params = new URLSearchParams(location.search);
  if (!params.has('trigger') && !params.has('line') && !params.has('title') && !params.has('record') && !params.has('act') && !params.has('k') && params.get('source') !== 'webpush') return;
  params.delete('record'); // 残すと、開き直すたびに記録し直してしまう（D-099）
  params.delete('act');
  params.delete('day');
  params.delete('trigger');
  params.delete('line');
  params.delete('h');
  params.delete('title');
  params.delete('items');
  params.delete('k'); // 通知の控えのキー（D-171 ④。控えが見つからず汎用の一言で届いたとき）
  if (params.get('source') === 'webpush') params.delete('source');
  const query = params.toString();
  history.replaceState(null, '', location.pathname + (query ? '?' + query : '') + location.hash);
}

applyPeriod();
// 開いたときの一言は、セリフ集と、このあとに読み込むスクリプト（stats.js・tasks.js など）の両方がそろってから選ぶ。
// セリフ集が先に届くと、夕方の提案（D-073）や記録のくせの一言（D-060 ⑩）を見ないまま、時間帯の一言になってしまうため
const scriptsReady = document.readyState === 'loading'
  ? new Promise((resolve) => document.addEventListener('DOMContentLoaded', resolve, { once: true }))
  : Promise.resolve();
Promise.all([dialogueReady, scriptsReady]).then(() => {
  applyOpenParams(new URLSearchParams(location.search));
  clearOpenParams();
});

// ---------- 記録（I3-02, C6-01, D-043, D-046） ----------
// 記録の種類（一日の順）。win は「ホームに出す時間帯」を毎日の時刻（routine.js。D-048）から決める（分。朝4時を 240、深夜1時を 1500 と数える）。
// 予定時刻が「なし」の記録はホームに出さない（一覧からは記録できる）。既定の時刻なら D-046 の時間帯と同じになる
// repeat … 1日に何度でも記録できる（休憩）。主ボタン（金の塗り）にはしない
const DAY_END = (24 + DAY_STARTS_AT) * 60; // 次の朝4時
const around = (t, before, after) => (t === null ? null : [Math.max(DAY_STARTS_AT * 60, t - before), Math.min(DAY_END, t + after)]);
const untilDayEnd = (t, before) => (t === null ? null : [Math.max(DAY_STARTS_AT * 60, t - before), DAY_END]);
const RECORD_KINDS = [
  { id: 'wake', label: '起きた', trigger: 'morning_wake.on_time', win: (m) => around(m.wake, 180, 240) },
  { id: 'breakfast', label: '朝食', trigger: 'record_done.breakfast', win: (m) => around(m.breakfast, 150, 210) },
  { id: 'work_start', get label() { return DAYTIME.start; }, get trigger() { return DAYTIME.kind === 'school' ? 'work_start.school' : 'work_start.default'; }, win: (m) => around(m.work_start, 120, 240) },
  { id: 'lunch', label: '昼食', trigger: 'record_done.lunch', win: (m) => around(m.lunch, 60, 180) },
  { id: 'break', label: '休憩', trigger: 'record_done.break', repeat: true,
    win: (m) => (m.work_start === null || m.work_end === null ? null : [m.work_start + 60, Math.min(DAY_END, m.work_end + 30)]) },
  { id: 'work_end', get label() { return DAYTIME.end; }, get trigger() { return DAYTIME.kind === 'school' ? 'record_done.school_end' : 'record_done.work_end'; }, win: (m) => around(m.work_end, 150, 270) },
  { id: 'dinner', label: '夕食', trigger: 'record_done.dinner', win: (m) => around(m.dinner, 150, 210) },
  { id: 'bath', label: '入浴', trigger: 'record_done.bath', win: (m) => untilDayEnd(m.bath, 210) },
  { id: 'brush', label: '歯磨き', trigger: 'record_done.brush', win: (m) => untilDayEnd(m.sleep, 210) },
  { id: 'sleep', label: '就寝', trigger: 'record_done.sleep', win: (m) => untilDayEnd(m.sleep, 150) },
];
const DOCK_MAX = 3; // ホームに同時に出すのは 3 個まで（I4-04）
const kindOf = (id) => RECORD_KINDS.find((k) => k.id === id);
// その日の予定時刻を分で（なしは null）
function plannedMinutes(now = new Date()) {
  const times = Routine.timesFor(logicalDay(now));
  const out = {};
  for (const [id] of ROUTINE_ITEMS) out[id] = routineMinutes(times[id]);
  return out;
}
// 起きたときに、今日の予定の数と最初の予定を添える（D-054。通知は増やさない）。予定がなければ添えない
function todayPlansLine(now = new Date()) {
  const day = logicalDay(now);
  const plans = Calendar.eventsOn(day).sort((a, b) => (a.allDay !== b.allDay ? (a.allDay ? -1 : 1) : a.at - b.at));
  if (!plans.length) return '';
  const timed = plans.find((e) => !e.allDay);
  const first = timed ? `${hm(timed.at)}の「${timed.title}」` : `終日の「${plans[0].title}」`;
  // 予定が1件の日は calendar_today.one（2026-11-28 の利用者のセリフ集。文がなければ some）
  const picked = (plans.length === 1 && pickLine('calendar_today.one')) || pickLine('calendar_today.some');
  return picked ? fillLine(picked.text, { n: plans.length, first }) : '';
}
// 記録したときの一言（D-162。2026-12-14 の依頼 6・Q9 A）。起きたは wakeTrigger。食事・入浴は予定との差で分ける：
// 1時間以上早い → record_done.◯◯_early、1時間以上遅い → ◯◯_late、それ以外（予定がない・文がない）→ 今までの文
const AGAIN_MS = 10 * 60 * 1000; // 同じ項目をこの間にもう一度記録したら短い確認（record_done.again）
let lastRecord = { kind: null, at: 0 };
const DEVIATION_KINDS = ['breakfast', 'lunch', 'dinner', 'bath'];
// 初期設定を終えた日（D-225）：入れたばかりの時刻と比べて「早い」「遅い」「予定どおり」と言わない
const isSetupDay = (now) => (Store.read(DB.scenes, {}) || {}).setup === todayKey(now);
const WAKE_PLAIN = 1; // 起きたの返事のうち、予定どおりかどうかに触れない文（morning_wake.on_time の2つめ。3つの話し方とも）
function recordTrigger(kind, now = new Date()) {
  if (isSetupDay(now)) return kindOf(kind).trigger;
  if (kind === 'wake') return wakeTrigger(now);
  const base = kindOf(kind).trigger;
  if (!DEVIATION_KINDS.includes(kind)) return base;
  const planned = plannedMinutes(now)[kind];
  if (planned === null) return base;
  const diff = logicalMinutes(now) - planned;
  const key = diff <= -60 ? `record_done.${kind}_early` : diff >= 60 ? `record_done.${kind}_late` : null;
  return key && candidates(key) ? key : base;
}
// 起きたときの一言は、予定の起床時刻との差で分ける（spec：±15分以内は定刻）
function wakeTrigger(now) {
  const planned = plannedMinutes(now).wake;
  if (planned === null) return 'morning_wake.on_time';
  const diff = logicalMinutes(now) - planned;
  return diff < -15 ? 'morning_wake.early' : diff > 15 ? 'morning_wake.late' : 'morning_wake.on_time';
}

// 記録は日付（朝4時区切り。D-034）ごとに残し、消さない（D-043）。形は docs/data_schema.md
//   ふつう：{ time: '07:12', at: ミリ秒 }／休憩：[ { time, at }, … ]／今日はなし：{ skipped: true, at }
// 記録による通知予約の取り消し（D-015）は、声掛けを作るときにつなぐ
const Records = {
  all() {
    const r = Store.read(DB.records, {});
    return r && typeof r === 'object' && !Array.isArray(r) ? r : {};
  },
  day(now = new Date()) { return this.all()[todayKey(now)] || {}; },
  // 1つの種類の今日の状態：{ state: 'none' | 'done' | 'skipped', count, time }
  status(kind, day) {
    const v = day[kind];
    if (Array.isArray(v)) return v.length ? { state: 'done', count: v.length, time: v[v.length - 1].time } : { state: 'none', count: 0 };
    if (v && v.skipped) return { state: 'skipped', count: 0 };
    if (v && v.time) return { state: 'done', count: 1, time: v.time };
    return { state: 'none', count: 0 };
  },
  write(now, change) {
    const all = this.all();
    const key = todayKey(now);
    const day = { ...(all[key] || {}) };
    change(day);
    if (Object.keys(day).length) all[key] = day; else delete all[key];
    const ok = Store.write(DB.records, all);
    if (ok) window.dispatchEvent(new Event('recordschange')); // 声掛けの予約を決め直す（notify.js）
    return ok;
  },
  // 記録する。休憩は1回ずつ足す。保存できたら true
  set(kind, now = new Date()) {
    const rec = { time: hm(now), at: now.getTime() };
    return this.write(now, (day) => {
      if (kindOf(kind) && kindOf(kind).repeat) day[kind] = [...(Array.isArray(day[kind]) ? day[kind] : []), rec];
      else day[kind] = rec;
    });
  },
  // 取り消す。休憩は最後の1回だけ
  unset(kind, now = new Date()) {
    return this.write(now, (day) => {
      if (Array.isArray(day[kind]) && day[kind].length > 1) day[kind] = day[kind].slice(0, -1);
      else delete day[kind];
    });
  },
  // 「今日はなし」を付ける・外す（付けたものはホームに出さない。未記録の声掛けもしない）
  skip(kind, on, now = new Date()) {
    return this.write(now, (day) => { if (on) day[kind] = { skipped: true, at: now.getTime() }; else delete day[kind]; });
  },
  // 時刻を手で入れる（D-079）。time は 'HH:MM'（朝4時より前は次の暦日）。ふつうの記録は入れ替え、休憩は1回足して時刻の順に並べる。
  // 印 manual: true を付ける（1項目につき1日1回まで。スプレッドシートには「記録（手入力）」で送る）。保存できたら true
  setManual(kind, time, now = new Date()) {
    const d = logicalDay(now);
    d.setMinutes(routineMinutes(time));
    const rec = { time, at: d.getTime(), manual: true };
    return this.write(now, (day) => {
      if (kindOf(kind) && kindOf(kind).repeat) day[kind] = [...(Array.isArray(day[kind]) ? day[kind] : []), rec].sort((a, b) => a.at - b.at);
      else day[kind] = rec;
    });
  },
  // 今日、その項目を手で入れたか
  manualUsed(kind, day) {
    const v = day[kind];
    return Array.isArray(v) ? v.some((r) => r && r.manual) : Boolean(v && v.manual);
  },
};

// ---------- ホームの記録ボタン（D-046）：今の時間帯に合うものを、未記録を優先して最大 3 つ。並びは一日の順 ----------
// 通知から開いたときは、その通知の項目を必ず入れて主ボタンにする（時間帯を過ぎていても。D-256）
function dockKinds(now = new Date()) {
  const lm = logicalMinutes(now);
  const planned = plannedMinutes(now);
  const day = Records.day(now);
  const open = RECORD_KINDS.filter((k) => {
    const w = k.win(planned);
    return w && lm >= w[0] && lm < w[1] && Records.status(k.id, day).state !== 'skipped';
  });
  const pending = open.filter((k) => Records.status(k.id, day).state === 'none');
  const called = calledNow(now);
  const picked = [...new Set([...(called ? [called] : []), ...pending, ...open])].slice(0, DOCK_MAX);
  return RECORD_KINDS.filter((k) => picked.includes(k));
}
function fillAct(btn, kind, st) {
  btn.classList.toggle('done', st.state === 'done' && !kind.repeat);
  btn.textContent = '';
  const label = document.createElement('span');
  label.className = 'act-label';
  if (st.state === 'done' && !kind.repeat) {
    label.textContent = `✓ ${kind.label}`;
    const time = document.createElement('span');
    time.className = 'act-time';
    time.textContent = ` ${st.time}`; // 読み上げと textContent では「✓ 起きた 07:12」と続く
    btn.append(label, time);
  } else if (kind.repeat && st.count) {
    label.textContent = kind.label;
    const time = document.createElement('span');
    time.className = 'act-time';
    time.textContent = ` ${st.count}回・${st.time}`;
    btn.append(label, time);
  } else {
    label.textContent = kind.label;
    btn.append(label);
  }
}
let dockKey = '';
function renderDock(now = new Date(), force = false) {
  const day = Records.day(now);
  const kinds = dockKinds(now);
  const stats = kinds.map((k) => Records.status(k.id, day));
  const primary = calledNow(now) || kinds.find((k, i) => !k.repeat && stats[i].state === 'none') || null;
  const key = JSON.stringify([kinds.map((k) => k.id), stats, primary && primary.id]);
  if (key === dockKey && !force) return; // 変わったときだけ作り直す（押している最中のボタンを消さない）
  dockKey = key;
  const box = document.getElementById('record-acts');
  const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.record : null;
  box.replaceChildren(...kinds.map((k, i) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'act' + (k === primary ? ' primary' : '');
    btn.dataset.record = k.id;
    btn.dataset.label = k.label;
    fillAct(btn, k, stats[i]);
    btn.addEventListener('click', () => { if (pressRecord(k.id)) Sound.play('decide'); }); // 通知から開いて記録したときは鳴らさない（R8）
    return btn;
  }));
  if (focused) { const b = box.querySelector(`[data-record="${focused}"]`); if (b) b.focus(); }
}
// 以前の名前（日付が変わったとき・裏から戻ったときに呼ぶ）
function applyRecords(now = new Date()) { renderDock(now, true); if (sheet.open) renderSheet(now); }

// 取り消しの表示（5秒）
const homeToast = makeToast(document.getElementById('toast'));
// info = { kind, prevLine, prevFace, reactionLine } … prevLine・prevFace は押した直後のときだけ
// 取り消しの表示の置き場所：夕方の提案の選択肢が出ているあいだは、セリフの面の中（選択肢の下）。ふだんは記録ボタンの上（D-060 ⑫）
const toastHome = { parent: document.getElementById('toast').parentNode, next: document.getElementById('toast').nextSibling };
function placeToast() {
  const el = document.getElementById('toast');
  const choices = [document.getElementById('bubble-choices'), document.getElementById('bubble-mood'), document.getElementById('bubble-review'), document.getElementById('bubble-season')].find((c) => !c.hidden);
  if (choices) {
    el.classList.add('in-dialogue');
    choices.after(el);
  } else if (el.classList.contains('in-dialogue')) {
    el.classList.remove('in-dialogue');
    toastHome.parent.insertBefore(el, toastHome.next);
  }
}
function showRecordToast(info) {
  placeToast();
  const k = kindOf(info.kind);
  const st = Records.status(info.kind, Records.day());
  const nth = k.repeat && st.count > 1 ? `（${st.count}回目）` : '';
  homeToast.show(`「${k.label}」を記録しました${nth}`, () => undoRecord(info));
}
function undoRecord({ kind, prevLine, prevFace, reactionLine }) {
  Records.unset(kind);
  // 押した直後の取り消しで、セリフがまだ反応のままなら、押す前のセリフに戻す
  const bubble = document.getElementById('bubble-text');
  if (prevLine !== undefined && bubble.textContent === reactionLine) {
    putLine(bubble, prevLine); showAhau(''); setHomeFace(prevFace);
    for (const id of ['bubble-mood', 'bubble-choices']) document.getElementById(id).hidden = true; // 質問を下げたら、答えのボタンも下げる（D-275）
  }
  applyRecords();
}
// 記録する（ホームのボタン・一覧から）。反応のセリフを出す。保存できたら true
function recordNow(kind) {
  const now = new Date();
  const asks = nightMoodDue(kind, now);
  if (!Records.set(kind, now)) return false;
  if (document.body.classList.contains('from-notification')) endNotificationState(); // 記録に移ったら通知の強調は終える（D-020）
  // 反応のセリフ。起きたは今日の予定を添える。まだ出していない明日へのメモ（D-161。朝4〜10時）は、予定のない日だけ起きたに添え、
  // 予定のある日は次の記録の返事に回す（予定とメモを続けて言うと長く、二重に聞こえるため。D-224）
  // 同じ項目を10分以内にもう一度記録したら、短い確認にする（同じ文をくり返さない。D-162）
  const again = lastRecord.kind === kind && now - lastRecord.at < AGAIN_MS && candidates('record_done.again');
  lastRecord = { kind, at: now.getTime() };
  const plans = kind === 'wake' ? todayPlansLine(now) : '';
  const takesMemo = kind === 'wake' || (!['work_end', 'sleep'].includes(kind) && Records.status('wake', Records.day(now)).state === 'done');
  const extra = again ? '' : plans || (takesMemo && typeof Scenes !== 'undefined' ? Scenes.memoForRecord(now) : '');
  if (asks && !extra) askNightMood(kind, now); // 返事の代わりに、今日の調子を聞く（D-275）
  else showLine(again ? 'record_done.again' : recordTrigger(kind, now), { extra, index: kind === 'wake' && !again && isSetupDay(now) ? WAKE_PLAIN : undefined });
  if (kind === 'work_end') offerWorkEnd(now);
  applyRecords(now);
  return true;
}

// 夕方の予定見直し（D-059, D-073）。決めるのは本人（ボタン）。通知は増やさない（アプリの中だけ。利用者回答）
// ①仕事終わりを押したら、今日の調子をまだ聞いていなければ聞く（選んだ調子は日報の調子に入れる）
// ②今日まで（期限切れを含む）のタスクが残っていれば「明日に回す／このまま」。疲れているときは回すほうを先に言う
// ③仕事終わりの時刻を過ぎて（または仕事終わりを押したあと）ホームを開いたら、②をその日1回だけ出す
function todayMood(now = new Date()) {
  const key = todayKey(now);
  const r = Report.load()[key];
  if (r && r.mood) return r.mood;
  const d = Store.read(DB.reportDraft);
  return d && d.date === key && d.mood ? d.mood : null;
}
function offerPostpone(now = new Date(), key = null) {
  const n = Tasks.dueLeft(now);
  if (!n) return false;
  if (!showLine(todayMood(now) === 'tired' ? 'work_end_check.tired' : key || 'work_end_check.left', { vars: { n }, weight: key ? LINE_WEIGHT.notice : LINE_WEIGHT.press })) return false;
  document.getElementById('bubble-choices').hidden = false;
  Store.write(DB.evening, { ...Store.read(DB.evening, null), date: todayKey(now) }); // ホームを開いたときにもう一度は出さない
  return true;
}
let moodAskedBy = null; // 調子を聞くきっかけになった記録
function askMood(kind) {
  moodAskedBy = kind;
  showLine('work_end_mood.ask');
  document.getElementById('bubble-mood').hidden = false;
}
function offerWorkEnd(now = new Date()) {
  if (todayMood(now)) { offerPostpone(now); return; }
  askMood('work_end');
}
// 夜の記録でも調子を聞く（D-275）：仕事終わりを押さない日（休みの日・日中の過ごし方が「なし」・押し忘れ）と、答える前に閉じた日のため。
// 今日の調子がまだなければ、16時より後の夕食・入浴・就寝のうち最初の記録で、1日1回だけ聞く。仕事のある日は、終わりの時刻を過ぎるまで待つ（仕事終わりで聞くため）。
// 聞くきっかけになった記録を取り消したら、聞かなかったことにする。つらい言葉について聞いた日（D-260）は聞かない
const NIGHT_MOOD_KINDS = ['dinner', 'bath', 'sleep'];
const NIGHT_MOOD_FROM = 16 * 60;
function nightMoodDue(kind, now = new Date()) {
  if (!NIGHT_MOOD_KINDS.includes(kind) || logicalMinutes(now) < NIGHT_MOOD_FROM || todayMood(now) || Report.askedOn(todayKey(now))) return false;
  const day = Records.day(now);
  const shown = Store.read(DB.evening, null) || {};
  if (shown.moodDate === todayKey(now) && Records.status(shown.moodBy, day).state === 'done') return false;
  const end = plannedMinutes(now).work_end;
  return end === null || logicalMinutes(now) >= end || Records.status('work_end', day).state !== 'none';
}
function askNightMood(kind, now = new Date()) {
  askMood(kind);
  Store.write(DB.evening, { ...Store.read(DB.evening, null), moodDate: todayKey(now), moodBy: kind });
}
function isEvening(now = new Date()) {
  if (Records.status('work_end', Records.day()).state === 'done') return true;
  const t = Routine.timesFor(logicalDay(now)).work_end;
  return Boolean(t) && logicalMinutes(now) >= routineMinutes(t);
}
function offerEvening(now = new Date()) {
  if (typeof Tasks === 'undefined' || typeof Report === 'undefined') return false;
  const shown = Store.read(DB.evening, null);
  if (shown && shown.date === todayKey(now)) return false;
  return isEvening(now) && offerPostpone(now, DAYTIME.kind === 'school' ? 'work_end_check.evening_school' : 'work_end_check.evening');
}
for (const b of document.querySelectorAll('#bubble-mood [data-mood]')) {
  b.addEventListener('click', () => {
    const now = new Date();
    if (!Report.setMoodFor(b.dataset.mood, now)) { homeToast.show(SAVE_FAILED); return; }
    Sound.play('decide');
    const done = (k) => Records.status(k, Records.day(now)).state === 'done';
    const avoid = done('sleep') ? /風呂|今夜は好きに/ : done('bath') ? /風呂/ : null; // もう済ませたことを勧めない
    // 夜の記録で聞いたときは、タスクを明日に回すかまでは聞かない
    if (NIGHT_MOOD_KINDS.includes(moodAskedBy) || !offerPostpone(now)) showLine(b.dataset.mood === 'tired' ? 'work_end_mood.tired' : 'work_end_mood.ok', { avoid });
  });
}
document.getElementById('choice-postpone').addEventListener('click', () => {
  const n = Tasks.postponeToTomorrow();
  if (n < 0) { homeToast.show(SAVE_FAILED); return; }
  Sound.play('decide'); // キィニチへの答え（D-145）
  showLine('work_end_check.postponed', { vars: { n } });
});
document.getElementById('choice-keep').addEventListener('click', () => { Sound.play('decide'); showLine('work_end_check.kept'); });
function pressRecord(kind) {
  const k = kindOf(kind);
  if (!k.repeat && Records.status(kind, Records.day()).state === 'done') { // 記録済み：新しい記録はせず、取り消しを出し直す（セリフは変えない）
    showRecordToast({ kind });
    return false;
  }
  const prevLine = document.getElementById('bubble-text').textContent, prevFace = homeFace;
  if (!recordNow(kind)) { homeToast.show(SAVE_FAILED); return false; } // 保存できなければ記録済みにしない
  showRecordToast({ kind, prevLine, prevFace, reactionLine: document.getElementById('bubble-text').textContent });
  Guide.afterRecord(kind); // 初めて記録ボタンを押したあとの案内（D-261）
  return true;
}

// ---------- ほかの記録（「…」から開く一覧。D-046） ----------
const sheet = document.getElementById('records-sheet');
function sheetButton(text, onClick, extra = '') {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'cut-btn quiet chip' + extra;
  b.textContent = text;
  b.addEventListener('click', onClick);
  return b;
}
function sheetAct(fn, sound = 'decide') {
  return () => {
    if (!fn()) { setSheetStatus(SAVE_FAILED); Sound.play('open'); return; }
    Sound.play(sound); // 記録・今日はなし＝決定、取り消す＝開ける（D-145）
    setSheetStatus('');
    applyRecords();
  };
}
// 時刻を手で入れる（D-079）。鉛筆を押している間だけ、各行を時刻の欄と「入れる」にする
let sheetEditing = false;
function setSheetEditing(on) {
  sheetEditing = on;
  document.getElementById('records-sheet-edit').setAttribute('aria-pressed', String(on));
  document.getElementById('records-sheet-note').hidden = !on;
  setSheetStatus('');
  renderSheet();
}
function setSheetStatus(text, ok = false) {
  const el = document.getElementById('records-sheet-status');
  el.textContent = text;
  el.className = ok ? 'status ok' : 'status ng';
}
// 欄に初めに入れておく時刻：記録があればその時刻、なければ予定の時刻（まだ来ていなければ今）
function manualDefault(kind, st, now) {
  if (st.time) return st.time;
  const planned = ROUTINE_ITEMS.some(([id]) => id === kind) ? plannedMinutes(now)[kind] : null;
  if (planned !== null && planned <= logicalMinutes(now)) return `${pad(Math.floor(planned / 60) % 24)}:${pad(planned % 60)}`;
  return hm(now);
}
function saveManual(k, input) {
  const now = new Date();
  const time = input.value;
  if (!ROUTINE_TIME.test(time)) { setSheetStatus('時刻を選んでください'); input.focus(); return; }
  if (routineMinutes(time) > logicalMinutes(now)) { setSheetStatus('これから先の時刻は入れられません'); input.focus(); return; }
  if (Records.manualUsed(k.id, Records.day(now))) return;
  if (!Records.setManual(k.id, time, now)) { setSheetStatus(SAVE_FAILED); Sound.play('open'); return; }
  applyRecords(now); // 一覧（手で入れたあとの形）とホームの記録ボタンを描き直す。キィニチは何も言わない（あとから入れることが多いため）
  setSheetStatus(`「${k.label}」を ${time} で入れました`, true);
}
function manualActs(k, st, used, now) {
  if (used) {
    const note = document.createElement('span');
    note.className = 'sheet-used';
    note.textContent = '今日は入力済み';
    return [note];
  }
  const input = document.createElement('input');
  input.type = 'time';
  input.className = 'sheet-time';
  input.value = manualDefault(k.id, st, now);
  input.setAttribute('aria-label', `「${k.label}」の時刻`);
  return [input, sheetButton('入れる', () => saveManual(k, input), ' rec')];
}
function renderSheet(now = new Date()) {
  const day = Records.day(now);
  document.getElementById('records-sheet-title').textContent = `${labelLong(logicalDay(now))}の記録`;
  // 日中の過ごし方が「なし」なら、仕事開始・仕事終わりは出さない（D-187 ③）
  document.getElementById('records-list').replaceChildren(...RECORD_KINDS.filter((k) => DAYTIME.uses || !k.id.startsWith('work_')).map((k) => {
    const st = Records.status(k.id, day);
    const used = Records.manualUsed(k.id, day);
    const li = document.createElement('li');
    li.className = 'sheet-row' + (st.state === 'done' ? ' done' : st.state === 'skipped' ? ' skipped' : '');
    li.dataset.record = k.id;
    const body = document.createElement('span');
    body.className = 'sheet-body';
    const name = document.createElement('span');
    name.className = 'sheet-name';
    name.textContent = k.label;
    const state = document.createElement('span');
    state.className = 'sheet-state';
    state.textContent = (st.state === 'skipped' ? '今日はなし'
      : st.state === 'done' ? (k.repeat ? `✓ ${st.count}回・最後 ${st.time}` : `✓ ${st.time}`) : '未記録') + (used ? '（手入力）' : '');
    body.append(name, state);
    const acts = document.createElement('span');
    acts.className = 'sheet-acts';
    if (sheetEditing) {
      acts.append(...manualActs(k, st, used, now));
    } else if (st.state === 'skipped') {
      acts.append(sheetButton('なしをやめる', sheetAct(() => Records.skip(k.id, false), 'open')));
    } else if (st.state === 'done') {
      if (k.repeat) acts.append(sheetButton('もう1回', sheetAct(() => recordNow(k.id)), ' rec'));
      acts.append(sheetButton(k.repeat ? '1回取り消す' : '取り消す', sheetAct(() => Records.unset(k.id), 'open')));
    } else {
      acts.append(sheetButton('今日はなし', sheetAct(() => Records.skip(k.id, true)), ' skip'), sheetButton('記録', sheetAct(() => recordNow(k.id)), ' rec'));
    }
    li.append(body, acts);
    return li;
  }));
}
document.getElementById('records-more').addEventListener('click', () => {
  Sound.play('open'); // 開ける（D-145）
  homeToast.hide();
  setSheetEditing(false); // 開くときはいつものボタンの形から
  sheet.showModal();
  document.getElementById('records-sheet-close').focus();
});
document.getElementById('records-sheet-close').addEventListener('click', () => sheet.close());
document.getElementById('records-sheet-edit').addEventListener('click', () => setSheetEditing(!sheetEditing));
sheet.addEventListener('click', (e) => { if (e.target === e.currentTarget) sheet.close(); }); // 枠の外を押すと閉じる
applyRecords();
// 毎日の時刻を変えたら、ホームの記録ボタンと次の予定を決め直す
window.addEventListener('routinechange', () => { applyRecords(); lastEventKey = ''; renderNextEvent(); });

// ---------- 予定（D-164。アプリの中の予定） ----------
// 予定を足す・直す・消したら、次の予定・予定画面を描き直す
window.addEventListener('calendarchange', () => { lastEventKey = ''; renderNextEvent(); if (typeof Schedule !== 'undefined') Schedule.refresh(); });

// ---------- 開いたときの判定し直し（P1-11, P1-12） ----------
// ホーム画面のアプリは裏から再開されることが多い。表示に戻ったときに、セリフ・主ボタン・記録・時間帯を判定し直す
const RESUME_REFRESH_MS = 10 * 60 * 1000; // 仮決定（D-019）
let hiddenAt = null;
function onResume(away) {
  const now = new Date();
  applyRecords(now);
  if (away >= RESUME_REFRESH_MS) { // 長く裏にあった：通知から開いた状態を終え、今の時間帯の一言に戻す
    homeToast.hide();
    endNotificationState();
    resetHomeLine(); // 開き直した：一言の重さを数え直す（D-161）
    if (!showMuted(now) && !offerEvening(now)) showIdle(now);
    checkPush(); // 購読が切れていないか確かめ直す
  }
  lastMinute = ''; // 時計と次の予定をすぐ更新する
  tick();
  applyPeriod(now);
  markPrimary(now);
}
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'hidden') { hiddenAt = Date.now(); return; }
  if (hiddenAt === null) return;
  const away = Date.now() - hiddenAt;
  hiddenAt = null;
  onResume(away);
});
window.addEventListener('pageshow', (e) => { if (e.persisted) onResume(Infinity); });

// 通知のタップで画面の移動に失敗したとき、Service Worker から URL が届く（sw.js）。通知から開いたときと同じ処理をする
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.addEventListener('message', (e) => {
    if (!e.data || e.data.type !== 'open-url') return;
    const target = new URL(e.data.url, location.href);
    if (target.hash) location.hash = target.hash; // タイマー終了の通知は #timer を開く（D-028）
    dialogueReady.then(() => applyOpenParams(target.searchParams));
  });
  if (navigator.serviceWorker.startMessages) navigator.serviceWorker.startMessages();
}

// ---------- 設定：キィニチの一言のオン・オフ（D-047） ----------
// オフのときは、各機能画面の一言の面（dialogue-mini）を出さない。ホームのセリフと通知はそのまま
function setSwitch(id, on) {
  const b = document.getElementById(id);
  b.setAttribute('aria-checked', String(on));
  b.textContent = on ? 'オン' : 'オフ';
}
function applyScreenLines() {
  const on = Prefs.get('screenLines');
  document.body.classList.toggle('no-screen-lines', !on);
  setSwitch('pref-lines', on);
}
document.getElementById('pref-lines').addEventListener('click', () => {
  Prefs.set('screenLines', !Prefs.get('screenLines'));
  applyScreenLines();
});
applyScreenLines();
// 声掛けの通知のオン・オフ（D-049）。オフにすると、予約済みの声掛けも取り消す（タイマーの通知は別）
document.getElementById('pref-voice').addEventListener('click', () => {
  Prefs.set('voice', !Prefs.get('voice'));
  setSwitch('pref-voice', Prefs.get('voice'));
  renderCalls();
  window.dispatchEvent(new Event('routinechange'));
});
setSwitch('pref-voice', Prefs.get('voice'));
// 声掛けの量（D-213）：ふだんは3つから選ぶだけ。「項目ごとに選ぶ」を開くと、毎日の時刻の項目が1行ずつ並び、押した項目だけ ちょうど／30分後／なし を選ぶ（D-098）
const CALL_LABELS = { on: 'ちょうど', late: '30分後', off: 'なし' };
let callsOpen = false; // 「項目ごとに選ぶ」を開いているか（覚えない）
let callKind = null;   // 選ぶ画面を開いている項目
function callLevelText(level) {
  if (level === 'low') return '起床と就寝の時刻になったら声をかけます。';
  if (level === 'normal') return '起床と就寝は、時刻になったら声をかけます。食事は、30分過ぎても記録がなければ声をかけます。';
  if (level === 'high') return `「ふつう」に加えて、${[...(DAYTIME.uses ? [DAYTIME.start, DAYTIME.end] : []), '入浴'].join('・')}も時刻になったら声をかけます。`;
  return '今は項目ごとの設定です。上の3つから選ぶと、その内容に変わります。';
}
function renderCalls() {
  const $ = (id) => document.getElementById(id);
  const level = Prefs.callLevel();
  $('call-options').hidden = !Prefs.get('voice'); // 声掛けをオフにしている間は、量を選ぶ所を出さない
  for (const b of $('call-levels').children) b.setAttribute('aria-pressed', String(b.dataset.level === level));
  $('call-level-note').textContent = callLevelText(level);
  $('call-each').setAttribute('aria-expanded', String(callsOpen));
  $('call-each-mark').textContent = callsOpen ? '閉じる ▴' : '開く ▾';
  $('call-list').hidden = !callsOpen;
  $('call-list').replaceChildren(...ROUTINE_ITEMS.filter(([id]) => DAYTIME.uses || !id.startsWith('work_')).map(([id, label]) => {
    const mode = Prefs.callMode(id);
    const li = document.createElement('li');
    li.dataset.id = id;
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'call-row-btn' + (mode === 'off' ? ' off' : '');
    b.setAttribute('aria-label', `${label}の声掛け ${CALL_LABELS[mode]}。変える`);
    for (const [cls, text] of [['call-name', label], ['call-value', CALL_LABELS[mode]], ['band-go', '›']]) {
      const s = document.createElement('span');
      s.className = cls;
      s.textContent = text;
      b.append(s);
    }
    b.addEventListener('click', () => openCall(id, label));
    li.append(b);
    return li;
  }));
}
// 変えたあと：画面と予約を作り直す。保存できなければ知らせる
function callsChanged(ok) {
  document.getElementById('call-status').textContent = ok ? '' : SAVE_FAILED;
  renderCalls();
  if (ok) window.dispatchEvent(new Event('routinechange'));
}
// 選ぶ画面の説明：平日・休日・足した型の時刻から、実際に声が掛かる時刻を書く（同じなら1つ。使っていない区分は出さない。就寝は次の日の区分で決まる。D-155）
function callTimes(id, plus) {
  const r = Routine.load();
  const at = (kind) => { const t = Routine.pointsOf(Routine.patternOf(kind, r))[id]; return t ? clockHm(clockMin(t) + plus) : null; };
  // 足した型（D-251）も並べる。同じ時刻の区分はまとめる（例：平日と早番の日 12:00・休日 13:00）
  const names = new Map();
  for (const [kind, name] of Routine.kinds(r)) names.set(at(kind), [...(names.get(at(kind)) || []), name]);
  if (names.size === 1 && !names.has(null)) return `${[...names.keys()][0]} `;
  const parts = [...names].filter(([t]) => t).map(([t, list]) => `${list.join('と')} ${t}`);
  return parts.length ? `${id === 'sleep' ? '翌朝が' : ''}${parts.join('・')} ` : plus ? `時刻の${plus}分後` : '時刻';
}
function openCall(id, label) {
  Sound.play('open'); // 画面・欄を開ける（D-145）
  callKind = id;
  document.getElementById('call-heading').textContent = `${label}の声掛け`;
  const now = Prefs.callMode(id);
  const texts = { on: `${callTimes(id, 0)}になったら`, late: `${callTimes(id, 30)}になっても記録がなければ`, off: '声をかけません' };
  document.getElementById('call-pick').replaceChildren(...Object.keys(CALL_LABELS).map((mode) => {
    const li = document.createElement('li');
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'call-row-btn call-choice';
    b.dataset.call = mode;
    b.setAttribute('aria-pressed', String(mode === now));
    const name = document.createElement('span');
    name.className = 'call-name';
    name.textContent = CALL_LABELS[mode];
    const sub = document.createElement('small');
    sub.textContent = texts[mode];
    name.append(sub);
    const check = document.createElement('span');
    check.className = 'call-check';
    check.setAttribute('aria-hidden', 'true');
    check.textContent = mode === now ? '✓' : '';
    b.append(name, check);
    b.addEventListener('click', () => pickCall(mode));
    li.append(b);
    return li;
  }));
  document.getElementById('call-dialog').showModal();
}
function pickCall(mode) {
  const id = callKind;
  const changed = Prefs.callMode(id) !== mode;
  document.getElementById('call-dialog').close();
  Sound.play('select');
  if (changed) callsChanged(Prefs.setCallMode(id, mode));
  const row = document.querySelector(`#call-list li[data-id="${id}"] button`); // 一覧を作り直したので、押した行に戻す
  if (row) row.focus({ preventScroll: true });
}
for (const b of document.getElementById('call-levels').children) {
  b.addEventListener('click', () => { if (Prefs.callLevel() !== b.dataset.level) callsChanged(Prefs.setCallLevel(b.dataset.level)); });
}
document.getElementById('call-each').addEventListener('click', () => {
  callsOpen = !callsOpen;
  Sound.play(callsOpen ? 'open' : 'close');
  renderCalls();
});
document.getElementById('call-close').addEventListener('click', () => document.getElementById('call-dialog').close());
document.getElementById('call-dialog').addEventListener('click', (e) => { if (e.target === e.currentTarget) { Sound.play('close'); e.currentTarget.close(); } });
renderCalls();
// 1日の輪の色（D-111）：項目ごとに8色から選ぶ。押すと選ぶ画面
let ringColorKind = null;
function swatchButton(c, pressed, onClick) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'swatch-btn';
  b.setAttribute('aria-label', RING_COLORS[c]);
  b.setAttribute('aria-pressed', String(pressed));
  const sw = document.createElement('span');
  sw.className = 'swatch ' + c;
  b.append(sw);
  b.addEventListener('click', onClick);
  return b;
}
function renderRingColors() {
  document.getElementById('ring-colors').replaceChildren(...RING_ITEMS.filter(([kind]) => DAYTIME.uses || kind !== 'work').map(([kind, name]) => {
    const li = document.createElement('li');
    li.className = 'ring-color-row';
    const label = document.createElement('span');
    label.className = 'ring-color-name';
    label.textContent = name;
    const b = swatchButton(RingColors.of(kind), false, () => openRingColor(kind, name));
    b.dataset.ring = kind;
    b.removeAttribute('aria-pressed');
    b.setAttribute('aria-label', `${name}の色（今は${RING_COLORS[RingColors.of(kind)]}）を変える`);
    li.append(label, b);
    return li;
  }));
}
function openRingColor(kind, name) {
  Sound.play('open'); // 画面・欄を開ける（D-145）
  ringColorKind = kind;
  document.getElementById('ring-color-heading').textContent = `${name}の色`;
  const now = RingColors.of(kind);
  document.getElementById('ring-color-pick').replaceChildren(...Object.keys(RING_COLORS).map((c) => swatchButton(c, c === now, () => pickRingColor(c))));
  document.getElementById('ring-color-dialog').showModal();
}
function pickRingColor(c) {
  RingColors.set(ringColorKind, c);
  document.getElementById('ring-color-dialog').close();
  renderRingColors();
  if (typeof Schedule !== 'undefined') Schedule.refresh();
}
document.getElementById('ring-color-reset').addEventListener('click', () => pickRingColor(null));
document.getElementById('ring-color-close').addEventListener('click', () => document.getElementById('ring-color-dialog').close());
renderRingColors();
// 予定の「1日」を記録した時刻に合わせるかのオン・オフ（D-229）。予定の画面は開くたびに描き直す
document.getElementById('pref-follow').addEventListener('click', () => {
  Prefs.set('followRecords', !Prefs.get('followRecords'));
  setSwitch('pref-follow', Prefs.get('followRecords'));
});
setSwitch('pref-follow', Prefs.get('followRecords'));
// 週報の作成のオン・オフ（D-058。欄の名前は D-201）
document.getElementById('pref-weekly').addEventListener('click', () => {
  Prefs.set('weekly', !Prefs.get('weekly'));
  setSwitch('pref-weekly', Prefs.get('weekly'));
});
setSwitch('pref-weekly', Prefs.get('weekly'));
// 効果音（R8。D-139・D-142）：音の大きさのつまみ（0〜100。0 は鳴らさない）と、選ぶときの音のオン・オフ
const soundVolume = document.getElementById('sound-volume');
function showSoundVolume(v) {
  const text = v > 0 ? String(v) : 'オフ';
  document.getElementById('sound-volume-value').textContent = text;
  soundVolume.setAttribute('aria-valuetext', text);
}
function applySound() {
  const s = Sound.settings();
  soundVolume.value = String(s.volume);
  showSoundVolume(s.volume);
  setSwitch('pref-sound-select', s.select);
}
soundVolume.addEventListener('input', () => { Sound.set('volume', Number(soundVolume.value)); showSoundVolume(Number(soundVolume.value)); });
soundVolume.addEventListener('change', () => { Sound.set('volume', Number(soundVolume.value)); applySound(); Sound.play('decide'); }); // 離したら、その大きさで1回鳴らす
document.getElementById('pref-sound-select').addEventListener('click', () => { Sound.set('select', !Sound.settings().select); applySound(); });
applySound();
// キィニチの話し方（D-082）。変えたら声掛けの通知の文も選び直す（notify.js が tonechange を聞く）
const TONE_NOTES = {
  client: 'あなたは依頼人です。キィニチは無愛想ですが礼儀正しく、引き受けたことは確実にこなします（最初はこの設定です）。',
  friend: 'あなたは親しい友人です。キィニチの言い方は短く、ときどき軽い皮肉や本音が混ざります。',
  sweet: 'あなたは、キィニチが気を許した相手です。手間を引き受け、休んでいいと言い、短く素直に褒めてくれます。',
};
function applyTone() {
  const t = currentTone();
  for (const b of document.querySelectorAll('#view-set-kiinichi [data-tone]')) b.setAttribute('aria-pressed', String(b.dataset.tone === t));
  setText('tone-note', TONE_NOTES[t]);
}
for (const b of document.querySelectorAll('#view-set-kiinichi [data-tone]')) {
  b.addEventListener('click', () => {
    if (currentTone() === b.dataset.tone) return;
    Prefs.set('tone', b.dataset.tone);
    applyTone();
    window.dispatchEvent(new Event('tonechange'));
  });
}
applyTone();
// 設定の入口の2行目に、今の設定を出す（D-266）。設定の最初の画面を開くたびに読み直す
function renderSettingLinks() {
  const text = (sel) => document.querySelector(sel).textContent, portrait = Portrait.conf();
  const now = {
    'set-kiinichi': `話し方：${text('#view-set-kiinichi [data-tone][aria-pressed="true"]')} ・ 一言：${text('#pref-lines')} ・ 立ち絵：${!portrait ? '紋章' : portrait.builtin ? '標準' : '写真'}`,
    'set-calls': `声掛け：${text('#pref-voice')} ・ 効果音：${text('#sound-volume-value')}`,
    'set-weekly': `週報の作成：${text('#pref-weekly')}`,
  };
  for (const [id, t] of Object.entries(now)) document.querySelector(`#view-settings [data-view="${id}"] .sub-link-now`).textContent = t;
}
window.addEventListener('hashchange', () => { if (location.hash === '#settings') renderSettingLinks(); });
document.addEventListener('DOMContentLoaded', renderSettingLinks); // 設定の画面から開き直したとき（portrait.js を読んだあと）

// Web Push：ボタン操作 → 通知許可 → 購読 → 送信サーバーに登録

function base64UrlToBytes(str) {
  const s = atob(str.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((str.length + 3) % 4));
  return Uint8Array.from(s, (c) => c.charCodeAt(0));
}

// prepare：許可を取ったあと、購読の前に行うこと（招待コードでの登録。許可ダイアログは押した直後に出す必要があるため、先に許可を取る）
async function enablePush(prepare) {
  if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
    throw new Error(isStandalone() ? 'この端末はWeb Pushに対応していません（iOS 16.4以降が必要）'
                                   : 'ホーム画面のアイコンから開いてください（Safariでは使えません）');
  }
  // 許可ダイアログは利用者の操作の直後に出す必要がある（iOSの制約）
  const permission = pushAllowed() ? 'granted' : await Notification.requestPermission();
  if (permission !== 'granted') throw new Error('通知が許可されませんでした');
  if (prepare) await prepare();
  const { publicKey } = await Settings.api('/api/vapid-public-key', { auth: false });
  const reg = await navigator.serviceWorker.ready;
  let sub = await reg.pushManager.getSubscription();
  if (sub) {
    // 送信サーバーの鍵が変わっていたら作り直す
    const current = sub.options && sub.options.applicationServerKey;
    const same = current && btoa(String.fromCharCode(...new Uint8Array(current))) === btoa(String.fromCharCode(...base64UrlToBytes(publicKey)));
    if (!same) { await sub.unsubscribe(); sub = null; }
  }
  if (!sub) {
    sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: base64UrlToBytes(publicKey) });
  }
  await Settings.api('/api/subscribe', { method: 'POST', body: sub.toJSON() });
}

// 購読が切れていないかを確かめ、切れていたら登録し直す（D-033）。
// 送信サーバーは、プッシュサービスに「購読が無効」と言われると購読を消す。そのままだと、利用者が設定で押し直すまで通知がすべて止まる。
// 設定済み・通知を許可済みのときだけ動く（許可ダイアログは出ない）。通信できないときは何もしない
let pushCheck = null;
function checkPush() {
  if (document.body.dataset.state !== 'ready' || !Settings.ready()) return Promise.resolve(false);
  if (!('Notification' in window) || Notification.permission !== 'granted') return Promise.resolve(false);
  if (pushCheck) return pushCheck; // 同時に2回は動かさない
  pushCheck = Settings.api('/api/status')
    .then((st) => { Settings.refresh(st); return st.subscribed === false ? repairPush() : false; })
    .catch(() => false)
    .finally(() => { pushCheck = null; });
  return pushCheck;
}
// 登録し直す。できたら true。タイマーと声掛けから同時に呼ばれても1回だけ行う
let repairing = null;
function repairPush() {
  if (!pushAllowed()) return Promise.resolve(false); // 通知を断った端末（D-225）。確認の画面を勝手に出さない
  if (repairing) return repairing;
  repairing = enablePush()
    .then(() => { setText('push-status', '有効（送信サーバーに登録し直しました）', 'ok'); return true; })
    .catch((e) => { setText('push-status', '通知の登録が切れています。「通知を有効にする」を押してください（' + e.message + '）', 'ng'); return false; })
    .finally(() => { repairing = null; });
  return repairing;
}

function explainError(e) {
  if (/許可されませんでした/.test(e.message)) {
    return e.message + '。iPhoneの「設定」→「通知」で、このアプリ（ホーム画面のアイコンと同じ名前）の通知をオンにしてから、もう一度押してください';
  }
  return e.message;
}

// ---------- 通知の設定（通知とデータ。D-173） ----------
const $id = (id) => document.getElementById(id);
for (const el of document.querySelectorAll('[data-privacy]')) el.append($id('privacy-text').content.cloneNode(true));
function renderPush() {
  const d = Settings.device();
  setText('push-device', d ? `${d.id.slice(0, 6)}…` : '未登録'); // 種類（招待制・週報）は出さない（D-176）
  $id('enable-push').hidden = !d;
  $id('push-registered').hidden = !d;
  $id('push-join').hidden = Boolean(d);
  $id('owner-card').hidden = !(d && d.role === 'owner');
  $id('push-alert').hidden = !(!d && document.body.dataset.state === 'ready');
}
function pushAction(text, ok = true) { setText('push-action', text, ok ? 'status' : 'status ng'); }
renderPush();
window.addEventListener('pushdevicelost', () => {
  renderPush();
  setText('push-status', 'この端末の登録が送信サーバーから消えています。招待コードで登録し直してください', 'ng');
});
window.addEventListener('pushrolechange', renderPush);

$id('push-join-go').addEventListener('click', () => {
  const invite = $id('push-invite').value.trim();
  if (!invite) { pushAction('招待コードを入力してください', false); return; }
  pushAction('登録しています…');
  enablePush(() => Settings.register(invite))
    .then(() => {
      Sound.play('decide');
      $id('push-invite').value = '';
      pushAction('送信サーバーに登録し、通知を有効にしました');
      setText('push-status', '有効（送信サーバーに登録済み）', 'ok');
    })
    .catch((e) => { Sound.play('open'); pushAction('失敗: ' + explainError(e), false); })
    .finally(() => { if (Settings.device()) Settings.announce(); renderPush(); });
});
$id('push-rotate').addEventListener('click', () => {
  pushAction('作り直しています…');
  Settings.rotate()
    .then(() => { Sound.play('decide'); pushAction('端末の鍵を作り直しました（前の鍵は使えません）'); })
    .catch((e) => { Sound.play('open'); pushAction('失敗: ' + e.message, false); })
    .finally(renderPush);
});
$id('push-unregister').addEventListener('click', async () => {
  const ok = await confirmDialog('この端末の登録を解除します。通知は届かなくなり、送信サーバー上の端末ID・通知の送信先・予約を削除します。この端末の日報や記録は残ります。', '解除する', true);
  if (!ok) return;
  pushAction('解除しています…');
  try {
    await Settings.unregister();
    try { const sub = await (await navigator.serviceWorker.ready).pushManager.getSubscription(); if (sub) await sub.unsubscribe(); } catch (_) {}
    pushAction('解除しました。また使うときは、招待コードで登録してください');
    setText('push-status', '未設定', '');
  } catch (e) {
    pushAction('失敗: ' + e.message, false);
  }
  renderPush();
});

// 開発者向け（管理者の端末だけ。D-171 ⑧）
function makeInvite(weekly) {
  setText('invite-status', '作っています…', 'status');
  Settings.api('/api/admin/invite', { method: 'POST', body: { weekly, note: $id('invite-note').value.trim() } })
    .then((r) => {
      $id('invite-code').hidden = $id('invite-copy').hidden = false;
      $id('invite-code').textContent = r.code;
      lastInvite = r;
      setText('invite-status', `${weekly ? '週報つきの' : ''}招待コードです（有効期限 ${new Date(r.expiresAt).toLocaleDateString('ja-JP')}、1回のみ使用可）`, 'status');
      $id('invite-note').value = '';
    })
    .catch((e) => setText('invite-status', '失敗: ' + e.message, 'status ng'));
}
let lastInvite = null;
// 友人に送る案内文（D-177）。URL はこのアプリの場所から作る
function inviteMessage(r) {
  const url = location.origin + location.pathname.replace(/index\.html$/, '');
  const until = new Date(r.expiresAt).toLocaleDateString('ja-JP');
  return [
    'いちにちキィニチの招待コードです。',
    `1. iPhone の Safari で開く：${url}`,
    '2. 「共有」→「ホーム画面に追加」を選び、「ウェブアプリとして開く」をオンにして追加する',
    `3. ホーム画面のアイコンから開き、招待コード「${r.code}」を入力する`,
    '4. 通知の確認で「許可」を選ぶ',
    '',
    `招待コードは1回だけ使えます。有効期限は${until}です。iOS 16.4 以降が必要です。`,
    '記録は iPhone の中に保存されるので、アプリを削除すると消えます。機種変更のときは、先に「設定」→「通知とデータ」→「引っ越し」で書き出してください。',
  ].join('\n');
}
$id('invite-copy').addEventListener('click', async () => {
  if (!lastInvite) return;
  try {
    await navigator.clipboard.writeText(inviteMessage(lastInvite));
    Sound.play('decide');
    setText('invite-status', '案内文をコピーしました', 'status');
  } catch (_) {
    setText('invite-status', 'コピーできませんでした。招待コードを長押ししてコピーしてください', 'status ng');
  }
});
$id('invite-make').addEventListener('click', () => makeInvite(false));
$id('invite-make-weekly').addEventListener('click', () => makeInvite(true));
function deviceRow(d) {
  const li = document.createElement('li');
  const seen = new Date(d.seen_at).toLocaleDateString('ja-JP');
  const text = document.createElement('p');
  text.textContent = `${d.self ? 'この端末' : (d.note || '名前なし')}・${d.role === 'owner' ? '管理者' : '招待'}・${d.weekly ? `週報あり（今月 ${d.weekly_used} 回）` : '週報なし'}・${d.subscribed ? '通知あり' : '通知なし'}・${seen} に使用`;
  li.append(text);
  if (!d.self) {
    const row = document.createElement('div');
    row.className = 'form-actions';
    const w = document.createElement('button');
    w.type = 'button'; w.className = 'cut-btn quiet'; w.textContent = d.weekly ? '週報を外す' : '週報を付ける';
    w.addEventListener('click', () => Settings.api('/api/admin/device', { method: 'POST', body: { id: d.id, action: 'weekly', weekly: !d.weekly } }).then(loadDevices).catch((e) => setText('invite-status', '失敗: ' + e.message, 'status ng')));
    const del = document.createElement('button');
    del.type = 'button'; del.className = 'cut-btn quiet'; del.textContent = '消す';
    del.addEventListener('click', async () => {
      if (!(await confirmDialog(`${d.note || 'この'}端末の登録を消します。その端末には、招待コードで登録し直すまで通知が届きません。`, '消す', true))) return;
      Settings.api('/api/admin/device', { method: 'POST', body: { id: d.id, action: 'remove' } }).then(loadDevices).catch((e) => setText('invite-status', '失敗: ' + e.message, 'status ng'));
    });
    row.append(w, del);
    li.append(row);
  }
  return li;
}
function loadDevices() {
  return Settings.api('/api/admin/devices').then((r) => {
    $id('device-list').replaceChildren(...r.devices.map(deviceRow));
    setText('invite-status', `端末 ${r.devices.length}/${r.max} 台・使われていない招待コード ${r.invites} 件・今月の週報 ${r.weeklyTotal.used}/${r.weeklyTotal.limit} 回`, 'status');
  }).catch((e) => setText('invite-status', '失敗: ' + e.message, 'status ng'));
}
$id('devices-load').addEventListener('click', loadDevices);
// 送信の記録（D-177）
const signed = (n) => (n > 0 ? '+' : '') + n;
function statsLines(r) {
  if (!r.count) return ['送信の記録はまだありません。'];
  const lines = [`直近 ${r.count} 件：送信 ${r.sent}・再送待ち ${r.retry}・送信不可 ${r.dropped}`];
  if (r.sent) lines.push(`予約時刻との差：中央値 ${signed(r.lagSec.median)} 秒、最大 ${signed(r.lagSec.max)} 秒、最小 ${signed(r.lagSec.min)} 秒`);
  if (r.cron) lines.push(`Cron 1回の経過時間：直近 ${r.cron.last.ms} ms（${r.cron.last.n} 件）、7日間の最大 ${r.cron.max.ms} ms（${r.cron.max.n} 件）`);
  lines.push(`送信待ちの予約：${r.queued} 件`);
  return lines;
}
$id('stats-load').addEventListener('click', () => {
  Settings.api('/api/admin/stats').then((r) => {
    $id('send-stats').replaceChildren(...statsLines(r).map((t) => { const p = document.createElement('p'); p.textContent = t; return p; }));
  }).catch((e) => setText('invite-status', '失敗: ' + e.message, 'status ng'));
});

document.getElementById('enable-push').addEventListener('click', () => {
  setText('push-status', '設定中…', '');
  enablePush()
    .then(() => { Sound.play('decide'); setText('push-status', '有効（送信サーバーに登録済み）', 'ok'); Settings.announce(); }) // 有効にできた＝決定、だめ＝開ける（D-145）。断っていた間の声掛けの予約を入れる（D-225）
    .catch((e) => { Sound.play('open'); setText('push-status', '失敗: ' + explainError(e), 'ng'); });
});

if ('serviceWorker' in navigator) {
  navigator.serviceWorker
    .register('sw.js', { updateViaCache: 'none' }) // sw.js 自体も一時保存を使わず更新を確認する
    .then(() => navigator.serviceWorker.ready)
    .then((reg) => {
      setText('sw-status', '登録済み', 'ok');
      if (reg.pushManager) {
        reg.pushManager.getSubscription().then((sub) => {
          if (sub) setText('push-status', '購読あり（この端末）', 'ok');
        }).catch(() => {}).then(checkPush);
      }
    })
    .catch((e) => setText('sw-status', '登録失敗: ' + e.message, 'ng'));
} else {
  setText('sw-status', '非対応', 'ng');
}
