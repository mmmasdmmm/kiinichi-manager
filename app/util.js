// 各画面が共通で使う小道具（日付・保存）。画面には触らない。index.html で最初に読み込む。

function pad(n) { return String(n).padStart(2, '0'); }
function hm(d) { return `${pad(d.getHours())}:${pad(d.getMinutes())}`; }
function dateStr(d) { return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; }
// n 日後の同じ時刻
function addDays(d, n) { const x = new Date(d); x.setDate(x.getDate() + n); return x; }
// その日の 0 時
function startOfDay(d) { const x = new Date(d); x.setHours(0, 0, 0, 0); return x; }
// 'YYYY-MM-DD' → その日の 0 時
function parseDay(key) { const [y, m, d] = key.split('-').map(Number); return new Date(y, m - 1, d); }
// 日付の表示：短い「11/20(金)」、長い「11月20日(金)」
function labelShort(d) { return d.toLocaleDateString('ja-JP', { month: 'numeric', day: 'numeric', weekday: 'short' }); }
function labelLong(d) { return d.toLocaleDateString('ja-JP', { month: 'long', day: 'numeric', weekday: 'short' }); }

// ---------- 1日の区切り（D-034） ----------
// 記録・日報・タスクの期限と完了日・通知のキーは、朝4時で日付を区切る（深夜1時は「前の日」）。
// 予定画面と「次の予定」は暦どおり（0時区切り）のまま。
const DAY_STARTS_AT = 4; // 時
// その時刻が属する日（0時の Date）
function logicalDay(now = new Date()) {
  const d = startOfDay(now);
  if (now.getHours() < DAY_STARTS_AT) d.setDate(d.getDate() - 1);
  return d;
}
// その時刻が属する日の 'YYYY-MM-DD'
function todayKey(now = new Date()) { return dateStr(logicalDay(now)); }

function newId() { return Date.now().toString(36) + Math.random().toString(36).slice(2, 7); }

// ---------- 端末内の保存（localStorage。フェーズ2で保存先を変えるときは、ここを差し替える） ----------
const Store = {
  // 読めない・壊れているときは fallback
  read(key, fallback = null) {
    try {
      const raw = localStorage.getItem(key);
      return raw === null ? fallback : JSON.parse(raw);
    } catch (_) { return fallback; }
  },
  // 保存できたら true。失敗（容量超過など）しても例外は出さない。呼び出し側が false を見て画面に知らせる
  write(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch (_) { return false; }
    // スプレッドシートに控えるデータが変わったことを知らせる（sync.js。D-050）
    if (SYNCED.includes(key)) window.dispatchEvent(new CustomEvent('datachange', { detail: key }));
    return true;
  },
  remove(key) {
    try { localStorage.removeItem(key); } catch (_) {}
  },
};
const SAVE_FAILED = '保存できませんでした。もう一度試してください';

