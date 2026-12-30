// 毎日の時刻（D-048）。起床・食事・仕事・入浴・就寝の予定時刻を、平日と休日の2つ持つ。名前を付けた型（例：早番の日）を3つまで足せる（D-251）。
// ホームの記録ボタンの時間帯（app.js）、予定の一覧の生活の時刻（sample-data.js）、起床の早い／遅い、声掛けの時刻の基準になる。
// 保存は db.routine（同期の対象）。その日だけの変更は db.routineOverrides（D-060 ⑭）で、平日・休日の時刻より先に見る。
// 設定の画面は予定の画面に移した（「毎日の時刻」のボタンで開く。D-060 ⑭）。util.js の後、sample-data.js・app.js の前に読み込む。

const ROUTINE_ITEMS = [
  ['wake', '起床'], ['breakfast', '朝食'], ['work_start', DAYTIME.start], ['lunch', '昼食'],
  ['work_end', DAYTIME.end], ['dinner', '夕食'], ['bath', '入浴'], ['sleep', '就寝'],
];
// 日中の過ごし方を変える（D-187・D-243）。画面を読み直さず、一覧の名前をその場で差し替える。保存できたら true。
// ホームの記録（app.js の RECORD_KINDS）は、そのつど DAYTIME を見る。描き直しは、このあとの routinechange で行う
function setDaytime(kind) {
  if (!Prefs.set('daytime', kind)) return false;
  Object.assign(DAYTIME, daytimeOf(kind));
  for (const [list, id, label] of [[ROUTINE_BANDS, 'work', DAYTIME.band], [RING_ITEMS, 'work', DAYTIME.band], [ROUTINE_ITEMS, 'work_start', DAYTIME.start], [ROUTINE_ITEMS, 'work_end', DAYTIME.end]]) {
    list.find(([k]) => k === id)[1] = label;
  }
  return true;
}
const ROUTINE_TIME = /^([01]\d|2[0-3]):[0-5]\d$/;
const WEEK_LABELS = ['日', '月', '火', '水', '木', '金', '土'];
const TYPE_MAX = 3;      // 足せる型の数（D-251）
const TYPE_NAME_MAX = 8; // 型の名前の長さ

// 'HH:MM' → 朝4時を区切りにした分（深夜1時 → 25 * 60）。なしは null
function routineMinutes(hhmm) {
  if (!hhmm) return null;
  const [h, m] = hhmm.split(':').map(Number);
  return (h < DAY_STARTS_AT ? h + 24 : h) * 60 + m;
}
// 朝4時を区切りにした、今の分
function logicalMinutes(now = new Date()) {
  const h = now.getHours();
  return (h < DAY_STARTS_AT ? h + 24 : h) * 60 + now.getMinutes();
}

// 日本の祝日（国民の祝日・振替休日・国民の休日。行事や記念日は入れない。D-094）。その日の祝日の名前、祝日でなければ null。
// 外から取らずに決まりで計算する（2020年以降の法律。春分・秋分は計算式で、正式には前の年の2月に決まる）
const JpHoliday = (() => {
  const cache = new Map();
  const nthMonday = (y, m, n) => { const first = new Date(y, m - 1, 1).getDay(); return 1 + ((8 - first) % 7) + (n - 1) * 7; };
  const equinox = (y, base) => Math.floor(base + 0.242194 * (y - 1980) - Math.floor((y - 1980) / 4));
  function fixed(y) { // その年の祝日（振替・国民の休日を除く）{ 'M-D': 名前 }
    const h = {};
    const put = (m, d, name) => { h[`${m}-${d}`] = name; };
    put(1, 1, '元日');
    put(1, nthMonday(y, 1, 2), '成人の日');
    put(2, 11, '建国記念の日');
    if (y >= 2020) put(2, 23, '天皇誕生日');
    put(3, equinox(y, 20.8431), '春分の日');
    put(4, 29, '昭和の日');
    put(5, 3, '憲法記念日'); put(5, 4, 'みどりの日'); put(5, 5, 'こどもの日');
    if (y === 2020) { put(7, 23, '海の日'); put(7, 24, 'スポーツの日'); put(8, 10, '山の日'); }
    else if (y === 2021) { put(7, 22, '海の日'); put(7, 23, 'スポーツの日'); put(8, 8, '山の日'); }
    else { put(7, nthMonday(y, 7, 3), '海の日'); put(8, 11, '山の日'); put(10, nthMonday(y, 10, 2), 'スポーツの日'); }
    put(9, nthMonday(y, 9, 3), '敬老の日');
    put(9, equinox(y, 23.2488), '秋分の日');
    put(11, 3, '文化の日');
    put(11, 23, '勤労感謝の日');
    return h;
  }
  function year(y) {
    if (cache.has(y)) return cache.get(y);
    const base = fixed(y);
    const out = {};
    const name = (d) => base[`${d.getMonth() + 1}-${d.getDate()}`] || null;
    for (let d = new Date(y, 0, 1); d.getFullYear() === y; d.setDate(d.getDate() + 1)) {
      const key = dateStr(d);
      const n = name(d);
      if (n) { out[key] = n; continue; }
      const prev = new Date(d); prev.setDate(prev.getDate() - 1);
      const next = new Date(d); next.setDate(next.getDate() + 1);
      if (d.getDay() !== 0 && name(prev) && name(next)) out[key] = '国民の休日'; // 祝日にはさまれた平日
    }
    // 振替休日：日曜の祝日のあと、最初の祝日でない日
    for (const key of Object.keys(out).sort()) {
      const d = parseDay(key);
      if (d.getDay() !== 0 || !base[`${d.getMonth() + 1}-${d.getDate()}`]) continue;
      const s = new Date(d);
      do { s.setDate(s.getDate() + 1); } while (out[dateStr(s)]);
      if (s.getFullYear() === y) out[dateStr(s)] = '振替休日';
    }
    cache.set(y, out);
    return out;
  }
  return { nameOf: (day) => year(day.getFullYear())[dateStr(day)] || null };
})();

