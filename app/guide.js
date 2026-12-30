// 初回だけの案内（D-261）：まわりを暗くし、押す所だけを明るく残して、短い文を添える。
//   ・予定：初めて予定を開いたとき、輪の上で動かす練習（schedule.js の startPractice。動かした分は保存しない）
//   ・手動の記録：初めて記録ボタンを押し、キィニチの返事が終わったあと（「…」→ 一覧の鉛筆）
//   ・週報：初めて週報を読めるとき（ホームの右上の印）
// どれも一度だけ。「あとで」を押したら、次の機会にもう一度だけ出す。前から使っている人にも出す
const Guide = (() => {
  const $ = (id) => document.getElementById(id);
  const el = $('guide'), dim = $('guide-dim'), edge = $('guide-edge'), hit = $('guide-hit'), note = $('guide-note'), later = $('guide-later');
  const OVER = 200;   // 画面の外まで暗くする幅（style.css の --size-guide-over と同じ）
  const PAD = 4, CUT = 6, GAP = 12, EDGE = 16; // 押す所のまわりの余白・斜めの角・文との間・画面の端との間（px）
  const SHOWN_MAX = 2;
  const AGAIN_MS = 10 * 60 * 1000; // 「次の機会」：開き直しと同じ10分（D-019）より前には、もう一度出さない
  const SETTLE_MS = 400; // 画面の切り替え・一覧がせり上がる動き（CR-M04）が終わってから出す

  // ---------- 出したかどうか ----------
  const load = () => Store.read(DB.guide, {}) || {};
  const put = (id, patch) => { const all = load(); Store.write(DB.guide, { ...all, [id]: { ...all[id], ...patch } }); };
  function due(id, now = Date.now()) {
    const g = load()[id];
    return !g || (!g.done && g.shown < SHOWN_MAX && now - g.at >= AGAIN_MS);
  }
  const markShown = (id) => put(id, { shown: ((load()[id] || {}).shown || 0) + 1, at: Date.now() });
  const markDone = (id) => put(id, { done: true });

  // ---------- 表示 ----------
  let step = null; // { text, button, area() → { path, box }, target, press, close }
  const rectPath = ({ left: l, top: t, right: r, bottom: b }) => `M${l + CUT} ${t}H${r}V${b - CUT}L${r - CUT} ${b}H${l}V${t + CUT}Z`;
  function buttonArea(target) {
    const r = target.getBoundingClientRect();
    const box = { left: r.left - PAD, top: r.top - PAD, right: r.right + PAD, bottom: r.bottom + PAD };
    return { box, path: rectPath(box) };
  }
  function place() {
    if (!step) return;
    const { path, box } = step.area();
    const W = window.innerWidth, H = window.innerHeight;
    // 暗い面は画面より OVER だけ外へ広い。輪郭の座標は、その面の左上から測る
    dim.style.clipPath = `path(evenodd, "M0 0H${W + OVER * 2}V${H + OVER * 2 + 200}H0Z${shift(path)}")`;
    edge.setAttribute('d', path);
    edge.setAttribute('transform', `translate(${OVER} ${OVER})`);
    if (step.target) for (const [k, v] of [['left', box.left], ['top', box.top], ['width', box.right - box.left], ['height', box.bottom - box.top]]) hit.style[k] = `${v}px`;
    // 文：押す所の下。入らなければ上
    const w = note.offsetWidth, h = note.offsetHeight;
    const below = box.bottom + GAP, above = box.top - GAP - h;
    note.style.top = `${below + h <= H - EDGE ? below : Math.max(EDGE, above)}px`;
    note.style.left = `${Math.min(Math.max(EDGE, (box.left + box.right) / 2 - w / 2), W - EDGE - w)}px`;
  }
  // 絶対座標の点（M・L・H・V・A の終わり）だけを OVER ずつ動かす
  function shift(path) {
    return path.replace(/([MLHVA])([^MLHVAaZ]*)/g, (_, c, rest) => {
      const n = rest.trim().split(/[\s,]+/).map(Number);
      if (c === 'A') { n[5] += OVER; n[6] += OVER; } else for (let i = 0; i < n.length; i += 1) n[i] += OVER;
      return c + n.join(' ');
    });
  }
  function show(next) {
    step = next;
    // 折り返すときは、読点・句点のあとで
    $('guide-text').replaceChildren(...next.text.match(/[^、。]+[、。]?/g).map((t) => { const s = document.createElement('span'); s.textContent = t; return s; }));
    later.textContent = next.button || 'あとで';
    hit.hidden = !next.target;
    if (next.target) hit.setAttribute('aria-label', next.target.getAttribute('aria-label') || next.target.textContent);
    // 押す所がボタンなら、ほかを触れない画面として出す。輪の練習は、輪そのものを触るので重ねるだけ
    if (!el.open) { if (next.target) el.showModal(); else el.show(); }
    place();
    for (const a of document.getAnimations()) a.finished.then(place, () => {}); // まだ動いていれば、終わった所に合わせ直す
    note.focus({ preventScroll: true });
  }
  function close() {
    step = null;
    if (el.open) el.close();
  }
  let nudgeTimer = null;
  function nudge() {
    note.classList.remove('nudge'); void note.offsetWidth; note.classList.add('nudge');
    clearTimeout(nudgeTimer);
    nudgeTimer = setTimeout(() => note.classList.remove('nudge'), 300);
  }
  function putOff() { const s = step; if (!s) return; close(); if (s.close) s.close(); }

  dim.addEventListener('pointerdown', nudge);
  later.addEventListener('click', putOff);
  el.addEventListener('cancel', (e) => { e.preventDefault(); putOff(); });
  hit.addEventListener('click', () => { const s = step; if (!s) return; close(); s.press(); s.target.click(); if (s.after) s.after(); });
  for (const type of ['resize', 'scroll']) window.addEventListener(type, place, { passive: true });
  window.addEventListener('hashchange', putOff); // 通知などからほかの画面へ移った
  document.addEventListener('focusin', (e) => { if (step && !step.target && !el.contains(e.target)) note.focus({ preventScroll: true }); });

  // ---------- 出してよいとき ----------
  const at = (view) => (location.hash.slice(1) || 'home') === view && document.visibilityState === 'visible';
  const asking = () => ['bubble-choices', 'bubble-mood', 'bubble-review', 'bubble-season'].some((id) => !$(id).hidden); // キィニチが答えを待っている
  function calm(view) {
    return at(view) && document.body.dataset.state === 'ready' && !document.querySelector('dialog[open]') && $('portrait-editor').hidden
      && (view !== 'home' || (!asking() && !document.body.classList.contains('from-notification')));
  }

  // 予定：輪の上で動かす練習
  function startSchedule() {
    if (!due('schedule') || !calm('schedule')) return;
    const run = Schedule.startPractice({
      drawn: () => place(),
      refused: nudge,
      moved: () => { markDone('schedule'); show({ ...base, text: 'この日の時刻だけを動かせます。練習なので、元の時刻に戻します', button: '閉じる' }); },
    });
    if (!run) return; // 今日はもう動かせるものがない（記録済みなど）。次に開いたとき
    const base = { area: run.area, close: run.end };
    markShown('schedule');
    $('day-ring').scrollIntoView({ block: 'center' });
    show({ ...base, text: `${run.title}を長押しで選んでから、動かしてみてください` });
  }

  // 手動の記録：「…」→ 一覧の鉛筆
  function startRecords() {
    markShown('records');
    const more = $('records-more'), pencil = $('records-sheet-edit');
    show({
      text: '押すと、その日の記録をまとめて見られます', target: more, area: () => buttonArea(more), press: () => {},
      after: () => setTimeout(() => {
        if (!$('records-sheet').open || step) return;
        show({ text: '押し忘れたときは、時刻を選んで記録できます', target: pencil, area: () => buttonArea(pencil), press: () => markDone('records') });
      }, SETTLE_MS),
    });
  }
  // 返事が終わるまで待つ：取り消しの表示が消え、返事を読み終わるくらいの時間がたち、選択肢も残っていないとき。
  // 待つ間にほかの画面へ移った・取り消したら出さない（次に記録したとき）
  let waiting = null;
  function afterRecord(kind) {
    clearInterval(waiting);
    if (!due('records')) return;
    const from = Date.now(), read = 1500 + $('bubble-text').textContent.length * 100;
    waiting = setInterval(() => {
      if (document.visibilityState !== 'visible') return;
      if (!at('home') || document.querySelector('dialog[open]') || Records.status(kind, Records.day()).state !== 'done') { clearInterval(waiting); return; }
      if (!$('toast').hidden || Date.now() - from < read || !calm('home')) return;
      clearInterval(waiting);
      startRecords();
    }, 300);
  }

  // 週報：ホームの右上の印
  function startWeekly() {
    if (!due('weekly') || !calm('home') || !Weekly.unread()) return;
    markShown('weekly');
    const entry = $('summary-entry');
    show({ text: 'キィニチの週報は、ここから読めます', target: entry, area: () => buttonArea(entry), press: () => markDone('weekly') });
  }

  let opening = null;
  function opened() {
    clearTimeout(opening);
    opening = setTimeout(() => { if (at('schedule')) startSchedule(); else if (at('home')) startWeekly(); }, SETTLE_MS);
  }
  window.addEventListener('hashchange', opened);
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') opened(); });
  opened();

  return { afterRecord, due };
})();