// ---------- 保存の形（D-043。項目の一覧は docs/data_schema.md） ----------
// データのキーは db.* にそろえ、db.meta.schema に形の版を持つ。形を変えるときは MIGRATIONS に 1 つ足す。
const DB = {
  meta: 'db.meta',               // { schema: 6 }
  tasks: 'db.tasks',             // [ { id, title, due, priority, subtasks: [ { id, title, done, doneAt } ], done, doneAt, createdAt, updatedAt, toReport } ]
  reports: 'db.reports',         // { 'YYYY-MM-DD': { mood, feel, log, memo, tasks: [名前], heavy, know（旧）, concern（旧）, left（旧）, savedAt } } … 欄は D-149・D-259
  reportDraft: 'db.reportDraft', // { date, mood, feel, log, memo } … 保存前の書きかけ（この端末だけ）
  records: 'db.records',         // { 'YYYY-MM-DD': { wake: { time: '07:12', at: 1794190000000 }, … } } … 日付は朝4時区切り
  timer: 'db.timer',             // { list: [ { id, name, minutes } ], running, done, cancelPending } … list は一覧のテンプレート（初めの4つも利用者が足したものも同じ形。D-206）
  pomodoro: 'db.pomodoro',       // { conf: { work, short, long, rounds, autoBreak, autoWork }, run } … ポモドーロの設定と、動いている回（D-207。この端末だけ）
  pomoNotify: 'db.pomoNotify',   // { 予約したキー: 送る時刻 } … ポモドーロの切り替わりの通知の予約（D-207。この端末だけ・引っ越しで移さない）
  routineOverrides: 'db.routineOverrides', // { 'YYYY-MM-DD': { 項目: 'HH:MM' か null } } … 毎日の時刻をその日だけ変えたもの（D-060 ⑭）
  routine: 'db.routine',         // { weekday: { sleep: { start, min }, … }, holiday: { … }, types: [{ id, name, days, pattern }], holidays: [0, 6], … } … 毎日の時刻（D-048・D-251）
  prefs: 'db.prefs',             // { screenLines: true, voice: true, weekly: true, taskFolded: [], tone: 'client' } … 端末ごとの好み（D-047, D-049, D-082）
  sync: 'db.sync',               // { url, token, lastAt, lastSig, dirty, error } … スプレッドシートへの控えの送り先と状態（D-050。この端末だけ）
  events: 'db.events',           // [ { id, title, memo, color, allDay, date, endDate, start, end, seriesId, createdAt, updatedAt } ] … 予定（D-164〜D-166。端末が正本。スプレッドシートに控え）
  eventSeries: 'db.eventSeries', // [ { id, title, memo, color, allDay, start, end, days, from, through, createdAt, updatedAt } ] … 予定のくり返しのもと（D-166）
  topic: 'db.topic',             // { 週の初めの日付: { text, at } } … 今週の話題（D-244）。欄は D-259 でなくし、前に書いた分だけが残る
  weekly: 'db.weekly',           // { 週の初めの日付: { parts, tone, v, level, at, unread, topic, reply, redone }（古いものは { text, at }） } … 週報（D-058・D-148）
  stats: 'db.stats',             // { days: { 日付: { notified, missed, skipped, unused, timers } }, closedThrough, lineShown } … 内部の記録（D-060 ⑩。この端末だけ・見せない）
  portrait: 'db.portrait',     // { w, h, alpha, scale, x, y, ui, at } … 写真から選んだ立ち絵の置き方と部品の透け具合（D-066, D-067。画像は IndexedDB。この端末だけ）
  faces: 'db.faces',           // 前の版で入れた「表情ごとの画像」の控え（D-219）。もう使わない（D-236）。初期設定に戻すと消える
  faceNow: 'db.faceNow',       // { face, at, tired: { key, at } } … 今の表情と変えた時刻、「疲れた」に気づいた時刻（D-219。この端末だけ）
  evening: 'db.evening',         // { date, moodDate, moodBy } … 夕方の提案をホームで出した日（その日1回だけにするため。D-073）と、夜の記録で調子を聞いた日・そのときの記録（D-275）。この端末だけ
  touch: 'db.touch',             // { mutedUntil, stoppedAt, muteLevel, lastAt } … 触る段階の打ち切りの黙る時間（D-087, D-088。閉じても覚える。この端末だけ）
  scenes: 'db.scenes',           // { first, since, shown: { キー: 日付 }, tasksSeen: { date, done } } … ホームを開いたときの場面（D-083。この端末だけ）
  season: 'db.season',           // { 'yearend-2026': { answer: 'asked' / 'later' / 'none' / 'added', at: 日付, again } } … 夏と年末の連休を聞いた控え（D-191。この端末だけ）
  timerLog: 'db.timerLog',       // [ { id, taskId, name, start, end, minutes, how } ] … タスクから始めたタイマーの記録（D-117。90日。スプレッドシートに控え）
  blocks: 'db.blocks',           // [ { id, date, start, end, kind, title, taskId, color } ] … 1日の輪に置いた時間（D-112。スプレッドシートに控え）
  routineReview: 'db.routineReview', // { week, kept: ['weekday|bath', …], seen: { 'weekday|bath': ミリ秒 } } … 毎日の時刻の見直しの提案で「このまま」を選んだもの（kept はその週だけ。seen はそのとき見ていたいちばん新しい記録。D-159・D-255。この端末だけ）
  lastSeen: 'db.lastSeen',       // { at } … 最後にアプリを使っていた時刻（休憩の声掛けの判定。D-194。この端末だけ・引っ越しで移さない）
  guide: 'db.guide',             // { schedule, records, weekly, header, routine: { shown: 出した回数, at, done }, fresh } … 初回だけの案内（D-261・D-269。fresh は、header と routine を出す人の印。この端末だけ）
  notify: 'db.notify',           // { 予約したキー: { at, body } } … 送信サーバーに予約した声掛け（D-049。この端末だけ）
};
const SCHEMA = 7;
// スプレッドシートに控えるデータ（D-050）
const SYNCED = [DB.tasks, DB.reports, DB.records, DB.routine, DB.routineOverrides, DB.timer, DB.blocks, DB.timerLog, DB.events, DB.eventSeries]; // blocks：1日の輪に置いた時間（D-112）。timerLog：タイマーの記録（D-117）。events・eventSeries：予定とくり返し（D-165・D-166）
// ---------- 毎日の時刻の形（D-155）：開始＋長さ ----------
// 帯は睡眠・朝食・仕事・昼食・夕食・入浴の6つ。{ start: 'HH:MM', min: 分 } か null（なし）。終わり＝開始＋長さ。
// 版 3 までは8つの時刻（起床・朝食・仕事開始・昼食・仕事終わり・夕食・入浴・就寝）で持っていた。routineBandsFromPoints がそこから逆算する
// 日中の過ごし方（D-187）：仕事（はじめ）・学校・なし。名前と、仕事の帯を記録と声掛けに使うかを決める。変えるのは setDaytime（routine.js）だけ
function daytimeOf(value) {
  const kind = ['work', 'school', 'none'].includes(value) ? value : 'work';
  const [band, start, end] = kind === 'school' ? ['学校', '授業開始', '授業終わり'] : ['仕事', '仕事開始', '仕事終わり'];
  return { kind, uses: kind !== 'none', band, start, end };
}
const DAYTIME = daytimeOf((Store.read(DB.prefs, {}) || {}).daytime);
// 休みの期間（D-189）：1つの期間の長さ（日）の上限と、これから先の期間の数の上限。長さは終わりの日を含めて数える
const BREAK_MAX_DAYS = 92;
const BREAK_MAX_COUNT = 10;
function breakDays(b) { return Math.round((parseDay(b.end) - parseDay(b.start)) / 86400000) + 1; }
const ROUTINE_BANDS = [['sleep', '睡眠'], ['breakfast', '朝食'], ['work', DAYTIME.band], ['lunch', '昼食'], ['dinner', '夕食'], ['bath', '入浴']];
// 画面に出す帯（「なし」のときは仕事の帯を出さない。保存した値は消さない）
const shownBands = () => ROUTINE_BANDS.filter(([id]) => DAYTIME.uses || id !== 'work');
const BAND_DEFAULT_MIN = { sleep: 450, work: 480, breakfast: 60, lunch: 60, dinner: 60, bath: 60 }; // 食事・入浴は1時間（D-232。前は30分）
const OLD_LIFE_MIN = 30; // 版 3 までのデータ（長さを持たない）から読み替えるときの、食事・入浴の長さ。使っている端末の時刻を変えないため、30分のまま
const BAND_RANGE = { sleep: [60, 960], work: [60, 960], breakfast: [5, 180], lunch: [5, 180], dinner: [5, 180], bath: [5, 180] };
const HHMM = /^([01]\d|2[0-3]):[0-5]\d$/;
const clockMin = (hhmm) => { const [h, m] = hhmm.split(':').map(Number); return h * 60 + m; };
const clockHm = (min) => { const v = ((min % 1440) + 1440) % 1440; return `${String(Math.floor(v / 60)).padStart(2, '0')}:${String(v % 60).padStart(2, '0')}`; };
const bandEnd = (b) => (b ? clockHm(clockMin(b.start) + b.min) : null);
function clampBandMin(id, min) { const [lo, hi] = BAND_RANGE[id]; return Math.min(hi, Math.max(lo, Math.round(min))); }
// 8つの時刻の1区分 → 6つの帯。睡眠＝その区分の就寝 → 起床、仕事＝仕事開始 → 仕事終わり。片方だけのときは既定の長さで補う
function routineBandsFromPoints(p, lifeMin = OLD_LIFE_MIN) {
  const t = (id) => (p && typeof p[id] === 'string' && HHMM.test(p[id]) ? p[id] : null);
  const span = (a, b) => { const d = ((clockMin(b) - clockMin(a)) % 1440 + 1440) % 1440; return d || null; };
  const pair = (id, s, e) => {
    if (s && e) return { start: s, min: clampBandMin(id, span(s, e) || BAND_DEFAULT_MIN[id]) };
    if (s) return { start: s, min: BAND_DEFAULT_MIN[id] };
    if (e) return { start: clockHm(clockMin(e) - BAND_DEFAULT_MIN[id]), min: BAND_DEFAULT_MIN[id] };
    return null;
  };
  const out = { sleep: pair('sleep', t('sleep'), t('wake')), work: pair('work', t('work_start'), t('work_end')) };
  for (const id of ['breakfast', 'lunch', 'dinner', 'bath']) out[id] = t(id) ? { start: t(id), min: lifeMin } : null;
  return out;
}
// 版 3 までの形か（起床・仕事開始などの時刻を持つ）
const isPointRoutine = (p) => Boolean(p && typeof p === 'object' && ['wake', 'work_start', 'work_end'].some((k) => k in p) || (p && typeof p.sleep === 'string'));