const Routine = {
  // はじめの値（D-187 ④。一般的な目安）：睡眠 23:00 から7時間30分（起床 6:30）・仕事 9:00〜18:00（学校は 8:30〜15:30）。
  // 休日は同じで仕事なし。休日は土日。wake・sleep を渡すと、起床・就寝と朝食（起床の30分後）をそれに合わせる（初期設定。D-187 ⑤）。rest はほかの項目の時刻（D-225）
  defaults(wake = '06:30', sleep = '23:00', daytime = DAYTIME.kind, rest = {}) {
    const [ws, we] = daytime === 'school' ? ['08:30', '15:30'] : ['09:00', '18:00'];
    const weekday = routineBandsFromPoints({ wake, breakfast: clockHm(clockMin(wake) + 30), work_start: ws, lunch: '12:00', work_end: we, dinner: '19:00', bath: '21:00', sleep, ...rest }, BAND_DEFAULT_MIN.lunch);
    return { weekday, holiday: { ...weekday, work: null }, types: [], holidays: [0, 6], publicHolidays: true, breaks: [], days: {} }; // types：足した型（D-251）。publicHolidays：祝日も休日にする（D-094）。breaks：休みの期間（D-189）。days：その日だけの区分（D-190）
  },
  // D-187 より前のはじめの値（D-155。作者の時刻）。設定を終えていて毎日の時刻を保存していない端末は、これを保存して時刻を変えない（D-187 ⑥）
  oldDefaults() {
    const weekday = routineBandsFromPoints({ wake: '07:00', breakfast: '07:30', work_start: '09:00', lunch: '12:00', work_end: '18:30', dinner: '19:30', bath: '22:30', sleep: '23:30' });
    return { weekday, holiday: { ...weekday, work: null }, types: [], holidays: [0, 6], publicHolidays: true, breaks: [], days: {} };
  },
  // 休みの期間（D-189）：[{ start: 'YYYY-MM-DD', end: 'YYYY-MM-DD' }]。終わりの日を含み、その間は休日の時刻にする。
  // 1つの期間は BREAK_MAX_DAYS 日まで。形の違うものは読まない。始めの日の順に並べる
  breaksOf(v) {
    if (!Array.isArray(v)) return [];
    const ok = (k) => typeof k === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(k) && dateStr(parseDay(k)) === k;
    return v.filter((b) => b && ok(b.start) && ok(b.end) && b.start <= b.end && breakDays(b) <= BREAK_MAX_DAYS)
      .map((b) => ({ start: b.start, end: b.end }))
      .sort((a, b) => (a.start < b.start ? -1 : a.start > b.start ? 1 : a.end < b.end ? -1 : 1));
  },
  // 足した型（D-251）：[{ id: 't1', name: '早番の日', days: [1, 3], pattern: { sleep: { start, min }, … } }]。days はその型にする曜日。
  // 1つの曜日は1つの型だけ（先にある型が取る）。形の違うもの・4つめからは読まない
  typesOf(v, base, old) {
    const taken = new Set(), ids = new Set();
    return (Array.isArray(v) ? v : []).filter((t) => {
      const ok = t && /^t[1-9]$/.test(t.id) && !ids.has(t.id) && typeof t.name === 'string' && t.name.trim();
      if (ok) ids.add(t.id);
      return ok;
    }).slice(0, TYPE_MAX).map((t) => ({
      id: t.id, name: t.name.trim().slice(0, TYPE_NAME_MAX),
      days: (Array.isArray(t.days) ? t.days : []).filter((n) => Number.isInteger(n) && n >= 0 && n <= 6 && !taken.has(n) && taken.add(n)).sort(),
      pattern: this.pattern(t.pattern, base, old),
    }));
  },
  // 区分の一覧 [[id, 名前], …]。平日・休日・足した型の順
  kinds(r = this.load()) { return [['weekday', '平日'], ['holiday', '休日'], ...r.types.map((t) => [t.id, t.name])]; },
  nameOf(type, r = this.load()) { return (this.kinds(r).find(([id]) => id === type) || ['', '平日'])[1]; },
  // その区分の帯（r の中のもの。書き換えると r が変わる）
  patternOf(type, r = this.load()) { const t = r.types.find((x) => x.id === type); return t ? t.pattern : r[type] || r.weekday; },
  // 曜日を区分に入れる・外す（外すと平日）。1つの曜日は1つの区分だけなので、ほかの区分からは外す（r を変える）
  putWeekday(r, n, type) {
    r.holidays = r.holidays.filter((k) => k !== n);
    for (const t of r.types) t.days = t.days.filter((k) => k !== n);
    const list = type === 'holiday' ? r.holidays : (r.types.find((t) => t.id === type) || {}).days;
    if (list) { list.push(n); list.sort(); }
  },
  // 型を足す（r を変える）。時刻は pattern を写す。足した型を返す
  addType(r, name, days, pattern) {
    const id = ['t1', 't2', 't3'].find((k) => !r.types.some((t) => t.id === k));
    if (!id || r.types.length >= TYPE_MAX) return null;
    const t = { id, name: name.trim().slice(0, TYPE_NAME_MAX), days: [], pattern: { ...pattern } };
    r.types.push(t);
    days.forEach((n) => this.putWeekday(r, n, id));
    return t;
  },
  // 型を消す（r を変える）。その型の曜日は平日に戻り、その日だけこの型にしていた日も、いつもの区分に戻る
  removeType(r, id) {
    r.types = r.types.filter((t) => t.id !== id);
    for (const k of Object.keys(r.days)) if (r.days[k] === id) delete r.days[k];
  },
  // 型の名前がだめなら、その理由（id は直している型）
  badTypeName(r, name, id = null) {
    const v = name.trim();
    if (!v) return '名前を入力してください';
    return this.kinds(r).some(([k, n]) => k !== id && n === v) ? `「${v}」はもうあります。別の名前にしてください` : '';
  },
  // その日だけの区分（D-190）：{ 'YYYY-MM-DD': 'weekday' か 'holiday' か足した型の id }。休日の出勤・シフトの出勤日と休みの日
  dayTypesOf(v, types = []) {
    const out = {};
    if (!v || typeof v !== 'object' || Array.isArray(v)) return out;
    for (const [k, t] of Object.entries(v)) if (/^\d{4}-\d{2}-\d{2}$/.test(k) && (t === 'weekday' || t === 'holiday' || types.some((x) => x.id === t))) out[k] = t;
    return out;
  },
  // その日（0時の Date）を含む休みの期間。なければ null
  breakOf(day) {
    const k = dateStr(day);
    return this.load().breaks.find((b) => b.start <= k && k <= b.end) || null;
  },
  // 帯の値を確かめる。null は「なし」、形が違えば既定値
  band(id, v, base) {
    if (v === null) return null;
    if (v && typeof v === 'object' && typeof v.start === 'string' && ROUTINE_TIME.test(v.start) && Number.isFinite(v.min)) return { start: v.start, min: clampBandMin(id, v.min) };
    return base;
  },
  // 1つの区分（平日・休日）。版 3 までの8つの時刻の形も読む（引っ越しで古いデータを読み込んだとき）
  pattern(p, base, oldBase) {
    if (isPointRoutine(p)) p = routineBandsFromPoints({ ...oldBase, ...p });
    const out = {};
    for (const [id] of ROUTINE_BANDS) out[id] = p && Object.prototype.hasOwnProperty.call(p, id) ? this.band(id, p[id], base[id]) : base[id];
    return out;
  },
  load() {
    const d = this.defaults();
    const r = Store.read(DB.routine);
    if (!r || typeof r !== 'object') return d;
    const old = { wake: '07:00', breakfast: '07:30', work_start: '09:00', lunch: '12:00', work_end: '18:30', dinner: '19:30', bath: '22:30', sleep: '23:30' };
    const types = this.typesOf(r.types, d.weekday, old);
    return {
      weekday: this.pattern(r.weekday, d.weekday, old),
      holiday: this.pattern(r.holiday, d.holiday, { ...old, work_start: null, work_end: null }),
      types,
      holidays: Array.isArray(r.holidays) ? [...new Set(r.holidays.filter((n) => Number.isInteger(n) && n >= 0 && n <= 6))].sort() : d.holidays,
      publicHolidays: typeof r.publicHolidays === 'boolean' ? r.publicHolidays : d.publicHolidays,
      breaks: this.breaksOf(r.breaks),
      days: this.dayTypesOf(r.days, types),
      since: r.since && typeof r.since === 'object' && !Array.isArray(r.since) ? r.since : null,
      updatedAt: Number.isFinite(r.updatedAt) ? r.updatedAt : 0,
    };
  },
  // asIs：渡したものをそのまま書く（取り消し。since も前のものに戻す）
  save(r, asIs = false) { return Store.write(DB.routine, asIs ? r : { ...r, since: this.sinceAfter(this.load(), r), updatedAt: Date.now() }); },
  // 時刻の見直しの提案（summary.js）が記録を数え始める時点 since：{ '区分|項目': ミリ秒 }（D-255）。
  // 過ぎた日の区分と予定の時刻は、今の設定から出している。変える前の記録まで数えると、直したばかりの時刻を元に戻す提案や、
  // 足したばかりの型への提案が出てしまうため、時刻を変えた項目・足した型・曜日を入れた区分は、そこから数え直す
  sinceAfter(prev, next) {
    const now = Date.now(), out = {};
    const kindOf = (r, n) => { const t = r.types.find((x) => x.days.includes(n)); return t ? t.id : r.holidays.includes(n) ? 'holiday' : 'weekday'; };
    const gained = new Set([0, 1, 2, 3, 4, 5, 6].filter((n) => kindOf(next, n) !== kindOf(prev, n)).map((n) => kindOf(next, n)));
    const had = this.kinds(prev).map(([id]) => id);
    for (const [type] of this.kinds(next)) {
      const fresh = !had.includes(type) || gained.has(type);
      const a = this.pointsOf(this.patternOf(type, prev)), b = this.pointsOf(this.patternOf(type, next));
      for (const [id] of ROUTINE_ITEMS) {
        const at = fresh || a[id] !== b[id] ? now : this.countFrom(type, id, prev);
        if (at) out[`${type}|${id}`] = at;
      }
    }
    return out;
  },
  // since のない控え（前の版）は、いつ変えたか分からないので、最後に保存した時から数える
  countFrom(type, id, r = this.load()) { return (r.since ? r.since[`${type}|${id}`] : r.updatedAt) || 0; },
  // 1つの区分の帯を、8つの時刻で（その区分の中だけで見る：就寝＝睡眠の始まり、起床＝睡眠の終わり）。スプレッドシートへの控え・設定の表示に使う
  pointsOf(p) {
    return {
      wake: bandEnd(p.sleep), breakfast: p.breakfast ? p.breakfast.start : null,
      work_start: p.work ? p.work.start : null, lunch: p.lunch ? p.lunch.start : null,
      work_end: bandEnd(p.work), dinner: p.dinner ? p.dinner.start : null,
      bath: p.bath ? p.bath.start : null, sleep: p.sleep ? p.sleep.start : null,
    };
  },
  // その日（0時の Date。1日の区切りは朝4時なので logicalDay() の値を渡す）の区分：'weekday'・'holiday'・足した型の id（D-251）
  // 「祝日も休日にする」がオンなら、日本の祝日も休日（D-094）。休みの期間の中の日も休日（D-189）
  // その日だけの区分（D-190）があればそれ（休みの期間の中の出勤日も）
  typeOf(day) {
    const r = this.load();
    return r.days[dateStr(day)] || this.usualTypeOf(day, r);
  },
  // その日だけの区分を入れないときの区分（いつもの区分）。祝日と休みの期間は、曜日の型より先に休日（D-251）
  usualTypeOf(day, r = this.load()) {
    const k = dateStr(day), n = day.getDay();
    if ((r.publicHolidays && JpHoliday.nameOf(day)) || r.breaks.some((b) => b.start <= k && k <= b.end)) return 'holiday';
    const t = r.types.find((x) => x.days.includes(n));
    return t ? t.id : r.holidays.includes(n) ? 'holiday' : 'weekday';
  },
  // その日だけの区分を決める（D-190）。いつもの区分と同じか undefined なら、決めたものを消す
  setDayType(day, type) {
    const r = this.load();
    const k = dateStr(day);
    if (type === undefined || type === this.usualTypeOf(day, r)) delete r.days[k]; else r.days[k] = type;
    return this.save(r);
  },
  // その日だけの変更 { 'YYYY-MM-DD': { wake: '08:30', breakfast: null } }（D-060 ⑭）
  overrides() {
    const o = Store.read(DB.routineOverrides, {});
    return o && typeof o === 'object' && !Array.isArray(o) ? o : {};
  },
  overrideOf(day, id) {
    const o = this.overrides()[dateStr(day)];
    return o && Object.prototype.hasOwnProperty.call(o, id) && (o[id] === null || ROUTINE_TIME.test(o[id])) ? { value: o[id] } : null;
  },
  // その日だけ変える（value は 'HH:MM' か null＝この日はなし）。value に undefined を渡すと元に戻す
  setOverride(day, id, value) {
    const all = this.overrides();
    const key = dateStr(day);
    const o = { ...(all[key] || {}) };
    if (value === undefined) delete o[id]; else o[id] = value;
    if (Object.keys(o).length) all[key] = o; else delete all[key];
    return Store.write(DB.routineOverrides, all);
  },
  // 食事・入浴の長さ（分）。その日だけ変えたもの（D-129。「lunch_min: 60」の形）があればそれ、なければ平日・休日の長さ（D-155）。帯がなければ null
  lengthFor(day, id) {
    const o = this.overrides()[dateStr(day)];
    const v = o ? o[`${id}_min`] : undefined;
    if (Number.isInteger(v) && v >= 5 && v <= 720) return v;
    const b = this.patternOf(this.typeOf(day))[id];
    return b ? b.min : null;
  },
  // その日だけ長さを変える（undefined で元に戻す）。平日・休日の長さと同じなら覚えない（差だけ覚える）
  setLength(day, id, minutes) {
    const b = this.patternOf(this.typeOf(day))[id];
    return this.setOverride(day, `${id}_min`, b && minutes === b.min ? undefined : minutes);
  },
  // 60日より前の上書きと、終わって60日たった休みの期間を消す（週の振り返りで過ぎた日の区分を使うので、すぐには消さない）
  prune(now = new Date()) {
    const all = this.overrides();
    const limit = dateStr(addDays(logicalDay(now), -60));
    const keys = Object.keys(all).filter((k) => k < limit);
    if (keys.length) { keys.forEach((k) => delete all[k]); Store.write(DB.routineOverrides, all); }
    const r = Store.read(DB.routine);
    if (r && Array.isArray(r.breaks) && r.breaks.some((b) => !b || !(b.end >= limit))) Store.write(DB.routine, { ...r, breaks: this.breaksOf(r.breaks).filter((b) => b.end >= limit) });
    const days = r && r.days && typeof r.days === 'object' ? Object.keys(r.days).filter((k) => !(k >= limit)) : [];
    if (days.length) { const d = { ...r.days }; days.forEach((k) => delete d[k]); Store.write(DB.routine, { ...Store.read(DB.routine), days: d }); }
  },
  // 平日・休日の時刻（その日だけの変更を入れない）
  // 睡眠は「起きる日の区分」で決める（D-155。Q1）：その日の起床＝その日の区分の睡眠の終わり、
  // その日の就寝（夜）＝次の日の区分の睡眠の始まり。月曜の朝は必ず平日の睡眠、金曜の夜は休日の睡眠になる
  baseTimesFor(day) {
    const r = this.load();
    const p = this.patternOf(this.typeOf(day), r);
    const next = this.patternOf(this.typeOf(addDays(day, 1)), r);
    const out = { ...this.pointsOf(p), sleep: next.sleep ? next.sleep.start : null };
    if (!DAYTIME.uses) out.work_start = out.work_end = null; // 日中の過ごし方が「なし」（D-187 ③）
    return out;
  },
  // その日の予定時刻 { wake: '07:00', work_start: null, … }。その日だけの変更を先に見る
  timesFor(day) {
    const base = this.baseTimesFor(day);
    const o = this.overrides()[dateStr(day)];
    if (!o) return base;
    const out = { ...base };
    for (const [id] of ROUTINE_ITEMS) if (this.overrideOf(day, id) && (DAYTIME.uses || !id.startsWith('work_'))) out[id] = o[id];
    return out;
  },
  // その日の生活の時刻を予定の形で（深夜0〜4時の時刻は次の暦日の時点にする）
  eventsFor(day) {
    const times = this.timesFor(day);
    return ROUTINE_ITEMS.filter(([id]) => times[id]).map(([id, title]) => {
      const [h, m] = times[id].split(':').map(Number);
      const at = new Date(day);
      if (h < DAY_STARTS_AT) at.setDate(at.getDate() + 1);
      at.setHours(h, m, 0, 0);
      return { at, title, kind: 'routine', id, allDay: false, day: dateStr(day), overridden: Boolean(this.overrideOf(day, id)) };
    });
  },
  // 「なし」にした項目も含めた、その日の生活の時刻の一覧（予定のリストで、この日だけ「なし」にしたものも直せるように）
  skippedFor(day) {
    const o = this.overrides()[dateStr(day)] || {};
    return ROUTINE_ITEMS.filter(([id]) => o[id] === null && this.baseTimesFor(day)[id]).map(([id, title]) => ({ id, title, day: dateStr(day) }));
  },
};
Routine.prune();
// 今使っている端末の時刻を変えない（D-187 ⑥）
if (Store.read(DB.routine) === null && Store.read('setup.done') !== null) Routine.save({ ...Routine.oldDefaults(), since: {}, updatedAt: Date.now() }, true);

