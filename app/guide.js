// 初回だけの案内（D-261）：まわりを暗くし、押す所だけを明るく残して、短い文を添える。
//   ・予定：初めて予定を開いたとき、輪の上で動かす練習（schedule.js の startPractice。動かした分は保存しない）
//   ・手動の記録：これから始めた人は、初めてホームに着いて、キィニチのセリフを読み終わるころ（D-270）。前から使っている人は、初めて記録ボタンを押し、返事が終わったあと（「…」→ 一覧の鉛筆）
//   ・週報：初めて週報を読めるとき（ホームの右上の印）
//   ・ボタンの名前（D-269）：初めて予定を開いたとき（輪の練習の前）と、初めて「テンプレートの時刻設定」を開いたとき。何か所かを一度に明るくし、線で名前を付ける
// どれも一度だけ。「あとで」を押したら、次の機会にもう一度だけ出す。前から使っている人にも出す（ボタンの名前だけは、これから初期設定をする人にだけ出す）
const Guide = (() => {
  const $ = (id) => document.getElementById(id);
  const el = $('guide'), dim = $('guide-dim'), edge = $('guide-edge'), hit = $('guide-hit'), text = $('guide-text'), later = $('guide-later'), marks = $('guide-marks');
  const OVER = 200;   // 画面の外まで暗くする幅（style.css の --size-guide-over と同じ）
  const PAD = 4, CUT = 6, GAP = 20, EDGE = 16; // 押す所のまわりの余白・斜めの角・文との間（三角が入る）・画面の端との間（px）
  const RECORD_H = 52; // ホームの記録ボタンの高さ（style.css の --size-record）。「あとで」はどの画面でも、この高さの真ん中に置く
  const MARK_PAD = 2, MARK_ROW = 46, MARK_SIDE = 20, ARROW = 7; // ボタンの名前：囲みの余白・名前の段の高さ・名前の端から線まで・三角（style.css の --size-guide-arrow と同じ）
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
  const NEWCOMER = new Set(['header', 'routine']); // これから初期設定をする人にだけ出す案内（D-269）
  const enroll = () => { Store.write(DB.guide, { ...load(), fresh: true }); opened(); }; // 初期設定を終えたとき（setup.js）
  const dueNew = (id) => NEWCOMER.has(id) && fresh() && due(id);
  const markShown = (id) => put(id, { shown: ((load()[id] || {}).shown || 0) + 1, at: Date.now() });
  const markDone = (id) => put(id, { done: true });

  // ---------- 表示 ----------
  let step = null, touching = false; // { view, text, button, above, area() → { path, box, at }, target, press, close }。ボタンの名前は { view, marks: [{ target, text, row, side }], button, next }
  const rectPath = ({ left: l, top: t, right: r, bottom: b }) => `M${l + CUT} ${t}H${r}V${b - CUT}L${r - CUT} ${b}H${l}V${t + CUT}Z`;
  const tabTop = () => document.querySelector('.tabbar').getBoundingClientRect().top;
  function buttonArea(target, pad = PAD) {
    const r = target.getBoundingClientRect();
    const box = { left: r.left - pad, top: r.top - pad, right: r.right + pad, bottom: r.bottom + pad };
    return { box, path: rectPath(box) };
  }
  // 暗い面を path の形に抜き、金の線で囲む（lines は線だけ足す分）。暗い面は画面より OVER だけ外へ広い。輪郭の座標は、その面の左上から測る
  function paint(path, lines = '') {
    dim.style.clipPath = `path(evenodd, "M0 0H${window.innerWidth + OVER * 2}V${window.innerHeight + OVER * 2 + 200}H0Z${shift(path)}")`;
    edge.setAttribute('d', path + lines);
    edge.setAttribute('transform', `translate(${OVER} ${OVER})`);
  }
  // ボタンの名前：どのボタンからも線を下ろし、名前を段に分けて置く（row が段。side は線が名前のどちらの端に付くか）
  function placeMarks() {
    const W = window.innerWidth, areas = step.marks.map((m) => buttonArea(m.target, MARK_PAD));
    let lines = '', low = 0;
    step.marks.forEach((m, i) => {
      const li = marks.children[i], { box } = areas[i], w = li.offsetWidth, x = (box.left + box.right) / 2, top = box.bottom + GAP + m.row * MARK_ROW;
      const left = Math.max(EDGE, Math.min(m.side === 'left' ? x - MARK_SIDE : x + MARK_SIDE - w, W - EDGE - w));
      li.style.left = `${left}px`;
      li.style.top = `${top}px`;
      li.style.setProperty('--at', `${x - left}px`);
      lines += `M${x} ${box.bottom}V${top - ARROW * 2}`;
      low = Math.max(low, top + li.offsetHeight);
    });
    paint(areas.map((a) => a.path).join(''), lines);
    later.style.left = `${(W - later.offsetWidth) / 2}px`;
    later.style.top = `${Math.max(tabTop() - EDGE - (RECORD_H + later.offsetHeight) / 2, low)}px`;
  }
  function place() {
    if (!step) return;
    if (step.marks) { placeMarks(); return; }
    const area = step.area(), { path, box } = area;
    const W = window.innerWidth;
    paint(path);
    if (step.target) for (const [k, v] of [['left', box.left], ['top', box.top], ['width', box.right - box.left], ['height', box.bottom - box.top]]) hit.style[k] = `${v}px`;
    // 文：押す所の下（above なら上）。三角が、押す所の真ん中を指す
    const w = text.offsetWidth, h = text.offsetHeight, x = area.at === undefined ? (box.left + box.right) / 2 : area.at;
    const left = Math.min(Math.max(EDGE, x - w / 2), W - EDGE - w), top = step.above ? box.top - GAP - h : box.bottom + GAP;
    text.classList.toggle('above', Boolean(step.above));
    text.style.left = `${left}px`;
    text.style.top = `${top}px`;
    text.style.setProperty('--at', `${x - left}px`);
    // 「あとで」：下のタブの上の、記録ボタンの場所。文を上に置くときは、文のすぐ上
    later.style.left = `${(W - later.offsetWidth) / 2}px`;
    const home = tabTop() - EDGE - (RECORD_H + later.offsetHeight) / 2, low = top + h;
    later.style.top = `${step.above ? top - later.offsetHeight : Math.max(home, low)}px`; // 文には重ねない
    // 文が長くなった・彼の一言の行が増えて輪が下がった：文と「あとで」が元の場所に入るまで画面を送る（指を置いている間は動かさない）
    if (step.view === 'schedule' && low > home && !touching) window.scrollBy(0, low - home);
  }
  // 絶対座標の点（M・L・H・V・A の終わり）だけを OVER ずつ動かす
  function shift(path) {
    return path.replace(/([MLHVA])([^MLHVAaZ]*)/g, (_, c, rest) => {
      const n = rest.trim().split(/[\s,]+/).map(Number);
      if (c === 'A') { n[5] += OVER; n[6] += OVER; } else for (let i = 0; i < n.length; i += 1) n[i] += OVER;
      return c + n.join(' ');
    });
  }
  function showMarks(next) {
    step = next;
    marks.replaceChildren(...next.marks.map((m) => { const li = document.createElement('li'); li.textContent = m.text; return li; }));
    later.textContent = next.button;
    open(true);
    marks.focus({ preventScroll: true });
  }
  // 出す。modal は、ほかを触れない画面として出すとき
  function open(modal) {
    const named = Boolean(step.marks);
    text.hidden = named;
    marks.hidden = !named;
    el.classList.toggle('named', named);
    el.setAttribute('aria-labelledby', named ? 'guide-marks' : 'guide-text');
    if (named) hit.hidden = true;
    document.body.dataset.guide = step.view;
    if (!el.open) { if (modal) el.showModal(); else el.show(); }
    place();
    clearInterval(following);
    following = setInterval(place, 100); // 動きの途中や、セリフの行数が変わって下がずれたときも、押す所に合わせ続ける
  }
  function show(next) {
    step = next;
    // 折り返すときは、句点のあとで。句点がなければ、読点のあとで
    text.replaceChildren(...next.text.match(/。./.test(next.text) ? /[^。]+。?/g : /[^、]+、?/g).map((t) => { const s = document.createElement('span'); s.textContent = t; return s; }));
    later.textContent = next.button || 'あとで';
    hit.hidden = !next.target;
    if (next.target) hit.setAttribute('aria-label', next.target.getAttribute('aria-label') || next.target.textContent);
    open(Boolean(next.target)); // 押す所がボタンなら、ほかを触れない画面として出す。輪の練習は、輪そのものを触るので重ねるだけ
    text.focus({ preventScroll: true });
  }
  let following = null;
  function close() {
    step = null;
    clearInterval(following);
    delete document.body.dataset.guide;
    if (el.open) el.close();
  }
  let nudgeTimer = null;
  function nudge() {
    const e = step && step.marks ? later : text; // ボタンの名前を出しているときに押すのは「次へ」「閉じる」だけ
    e.classList.remove('nudge'); void e.offsetWidth; e.classList.add('nudge');
    clearTimeout(nudgeTimer);
    nudgeTimer = setTimeout(() => { for (const x of [text, later]) x.classList.remove('nudge'); }, 300);
  }
  function putOff() { const s = step; if (!s) return; close(); if (s.close) s.close(); }

  window.addEventListener('pointerdown', () => { touching = true; }, true);
  for (const type of ['pointerup', 'pointercancel']) window.addEventListener(type, () => { touching = false; }, true);
  dim.addEventListener('pointerdown', nudge);
  el.addEventListener('pointerdown', (e) => { if (step && step.marks && e.target !== dim && e.target !== later) nudge(); }); // ボタンの名前：明るい所や名前を押しても、何も開かない
  later.addEventListener('click', () => { const s = step; if (s && s.next) { close(); s.next(); } else putOff(); });
  el.addEventListener('cancel', (e) => { e.preventDefault(); putOff(); });
  hit.addEventListener('click', () => { const s = step; if (!s) return; close(); s.press(); s.target.click(); if (s.after) s.after(); });
  for (const type of ['resize', 'scroll']) window.addEventListener(type, place, { passive: true });
  window.addEventListener('hashchange', putOff); // 通知などからほかの画面へ移った
  document.addEventListener('focusin', (e) => { if (step && !step.target && !el.contains(e.target)) text.focus({ preventScroll: true }); });

  // ---------- 出してよいとき ----------
  const at = (view) => (location.hash.slice(1) || 'home') === view && document.visibilityState === 'visible';
  const asking = () => ['bubble-choices', 'bubble-mood', 'bubble-review', 'bubble-season'].some((id) => !$(id).hidden); // キィニチが答えを待っている
  function calm(view) {
    return at(view) && document.body.dataset.state === 'ready' && !document.querySelector('dialog[open]') && $('portrait-editor').hidden
      && (view !== 'home' || (!asking() && !document.body.classList.contains('from-notification')));
  }

  // 予定：初めての人には、先に見出しのボタンの名前を見せる（D-269）。続けて輪の練習
  function startHeader() {
    if (!dueNew('header') || !calm('schedule')) return false;
    const more = due('schedule') && Schedule.canPractice();
    markShown('header');
    showMarks({
      view: 'header', button: more ? '次へ' : '閉じる', next: () => { markDone('header'); if (more) startSchedule(); },
      marks: [
        { target: document.querySelector('.schedule-bar .schedule-modes'), text: '1日と月の切り替え', row: 0 },
        { target: $('routine-open'), text: 'テンプレートの時刻設定', row: 1 },
        { target: $('event-add-open'), text: '予定の追加', row: 2 },
      ],
    });
    return true;
  }
  // テンプレートの時刻設定：初めて開いたとき、2つのタブの中身（D-269）。ホームの「日付を選ぶ」から開いたときは、入力の邪魔をしない
  function startRoutine() {
    const tab = (name) => document.querySelector(`#routine-tabs [data-tab="${name}"]`);
    if (step || !dueNew('routine') || !calm('schedule') || $('routine-panel').hidden || tab('times').getAttribute('aria-pressed') !== 'true') return;
    markShown('routine');
    showMarks({
      view: 'routine', button: '閉じる', next: () => markDone('routine'),
      marks: [
        { target: tab('times'), text: '起床・食事・就寝などの時刻', row: 1, side: 'left' },
        { target: tab('common'), text: '休みの期間・日中の過ごし方', row: 0, side: 'left' },
      ],
    });
  }
  $('routine-open').addEventListener('click', () => { if (!$('routine-panel').hidden) setTimeout(startRoutine, SETTLE_MS); });

  // 予定：輪の上で動かす練習
  function startSchedule() {
    if (!due('schedule') || !calm('schedule')) return;
    const run = Schedule.startPractice({
      drawn: () => place(),
      refused: nudge,
      moved: () => { markDone('schedule'); show({ ...base, text: 'この日の時刻だけを動かせます。練習なので、元の時刻に戻します', button: '閉じる' }); },
    });
    if (!run) return; // 今日はもう動かせるものがない（記録済みなど）。次に開いたとき
    const from = window.scrollY;
    const base = { view: 'schedule', area: run.area, close: () => { run.end(); window.scrollTo(0, from); } }; // 閉じたら、送った画面を戻す（上の彼の一言が見えるように）
    markShown('schedule');
    show({ ...base, text: `${run.title}を長押しで選んでから、動かしてみてください` });
  }

  // 手動の記録：「…」→ 一覧の鉛筆
  function startRecords() {
    markShown('records');
    const more = $('records-more'), pencil = $('records-sheet-edit');
    const under = more.getBoundingClientRect().bottom + EDGE - tabTop(); // 背の低い画面では、下のタブに隠れていることがある
    if (under > 0) window.scrollBy(0, under);
    show({
      view: 'records', above: true, text: '押すと、その日の記録をまとめて見られます', target: more, area: () => buttonArea(more), press: () => {},
      after: () => setTimeout(() => {
        if (!$('records-sheet').open || step) return;
        show({ view: 'records', above: true, text: '押し忘れたときは、時刻を選んで記録できます', target: pencil, area: () => buttonArea(pencil), press: () => markDone('records') });
      }, SETTLE_MS),
    });
  }
  // 出すまで待つ：取り消しの表示が消え、いまのセリフを読み終わるくらいの時間がたち、選択肢も残っていないとき。
  // 待つ間にほかの画面へ移ったら出さない。stop() が true になったときも出さない
  let waiting = null;
  function waitRecords(stop) {
    clearInterval(waiting);
    if (!due('records')) return;
    let line = null, from = 0;
    waiting = setInterval(() => {
      if (document.visibilityState !== 'visible') return;
      if (!at('home') || stop()) { clearInterval(waiting); return; }
      const now = $('bubble-text').textContent + $('ahau-text').textContent;
      if (now !== line) { line = now; from = Date.now(); }
      if (!$('toast').hidden || Date.now() - from < 1500 + line.length * 100 || !calm('home')) return;
      clearInterval(waiting);
      startRecords();
    }, 300);
  }
  // これから始めた人には、初めてホームに着いたとき（D-270）。前から使っている人には、次に記録したとき（取り消したら、その次）
  const fresh = () => load().fresh === true;
  function afterRecord(kind) {
    waitRecords(fresh() ? () => false : () => Boolean(document.querySelector('dialog[open]')) || Records.status(kind, Records.day()).state !== 'done');
  }
  function startHome() {
    if (fresh() && due('records')) waitRecords(() => false); else startWeekly();
  }

  // 週報：ホームの右上の印
  function startWeekly() {
    if (!due('weekly') || !calm('home') || !Weekly.unread()) return;
    markShown('weekly');
    const entry = $('summary-entry');
    show({ view: 'weekly', text: 'キィニチの週報は、ここから読めます', target: entry, area: () => buttonArea(entry), press: () => markDone('weekly') });
  }

  let opening = null;
  function opened() {
    clearTimeout(opening);
    opening = setTimeout(() => { if (at('schedule')) { if ($('routine-panel').hidden && !startHeader()) startSchedule(); } else if (at('home')) startHome(); }, SETTLE_MS);
  }
  window.addEventListener('hashchange', opened);
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') opened(); });
  opened();

  return { afterRecord, due, enroll };
})();