// 初めから入っているタイマー（D-026 ③）。kind は終了のセリフ（timer_done.*）の種類
const TIMER_FIRST = [
  { id: 'work', name: '作業', minutes: 25, kind: 'work' },
  { id: 'break', name: '休憩', minutes: 5, kind: 'break' },
  { id: 'bath', name: '入浴', minutes: 20, kind: 'bath' },
  { id: 'brush', name: '歯磨き', minutes: 3, kind: 'brush' },
];
// 保存した中身から、一覧のテンプレート [ { id, name, minutes } ] を作る（D-206）。list があればそれだけ（空なら空のまま）。
// 前の形（custom＝作ったもの、builtin＝用途別で変えた分）なら、用途別（変えた時間で）→ 作ったもの の順に並べる
function timerList(s) {
  const ok = (n) => Number.isInteger(n) && n >= 1 && n <= 600;
  const good = (list) => list.filter((t) => t && typeof t.name === 'string' && ok(t.minutes)).map(({ id, name, minutes }) => ({ id, name, minutes }));
  if (s && Array.isArray(s.list)) return good(s.list);
  const changed = (s && s.builtin) || {};
  return [...TIMER_FIRST.map(({ id, name, minutes }) => ({ id, name, minutes: ok(changed[id]) ? changed[id] : minutes })), ...good(s && Array.isArray(s.custom) ? s.custom : [])];
}