// ---------- 設定の「毎日の時刻」 ----------
(() => {
  const $ = (id) => document.getElementById(id);
  if (!$('routine-list')) return;
  let mode = 'weekday';
  // 「時刻」と「休み・過ごし方」のタブ（D-263）。開くたびに「時刻」から
  const tabs = [...document.querySelectorAll('#routine-tabs [data-tab]')];
  function showTab(name) {
    for (const b of tabs) {
      b.setAttribute('aria-pressed', String(b.dataset.tab === name));
      $(b.getAttribute('aria-controls')).hidden = b.dataset.tab !== name;
    }
    $('routine-status').textContent = ''; // もう一方のタブで変えたときの知らせは残さない
  }
  for (const b of tabs) b.addEventListener('click', () => showTab(b.dataset.tab));
  function changed(message) {
    $('routine-status').textContent = message;
    window.dispatchEvent(new Event('routinechange')); // ホームの記録ボタン・予定・声掛け（notify.js）を決め直す
  }
  function update(fn) {
    const r = Routine.load();
    fn(r);
    if (!Routine.save(r)) { $('routine-status').textContent = SAVE_FAILED; Sound.play('open'); return false; }
    changed(`保存しました（${hm(new Date())}）`);
    return true;
  }
  // 長さの書き方。長さの幅は睡眠・仕事が1〜16時間、食事・入浴が5分〜3時間（BAND_RANGE）
  const durLabel = (m) => { const h = Math.floor(m / 60), r = m % 60; return h ? `${h}時間${r ? `${r}分` : ''}` : `${r}分`; };
  // ---------- 1行の帯と、押すと下から出る画面（D-157。docs/research/2026-12-15_routine_panel_ui/ の案A） ----------
  const BAND_KIND = { sleep: 'sleep', work: 'work', breakfast: 'meal', lunch: 'meal', dinner: 'meal', bath: 'bath' }; // 1日の輪と同じ色（D-111）
  const bandColor = (id) => `var(--ring-${RingColors.of(BAND_KIND[id])})`;
  const modeLabel = () => Routine.nameOf(mode);
  const subOf = (id, band) => (band ? durLabel(band.min) + (id === 'sleep' ? `・翌朝が${modeLabel()}` : '') : id === 'sleep' ? `翌朝が${modeLabel()}` : '');
  // 1つの帯＝1行（名前と長さ／始まり – 終わり／›）。行全体が1つのボタン
  function bandRow(id, label, band) {
    const li = document.createElement('li');
    li.className = 'band-item' + (band ? '' : ' off');
    li.dataset.band = id;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'band-row-btn';
    btn.setAttribute('aria-label', band ? `${label} ${band.start}から${durLabel(band.min)}。直す` : `${label} なし。直す`);
    const mark = document.createElement('span');
    mark.className = 'band-color';
    mark.style.setProperty('background', bandColor(id));
    const name = document.createElement('span');
    name.className = 'band-name';
    name.textContent = label;
    const sub = document.createElement('small');
    sub.className = 'band-sub';
    // 折れるときは「・」の所で（SE で「翌朝が休／日」と切れないように）
    subOf(id, band).split('・').forEach((t, k, all) => { const w = document.createElement('span'); w.textContent = t + (k < all.length - 1 ? '・' : ''); sub.append(w); });
    if (sub.textContent) name.append(sub);
    const time = document.createElement('span');
    time.className = 'band-time';
    if (band) {
      const dash = document.createElement('em');
      dash.textContent = '–';
      time.append(band.start, dash, bandEnd(band));
    } else time.textContent = 'なし';
    const go = document.createElement('span');
    go.className = 'band-go';
    go.setAttribute('aria-hidden', 'true');
    go.textContent = '›';
    btn.append(mark, name, time, go);
    btn.addEventListener('click', () => openBand(id));
    li.append(btn);
    return li;
  }
  // 1日の帯：0〜24時に6つの帯を塗る。0時をまたぐものは両端に分ける。睡眠・仕事に重なる食事と入浴（仕事の中の昼食など）は上に細く
  function renderStrip(times) {
    $('routine-strip-title').textContent = `${modeLabel()}の1日`;
    const spans = shownBands().filter(([id]) => times[id]).map(([id]) => {
      const s = clockMin(times[id].start);
      return { id, s, e: s + times[id].min, min: times[id].min };
    });
    const parts = (x) => (x.e > 1440 ? [[x.s, 1440], [0, x.e - 1440]] : [[x.s, x.e]]);
    const hit = (x, y) => parts(x).some(([a, b]) => parts(y).some(([c, d]) => a < d && c < b));
    const segs = [];
    for (const x of [...spans].sort((p, q) => q.min - p.min)) { // 長いものから描く（短いものが上）
      const thin = !['sleep', 'work'].includes(x.id) && spans.some((y) => y !== x && y.min > x.min && hit(x, y)); // 睡眠と仕事は、互いに重なっても細くしない
      for (const [a, b] of parts(x)) {
        const i = document.createElement('i');
        i.className = 'strip-seg' + (thin ? ' on' : '');
        i.dataset.band = x.id;
        i.style.setProperty('left', `${(a / 1440) * 100}%`);
        i.style.setProperty('width', `${((b - a) / 1440) * 100}%`);
        i.style.setProperty('background', bandColor(x.id));
        segs.push(i);
      }
    }
    $('routine-strip-bar').replaceChildren(...segs);
  }
  // 下から出る画面（始まり → 終わり・記録と声掛けに使う）。変えるとすぐ保存。どの項目も同じ入れ方（D-169）
  let editing = null; // 開いている帯の id
  const lastOn = {};  // オフにする前の値（同じ画面のうちにオンに戻したら戻す）
  const sheet = $('routine-band');
  function bandNow() { return Routine.patternOf(mode)[editing]; }
  function sheetStatus(text) { $('routine-band-status').textContent = text; }
  function saveBand(value, sound) {
    const ok = update((x) => { Routine.patternOf(mode, x)[editing] = value; });
    if (ok) { Sound.play(sound); sheetStatus(''); } else sheetStatus(SAVE_FAILED);
    render();
    renderSheet();
    return ok;
  }
  function renderSheet() {
    if (!editing) return;
    const id = editing, band = bandNow();
    const label = ROUTINE_BANDS.find(([k]) => k === id)[1];
    $('routine-band-name').textContent = `${label}（${id === 'sleep' ? `翌朝が${modeLabel()}` : modeLabel()}）`;
    $('routine-band-mark').style.setProperty('background', bandColor(id));
    const on = Boolean(band);
    const sleep = id === 'sleep';
    const start = $('routine-band-start'), end = $('routine-band-end');
    start.value = on ? band.start : '';
    end.value = on ? bandEnd(band) : '';
    start.disabled = end.disabled = !on;
    $('routine-band-time-label').textContent = sleep ? '就寝 → 起床' : '始まり → 終わり';
    start.setAttribute('aria-label', sleep ? '就寝' : '始まり');
    end.setAttribute('aria-label', sleep ? '起床' : '終わり');
    $('routine-band-len').textContent = on ? `${durLabel(band.min)}（${sleep ? '就寝をずらすと起床' : '始まりをずらすと終わり'}もずれます）` : 'なし';
    $('routine-band-use').setAttribute('aria-checked', String(on));
    $('routine-band-use').textContent = on ? 'オン' : 'オフ';
  }
  function openBand(id) {
    Sound.play('open'); // 画面を開ける（D-145）
    editing = id;
    sheetStatus('');
    renderSheet();
    sheet.showModal();
  }
  $('routine-band-start').addEventListener('change', () => {
    const v = $('routine-band-start').value;
    const band = bandNow();
    if (!band || !ROUTINE_TIME.test(v) || v === band.start) return;
    saveBand({ start: v, min: band.min }, 'decide'); // 時刻を変えた（D-145）
  });
  // 終わりを変えた：長さを決め直す（始まりはそのまま。終わりが始まりより前なら次の日）。長さの幅の外なら知らせて戻す
  $('routine-band-end').addEventListener('change', () => {
    const v = $('routine-band-end').value, band = bandNow();
    if (!band || !ROUTINE_TIME.test(v)) return;
    const m = (clockMin(v) - clockMin(band.start) + 1440) % 1440;
    if (m === band.min) return;
    const [lo, hi] = BAND_RANGE[editing];
    if (m < lo || m > hi) { sheetStatus(`長さは${durLabel(lo)}〜${durLabel(hi)}にしてください`); renderSheet(); return; }
    saveBand({ start: band.start, min: m }, 'decide');
  });
  // 記録と声掛けに使う（前の「なし」。名前は D-169）。オンに戻すときは、オフにする前の値 → 平日の値 → はじめの値
  $('routine-band-use').addEventListener('click', () => {
    const band = bandNow();
    if (band) { lastOn[`${mode}:${editing}`] = band; saveBand(null, 'select'); return; }
    const fallback = lastOn[`${mode}:${editing}`] || Routine.load().weekday[editing] || Routine.defaults().weekday[editing]
      || { start: Routine.defaults().weekday.lunch.start, min: BAND_DEFAULT_MIN[editing] };
    saveBand({ ...fallback }, 'select');
  });
  $('routine-band-close').addEventListener('click', () => sheet.close());
  sheet.addEventListener('click', (e) => { if (e.target === e.currentTarget) { Sound.play('close'); sheet.close(); } });
  sheet.addEventListener('close', () => { editing = null; });
  function render() {
    const r = Routine.load();
    if (!Routine.kinds(r).some(([id]) => id === mode)) mode = 'weekday'; // 開いていた型を消した
    const times = Routine.patternOf(mode, r);
    const type = r.types.find((t) => t.id === mode); // 足した型を開いているとき（D-251）
    renderModes(r);
    renderStrip(times);
    $('routine-list').replaceChildren(...shownBands().map(([id, label]) => bandRow(id, label, times[id])));
    // 曜日の帯：開いている区分にする曜日（D-253）。平日は、ほかの区分になっていない曜日
    const dayName = modeLabel(), taken = [...r.holidays, ...r.types.flatMap((t) => t.days)];
    const mine = type ? type.days : mode === 'holiday' ? r.holidays : [0, 1, 2, 3, 4, 5, 6].filter((n) => !taken.includes(n));
    $('routine-type-edit').hidden = !type;
    $('routine-type-add').hidden = r.types.length >= TYPE_MAX;
    $('routine-holidays').replaceChildren(...WEEK_LABELS.map((w, n) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'cut-btn quiet chip';
      b.textContent = w;
      b.setAttribute('aria-pressed', String(mine.includes(n)));
      b.setAttribute('aria-label', `${w}曜日を${dayName}にする`);
      b.addEventListener('click', () => {
        const to = !mine.includes(n) ? mode : mode === 'weekday' ? 'holiday' : 'weekday'; // 外した曜日は平日へ。平日から外したら休日へ
        const ok = update((x) => Routine.putWeekday(x, n, to));
        if (ok) Sound.play('select'); // 休日の曜日（D-145）
        render();
        if (ok) $('routine-status').textContent = `${w}曜日を「${Routine.nameOf(to)}」にしました`; // どこへ移ったかを書く
      });
      return b;
    }));
    $('routine-public').setAttribute('aria-checked', String(r.publicHolidays));
    $('routine-public').textContent = r.publicHolidays ? 'オン' : 'オフ';
    renderBreaks(r);
  }
  // ---------- 足した型（D-251）。平日・休日の右に名前を並べる。いちばん右は「＋ パターンを追加」（D-254） ----------
  function renderModes(r) {
    $('routine-modes').replaceChildren($('routine-mode-weekday'), $('routine-mode-holiday'), ...r.types.map((t) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'cut-btn quiet chip';
      b.dataset.type = t.id;
      b.textContent = t.name;
      b.addEventListener('click', () => { mode = t.id; render(); });
      return b;
    }), $('routine-type-add'));
    const pressed = { 'routine-mode-weekday': 'weekday', 'routine-mode-holiday': 'holiday' };
    for (const b of $('routine-modes').querySelectorAll('button:not(.routine-type-add)')) b.setAttribute('aria-pressed', String((pressed[b.id] || b.dataset.type) === mode));
  }
  // 型を足す・名前を変える・消す（下から出る画面）。足すときは名前と曜日、時刻は平日のものを写す
  const typeSheet = $('routine-type');
  let typeId = null;   // 直している型の id。足すときは null
  let typeDays = [];   // 足すときに選んだ曜日
  function renderTypeDays() {
    $('routine-type-days').replaceChildren(...WEEK_LABELS.map((w, n) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'cut-btn quiet chip';
      b.textContent = w;
      b.setAttribute('aria-pressed', String(typeDays.includes(n)));
      b.setAttribute('aria-label', `${w}曜日`);
      b.addEventListener('click', () => { typeDays = typeDays.includes(n) ? typeDays.filter((k) => k !== n) : [...typeDays, n]; Sound.play('select'); renderTypeDays(); });
      return b;
    }));
  }
  function openType(id) {
    Sound.play('open');
    typeId = id;
    typeDays = [];
    $('routine-type-title').textContent = id ? '名前の変更・削除' : 'パターンを追加';
    $('routine-type-name').value = id ? Routine.nameOf(id) : '';
    $('routine-type-new').hidden = Boolean(id);
    $('routine-type-delete').hidden = !id;
    $('routine-type-save').textContent = id ? '保存' : '追加';
    $('routine-type-status').textContent = '';
    renderTypeDays();
    typeSheet.showModal();
    $('routine-type-title').focus(); // 開いただけでキーボードを出さない
  }
  $('routine-type-add').addEventListener('click', () => openType(null));
  $('routine-type-edit').addEventListener('click', () => openType(mode));
  $('routine-type-close').addEventListener('click', () => typeSheet.close());
  typeSheet.addEventListener('click', (e) => { if (e.target === e.currentTarget) { Sound.play('close'); typeSheet.close(); } });
  $('routine-type-save').addEventListener('click', () => {
    const name = $('routine-type-name').value.trim();
    const say = (m) => { $('routine-type-status').textContent = m; Sound.play('open'); };
    const bad = Routine.badTypeName(Routine.load(), name, typeId);
    if (bad) return say(bad);
    let added = null;
    const ok = update((r) => {
      if (typeId) r.types.find((t) => t.id === typeId).name = name;
      else added = Routine.addType(r, name, typeDays, r.weekday);
    });
    if (!ok) return say(SAVE_FAILED);
    Sound.play('decide');
    if (added) mode = added.id; // 足した型を開いて、違う時刻を直せるようにする
    typeSheet.close();
    render();
    if (!added) return;
    $('routine-status').textContent = `「${name}」を追加しました`;
    window.scrollTo(0, Math.max(0, window.scrollY + $('routine-modes').getBoundingClientRect().top - window.innerHeight / 6));
  });
  $('routine-type-delete').addEventListener('click', () => {
    const prev = Routine.load(), name = Routine.nameOf(typeId, prev), id = typeId;
    if (!update((r) => Routine.removeType(r, id))) { $('routine-type-status').textContent = SAVE_FAILED; return; }
    Sound.play('open');
    typeSheet.close();
    render();
    $('routine-status').textContent = '';
    // 5秒は取り消せる（予定を消したときと同じ帯）
    window.dispatchEvent(new CustomEvent('routinetoast', { detail: { message: `「${name}」を削除しました`, undo: () => { Routine.save(prev, true); mode = id; changed(''); render(); } } }));
  });
  // ---------- 休みの期間（D-189）。これから先の期間（終わりの日が今日以降）だけ出す ----------
  const breakLabel = (b) => `${labelShort(parseDay(b.start))}〜${labelShort(parseDay(b.end))}`;
  const upcoming = (r) => { const t = dateStr(logicalDay(new Date())); return r.breaks.filter((b) => b.end >= t); };
  function renderBreaks(r) {
    $('routine-breaks').replaceChildren(...upcoming(r).map((b) => {
      const li = document.createElement('li');
      const text = document.createElement('span');
      const range = document.createElement('span');
      range.className = 'break-range';
      range.textContent = breakLabel(b);
      const days = document.createElement('small');
      days.className = 'break-days';
      days.textContent = `${breakDays(b)}日間`;
      text.append(range, days);
      const del = document.createElement('button');
      del.type = 'button';
      del.className = 'cut-btn quiet chip';
      del.textContent = '削除';
      del.setAttribute('aria-label', `${breakLabel(b)}の休みの期間を削除`);
      del.addEventListener('click', () => {
        if (update((x) => { x.breaks = x.breaks.filter((y) => !(y.start === b.start && y.end === b.end)); })) {
          Sound.play('open');
          $('routine-status').textContent = `${breakLabel(b)}の休みの期間を削除しました`;
        }
        render();
      });
      li.append(text, del);
      return li;
    }));
  }
  function breakText(id) {
    const v = $(id).value;
    $(`${id}-text`).textContent = /^\d{4}-\d{2}-\d{2}$/.test(v) ? labelShort(parseDay(v)) : '日付を選ぶ';
  }
  function showBreakForm(open) {
    $('routine-break-form').hidden = !open;
    $('routine-break-add').hidden = open;
    $('routine-break-add').setAttribute('aria-expanded', String(open));
    if (!open) return;
    const t = dateStr(logicalDay(new Date()));
    $('routine-break-start').value = t;
    $('routine-break-end').value = t;
    breakText('routine-break-start');
    breakText('routine-break-end');
  }
  $('routine-break-add').addEventListener('click', () => { Sound.play('open'); showBreakForm(true); });
  $('routine-break-cancel').addEventListener('click', () => showBreakForm(false));
  // 始めの日を終わりの日よりあとにしたら、終わりの日も同じ日にそろえる
  $('routine-break-start').addEventListener('change', () => {
    const a = $('routine-break-start').value, e = $('routine-break-end').value;
    if (a && (!e || e < a)) $('routine-break-end').value = a;
    breakText('routine-break-start');
    breakText('routine-break-end');
  });
  $('routine-break-end').addEventListener('change', () => breakText('routine-break-end'));
  // ホームの「日付を選ぶ」（D-191）：欄を開いて、候補の期間を入れた入力を出す
  window.addEventListener('routinebreakopen', (e) => {
    if ($('routine-panel').hidden) $('routine-open').click();
    showTab('common');
    showBreakForm(true);
    $('routine-break-start').value = e.detail.start;
    $('routine-break-end').value = e.detail.end;
    breakText('routine-break-start');
    breakText('routine-break-end');
    const top = $('routine-break-form').getBoundingClientRect().top;
    window.scrollTo(0, Math.max(0, window.scrollY + top - window.innerHeight / 3));
  });
  $('routine-break-save').addEventListener('click', () => {
    const b = { start: $('routine-break-start').value, end: $('routine-break-end').value };
    const say = (m) => { $('routine-status').textContent = m; Sound.play('open'); };
    if (!/^\d{4}-\d{2}-\d{2}$/.test(b.start) || !/^\d{4}-\d{2}-\d{2}$/.test(b.end)) return say('始まりの日と終わりの日を選んでください');
    if (b.end < b.start) return say('終わりの日は、始まりの日以降にしてください');
    if (b.end < dateStr(logicalDay(new Date()))) return say('過ぎた期間は追加できません');
    if (breakDays(b) > BREAK_MAX_DAYS) return say(`1つの期間は${BREAK_MAX_DAYS}日までにしてください`);
    const r = Routine.load();
    if (r.breaks.some((y) => y.start === b.start && y.end === b.end)) return say('同じ期間がもうあります');
    if (upcoming(r).length >= BREAK_MAX_COUNT) return say(`休みの期間は${BREAK_MAX_COUNT}個までです。いらないものを削除してください`);
    if (!update((x) => { x.breaks = Routine.breaksOf([...x.breaks, b]); })) return;
    Sound.play('decide');
    showBreakForm(false);
    render();
    $('routine-status').textContent = `${breakLabel(b)}を休みの期間にしました`;
  });
  $('routine-public').addEventListener('click', () => { update((x) => { x.publicHolidays = !x.publicHolidays; }); render(); });
  // 日中の過ごし方（D-187）。名前・記録・声掛けが変わる。前は画面を読み直していて、そのたびに画面が消えて位置が動いた（D-243）
  const DAYTIME_NAMES = { work: '仕事', school: '学校', none: 'なし' };
  const daytimeButtons = [...document.querySelectorAll('#routine-daytime [data-daytime]')];
  const pressDaytime = () => { for (const b of daytimeButtons) b.setAttribute('aria-pressed', String(b.dataset.daytime === DAYTIME.kind)); };
  pressDaytime();
  for (const b of daytimeButtons) {
    b.addEventListener('click', () => {
      if (b.dataset.daytime === DAYTIME.kind) return;
      if (!setDaytime(b.dataset.daytime)) { $('routine-status').textContent = SAVE_FAILED; Sound.play('open'); return; }
      Sound.play('select');
      pressDaytime();
      const top = b.getBoundingClientRect().top;
      render();
      window.scrollBy(0, b.getBoundingClientRect().top - top); // 上の「仕事」の行が消えても、押したボタンを動かさない（D-243・D-253）
      renderCalls(); // 設定の声掛けと1日の輪の色（app.js）。ほかの画面は routinechange か、開いたときに描き直す
      renderRingColors();
      window.dispatchEvent(new Event('routinechange'));
      $('routine-status').textContent = `日中の過ごし方を「${DAYTIME_NAMES[DAYTIME.kind]}」にしました`;
    });
  }
  $('routine-mode-weekday').addEventListener('click', () => { mode = 'weekday'; render(); });
  $('routine-mode-holiday').addEventListener('click', () => { mode = 'holiday'; render(); });
  // 予定の画面の「毎日の時刻」のボタンで開く・閉じる（D-060 ⑭）
  $('routine-open').addEventListener('click', () => {
    const open = $('routine-panel').hidden;
    $('routine-panel').hidden = !open;
    $('routine-open').setAttribute('aria-expanded', String(open));
    if (open) {
      showTab('times');
      render();
      // 開いた欄の頭が見えるように、ページそのものを動かす。scrollIntoView は iPhone のホーム画面アプリで
      // 見えている範囲だけを動かすことがあり、下に固定したタブバーが画面の途中に浮いて見えた（2026-12-03 の報告）
      const top = $('routine-panel').getBoundingClientRect().top;
      if (top < 0 || top > window.innerHeight / 2) window.scrollTo(0, Math.max(0, window.scrollY + top - 16));
    }
  });
  render();
})();

