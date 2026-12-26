// 表情差分（D-219・D-220）。今の表情を1つ決めて、ホームの立ち絵を差し替える。
// ・出ているセリフに表情が決めてあれば、そのセリフが出ている間はその表情（割り当てはセリフ集の face。data/dialogue_template.yaml）
// ・「おまかせ」のセリフなら、時刻と記録から決める。その条件と優先順はこのファイルだけに置く
// ・表情が替わるのは、最初から入っている立ち絵（portrait-default.js）だけ。写真から選んだ画像は、いつもその1枚（D-236）
// ・画像がないとき：セリフの表情は近い表情（INSTEAD）か通常の画像。時刻と記録の表情は飛ばして、次に当てはまるもの
// app.js（Records・todayMood・plannedMinutes）、tasks.js、report.js、routine.js、portrait.js の後に読み込む。
const Face = (() => {
  const MIN = 60 * 1000;
  const MORNING_MIN = 90;      // 朝：起床から
  const WORK_OVER_MIN = 120;   // 仕事中：仕事終わりの記録がなければ、予定の終わりからこの時間で戻す
  const TIRED_MS = 120 * MIN;  // 心配：「疲れた」を選んでから
  const SOFT_MS = 30 * MIN;    // 柔らかい：日報の保存・タスクの完了から
  const SLEEP_OVER_MIN = 30;   // 深夜：就寝の予定からこの時間が過ぎても、就寝の記録がないとき
  const SLEEP_MAX_MIN = 360;   // 　　　長くてもこの時間まで（朝方に寝る人で、昼も深夜の顔にならないように）
  const HOLD_MS = 10 * MIN;    // 弱い表情へ戻すのは、変えてからこの時間がたってから（行ったり来たりしない）
  // セリフの表情の画像がないときの代わり（なければ通常の画像）。警戒・節目は文が少ないので、画像の枠は作らない
  const INSTEAD = { guard: ['work'], shy: ['soft'], fest: ['soft'] }; // 警戒は、目をそらす「困り」ではなく、まっすぐ見る「仕事中」（D-221）
  const START_MS = 1500;       // 開いたとき、最初の一言をこの時間まで待つ（時間帯の顔が一瞬出てから替わらないように）
  const ORDER = ['worried', 'soft', 'late', 'work', 'morning']; // 時刻と記録で決めるときの強さ（前ほど強い）

  // ---------- 今の表情を決める ----------
  // 時刻は「朝4時を 240、深夜1時を 1500」と数える分（logicalMinutes・plannedMinutes と同じ）
  function inMorning(day, plan, m) {
    const wake = Records.status('wake', day);
    const from = wake.state === 'done' ? routineMinutes(wake.time) : wake.state === 'skipped' ? null : plan.wake;
    return from !== null && m >= from && m < from + MORNING_MIN;
  }
  function inWork(day, plan, m) {
    if (!DAYTIME.uses) return false;
    const start = Records.status('work_start', day);
    if (Records.status('work_end', day).state === 'done' || start.state === 'skipped') return false;
    const planned = plan.work_start !== null && plan.work_end !== null;
    const planEnd = planned ? plan.work_end + (plan.work_end > plan.work_start ? 0 : 1440) : null; // 夜勤は日をまたぐ
    if (start.state !== 'done') return planned && m >= plan.work_start && m < planEnd;
    const from = routineMinutes(start.time);
    const end = planned && planEnd > from ? planEnd : from + BAND_DEFAULT_MIN.work; // 予定のない日は8時間とみなす
    return m >= from && m < end + WORK_OVER_MIN;
  }
  function isLate(day, plan, m) {
    if (m >= 1440) return true; // 0:00〜3:59
    if (plan.sleep === null || Records.status('sleep', day).state !== 'none') return false;
    return m >= plan.sleep + SLEEP_OVER_MIN && m < plan.sleep + SLEEP_OVER_MIN + SLEEP_MAX_MIN;
  }
  function isSoft(now) {
    const recent = (at) => at > 0 && now - at >= 0 && now - at < SOFT_MS;
    const reports = Report.load();
    return [logicalDay(now), addDays(logicalDay(now), -1)].some((d) => recent((reports[dateStr(d)] || {}).formAt))
      || Tasks.load().some((t) => t.done && recent(t.doneAt));
  }
  // 「疲れた」に初めて気づいた時刻を state に残し、そこから2時間。次の朝は、その日の調子をまだ選んでいなければ「朝」の間だけ
  function isWorried(now, day, plan, m, state) {
    const key = todayKey(now);
    const mood = todayMood(now);
    if (mood !== 'tired') delete state.tired;
    else if (!state.tired || state.tired.key !== key) state.tired = { key, at: now.getTime() };
    if (mood === 'tired') return now - state.tired.at < TIRED_MS;
    const yesterday = Report.load()[dateStr(addDays(logicalDay(now), -1))];
    return mood === null && Boolean(yesterday && yesterday.mood === 'tired') && inMorning(day, plan, m);
  }
  // 画像のある表情のうち、当てはまるいちばん強いもの（なければ null）
  function pick(now, images, state) {
    const day = Records.day(now), plan = plannedMinutes(now), m = logicalMinutes(now);
    const on = {
      worried: isWorried(now, day, plan, m, state), soft: isSoft(now), late: isLate(day, plan, m),
      work: inWork(day, plan, m), morning: inMorning(day, plan, m),
    };
    return ORDER.find((id) => images[id] && on[id]) || null;
  }
  const rank = (id) => (id ? ORDER.indexOf(id) : ORDER.length);
  let started = false;
  const put = (face) => { if (started) Portrait.setFace(face); return face; };
  // セリフの表情（通常と決めてあるとき・画像も代わりもないときは null＝通常の画像）
  const forLine = (id, have) => [id, ...(INSTEAD[id] || [])].find((x) => have[x]) || null;
  function update(now = new Date()) {
    const have = Portrait.faces(); // 出せる表情（写真から選んだ画像を出しているときは空）
    if (!Object.keys(have).length) return put(null);
    const saved = Store.read(DB.faceNow, null) || {};
    const state = { ...saved };
    const next = pick(now, have, state);
    const cur = saved.face && have[saved.face] ? saved.face : null;
    const since = now - (saved.at || 0);
    const hold = rank(next) > rank(cur) && since >= 0 && since < HOLD_MS; // 強い表情へはすぐ、弱い表情へは10分たってから
    if (!hold && next !== cur) Object.assign(state, { face: next, at: now.getTime() });
    if (JSON.stringify(state) !== JSON.stringify(saved)) Store.write(DB.faceNow, state);
    const line = homeFace && now.getTime() < homeFace.until ? homeFace.id : null;
    return put(line ? forLine(line, have) : hold ? cur : next);
  }

  // ---------- 決め直すとき ----------
  // セリフが替わったとき（すぐ）、記録・日報・調子が変わったとき、ホームに戻ったとき、アプリに戻ったとき、開いている間は30秒ごと
  for (const type of ['recordschange', 'reportsaved', 'moodchange', 'routinechange', 'pageshow']) window.addEventListener(type, () => update());
  window.addEventListener('hashchange', () => update());
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') update(); });
  setInterval(() => { if (document.visibilityState === 'visible') update(); }, 30 * 1000);
  window.addEventListener('portraitchange', () => update()); // 立ち絵を替えた・初期設定に戻した

  function start() { started = true; update(); }
  window.addEventListener('homeline', start);
  setTimeout(() => { if (!started) start(); }, START_MS); // セリフ集が読めないときも、立ち絵は出す

  return { update };
})();