const MIGRATIONS = {
  // 1（フェーズ1の仮の保存先）→ 2：キーを db.* に移す。記録は当日分だけだったものを、日付ごとの履歴にする
  2() {
    const moves = [['tasks.v1', DB.tasks], ['reports.v1', DB.reports], ['reports.draft', DB.reportDraft], ['timer.v1', DB.timer]];
    for (const [from, to] of moves) {
      const old = Store.read(from);
      if (old === null || Store.read(to) !== null) continue; // 新しいほうにもうあれば、そちらを残す
      if (from === 'tasks.v1' && Array.isArray(old)) {
        for (const t of old) if (t && !t.updatedAt) t.updatedAt = t.doneAt || t.createdAt || Date.now();
      }
      if (!Store.write(to, old)) return false;
    }
    const today = Store.read('records.today');
    if (today && typeof today.date === 'string' && today.items && Store.read(DB.records) === null) {
      const day = {};
      for (const [kind, time] of Object.entries(today.items)) {
        if (typeof time === 'string') day[kind] = { time, at: parseDay(today.date).getTime() };
      }
      if (!Store.write(DB.records, { [today.date]: day })) return false;
    }
    for (const key of ['tasks.v1', 'reports.v1', 'reports.draft', 'timer.v1', 'records.today']) Store.remove(key);
    return true;
  },
  // 2 → 3：日報の欄の改定（D-149）。できたこと done → 今日の記録 log、明日いちばんにやること tomorrow → 明日へのメモ memo。
  // やり残したこと left は意味が違うので移さず、古い名前のまま残す（W-7）。完了したタスクの「・名前」の行は log に残ったまま
  3() {
    const move = (r) => {
      if (!r || typeof r !== 'object') return r;
      const { done, tomorrow, ...rest } = r;
      if (done !== undefined && rest.log === undefined) rest.log = done;
      if (tomorrow !== undefined && rest.memo === undefined) rest.memo = tomorrow;
      return rest;
    };
    const all = Store.read(DB.reports);
    if (all && typeof all === 'object' && !Array.isArray(all)) {
      const next = {};
      for (const [k, r] of Object.entries(all)) next[k] = move(r);
      if (!Store.write(DB.reports, next)) return false;
    }
    const draft = Store.read(DB.reportDraft);
    if (draft && typeof draft === 'object') {
      if (!Store.write(DB.reportDraft, move(draft))) return false; // 書きかけの「やり残したこと」も残す（保存するときに日報へ入る）
    }
    return true;
  },
  // 3 → 4：毎日の時刻を「開始＋長さ」に（D-155）。平日・休日それぞれの8つの時刻から長さを逆算する（利用者の入力なし）。
  // 時刻がないものは版 3 の既定の時刻で補う（版 3 の読み方と同じ）。その日だけの変更（db.routineOverrides）はそのまま使う
  4() {
    const r = Store.read(DB.routine);
    if (!r || typeof r !== 'object' || Array.isArray(r)) return true;
    const old = { wake: '07:00', breakfast: '07:30', work_start: '09:00', lunch: '12:00', work_end: '18:30', dinner: '19:30', bath: '22:30', sleep: '23:30' };
    const next = { ...r };
    for (const [kind, base] of [['weekday', old], ['holiday', { ...old, work_start: null, work_end: null }]]) {
      if (isPointRoutine(r[kind])) next[kind] = routineBandsFromPoints({ ...base, ...r[kind] });
    }
    return Store.write(DB.routine, next);
  },
  // 4 → 5：Google カレンダーをやめる（D-164）。予定は取り込まないので、Google の予定の控えを消す。アプリの予定（db.events）は空から始める
  5() {
    Store.remove('db.calendar');
    Store.remove('db.calendarError');
    return true;
  },
  // 5 → 6：タイマーの一覧を1つにまとめる（D-206）。用途別も消せるようになったので、この先は list にあるものだけを出す（消したものは戻らない）
  6() {
    const s = Store.read(DB.timer);
    if (!s || typeof s !== 'object' || Array.isArray(s) || Array.isArray(s.list)) return true; // まだ使っていない（timer.js が初めの4つを出す）
    const { custom, builtin, ...rest } = s;
    return Store.write(DB.timer, { ...rest, list: timerList(s) });
  },
  // 6 → 7：ポモドーロの「自動で始める」の初期設定を両方オンに（D-215）。設定は始めただけでも保存されるので、両方オフのままなら前の初期設定とみなして
  // オンにする。片方でもオンなら自分で選んだものなので変えない。このあとオフにしたものは、そのまま残る
  7() {
    const s = Store.read(DB.pomodoro);
    if (!s || typeof s !== 'object' || !s.conf || s.conf.autoBreak || s.conf.autoWork) return true;
    return Store.write(DB.pomodoro, { ...s, conf: { ...s.conf, autoBreak: true, autoWork: true } });
  },
};
// 起動のたびに呼ぶ。済んでいれば何もしない。途中で保存に失敗したら版を上げず、次に開いたときにやり直す（元のデータは消さない）
function migrateData() {
  const meta = Store.read(DB.meta);
  let schema = meta && Number.isInteger(meta.schema) ? meta.schema : 1;
  while (schema < SCHEMA) {
    if (!MIGRATIONS[schema + 1]()) return false;
    schema += 1;
    if (!Store.write(DB.meta, { schema, migratedAt: Date.now() })) return false;
  }
  return true;
}
migrateData();

