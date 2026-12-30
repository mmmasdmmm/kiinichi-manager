// 記録の時刻を予定の表示に反映する（D-158。2026-12-14 の依頼 2。確認事項 Q6 は A）。表示だけで、毎日の時刻・その日だけの変更・声掛けの時刻は変えない。
//   ①記録した時刻が予定と1時間以上ずれた項目は、記録の時刻で描く（睡眠・仕事は端ごと。食事・入浴は記録の時刻から設定の長さ）
//   ②まだ記録していない食事・入浴が、①で動いた帯（またはそれに押されて動いた帯）と重なったら、重ならなくなるまで後ろへずらす（前へはずらさない）
//   ③仕事と食事・入浴は重なってよい（ずらさない）
// 設定の「記録した時刻に合わせる」がオフなら、どれもしないで予定の時刻のまま見せる（D-229）。見直しの提案（summary.js）は、オフでも記録と予定を比べる。
// 1日の輪・予定のリスト（schedule.js）と、毎日の時刻の見直しの提案（summary.js）が使う。
// util.js・routine.js・app.js（Records）の後、schedule.js の前に読み込む。

const Actual = (() => {
  const GAP = 60;  // 分。これ以上ずれたら記録の時刻で描く
  const POINTS = ['wake', 'breakfast', 'work_start', 'lunch', 'work_end', 'dinner', 'bath', 'sleep'];
  const MEALS = ['breakfast', 'lunch', 'dinner', 'bath'];
  const toHm = (m) => clockHm(m);
  // その日（朝4時区切りの日の 0 時）の記録の時刻 { id: 'HH:MM' }。今日はなし・休憩は除く
  // all：何日も続けて見るときに、先に1回だけ読んだ記録
  function recorded(day, all = Records.all()) {
    const rec = all[dateStr(day)] || {};
    const out = {};
    for (const id of POINTS) {
      const v = rec[id];
      if (v && !Array.isArray(v) && !v.skipped && typeof v.time === 'string' && ROUTINE_TIME.test(v.time)) out[id] = v.time;
    }
    return out;
  }
  // 予定と記録の差（分。記録が遅ければ正）。どちらかがなければ null
  function diff(plan, rec) {
    if (!plan || !rec) return null;
    return routineMinutes(rec) - routineMinutes(plan);
  }

  // その日の表示の時刻。{ times: 8つの時刻, len: { 食事・入浴: 分 }, moved: { id: { plan, kind: 'actual' | 'shift' } } }
  function shownFor(day) {
    const plan = Routine.timesFor(day);
    const rec = recorded(day);
    const times = { ...plan };
    const len = {};
    const moved = {};
    for (const id of MEALS) len[id] = Routine.lengthFor(day, id) || BAND_DEFAULT_MIN[id];
    if (!Prefs.get('followRecords')) return { times, len, moved };
    for (const id of POINTS) {
      const d = diff(plan[id], rec[id]);
      if (d !== null && Math.abs(d) >= GAP) { times[id] = rec[id]; moved[id] = { plan: plan[id], kind: 'actual' }; }
    }
    // ずらす：その日の帯（朝4時を 240 とした分）。前の夜の睡眠は前の日の就寝（表示）から今日の起床まで
    const prev = addDays(day, -1);
    const prevSleep = (() => { // 前の日の就寝も、記録が1時間以上ずれていれば記録の時刻（前の日の分で数える）
      const p = Routine.timesFor(prev).sleep, r = recorded(prev).sleep;
      const d = diff(p, r);
      return d !== null && Math.abs(d) >= GAP ? r : p;
    })();
    const m = (id) => routineMinutes(times[id]);
    const bands = [];
    if (times.wake) bands.push({ id: 'sleep_am', start: prevSleep ? routineMinutes(prevSleep) - 1440 : -Infinity, end: m('wake'), moved: Boolean(moved.wake) });
    if (times.sleep) bands.push({ id: 'sleep_pm', start: m('sleep'), end: Infinity, moved: Boolean(moved.sleep) });
    if (times.work_start && times.work_end) bands.push({ id: 'work', start: m('work_start'), end: m('work_end'), moved: Boolean(moved.work_start || moved.work_end), work: true });
    for (const id of MEALS) if (times[id]) bands.push({ id, start: m(id), end: m(id) + len[id], moved: Boolean(moved[id]), free: !rec[id] });
    const hit = (a, b) => a !== b && !(a.work || b.work) && a.start < b.end && b.start < a.end;
    // 記録していない食事・入浴を、始まりの早い順に。動いた帯に重なったら、重なりがなくなるまで後ろへ
    for (const b of bands.filter((x) => x.free).sort((x, y) => x.start - y.start)) {
      let shifted = false;
      for (let n = 0; n < 10; n++) {
        const other = bands.find((o) => hit(b, o) && (o.moved || shifted));
        if (!other || !Number.isFinite(other.end)) break;
        const L = b.end - b.start;
        b.start = other.end; b.end = other.end + L;
        shifted = true;
      }
      if (shifted) {
        b.moved = true;
        moved[b.id] = { plan: plan[b.id], kind: 'shift' };
        times[b.id] = toHm(b.start);
      }
    }
    return { times, len, moved };
  }
  // その暦日の予定のリストの生活の時刻（Routine.eventsFor の形）。動いたものは時刻を変え、plan（予定の時刻）を添える
  function eventsFor(day) {
    const s = shownFor(day);
    return Routine.eventsFor(day).map((e) => {
      const mv = s.moved[e.id];
      if (!mv) return e;
      const [h, mm] = s.times[e.id].split(':').map(Number);
      const at = new Date(day);
      if (h < DAY_STARTS_AT) at.setDate(at.getDate() + 1);
      at.setHours(h, mm, 0, 0);
      return { ...e, at, plan: mv.plan, moved: mv.kind };
    });
  }
  return { GAP, recorded, diff, shownFor, eventsFor };
})();
