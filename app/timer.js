// タイマー画面（D-026 ③, D-028・D-208）の通常タイマー：一覧のテンプレート（足す・直す・消す。初めの4つも同じ。D-206）と、動いている間・終わったときの画面。
// 動かせるのは、ポモドーロ（pomodoro.js）と合わせて同時に1つ。動いている間の画面（輪・ボタン）は、ポモドーロもここで描く（drawRun。D-207）。
// 終了時刻を保存するので、アプリを閉じても残り時間は正しく進む。一時停止の間は、残りの長さを保存して進めない。
// アプリを閉じている間の終了は、開始時に通知を予約して知らせる（D-015。送信サーバーの /api/schedule・/api/cancel）。
// 保存は localStorage の db.timer（D-043。形は docs/data_schema.md）。util.js（保存）、dialogue.js（セリフ）、ui.js（確認・取り消しの表示）、pomodoro.js、
// settings.js の Settings、app.js の repairPush（購読の登録し直し）を使う。

const Timer = (() => {
  const KEY = DB.timer;
  const NOTIFY_KEY = 'timer'; // 通知予約のキー。動かせるのは1つなので固定（同じキーは上書きされる）
  const MAX_MINUTES = 600;
  const NAME_MAX = 30;
  const FALLBACK_LINE = '時間だ。';
  const MIN_MS = 60000;
  const $ = (id) => document.getElementById(id);

  // ---------- 保存 ----------
  // { list: [{ id, name, minutes }], running: { name, minutes, kind, endAt, startedAt, taskId, line, text, notify, notifyError, pausedLeft, pausedAt } | null, done: { … } | null,
  //   cancelPending: 取り消しがまだ送信サーバーに届いていない }
  // 一時停止の間だけ running.pausedLeft（残りのミリ秒）がある（D-206）
  function load() {
    let s = Store.read(KEY);
    if (!s || typeof s !== 'object' || Array.isArray(s)) s = {};
    return {
      list: timerList(s),
      running: s.running && Number.isFinite(s.running.endAt) ? s.running : null,
      done: s.done && Number.isFinite(s.done.endAt) ? s.done : null,
      cancelPending: s.cancelPending === true,
    };
  }
  const paused = (run) => Boolean(run) && Number.isFinite(run.pausedLeft);
  const moving = (run) => Boolean(run) && !paused(run); // 時間が進んでいるか
  const leftOf = (run, now) => (paused(run) ? run.pausedLeft : Math.max(0, run.endAt - now));
  // 終わったときのセリフの種類は名前で決める（一覧はどれも同じ形なので。D-206）
  const kindOf = (name) => (TIMER_FIRST.find((t) => t.name === name) || { kind: 'default' }).kind;
  // 初めから入っているもの（名前も初めのまま）なら、その初めの形
  const firstOf = (t) => TIMER_FIRST.find((f) => f.id === t.id && f.name === t.name) || null;
  // スプレッドシートの控えに出す行 [名前, 分, 種類]（sync.js）
  const rows = () => load().list.map((t) => {
    const f = firstOf(t);
    return [t.name, t.minutes, !f ? '自分で作った' : f.minutes === t.minutes ? '用途別' : `用途別（初めは${f.minutes}分）`];
  });
  // 保存できたら true。失敗したら画面に知らせて false（D-033）
  function save(state) {
    if (Store.write(KEY, state)) return true;
    toast.show(SAVE_FAILED);
    return false;
  }
  function validMinutes(n) { return Number.isInteger(n) && n >= 1 && n <= MAX_MINUTES; }
  // 入力欄の文字から分数を読む。1〜600 の整数でなければ null
  function parseMinutes(text) {
    const n = Number(String(text).trim());
    return validMinutes(n) ? n : null;
  }

  // ---------- 通知の予約（D-015） ----------
  // 開始・停止を続けて押しても順番どおりに届くよう、送信サーバーへの呼び出しは1つずつ行う
  let apiChain = Promise.resolve();
  function setNotify(endAt, notify, notifyError) {
    const state = load();
    if (!moving(state.running) || state.running.endAt !== endAt) return; // その間に止めた・別のタイマーを始めた
    state.running.notify = notify;
    state.running.notifyError = notifyError || '';
    save(state);
    render();
  }
  function reserve(run) {
    if (!pushAllowed()) { apiChain = apiChain.then(() => setNotify(run.endAt, 'ng', PUSH_OFF)); return; } // 通知を断った端末（D-225）
    const query = run.line === null ? '' : `&trigger=timer_done.${run.kind}&line=${run.line}&h=${lineHash(run.text)}`; // h は文の印（D-081）
    const entry = {
      at: run.endAt, title: Notice.TITLE, body: kinichOnly(run.text),
      url: new URL('index.html?source=webpush' + query + '#timer', location.href).href,
    };
    // 本文と開く先は端末の控えにだけ置き、送信サーバーにはキーと時刻と汎用の一言だけを渡す（D-171 ④。notice.js）
    const body = { ...Notice.wire(NOTIFY_KEY, entry, location.href), notBefore: true }; // 終わる前には届けない
    apiChain = apiChain.then(() => Notice.put({ [NOTIFY_KEY]: entry }).catch(() => {}))
      .then(() => Settings.api('/api/schedule', { method: 'POST', body }))
      // 購読が切れていたら（予約はできても届かない）、登録し直す（D-033）
      .then((r) => (r.subscribed === false ? repairPush() : true))
      .then((ok) => (ok ? setNotify(run.endAt, 'ok') : setNotify(run.endAt, 'ng', '通知の登録が切れています。設定の「通知を有効にする」を押してください')))
      .catch((e) => setNotify(run.endAt, 'ng', e.message === 'Not found' ? '送信サーバーの更新が必要です' : e.message));
  }
  // 取り消しは、送信サーバーに届くまで「取り消し待ち」として保存しておく。
  // 通信の失敗やアプリの終了で届かなかったときは、次に開いたとき・表示に戻ったときにやり直す（止めた・一時停止したタイマーの通知が届かないように。D-033）
  function setCancelPending(value) {
    const state = load();
    if (state.cancelPending === value) return;
    state.cancelPending = value;
    Store.write(KEY, state);
  }
  function cancelReserve() {
    setCancelPending(true);
    sendCancel();
  }
  function sendCancel() {
    apiChain = apiChain.then(() => {
      const state = load();
      // 別のタイマーが動いているなら、同じキーの予約は新しいタイマーのもの。取り消さない
      if (!state.cancelPending || moving(state.running)) return null;
      return Settings.api('/api/cancel', { method: 'POST', body: { key: NOTIFY_KEY } }).then(() => setCancelPending(false));
    }).catch(() => {}); // 届かなかったら「取り消し待ち」のまま残す
  }
  // 送信サーバーが変わったら（D-173）、動いているタイマーの終わりの通知を新しい送信サーバーに入れ直す
  window.addEventListener('pushserverchange', () => {
    const state = load();
    if (moving(state.running) && state.running.endAt > Date.now()) reserve(state.running);
  });
  function retryCancel() {
    const state = load();
    if (state.cancelPending && !moving(state.running)) sendCancel();
  }

  // ---------- タイマーの記録（D-117） ----------
  // タスクから始めたタイマーだけ、終わったとき・途中で止めたときに1回分を残す（実際にかかった時間。決めた時間までを数え、一時停止の間は数えない）
  const LOG_KEEP_DAYS = 90;
  function logLoad() { const l = Store.read(DB.timerLog, []); return Array.isArray(l) ? l.filter((x) => x && x.taskId && Number.isFinite(x.minutes)) : []; }
  function logRun(run, end, how) {
    if (!run || !run.taskId) return;
    const start = Number.isFinite(run.startedAt) ? run.startedAt : run.endAt - run.minutes * MIN_MS;
    const minutes = Math.round((run.minutes * MIN_MS - leftOf(run, end)) / MIN_MS);
    if (minutes < 1) return; // 1分未満は数えない（押し間違い）
    const limit = Date.now() - LOG_KEEP_DAYS * 24 * 3600 * 1000;
    const list = logLoad().filter((x) => x.end >= limit);
    list.push({ id: newId(), taskId: run.taskId, name: run.name, start, end: paused(run) ? run.pausedAt : Math.min(end, run.endAt), minutes, how });
    Store.write(DB.timerLog, list);
  }
  // そのタスクに実際に使った時間（分）と回数
  function actualFor(taskId) {
    const list = logLoad().filter((x) => x.taskId === taskId);
    return { minutes: list.reduce((s, x) => s + x.minutes, 0), count: list.length };
  }

  // ---------- 開始・一時停止・再開・終了 ----------
  function start(name, minutes, kind, taskId = null) {
    const picked = pickLine('timer_done.' + kind); // 通知の本文と、終了の画面に出すセリフを同じにする
    const state = load();
    if (state.running) logRun(state.running, Date.now(), 'stopped'); // 動いていたものを終えて始める
    const now = Date.now();
    state.running = {
      name, minutes, kind, endAt: now + minutes * MIN_MS, startedAt: now, taskId,
      line: picked ? picked.index : null, text: picked ? picked.text : FALLBACK_LINE,
      notify: 'pending', notifyError: '',
    };
    state.done = null;
    state.cancelPending = false; // 同じキーの予約を上書きするので、前の取り消しは要らない
    if (!save(state)) return false; // 保存できなければ始めない（閉じると消えるタイマーになるため）
    Pomodoro.giveWay(); // 動かせるのは1つ
    Sound.play('cursor'); // 開始（R8）
    toast.hide();
    reserve(state.running);
    render();
    if (kind !== 'break') say.react('timer_start.default', { min: minutes }); // 区切りのよい操作への短い反応（D-059）。休憩は、休憩のセリフを出す（D-208）
    return true;
  }
  // タスクから始める（D-071・D-217）：タスクの名前で、見込み時間で。見込みがなければ、一覧の「作業」の時間（それもなければ25分）
  const workMinutes = () => {
    const { list } = load();
    return (list.find((t) => t.id === 'work') || list.find((t) => t.name === TIMER_FIRST[0].name) || TIMER_FIRST[0]).minutes;
  };
  const startFor = (name, taskId = null, minutes = null) => start(name, Math.min(minutes || workMinutes(), MAX_MINUTES), 'work', taskId);
  const runningName = () => { const r = load().running; return Pomodoro.active() ? 'ポモドーロ' : r ? r.name : null; };
  // 一時停止：残りの長さを覚えて、終わりの通知を取り消す。再開：残りから終わりの時刻を決め直して、通知を予約し直す（D-206）
  function pause() {
    const now = Date.now();
    const state = load();
    settle(state, now);
    if (!moving(state.running)) { render(); return; } // 押したときには終わっていた
    state.running.pausedLeft = state.running.endAt - now;
    state.running.pausedAt = now;
    if (!save(state)) return;
    Sound.play('cursor');
    cancelReserve();
    render();
  }
  function resume() {
    const state = load();
    const run = state.running;
    if (!paused(run)) { render(); return; }
    run.endAt = Date.now() + run.pausedLeft;
    delete run.pausedLeft;
    delete run.pausedAt;
    run.notify = 'pending';
    run.notifyError = '';
    state.cancelPending = false; // 同じキーで予約し直すので、一時停止のときの取り消しは要らない
    if (!save(state)) return;
    Sound.play('cursor');
    reserve(run);
    render();
  }
  // 終了：一時停止しているときだけ押せる（終わりの通知は、一時停止のときに取り消している）
  function quit() {
    const state = load();
    if (!paused(state.running)) { render(); return; }
    logRun(state.running, Date.now(), 'stopped');
    state.running = null;
    if (save(state)) Sound.play('cursor'); // 終了（R8）
    render();
  }
  function closeDone() {
    const state = load();
    state.done = null;
    save(state);
    render();
  }
  // 時刻が来ていたら「終了」に移す。画面を見ているなら、同じ知らせが後から届かないよう通知の予約を取り消す
  function settle(state, now) {
    let changed = false;
    let ended = null;
    if (moving(state.running) && now >= state.running.endAt) {
      // アプリを開いて見ている間に時間になったときだけ、ぴっ・ぴっ・ぴっ（R8）。閉じている間に終わって、あとで開いたときは鳴らさない
      if (document.visibilityState === 'visible' && now - state.running.endAt < 2000) Sound.play('alarm');
      logRun(state.running, state.running.endAt, 'done');
      ended = state.running;
      state.done = { ...state.running, cleared: false };
      state.running = null;
      changed = true;
    }
    let cancel = false;
    if (state.done && !state.done.cleared && document.visibilityState === 'visible') {
      state.done.cleared = true;
      state.cancelPending = true;
      cancel = true;
      changed = true;
    }
    if (changed && Store.write(KEY, state) && ended) Stats.addTimer(ended.kind, ended.endAt); // 最後まで進んだ回数（D-212）。保存できなかったら次に数える
    if (cancel) sendCancel();
  }

  // ---------- 表示 ----------
  function clockText(ms) {
    const s = Math.max(0, Math.ceil(ms / 1000));
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
    return h ? `${h}:${pad(m)}:${pad(sec)}` : `${pad(m)}:${pad(sec)}`;
  }
  const setIf = setIfChanged;

  // 図の印（線のアイコン。24 の枠）
  const ICON = { play: 'M8 5l11 7-11 7z', pause: 'M9 5v14M15 5v14', stop: 'M6 6h12v12H6z', edit: 'M4 20h4L19 9l-4-4L4 16zM13 7l4 4' };
  const icon = (d) => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${d}"/></svg>`;
  // ［▶ 名前 …… 25分］：どこを押しても開始
  function startButton(title, minutes, onStart) {
    const main = document.createElement('button');
    main.type = 'button';
    main.className = 'task-main timer-start';
    main.setAttribute('aria-label', `「${title}」${minutes}分を開始`);
    const go = document.createElement('span'); // 押すと始まることを見た目で示す（Q-D）
    go.className = 'timer-go';
    go.setAttribute('aria-hidden', 'true');
    go.innerHTML = icon(ICON.play);
    const name = document.createElement('span');
    name.className = 'task-title';
    name.textContent = title;
    const min = document.createElement('span');
    min.className = 'timer-min';
    const num = document.createElement('b');
    num.textContent = String(minutes);
    min.append(num, '分');
    main.append(go, name, min);
    main.addEventListener('click', onStart);
    return main;
  }
  function rowBox(id, ...parts) {
    const li = document.createElement('li');
    li.className = 'task-row timer-row';
    li.dataset.id = id;
    li.append(...parts);
    return li;
  }
  // 登録したタイマーの1行（D-206）：開始のボタン｜鉛筆（直す・消す）
  function row(t) {
    const edit = document.createElement('button');
    edit.type = 'button';
    edit.className = 'timer-edit';
    edit.setAttribute('aria-label', `「${t.name}」を編集`);
    edit.innerHTML = icon(ICON.edit);
    edit.addEventListener('click', () => openForm(t.id));
    return rowBox(t.id, startButton(t.name, t.minutes, () => start(t.name, t.minutes, kindOf(t.name))), edit);
  }

  const say = makeSay($('timer-say-line')); // 画面を開いたときの一言（Q-A）。終了のときは終了のセリフ（timer_done.*）だけを出す
  let listKey = null;
  let ticker = null;
  // 動いている間の画面（通常・ポモドーロで同じ。D-208）：名前・残り時間・終わる時刻・ボタンだけ。
  // v = { name, state: 'running' | 'paused' | 'ready'（次を始めるのを待っている）, ms, ratio（残りの割合）, endAt, notify: 'pending' | 'ok' | 'ng', notifyError,
  //   say: [セリフのキー] か [印, 文]、ポモドーロだけ pomo・phase・main（待っているときの主ボタンの文） }
  let shownPhase = null;
  let stillSince = 0; // 止まった時刻。「一時停止」を続けて2回押したとき、同じ場所に出た「終了」が押されないようにする
  const GUARD_MS = 500;
  function drawRun(v) {
    const box = $('timer-running');
    const still = v.state !== 'running'; // 時間が進んでいない：主ボタンを金にし、「終了」を出す
    if (still && $('timer-stop').hidden) stillSince = performance.now();
    box.classList.toggle('is-still', still);
    box.dataset.phase = v.phase || '';
    $('pomo-cycle').hidden = !v.pomo;
    setIf($('timer-name'), v.name);
    // ポモドーロの時間が切り替わったら、名前を1回だけ入れ直して気づけるようにする（CR-M01）
    const phase = v.pomo ? v.phase : null;
    if (phase !== shownPhase) {
      $('timer-name').classList.remove('line-enter');
      if (phase && shownPhase) { void $('timer-name').offsetWidth; $('timer-name').classList.add('line-enter'); }
      shownPhase = phase;
    }
    setIf($('timer-rest'), clockText(v.ms));
    $('timer-rest').classList.toggle('is-long', v.ms > 3600 * 1000);
    // 残りの割合で輪を減らす（CR-G02）。周の長さは HTML の stroke-dasharray
    const arc = $('timer-arc');
    arc.setAttribute('stroke-dashoffset', String(Number(arc.getAttribute('stroke-dasharray')) * (1 - Math.min(1, Math.max(0, v.ratio)))));
    // 終わる時刻と通知を1つにまとめる。通知を予約できるまで・できなかったときは「に終わる」
    const willNotify = !still && v.notify === 'ok';
    setIf($('timer-end'), v.state === 'paused' ? '一時停止中' : still ? '' : `${hm(new Date(v.endAt))} に${willNotify ? '通知' : '終わる'}`);
    $('timer-when').classList.toggle('is-ok', willNotify);
    setIf($('timer-notify'), !still && v.notify === 'ng' ? `終わっても通知が届きません（${v.notifyError || '理由不明'}）` : '');
    $('timer-stop').hidden = !still;
    setIf($('timer-pause-text'), v.main || (still ? '再開' : '一時停止'));
    $('timer-pause-icon').setAttribute('d', still ? ICON.play : ICON.pause);
    $('timer-pause').classList.toggle('primary', still);
    $('timer-pause').classList.toggle('quiet', !still);
    if (v.say.length > 1) say.fixed(...v.say); else say(v.say[0]);
  }
  function runView(r, now) {
    const ms = leftOf(r, now);
    return {
      name: r.name, state: paused(r) ? 'paused' : 'running', ms, ratio: ms / (r.minutes * MIN_MS), endAt: r.endAt, notify: r.notify, notifyError: r.notifyError,
      say: [paused(r) ? 'timer_status.paused' : r.kind === 'break' ? 'timer_status.break' : 'timer_status.running'],
    };
  }
  function render(now = Date.now()) {
    const state = load();
    settle(state, now);
    const run = Pomodoro.view(now) || (state.running ? runView(state.running, now) : null);
    const mode = run ? 'running' : state.done ? 'done' : 'idle';
    $('timer-idle').hidden = mode !== 'idle';
    $('timer-running').hidden = mode !== 'running';
    $('timer-done').hidden = mode !== 'done';
    for (const id of ['timer-say', 'timer-say-room']) $(id).hidden = mode === 'done'; // 一言は 1 画面に 1 つ（C10-02）
    $('timer-say-room').classList.toggle('is-running', mode === 'running'); // 文の行数が変わっても、輪とボタンを動かさない（D-271）
    if (mode === 'idle') {
      say('timer_status.idle');
      const key = JSON.stringify(state.list);
      if (key !== listKey) { // 一覧が変わったときだけ作り直す
        listKey = key;
        $('timer-list').replaceChildren(...state.list.map(row));
        $('timer-empty').hidden = state.list.length > 0;
      }
      renderTasksEntry(now);
    } else if (mode === 'running') {
      drawRun(run);
    } else {
      const d = state.done;
      setIf($('timer-done-title'), d.name);
      setIf($('timer-done-at'), hm(new Date(d.endAt)));
      if ($('timer-done-line').textContent !== (d.text || FALLBACK_LINE)) putLine($('timer-done-line'), d.text || FALLBACK_LINE);
    }

    // 時間が進んでいる間だけ、残り時間を書き換える
    const tick = Boolean(run) && run.state === 'running';
    if (tick && ticker === null) ticker = setInterval(() => render(), 250);
    if (!tick && ticker !== null) { clearInterval(ticker); ticker = null; }
  }

  const toast = makeToast($('timer-toast')); // 取り消し（5秒）と、保存の失敗の知らせ

  // ---------- 新しいタイマー・編集（D-206）。下から出る画面1つ ----------
  // 新しいとき：「「登録したタイマー」に入れる」がオンなら一覧に足し、オフなら足さずにその場で始める。編集のとき：名前・時間を直す／削除する
  const sheet = $('timer-sheet');
  let editing = null; // 編集しているテンプレートの id（新しく作るときは null）
  let keep = true;
  function setKeep(on) {
    keep = on;
    $('timer-keep').setAttribute('aria-checked', String(on));
    $('timer-keep').textContent = on ? 'オン' : 'オフ';
    $('timer-keep-hint').textContent = on ? '一覧に入り、次からは押すだけで始められます' : '一覧には入れず、今回だけ使います';
    $('timer-name-aside').hidden = on; // 今回だけなら名前はなくてもいい
    $('timer-new-save').textContent = on ? '保存' : '開始';
  }
  function openForm(id = null) {
    const t = id === null ? null : load().list.find((x) => x.id === id);
    if (id !== null && !t) return;
    Sound.play('open'); // 画面・欄を開ける（D-145）
    editing = t ? t.id : null;
    setKeep(true);
    $('timer-form-title').textContent = t ? 'タイマーを編集' : '新しいタイマー';
    $('timer-keep-row').hidden = Boolean(t);
    $('timer-delete').hidden = !t;
    $('timer-new-name').value = t ? t.name : '';
    $('timer-new-min').value = t ? String(t.minutes) : '';
    // 初めから入っているタイマーの時間を変えてあるときだけ、初めの時間に戻すボタンを出す（D-044）
    const first = t && firstOf(t);
    const changed = Boolean(first) && first.minutes !== t.minutes;
    $('timer-new-reset').hidden = !changed;
    if (changed) $('timer-new-reset').textContent = `最初の時間（${first.minutes}分）に戻す`;
    $('timer-form-status').textContent = '';
    sheet.showModal();
    sheet.scrollTop = 0;
    (t ? $('timer-form-title') : $('timer-new-name')).focus(); // 編集は、直す・消すのどちらもあるのでキーボードを出さない
  }
  function closeForm() { if (sheet.open) sheet.close(); }
  // 一覧を書き換えて閉じる。保存できなければ、入力を残したまま知らせる
  function saveList(change, sound) {
    const state = load();
    change(state.list);
    if (!Store.write(KEY, state)) { $('timer-form-status').textContent = SAVE_FAILED; Sound.play('open'); return; }
    Sound.play(sound);
    closeForm();
    render();
  }
  $('timer-new-open').addEventListener('click', () => openForm());
  $('timer-new-cancel').addEventListener('click', closeForm);
  sheet.addEventListener('click', (e) => { if (e.target === e.currentTarget) { Sound.play('close'); closeForm(); } }); // 枠の外を押すと「やめる」と同じ
  $('timer-keep').addEventListener('click', () => setKeep(!keep));
  $('timer-new-reset').addEventListener('click', () => {
    saveList((list) => { const t = list.find((x) => x.id === editing); if (t && firstOf(t)) t.minutes = firstOf(t).minutes; }, 'open'); // 時間を変えた（D-143）
  });
  $('timer-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const name = $('timer-new-name').value.trim().slice(0, NAME_MAX);
    const minutes = parseMinutes($('timer-new-min').value);
    if (keep && !name) { $('timer-form-status').textContent = '名前を入力してください'; return; }
    if (minutes === null) { $('timer-form-status').textContent = `時間は1〜${MAX_MINUTES}分で入力してください`; return; }
    if (editing !== null) saveList((list) => { const t = list.find((x) => x.id === editing); if (t) Object.assign(t, { name, minutes }); }, 'open'); // 時間を変えた＝開ける（D-143）
    else if (keep) saveList((list) => list.push({ id: newId(), name, minutes }), 'decide'); // 作った＝決定（D-146）
    else { closeForm(); start(name || `${minutes}分`, minutes, kindOf(name)); }
  });
  $('timer-delete').addEventListener('click', async () => {
    const id = editing;
    const target = load().list.find((t) => t.id === id);
    if (!target || !(await confirmDialog(`「${target.name}」を削除しますか？`))) return;
    const state = load();
    const index = state.list.findIndex((t) => t.id === id);
    if (index < 0) return;
    const [removed] = state.list.splice(index, 1);
    closeForm();
    if (!save(state)) return;
    render();
    Sound.play('open'); // 削除（R8）
    toast.show(`「${removed.name}」を削除しました`, () => {
      const now = load();
      now.list.splice(Math.min(index, now.list.length), 0, removed);
      save(now);
      render();
    });
  });

  $('timer-pause').addEventListener('click', () => (Pomodoro.active() ? Pomodoro.main() : paused(load().running) ? resume() : pause()));
  $('timer-stop').addEventListener('click', () => {
    if (performance.now() - stillSince < GUARD_MS) return;
    if (Pomodoro.active()) Pomodoro.quit(); else quit();
  });
  $('timer-close').addEventListener('click', closeDone);

  // ---------- 今日のタスクから選ぶ（D-217） ----------
  // 待機の画面には入口の1行だけ（件数つき）。見込み時間を入れた今日のタスクがなければ、行ごと出さない
  const picker = $('timer-tasks');
  function todayTasks(now) { return typeof Tasks === 'undefined' ? [] : Tasks.timedToday(new Date(now)); } // tasks.js より先に動いても止めない
  function renderTasksEntry(now) {
    const n = todayTasks(now).length;
    $('timer-tasks-open').hidden = n === 0;
    setIf($('timer-tasks-count'), `${n}件`);
  }
  $('timer-tasks-open').addEventListener('click', () => {
    const tasks = todayTasks(Date.now());
    if (!tasks.length) { render(); return; }
    Sound.play('open'); // 画面・欄を開ける（D-145）
    $('timer-tasks-list').replaceChildren(...tasks.map((t) => rowBox(t.id, startButton(t.title, t.estimate, () => { picker.close(); startFor(t.title, t.id, t.estimate); }))));
    picker.showModal();
    picker.scrollTop = 0;
  });
  $('timer-tasks-close').addEventListener('click', () => picker.close());
  picker.addEventListener('click', (e) => { if (e.target === e.currentTarget) { Sound.play('close'); picker.close(); } }); // 枠の外を押すと「閉じる」と同じ

  onShow('timer', () => render());
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') retryCancel(); });
  // セリフ集を読み終える前に終わっていても表示は出す。予約の途中で閉じられていたら予約し直す
  const first = load();
  if (moving(first.running) && first.running.notify === 'pending' && Date.now() < first.running.endAt) reserve(first.running);
  render();
  retryCancel(); // 前回届かなかった取り消しをやり直す
  dialogueReady.then(() => { render(); Pomodoro.sync(); }); // ポモドーロの一言と通知の本文は、セリフ集を読んでから

  return { load, rows, parseMinutes, clockText, render, startFor, workMinutes, runningName, actualFor, logLoad, say, toast };
})();