// ---------- 端末ごとの好み（D-047）。決まっていないものは既定値 ----------
// callModes：毎日の時刻の項目ごとの声掛け 'on'（時刻ちょうど）・'late'（30分後、まだ記録がなければ）・'off'（D-098）。
// CALL_LEVELS：3つの量（D-213）。選ぶと callModes を丸ごと置き換える。今の量は callModes から決める（別には覚えない）
const CALL_LEVELS = {
  low: { wake: 'on', breakfast: 'off', work_start: 'off', lunch: 'off', work_end: 'off', dinner: 'off', bath: 'off', sleep: 'on' }, // D-225（前は食事3つ）
  normal: { wake: 'on', breakfast: 'late', work_start: 'off', lunch: 'late', work_end: 'off', dinner: 'late', bath: 'off', sleep: 'on' },
  high: { wake: 'on', breakfast: 'late', work_start: 'on', lunch: 'late', work_end: 'on', dinner: 'late', bath: 'on', sleep: 'on' },
};
const CALL_DEFAULTS = CALL_LEVELS.normal;
// routineView：予定の一覧での毎日の時刻の出し方（D-101）。D-169 で選ぶ所をなくし、いつも1行にまとめる（前に選んだ値は読まない）
// followRecords：予定の「1日」を、記録した時刻に合わせて見せるか（はじめはオフ。D-229。actual.js）
// ringColors：1日の輪の項目ごとの色（D-111。{ sleep: 'c1', … }。ないものははじめの色）
const PREF_DEFAULTS = { followRecords: false, screenLines: true, voice: true, weekly: true, taskFolded: [], tone: 'client', callModes: CALL_DEFAULTS, routineView: 'compact', ringColors: {}, sound: { select: true, volume: 60 }, daytime: 'work' }; // taskFolded：タスクのたたんだ優先度（D-070）。tone：話し方（D-082）。sound：効果音（D-139）
const Prefs = {
  get(name) {
    const p = Store.read(DB.prefs, {});
    return p && typeof p === 'object' && typeof p[name] === typeof PREF_DEFAULTS[name] ? p[name] : PREF_DEFAULTS[name];
  },
  set(name, value) {
    const p = Store.read(DB.prefs, {});
    return Store.write(DB.prefs, { ...(p && typeof p === 'object' ? p : {}), [name]: value });
  },
  // 項目ごとの声掛け（D-098）。知らない値・ない項目は既定値
  callMode(id) {
    const m = this.get('callModes');
    return m && ['on', 'late', 'off'].includes(m[id]) ? m[id] : CALL_DEFAULTS[id];
  },
  setCallMode(id, mode) { return this.set('callModes', { ...CALL_DEFAULTS, ...this.get('callModes'), [id]: mode }); },
  // 今の量（D-213）。どの量とも違えば null（項目ごとの設定）。日中の過ごし方が「なし」なら仕事の2つは比べない
  callLevel() {
    const ids = Object.keys(CALL_DEFAULTS).filter((id) => DAYTIME.uses || !id.startsWith('work_'));
    return Object.keys(CALL_LEVELS).find((k) => ids.every((id) => this.callMode(id) === CALL_LEVELS[k][id])) || null;
  },
  setCallLevel(level) { return this.set('callModes', { ...CALL_LEVELS[level] }); },
};
// 前から使っていて声掛けを選んだことのない端末は、今までの届き方（起床はなし）を保存して、通知を勝手に増やさない（D-213）。
// 新しく始める人は、初期設定で選んだ量を保存する（setup.js。D-225）
{
  const p = Store.read(DB.prefs, {});
  if (Store.read('setup.done') !== null && !(p && typeof p === 'object' && p.callModes)) Prefs.setCallMode('wake', 'off');
}

