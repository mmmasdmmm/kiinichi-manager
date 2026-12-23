// 予定（D-164〜D-166）。アプリの中（この端末）が正本。Google カレンダーは使わない（D-164）。
// 保存の形は docs/data_schema.md（db.events・db.eventSeries）：
//   時刻のある予定 … date（始まりの日）＋ start・end（'HH:MM'。終わりが始まり以前なら次の日）
//   終日の予定     … date 〜 endDate（終わりの日を含む。31日まで）。時刻は持たない（D-165）
//   メモ（任意。500字まで。通知には入れない）
//   色（任意。c1〜c8。選んでいなければ null＝設定の「予定」の色。D-203）
// くり返し（D-166）：曜日で選ぶ。くり返しのもと（db.eventSeries）から再来月の終わりまでの分を、ふつうの予定として作っておく。
//   一度作った日（through）より前は作り直さない（1回だけ消した分が戻らないように）
// 終わりの日から90日たった予定は消す（D-165 ⑤）。変えたら 'calendarchange' を知らせる（ホームの次の予定・予定画面・声掛けの予約・週次サマリー）。
// 画面からは今までと同じ形で読む：eventsOn(日付) → { at, title, kind: 'event', allDay, ref }、ref.start・ref.end はミリ秒。
// util.js の後、sample-data.js の前に読み込む。