// ---------- その日だけ変える（D-060 ⑭）。予定のリストの生活の時刻の行から開く ----------
const RoutineDay = (() => {
  const $ = (id) => document.getElementById(id);
  const dlg = $('routine-day');
  let target = null; // { id, title, day: 'YYYY-MM-DD' }
  function done(message) {
    dlg.close();
    window.dispatchEvent(new Event('routinechange'));
    if (message) window.dispatchEvent(new CustomEvent('routineday', { detail: message }));
  }
  function apply(value, sound = 'decide') {
    if (!Routine.setOverride(parseDay(target.day), target.id, value)) { $('routine-day-status').textContent = SAVE_FAILED; Sound.play('open'); return; }
    Sound.play(sound); // 保存・この日はなし＝決定、元に戻す＝開ける（D-145）
    const d = labelShort(parseDay(target.day));
    done(value === undefined ? `${d}の${target.title}を元に戻しました` : value === null ? `${d}の${target.title}をなしにしました` : `${d}の${target.title}を${value}にしました`);
  }
  function open(ev) {
    Sound.play('open'); // 画面・欄を開ける（D-145）
    target = { id: ev.id, title: ev.title, day: ev.day };
    const day = parseDay(ev.day);
    const base = Routine.baseTimesFor(day)[ev.id];
    const over = Routine.overrideOf(day, ev.id);
    $('routine-day-title').textContent = `${labelShort(day)}の${ev.title}`;
    const own = Routine.load().days[dateStr(day)];
    const holidayName = own ? 'この日だけ' : (Routine.load().publicHolidays && JpHoliday.nameOf(day)) || (Routine.breakOf(day) ? '休みの期間' : '');
    $('routine-day-base').textContent = `${Routine.nameOf(Routine.typeOf(day))}${holidayName ? `（${holidayName}）` : ''}の時刻：${base || 'なし'}${over ? `（この日だけ${over.value === null ? 'なし' : over.value}にしています）` : ''}`;
    $('routine-day-time').value = (over ? over.value : base) || base || '';
    $('routine-day-reset').hidden = !over;
    $('routine-day-status').textContent = '';
    dlg.showModal();
    $('routine-day-time').focus();
  }
  $('routine-day-close').addEventListener('click', () => dlg.close());
  dlg.addEventListener('click', (e) => { if (e.target === e.currentTarget) dlg.close(); });
  $('routine-day-save').addEventListener('click', () => {
    const v = $('routine-day-time').value;
    if (!ROUTINE_TIME.test(v)) { $('routine-day-status').textContent = '時刻を選んでください'; return; }
    const base = Routine.baseTimesFor(parseDay(target.day))[target.id];
    apply(v === base ? undefined : v); // 平日・休日の時刻と同じなら、上書きを消す
  });
  $('routine-day-none').addEventListener('click', () => apply(null));
  $('routine-day-reset').addEventListener('click', () => apply(undefined, 'open'));
  return { open };
})();