// ---------- 1日の輪の色（D-111）。毎日の時刻の一覧（routine.js）も使うので、どの画面より先に読み込むここに置く ----------
// 選べる色は8つだけ（このアプリの地に合い、白い文字が読める濃さ。自由な色は作らない）。キーは style.css の --ring-c1〜c8
const RING_COLORS = {
  c1: '藍', c2: '青緑', c3: '明るい緑', c4: '淡い青緑', c5: '金', c6: '淡い金', c7: '琥珀', c8: '空色',
};
// 項目と、はじめの色：毎日のルーティンは寒色で、色みを離して見分ける（D-239）。自分で入れたものは金の系統
const RING_ITEMS = [
  ['sleep', '睡眠', 'c1'], ['work', DAYTIME.band, 'c2'], ['meal', '食事', 'c3'], ['bath', '入浴', 'c8'],
  ['event', '予定', 'c5'], ['task', 'タスク', 'c6'], ['free', '自由時間', 'c7'],
];
const RingColors = {
  of(kind) {
    const item = RING_ITEMS.find(([k]) => k === kind);
    const mine = Prefs.get('ringColors');
    const c = mine && typeof mine === 'object' ? mine[kind] : null;
    return RING_COLORS[c] ? c : item ? item[2] : 'c6';
  },
  // 予定の色（D-203）：予定ごとに選んだ色。選んでいなければ「予定」の色。ref は Calendar の ref
  ofEvent(ref) { return ref && RING_COLORS[ref.color] ? ref.color : RingColors.of('event'); },
  set(kind, c) {
    const mine = { ...(Prefs.get('ringColors') || {}) };
    if (c === null) delete mine[kind]; else mine[kind] = c;
    return Prefs.set('ringColors', mine);
  },
};
