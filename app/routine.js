// 毎日の時刻（D-048）。起床・食事・仕事・入浴・就寝の予定時刻を、平日と休日の2つ持つ。
// ホームの記録ボタンの時間帯（app.js）、予定の一覧の生活の時刻（sample-data.js）、起床の早い／遅い、声掛けの時刻の基準になる。
// 保存は db.routine（同期の対象）。その日だけの変更は db.routineOverrides（D-060 ⑭）で、平日・休日の時刻より先に見る。
// 設定の画面は予定の画面に移した（「毎日の時刻」のボタンで開く。D-060 ⑭）。util.js の後、sample-data.js・app.js の前に読み込む。

const ROUTINE_ITEMS = [
  ['wake', '起床'], ['breakfast', '朝食'], ['work_start', '仕事開始'], ['lunch', '昼食'],
  ['work_end', '仕事終わり'], ['dinner', '夕食'], ['bath', '入浴'], ['sleep', '就寝'],
];
const ROUTINE_TIME = /^([01]\d|2[0-3]):[0-5]\d$/;
const WEEK_LABELS = ['日', '月', '火', '水', '木', '金', '土'];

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
  // 既定値（D-155。版 3 の既定の時刻から逆算）：睡眠 23:30 から7時間30分（起床 7:00）・仕事 9:00 から9時間30分（18:30 まで）。
  // 休日は同じで仕事なし。休日は土日
  defaults() {
    const weekday = routineBandsFromPoints({ wake: '07:00', breakfast: '07:30', work_start: '09:00', lunch: '12:00', work_end: '18:30', dinner: '19:30', bath: '22:30', sleep: '23:30' });
    return { weekday, holiday: { ...weekday, work: null }, holidays: [0, 6], publicHolidays: true }; // publicHolidays：祝日も休日にする（D-094）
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
    return {
      weekday: this.pattern(r.weekday, d.weekday, old),
      holiday: this.pattern(r.holiday, d.holiday, { ...old, work_start: null, work_end: null }),
      holidays: Array.isArray(r.holidays) ? [...new Set(r.holidays.filter((n) => Number.isInteger(n) && n >= 0 && n <= 6))].sort() : d.holidays,
      publicHolidays: typeof r.publicHolidays === 'boolean' ? r.publicHolidays : d.publicHolidays,
    };
  },
  save(r) { return Store.write(DB.routine, { ...r, updatedAt: Date.now() }); },
  // 1つの区分の帯を、8つの時刻で（その区分の中だけで見る：就寝＝睡眠の始まり、起床＝睡眠の終わり）。スプレッドシートへの控え・設定の表示に使う
  pointsOf(p) {
    return {
      wake: bandEnd(p.sleep), breakfast: p.breakfast ? p.breakfast.start : null,
      work_start: p.work ? p.work.start : null, lunch: p.lunch ? p.lunch.start : null,
      work_end: bandEnd(p.work), dinner: p.dinner ? p.dinner.start : null,
      bath: p.bath ? p.bath.start : null, sleep: p.sleep ? p.sleep.start : null,
    };
  },
  // その日（0時の Date。1日の区切りは朝4時なので logicalDay() の値を渡す）が平日か休日か
  // 「祝日も休日にする」がオンなら、日本の祝日も休日（D-094）
  typeOf(day) {
    const r = this.load();
    return r.holidays.includes(day.getDay()) || (r.publicHolidays && JpHoliday.nameOf(day)) ? 'holiday' : 'weekday';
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
    const b = this.load()[this.typeOf(day)][id];
    return b ? b.min : null;
  },
  // その日だけ長さを変える（undefined で元に戻す）。平日・休日の長さと同じなら覚えない（差だけ覚える）
  setLength(day, id, minutes) {
    const b = this.load()[this.typeOf(day)][id];
    return this.setOverride(day, `${id}_min`, b && minutes === b.min ? undefined : minutes);
  },
  // 60日より前の上書きを消す
  prune(now = new Date()) {
    const all = this.overrides();
    const limit = dateStr(addDays(logicalDay(now), -60));
    const keys = Object.keys(all).filter((k) => k < limit);
    if (keys.length) { keys.forEach((k) => delete all[k]); Store.write(DB.routineOverrides, all); }
  },
  // 平日・休日の時刻（その日だけの変更を入れない）
  // 睡眠は「起きる日の区分」で決める（D-155。Q1）：その日の起床＝その日の区分の睡眠の終わり、
  // その日の就寝（夜）＝次の日の区分の睡眠の始まり。月曜の朝は必ず平日の睡眠、金曜の夜は休日の睡眠になる
  baseTimesFor(day) {
    const r = this.load();
    const p = r[this.typeOf(day)];
    const next = r[this.typeOf(addDays(day, 1))];
    return { ...this.pointsOf(p), sleep: next.sleep ? next.sleep.start : null };
  },
  // その日の予定時刻 { wake: '07:00', work_start: null, … }。その日だけの変更を先に見る
  timesFor(day) {
    const base = this.baseTimesFor(day);
    const o = this.overrides()[dateStr(day)];
    if (!o) return base;
    const out = { ...base };
    for (const [id] of ROUTINE_ITEMS) if (this.overrideOf(day, id)) out[id] = o[id];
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

// ---------- 設定の「毎日の時刻」 ----------
(() => {
  const $ = (id) => document.getElementById(id);
  if (!$('routine-list')) return;
  let mode = 'weekday';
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
  // 長さの選び方：睡眠・仕事は1〜16時間を15分ごと、食事・入浴は5分〜3時間を5分ごと。今の値が刻みから外れていても選べるように足す
  const durLabel = (m) => { const h = Math.floor(m / 60), r = m % 60; return h ? `${h}時間${r ? `${r}分` : ''}` : `${r}分`; };
  function lengthOptions(id, current) {
    const [lo, hi] = BAND_RANGE[id], step = id === 'sleep' || id === 'work' ? 15 : 5;
    const list = [];
    for (let m = lo; m <= hi; m += step) list.push(m);
    if (current && !list.includes(current)) list.push(current);
    return list.sort((x, y) => x - y);
  }
  // 1つの帯の行（D-155）：名前・終わりの時刻・なし／開始の時刻・長さ
  function bandRow(id, label, band, r) {
    const li = document.createElement('li');
    li.className = 'routine-row band-row';
    li.dataset.band = id;
    const head = document.createElement('div');
    head.className = 'band-head';
    const name = document.createElement('label');
    name.htmlFor = 'routine-' + id;
    name.className = 'band-name';
    name.textContent = label;
    if (id === 'sleep') { // 睡眠は起きる日の区分で決める（Q1）
      const k = document.createElement('span');
      k.className = 'band-kind';
      k.textContent = mode === 'weekday' ? '（翌朝が平日）' : '（翌朝が休日）';
      name.append(k);
    }
    const end = document.createElement('span');
    end.className = 'band-end';
    end.id = 'routine-' + id + '-end';
    end.textContent = band ? `${id === 'sleep' ? '起床' : '終わり'} ${bandEnd(band)}` : '';
    const none = document.createElement('button');
    none.type = 'button';
    none.className = 'cut-btn quiet chip';
    none.textContent = 'なし';
    none.setAttribute('aria-pressed', String(!band));
    none.setAttribute('aria-label', `${mode === 'weekday' ? '平日' : '休日'}の${label}をなしにする`);
    none.addEventListener('click', () => {
      if (!band) { input.focus(); return; } // なしのときは時刻を入れてもらう
      if (update((x) => { x[mode][id] = null; })) Sound.play('select'); // なしにした（D-145）
      render();
    });
    head.append(name, end, none);
    const body = document.createElement('div');
    body.className = 'band-body';
    const input = document.createElement('input');
    input.type = 'time';
    input.id = 'routine-' + id;
    input.value = band ? band.start : '';
    input.setAttribute('aria-label', `${label}の始まり`);
    input.addEventListener('change', () => {
      const v = input.value || null;
      if (v !== null && !ROUTINE_TIME.test(v)) return;
      const ok = update((x) => {
        const cur = x[mode][id];
        x[mode][id] = v === null ? null : { start: v, min: cur ? cur.min : BAND_DEFAULT_MIN[id] };
      });
      if (ok) Sound.play('decide'); // 時刻を変えた（D-145）
      render();
    });
    const from = document.createElement('span');
    from.className = 'band-from';
    from.textContent = 'から';
    const len = document.createElement('select');
    len.id = 'routine-' + id + '-min';
    len.className = 'band-len';
    len.setAttribute('aria-label', `${label}の長さ`);
    len.disabled = !band;
    const cur = band ? band.min : BAND_DEFAULT_MIN[id];
    for (const m of lengthOptions(id, cur)) {
      const o = document.createElement('option');
      o.value = String(m);
      o.textContent = durLabel(m);
      o.selected = m === cur;
      len.append(o);
    }
    len.addEventListener('change', () => {
      const m = Number(len.value);
      if (!band || !Number.isInteger(m)) return;
      if (update((x) => { x[mode][id] = { start: x[mode][id].start, min: clampBandMin(id, m) }; })) Sound.play('decide');
      render();
    });
    body.append(input, from, len);
    li.append(head, body);
    return li;
  }
  function render() {
    const r = Routine.load();
    const times = r[mode];
    $('routine-mode-weekday').setAttribute('aria-pressed', String(mode === 'weekday'));
    $('routine-mode-holiday').setAttribute('aria-pressed', String(mode === 'holiday'));
    $('routine-list').replaceChildren(...ROUTINE_BANDS.map(([id, label]) => bandRow(id, label, times[id], r)));
    $('routine-holidays').replaceChildren(...WEEK_LABELS.map((w, n) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'cut-btn quiet chip';
      b.textContent = w;
      b.setAttribute('aria-pressed', String(r.holidays.includes(n)));
      b.setAttribute('aria-label', `${w}曜日を休日にする`);
      b.addEventListener('click', () => {
        if (update((x) => { x.holidays = x.holidays.includes(n) ? x.holidays.filter((k) => k !== n) : [...x.holidays, n].sort(); })) Sound.play('select'); // 休日の曜日（D-145）
        render();
      });
      return b;
    }));
    $('routine-public').setAttribute('aria-checked', String(r.publicHolidays));
    $('routine-public').textContent = r.publicHolidays ? 'オン' : 'オフ';
  }
  $('routine-public').addEventListener('click', () => { update((x) => { x.publicHolidays = !x.publicHolidays; }); render(); });
  // 予定の一覧での出し方（D-101）。表示の好みだけを変え、毎日の時刻のデータは変えない
  function renderView() {
    const v = Prefs.get('routineView');
    for (const b of document.querySelectorAll('#routine-view [data-rview]')) b.setAttribute('aria-pressed', String(b.dataset.rview === v));
  }
  for (const b of document.querySelectorAll('#routine-view [data-rview]')) {
    b.addEventListener('click', () => {
      if (!Prefs.set('routineView', b.dataset.rview)) { $('routine-status').textContent = SAVE_FAILED; Sound.play('open'); return; }
      renderView();
      if (typeof Schedule !== 'undefined') Schedule.refresh();
    });
  }
  renderView();
  $('routine-mode-weekday').addEventListener('click', () => { mode = 'weekday'; render(); });
  $('routine-mode-holiday').addEventListener('click', () => { mode = 'holiday'; render(); });
  // 予定の画面の「毎日の時刻」のボタンで開く・閉じる（D-060 ⑭）
  $('routine-open').addEventListener('click', () => {
    const open = $('routine-panel').hidden;
    $('routine-panel').hidden = !open;
    $('routine-open').setAttribute('aria-expanded', String(open));
    if (open) {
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
    const holidayName = Routine.load().publicHolidays && JpHoliday.nameOf(day);
    $('routine-day-base').textContent = `${Routine.typeOf(day) === 'holiday' ? '休日' : '平日'}${holidayName ? `（${holidayName}）` : ''}の時刻：${base || 'なし'}${over ? `（この日だけ${over.value === null ? 'なし' : over.value}にしています）` : ''}`;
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
    if (!ROUTINE_TIME.test(v)) { $('routine-day-status').textContent = '時刻を入れてください'; return; }
    const base = Routine.baseTimesFor(parseDay(target.day))[target.id];
    apply(v === base ? undefined : v); // 平日・休日の時刻と同じなら、上書きを消す
  });
  $('routine-day-none').addEventListener('click', () => apply(null));
  $('routine-day-reset').addEventListener('click', () => apply(undefined, 'open'));
  return { open };
})();