const Calendar = (() => {
  const KEEP_DAYS = 90;       // 終わりの日からこの日数たったら消す（D-165 ⑤）
  const MAX_ALLDAY_DAYS = 31; // 終日の予定の長さの上限（D-077）
  const TITLE_MAX = 200;
  const MEMO_MAX = 500;
  const DAY = /^\d{4}-\d{2}-\d{2}$/;
  const COLOR = /^c[1-8]$/; // 1日の輪と同じ8色（blocks.js の RING_COLORS）
  const WEEK = ['日', '月', '火', '水', '木', '金', '土'];

  // ---------- 読む（同じ中身なら読み直さない。月表示は1画面で何十回も読むため） ----------
  const cache = {};
  function readList(key) {
    let raw = null;
    try { raw = localStorage.getItem(key); } catch (_) {}
    if (cache[key] && cache[key].raw === raw) return cache[key].list;
    let list = [];
    try { const v = JSON.parse(raw); if (Array.isArray(v)) list = v; } catch (_) {}
    list = list.filter((x) => x && typeof x === 'object' && typeof x.id === 'string');
    cache[key] = { raw, list };
    return list;
  }
  const color8 = (v) => (typeof v === 'string' && COLOR.test(v) ? v : null);
  const days7 = (v) => (Array.isArray(v) ? [...new Set(v.filter((n) => Number.isInteger(n) && n >= 0 && n <= 6))].sort() : []);
  function normEvent(e) {
    const allDay = e.allDay === true;
    return {
      id: e.id, title: typeof e.title === 'string' && e.title ? e.title : '（名前なし）', memo: typeof e.memo === 'string' ? e.memo : '', color: color8(e.color), allDay,
      date: e.date, endDate: allDay ? (DAY.test(e.endDate || '') ? e.endDate : e.date) : null,
      start: allDay ? null : e.start, end: allDay ? null : e.end,
      seriesId: typeof e.seriesId === 'string' ? e.seriesId : null, createdAt: e.createdAt || 0, updatedAt: e.updatedAt || 0,
    };
  }
  const usable = (e) => DAY.test(e.date || '') && (e.allDay === true || (HHMM.test(e.start || '') && HHMM.test(e.end || '')));
  // 予定（ふつうの予定と、くり返しで作った回）
  function load() { return readList(DB.events).filter(usable).map(normEvent); }
  // くり返しのもと
  function loadSeries() {
    return readList(DB.eventSeries).filter((s) => DAY.test(s.from || '') && DAY.test(s.through || '') && days7(s.days).length)
      .map((s) => ({ ...s, days: days7(s.days), memo: typeof s.memo === 'string' ? s.memo : '', color: color8(s.color), allDay: s.allDay === true }));
  }

  // ---------- 形を変える ----------
  // その予定の始まりと終わり（ミリ秒）。終日は始まりの日の0時から、終わりの日の次の日の0時まで（含まない）
  function range(e) {
    const day = parseDay(e.date);
    if (e.allDay) return { start: day.getTime(), end: addDays(parseDay(e.endDate || e.date), 1).getTime() };
    const at = (hhmm) => { const [h, m] = hhmm.split(':').map(Number); const d = new Date(day); d.setHours(h, m, 0, 0); return d.getTime(); };
    const start = at(e.start);
    let end = at(e.end);
    if (end <= start) end = addDays(new Date(end), 1).getTime(); // 次の日の朝まで
    return { start, end };
  }
  // 画面に渡す形（ref）。start・end はミリ秒、startHm・endHm は時刻の文字列。repeat はくり返しの曜日（くり返しが続いているときだけ）
  function view(e, seriesById) {
    const r = range(e);
    const s = e.seriesId && seriesById ? seriesById.get(e.seriesId) : null;
    return { id: e.id, title: e.title, memo: e.memo, color: e.color, allDay: e.allDay, date: e.date, endDate: e.endDate, startHm: e.start, endHm: e.end,
      start: r.start, end: r.end, seriesId: s ? e.seriesId : null, repeat: s ? [...s.days] : [], editable: true };
  }
  const seriesMap = () => new Map(loadSeries().map((s) => [s.id, s]));
  function lastDay(e) { return e.allDay ? e.endDate : e.end <= e.start ? dateStr(addDays(parseDay(e.date), 1)) : e.date; }

  // その暦日の予定（予定画面の kind 'event' の形）。終日は日をまたぐものも日ごとに出す。時刻のある予定は始まる日にだけ出す（D-165 ④）
  function eventsOn(date) {
    const key = dateStr(date);
    const map = seriesMap();
    const out = [];
    for (const e of load()) {
      if (e.allDay) {
        if (e.date <= key && key <= e.endDate) out.push({ at: startOfDay(date), title: e.title, kind: 'event', allDay: true, ref: view(e, map) });
      } else if (e.date === key) {
        const ref = view(e, map);
        out.push({ at: new Date(ref.start), title: e.title, kind: 'event', allDay: false, ref });
      }
    }
    return out;
  }
  // 時刻のある予定のうち、始まりが from 〜 to（ミリ秒。to は含まない）のもの（予定の前の声掛け。notify.js）
  function timedBetween(from, to) {
    const map = seriesMap();
    return load().filter((e) => !e.allDay).map((e) => view(e, map)).filter((v) => v.start >= from && v.start < to);
  }
  // くり返しが続いている予定なら、そのくり返しのもと
  function seriesOf(ref) {
    if (!ref || !ref.seriesId) return null;
    return loadSeries().find((s) => s.id === ref.seriesId) || null;
  }
  // 「毎週 月・水」（7つ全部なら「毎日」）
  function repeatText(days) { const d = days7(days); return d.length === 7 ? '毎日' : d.length ? `毎週 ${d.map((n) => WEEK[n]).join('・')}` : ''; }

  // ---------- 入力を確かめる。だめなら理由の文で例外 ----------
  const daysBetween = (a, b) => Math.round((parseDay(b) - parseDay(a)) / 86400000);
  function clean(data) {
    const title = String(data.title || '').trim();
    if (!title) throw new Error('予定の名前を入れてください');
    if (title.length > TITLE_MAX) throw new Error(`予定の名前は${TITLE_MAX}字までです`);
    const memo = String(data.memo || '').trim();
    if (memo.length > MEMO_MAX) throw new Error(`メモは${MEMO_MAX}字までです`);
    const repeat = days7(data.repeat);
    const color = data.color === undefined ? undefined : color8(data.color); // undefined：色を渡さない直し方（輪の上で動かすなど）。今の色のまま
    const allDay = data.allDay === true;
    if (!DAY.test(data.date || '')) throw new Error(allDay ? '始まりの日と終わりの日を入れてください' : '日付と時刻を入れてください');
    if (allDay) {
      const endDate = repeat.length ? data.date : data.endDate; // くり返す終日の予定は1日だけ（D-166 ⑤）
      if (!DAY.test(endDate || '')) throw new Error('始まりの日と終わりの日を入れてください');
      const n = daysBetween(data.date, endDate) + 1;
      if (n < 1) throw new Error('終わりの日は、始まりの日と同じか後の日にしてください');
      if (n > MAX_ALLDAY_DAYS) throw new Error(`終日の予定は${MAX_ALLDAY_DAYS}日までです`);
      return { title, memo, color, allDay, date: data.date, endDate, start: null, end: null, repeat };
    }
    if (!HHMM.test(data.start || '') || !HHMM.test(data.end || '')) throw new Error('日付と時刻を入れてください');
    if (data.start === data.end) throw new Error('終わりは始まりと違う時刻にしてください');
    return { title, memo, color, allDay, date: data.date, endDate: null, start: data.start, end: data.end, repeat };
  }

  // ---------- 保存（予定とくり返しのもとを一緒に。片方だけ書けたときは元に戻す） ----------
  function raw(key) { try { return localStorage.getItem(key); } catch (_) { return null; } }
  function putRaw(key, value) {
    if (value === null) { Store.remove(key); return true; }
    return Store.write(key, JSON.parse(value));
  }
  function commit(list, series) {
    const before = raw(DB.events);
    if (!Store.write(DB.events, list)) return false;
    if (series && !Store.write(DB.eventSeries, series)) { putRaw(DB.events, before); return false; }
    window.dispatchEvent(new Event('calendarchange'));
    return true;
  }
  function must(ok) { if (!ok) throw new Error(SAVE_FAILED); }
  // 取り消しのための写し（消したあとの「取り消す」。D-165 ⑥）
  function snapshot() { return { events: raw(DB.events), series: raw(DB.eventSeries) }; }
  function restore(snap) {
    const ok = putRaw(DB.events, snap.events) && putRaw(DB.eventSeries, snap.series);
    window.dispatchEvent(new Event('calendarchange'));
    return ok;
  }

  // くり返しの回を1つ作る
  function occurrence(s, date, at) {
    return { id: newId(), title: s.title, memo: s.memo, color: s.color || null, allDay: s.allDay, date, endDate: s.allDay ? date : null,
      start: s.allDay ? null : s.start, end: s.allDay ? null : s.end, seriesId: s.id, createdAt: at, updatedAt: at };
  }
  // 作っておく範囲の終わり：再来月の終わり（D-166 ②）
  const horizon = (now) => dateStr(new Date(now.getFullYear(), now.getMonth() + 3, 0));
  // くり返しのもとから、まだ作っていない日の分を作る（list・series を書き換える）。作ったら true
  function fill(list, series, now) {
    const until = horizon(now);
    let changed = false;
    for (const s of series) {
      if (s.through >= until) continue;
      let d = addDays(parseDay(s.through), 1);
      if (dateStr(d) < s.from) d = parseDay(s.from);
      for (; dateStr(d) <= until; d = addDays(d, 1)) if (s.days.includes(d.getDay())) list.push(occurrence(s, dateStr(d), now.getTime()));
      s.through = until;
      changed = true;
    }
    return changed;
  }
  function newSeries(c, at) {
    return { id: newId(), title: c.title, memo: c.memo, color: c.color || null, allDay: c.allDay, start: c.start, end: c.end, days: c.repeat,
      from: c.date, through: dateStr(addDays(parseDay(c.date), -1)), createdAt: at, updatedAt: at };
  }
  function single(c, at) {
    return { id: newId(), title: c.title, memo: c.memo, color: c.color || null, allDay: c.allDay, date: c.date, endDate: c.endDate, start: c.start, end: c.end, seriesId: null, createdAt: at, updatedAt: at };
  }

  // 足す。くり返しなら、くり返しのもとを作って先の分も作る。返す値：{ event（最初の回）, series }
  function add(data, now = new Date()) {
    const c = clean(data);
    const at = now.getTime();
    const list = load();
    if (!c.repeat.length) {
      const ev = single(c, at);
      list.push(ev);
      must(commit(list, null));
      return { event: ev, series: null };
    }
    const series = loadSeries();
    const s = newSeries(c, at);
    series.push(s);
    const before = list.length;
    fill(list, series, now);
    must(commit(list, series));
    const first = list.slice(before).sort((a, b) => a.date.localeCompare(b.date))[0] || null;
    return { event: first, series: s };
  }
  // そのくり返しの、cut の日から先の回を消し、くり返しを終える（前の回はふつうの予定にする）
  function endSeries(list, series, sid, cut) {
    const kept = list.filter((e) => !(e.seriesId === sid && e.date >= cut)).map((e) => (e.seriesId === sid ? { ...e, seriesId: null } : e));
    return { list: kept, series: series.filter((s) => s.id !== sid) };
  }
  // 直す。scope：'one'＝この回だけ／'after'＝これ以降すべて（くり返しが続いている回のときだけ見る。D-166 ③）
  function update(id, data, scope = 'one', now = new Date()) {
    const c = clean(data);
    const at = now.getTime();
    let list = load();
    let series = loadSeries();
    const old = list.find((e) => e.id === id);
    if (!old) throw new Error('予定が見つかりません（消されたかもしれません）');
    if (c.color === undefined) c.color = old.color;
    const s = old.seriesId ? series.find((x) => x.id === old.seriesId) : null;
    if (s && scope === 'after') {
      ({ list, series } = endSeries(list, series, s.id, c.date < old.date ? c.date : old.date));
    } else if (s || !c.repeat.length) { // この回だけ（くり返しの曜日の変更は見ない）・くり返しのない予定のまま
      const next = { ...old, title: c.title, memo: c.memo, color: c.color, allDay: c.allDay, date: c.date, endDate: c.endDate, start: c.start, end: c.end, updatedAt: at };
      must(commit(list.map((e) => (e.id === id ? next : e)), null));
      return { event: next, series: s };
    } else {
      list = list.filter((e) => e.id !== id); // くり返しのない予定に、くり返しを付けた：その日からのくり返しにする
    }
    if (!c.repeat.length) { // 曜日を全部外した：その回だけの予定にする
      const ev = { ...single(c, at), createdAt: old.createdAt || at };
      list.push(ev);
      must(commit(list, series));
      return { event: ev, series: null };
    }
    const ns = newSeries(c, at);
    series.push(ns);
    const before = list.length;
    fill(list, series, now);
    must(commit(list, series));
    return { event: list.slice(before).sort((a, b) => a.date.localeCompare(b.date))[0] || null, series: ns };
  }
  // 消す。scope は update と同じ
  function remove(id, scope = 'one') {
    let list = load();
    let series = loadSeries();
    const old = list.find((e) => e.id === id);
    if (!old) return true;
    const s = old.seriesId ? series.find((x) => x.id === old.seriesId) : null;
    if (s && scope === 'after') ({ list, series } = endSeries(list, series, s.id, old.date));
    else list = list.filter((e) => e.id !== id);
    must(commit(list, s && scope === 'after' ? series : null));
    return true;
  }

  // ---------- 開いたとき・日が変わったとき：くり返しの先の分を作り、古い予定を消す ----------
  let tidiedOn = null;
  function tidy(now = new Date()) {
    tidiedOn = dateStr(now);
    const all = readList(DB.events);
    const list = load();
    const series = loadSeries();
    const cutoff = dateStr(addDays(startOfDay(now), -KEEP_DAYS));
    const kept = list.filter((e) => lastDay(e) >= cutoff);
    const made = fill(kept, series, now);
    if (!made && kept.length === all.length) return false;
    return commit(kept, made ? series : null);
  }
  tidy();
  const tidyIfNewDay = () => { if (dateStr(new Date()) !== tidiedOn) tidy(); };
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') tidyIfNewDay(); });
  setInterval(tidyIfNewDay, 60 * 1000);

  return { eventsOn, timedBetween, seriesOf, repeatText, range, add, update, remove, snapshot, restore, tidy, load, loadSeries, KEEP_DAYS, MAX_ALLDAY_DAYS };
})();