// ---------- 夏と年末の連休を聞く（D-191） ----------
// 候補の始めの日の2週間前から前の日まで、ホームを開いたときに1回（Scenes.show から）。その季節に休みの期間を入れていれば聞かない。
// 「まだ決まっていない」か答えなかったときは、1週間たってからもう一度だけ聞く。日中の過ごし方が「なし」の人には聞かない
const Season = (() => {
  const $ = (id) => document.getElementById(id);
  // 候補（月-日）。学校は学校の長い休みのよくある日付。around はこの季節の休みとみなす範囲（ここに休みの期間があれば聞かない）
  const KINDS = {
    summer: { name: '夏', work: ['08-13', '08-16'], school: ['07-20', '08-31'], around: ['07-01', '09-15'] },
    yearend: { name: '年末', work: ['12-29', '01-03'], school: ['12-25', '01-07'], around: ['12-15', '01-15'] },
  };
  const at = (y, md, startMd) => `${md < startMd ? y + 1 : y}-${md}`; // 終わりが年をまたぐとき（1月）は次の年
  const load = () => { const v = Store.read(DB.season, {}); return v && typeof v === 'object' && !Array.isArray(v) ? v : {}; };
  const short = (k) => { const d = parseDay(k); return `${d.getMonth() + 1}/${d.getDate()}`; };
  let asked = null; // 今出している問い
  function due(now = new Date()) {
    if (!DAYTIME.uses) return null;
    const today = todayKey(now), y = logicalDay(now).getFullYear();
    const r = Routine.load();
    for (const [kind, k] of Object.entries(KINDS)) {
      const [s0, e0] = k[DAYTIME.kind === 'school' ? 'school' : 'work'];
      const start = `${y}-${s0}`, end = at(y, e0, s0);
      if (today < dateStr(addDays(parseDay(start), -14)) || today >= start) continue;
      const a0 = `${y}-${k.around[0]}`, a1 = at(y, k.around[1], k.around[0]);
      if (r.breaks.some((b) => b.start <= a1 && b.end >= a0)) continue;
      const key = `${kind}-${y}`, st = load()[key];
      if (st && (st.answer === 'none' || st.answer === 'added')) continue;
      if (st && (st.again || today < dateStr(addDays(parseDay(st.at), 7)))) continue;
      return { kind, key, start, end, name: k.name, again: Boolean(st) };
    }
    return null;
  }
  function remember(key, patch) {
    const all = load();
    all[key] = { ...(all[key] || {}), ...patch };
    return Store.write(DB.season, all);
  }
  // 出したら true
  function offer(now = new Date()) {
    const d = due(now);
    if (!d) return false;
    const key = d.again ? 'season_ask.again' : `season_ask.ask_${d.kind}`;
    if (!showLine(key, { vars: { season: d.name }, weight: LINE_WEIGHT.carry })) return false;
    remember(d.key, d.again ? { again: true } : { answer: 'asked', at: todayKey(now) });
    asked = d;
    const range = `${short(d.start)}〜${short(d.end)}`;
    $('season-candidate').textContent = range;
    $('season-candidate').setAttribute('aria-label', `${labelShort(parseDay(d.start))}〜${labelShort(parseDay(d.end))}を休みの期間にする`);
    $('bubble-season').hidden = false;
    return true;
  }
  function answer(patch, line, vars) {
    const d = asked;
    if (!d) return null;
    if (!remember(d.key, { ...patch, at: todayKey() })) { homeToast.show(SAVE_FAILED); return null; }
    asked = null;
    Sound.play('decide'); // キィニチへの答え（D-145）
    if (line) showLine(line, { vars });
    return d;
  }
  $('season-candidate').addEventListener('click', () => {
    const d = asked;
    if (!d) return;
    const r = Routine.load();
    r.breaks = Routine.breaksOf([...r.breaks, { start: d.start, end: d.end }]);
    if (!Routine.save(r)) { homeToast.show(SAVE_FAILED); return; }
    window.dispatchEvent(new Event('routinechange'));
    answer({ answer: 'added' }, 'season_ask.added', { range: `${short(d.start)}〜${short(d.end)}` });
  });
  $('season-pick').addEventListener('click', () => {
    const d = answer({ answer: 'later' }, null);
    if (!d) return;
    location.hash = '#schedule';
    setTimeout(() => window.dispatchEvent(new CustomEvent('routinebreakopen', { detail: { start: d.start, end: d.end } })), 0);
  });
  $('season-none').addEventListener('click', () => answer({ answer: 'none' }, 'season_ask.none'));
  // 1回目に聞いたときは「もう一度だけ聞く」と返し、2回目に聞いたとき（again）はもう聞かないので別の文にする（D-214）
  $('season-later').addEventListener('click', () => answer({ answer: 'later' }, asked && asked.again ? 'season_ask.later_last' : 'season_ask.later'));
  return { due, offer };
})();
