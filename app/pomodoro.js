// ポモドーロ（D-207・D-208）：作業 → 休憩 をくり返し、決めた回数の作業が終わったら長い休憩。終わると次のまとまりに入る。
// 通常タイマー（timer.js）とは保存も設定も別。画面の輪・ボタンは timer.js の drawRun を一緒に使う（view() が中身を渡す）。
// 終わる時刻を保存し、残り時間も「今どの時間か」も時刻から数え直す。閉じている間に進んだ分は、次に開いたときにまとめて追いつく。
// 切り替わりの通知は、この先の分を先に予約しておき（自動で進むときは複数）、一時停止・終了のたびに差だけを予約・取り消しする。
// 保存は localStorage の db.pomodoro・db.pomoNotify（この端末だけ。形は docs/data_schema.md）。timer.js の前に読み込む。

const Pomodoro = (() => {
  const DEFAULTS = { work: 25, short: 5, long: 15, rounds: 4, autoBreak: true, autoWork: true }; // 自動で始めるは、はじめから両方オン（D-215）
  const NAME = { work: '作業', short: '休憩', long: '長い休憩' };
  const MIN_MS = 60000;
  const MAX_MINUTES = 180;
  const MAX_ROUNDS = 12;
  // 画面を見ないまま自動で進むのはここまで（作業8回ぶん）。その先は、次に開くまで待つ。通知を出し続けないように。送信サーバーの予約は1端末50件まで
  const MAX_AHEAD = 16;
  const FORGET_MS = 10 * 60000; // 送る時刻をこれだけ過ぎた予約は、もう届いたものとして忘れる
  const FALLBACK_LINE = '時間だ。';
  const $ = (id) => document.getElementById(id);
  const seen = () => document.visibilityState === 'visible';

  // ---------- 保存 ----------
  // { conf: { work, short, long（分）, rounds（回）, autoBreak, autoWork }, run: null | {
  //   phase: 'work' | 'short' | 'long', state: 'running' | 'paused' | 'ready'（次を始めるのを待っている）, minutes（この時間の長さ）,
  //   endAt（running）, left・pausedAt（paused）, done（このまとまりで終わった作業の数）, ended・endedAt（直前に終わった時間）,
  //   ahead（画面を見ないまま自動で進んだ数） } }
  const inRange = (n, max) => Number.isInteger(n) && n >= 1 && n <= max;
  function goodConf(c) {
    const out = { ...DEFAULTS };
    if (!c || typeof c !== 'object') return out;
    for (const k of ['work', 'short', 'long']) if (inRange(c[k], MAX_MINUTES)) out[k] = c[k];
    if (inRange(c.rounds, MAX_ROUNDS)) out.rounds = c.rounds;
    for (const k of ['autoBreak', 'autoWork']) if (typeof c[k] === 'boolean') out[k] = c[k];
    return out;
  }
  function goodRun(r) {
    if (!r || !NAME[r.phase] || !inRange(r.minutes, MAX_MINUTES) || !Number.isInteger(r.done) || r.done < 0) return null;
    const ok = r.state === 'running' ? Number.isFinite(r.endAt) : r.state === 'paused' ? Number.isFinite(r.left) : r.state === 'ready';
    return ok ? r : null;
  }
  function load() {
    const s = Store.read(DB.pomodoro) || {};
    return { conf: goodConf(s.conf), run: goodRun(s.run) };
  }
  const save = (state) => Store.write(DB.pomodoro, state);

  // ---------- 進み方（時刻と設定だけで決まる） ----------
  // 今の時間が終わったあとの形。作業は最後まで進んだときだけ数える（一時停止・途中の終了では数えない）
  function after(run, conf) {
    const work = run.phase === 'work';
    const done = work ? run.done + 1 : run.phase === 'long' ? 0 : run.done;
    const phase = !work ? 'work' : done >= conf.rounds ? 'long' : 'short';
    const next = { phase, state: 'ready', minutes: conf[phase], done, ended: run.phase, endedAt: run.endAt, ahead: 0 };
    const auto = (work ? conf.autoBreak : conf.autoWork) && run.ahead < MAX_AHEAD;
    return auto ? { ...next, state: 'running', endAt: run.endAt + next.minutes * MIN_MS, ahead: run.ahead + 1 } : next;
  }
  // この先の切り替わり [ { at, ended, next } ]。自分で始めるのを待つところまで
  function plan(run, conf) {
    const out = [];
    for (let r = run; r && r.state === 'running';) {
      const next = after(r, conf);
      out.push({ at: r.endAt, ended: r.phase, next });
      r = next;
    }
    return out;
  }
  // 時刻が来ていたら次へ進める（いくつ過ぎていても順に）。画面を見ているときに切り替わったら音を鳴らす
  function settle(now = Date.now()) {
    const state = load();
    let { run } = state;
    if (!run) return state;
    let ring = false;
    const worked = [];
    while (run.state === 'running' && now >= run.endAt) {
      if (seen() && now - run.endAt < 2000) ring = true;
      if (run.phase === 'work') worked.push(run.endAt);
      run = after(run, state.conf);
    }
    if (seen() && run.ahead) run = { ...run, ahead: 0 };
    if (run !== state.run) {
      state.run = run;
      if (save(state)) worked.forEach((at) => Stats.addTimer('pomo', at)); // 最後まで進んだ作業の回数（D-212）
      sync();
    }
    if (ring) Sound.play('alarm');
    return state;
  }

  // ---------- 開始・一時停止・再開・終了 ----------
  const leftOf = (run, now) => (run.state === 'ready' ? run.minutes * MIN_MS : run.state === 'paused' ? run.left : Math.max(0, run.endAt - now));
  const go = (run, now, ms) => {
    const { left, pausedAt, ...rest } = run;
    return { ...rest, state: 'running', endAt: now + ms, ahead: 0 };
  };
  function commit(state) {
    if (!save(state)) { Timer.toast.show(SAVE_FAILED); return false; }
    Sound.play('cursor'); // 開始・停止（R8）
    sync();
    Timer.render();
    return true;
  }
  function start() {
    const state = load();
    if (state.run || Timer.load().running) { Timer.render(); return; } // 動かせるのは、通常のタイマーと合わせて1つ
    const { work } = state.conf;
    state.run = go({ phase: 'work', minutes: work, done: 0, ended: null, endedAt: null }, Date.now(), work * MIN_MS);
    if (commit(state)) Timer.say.react('timer_start.default', { min: work });
  }
  // 大きいボタン：動いている → 一時停止、一時停止中 → 再開、待っている → 次を始める
  function main() {
    const now = Date.now();
    const was = (load().run || {}).state;
    const state = settle(now);
    const { run } = state;
    if (!run || run.state !== was) { Timer.render(); return; } // 押したときに、ちょうど切り替わっていた
    state.run = was === 'running' ? { ...run, state: 'paused', left: run.endAt - now, pausedAt: now } : go(run, now, leftOf(run, now));
    if (commit(state) && was === 'ready' && run.phase === 'work') Timer.say.react('timer_start.default', { min: run.minutes });
  }
  // 終了：今の作業は数えず、次は1回目から
  function quit() {
    const state = load();
    if (!state.run) return;
    state.run = null;
    commit(state);
  }
  // タスクから通常のタイマーを始めるとき：音と描き直しは、始める側に任せる
  function giveWay() {
    const state = load();
    if (!state.run) return;
    state.run = null;
    save(state);
    sync();
  }
  // ---------- 切り替わりの通知（D-015・D-171 ④） ----------
  // 終わったときのセリフ。通知の本文と画面の一言を同じ文にするため、時刻から決める
  function lineOf(ended, at) {
    const key = ended === 'work' ? 'timer_done.work' : 'timer_done.break';
    const lines = candidates(key);
    if (!lines) return { key, index: null, raw: FALLBACK_LINE };
    const index = parseInt(lineHash(String(at)), 36) % lines.length;
    return { key, index, raw: lines[index] };
  }
  function entryOf({ at, ended, next }) {
    const { key, index, raw } = lineOf(ended, at);
    const what = `${NAME[next.phase]} ${next.minutes}分`;
    const query = index === null ? '' : `&trigger=${key}&line=${index}&h=${lineHash(raw)}`;
    return {
      at, title: Notice.TITLE, body: `${kinichOnly(raw)}\n${next.state === 'running' ? `${what}を開始` : `次は${what}`}`, // 題名はどの通知も同じ（D-245）
      url: new URL('index.html?source=webpush' + query + '#timer', location.href).href,
    };
  }
  // db.pomoNotify = { キー: { at, ok } }。送る前に書いておき、届いたら ok にする（途中で閉じても、あとで取り消せるように）
  function reserved() { const s = Store.read(DB.pomoNotify, {}); return s && typeof s === 'object' && !Array.isArray(s) ? s : {}; }
  function mark(key, value) {
    const s = reserved();
    if (value) s[key] = value; else delete s[key];
    Store.write(DB.pomoNotify, s);
  }
  let notify = { state: 'pending', error: '' };
  function setNotify(state, error = '') {
    notify = { state, error };
    Timer.render();
  }
  let chain = Promise.resolve();
  function sync() { chain = chain.then(send).catch(() => {}); }
  async function send() {
    await dialogueReady; // 通知の本文にセリフ集を使う
    const { conf, run } = load();
    const now = Date.now();
    const want = Object.fromEntries(plan(run, conf).filter((p) => p.at > now).map((p) => [`pomo:${p.at.toString(36)}`, entryOf(p)]));
    const have = reserved();
    const add = Object.keys(want).filter((k) => !have[k] || !have[k].ok);
    const drop = Object.keys(have).filter((k) => !want[k]);
    if (Object.keys(want).length && !pushAllowed()) { setNotify('ng', PUSH_OFF); return; } // 通知を断った端末（D-225）
    if (!Object.keys(want).length && !drop.length) return;
    if (Object.keys(want).length) await Notice.put(want).catch(() => {}); // 本文と開く先は端末の控えにだけ置く
    if (add.length) setNotify('pending');
    let error = '';
    let lost = false;
    await Promise.all([
      ...add.map(async (key) => {
        const { at } = want[key];
        mark(key, { at, ok: false });
        try {
          const r = await Settings.api('/api/schedule', { method: 'POST', body: { ...Notice.wire(key, want[key], location.href), notBefore: true } }); // 終わる前には届けない
          mark(key, { at, ok: true });
          if (r.subscribed === false) lost = true;
        } catch (e) { error = e.message === 'Not found' ? '送信サーバーの更新が必要です' : e.message; } // 次に開いた・表示に戻ったときにやり直す
      }),
      ...drop.map(async (key) => {
        const { at } = have[key];
        if (at <= now - FORGET_MS) { mark(key, null); return; }
        if (at <= now && !seen()) return; // 閉じている間に終わった分は、そのまま届ける
        try {
          await Settings.api('/api/cancel', { method: 'POST', body: { key } });
          mark(key, null);
        } catch (_) { /* 届かなかったら控えを残し、次に開いた・表示に戻ったときにやり直す */ }
      }),
    ]);
    // 購読が切れていたら（予約はできても届かない）、登録し直す（D-033）
    if (lost && !(await repairPush())) error = '通知の登録が切れています。設定の「通知を有効にする」を押してください';
    setNotify(error ? 'ng' : 'ok', error);
  }

  // ---------- 表示 ----------
  // 長い休憩までの作業の回数だけ、印を並べる（済み・今・これから。D-208）
  function drawCycle(rounds, run) {
    const el = $('pomo-cycle');
    const now = run.phase === 'work' ? run.done : -1;
    const label = now < 0 ? `作業 ${rounds}回のうち${run.done}回が終了` : `作業 ${rounds}回のうち${run.done + 1}回目`;
    if (el.getAttribute('aria-label') === label) return;
    el.setAttribute('aria-label', label);
    el.replaceChildren(...Array.from({ length: rounds }, (_, i) => {
      const mark = document.createElement('i');
      mark.dataset.state = i < run.done ? 'done' : i === now ? 'now' : 'next';
      return mark;
    }));
  }
  // 画面の一言：次を待っている間は、通知と同じ「終わったときのセリフ」。休憩の間は、休憩のセリフ（D-208）
  function sayOf(run) {
    if (run.state === 'ready') return [`pomo:${run.endedAt}:${dialogue ? 1 : 0}`, kinichOnly(lineOf(run.ended, run.endedAt).raw)];
    return [run.state === 'paused' ? 'timer_status.paused' : run.phase === 'work' ? 'timer_status.running' : 'timer_status.break'];
  }
  // 動いている間の画面の中身（timer.js の drawRun に渡す。形はそちらの説明）。始めていなければ null
  function view(now) {
    const { conf, run } = settle(now);
    if (!run) { drawPanel(conf); return null; }
    drawCycle(conf.rounds, run);
    const ms = leftOf(run, now);
    return {
      pomo: true, phase: run.phase, name: NAME[run.phase], state: run.state, say: sayOf(run),
      ms, ratio: ms / (run.minutes * MIN_MS), endAt: run.endAt, notify: notify.state, notifyError: notify.error,
      main: run.state === 'ready' ? `${NAME[run.phase]}を始める` : null,
    };
  }
  // 待機の画面のポモドーロの面
  function drawPanel(conf) {
    const text = `作業 ${conf.work}分 ・ 休憩 ${conf.short}分`;
    if ($('pomo-sum').textContent === text) return;
    $('pomo-sum').textContent = text;
    $('pomo-start').setAttribute('aria-label', `ポモドーロを開始。作業 ${conf.work}分、休憩 ${conf.short}分`);
  }

  // ---------- 設定（下から出る画面。始める前だけ開ける） ----------
  const sheet = $('pomo-sheet');
  const FIELDS = [['work', '作業', MAX_MINUTES, '分'], ['short', '休憩', MAX_MINUTES, '分'], ['long', '長い休憩', MAX_MINUTES, '分'], ['rounds', '長い休憩までの作業', MAX_ROUNDS, '回']];
  const SWITCHES = [['autoBreak', 'pomo-auto-break'], ['autoWork', 'pomo-auto-work']];
  function setSwitch(id, on) {
    $(id).setAttribute('aria-checked', String(on));
    $(id).textContent = on ? 'オン' : 'オフ';
  }
  function openConf() {
    Sound.play('open'); // 画面・欄を開ける（D-145）
    const { conf } = load();
    for (const [k] of FIELDS) $('pomo-' + k).value = String(conf[k]);
    for (const [k, id] of SWITCHES) setSwitch(id, conf[k]);
    $('pomo-conf-status').textContent = '';
    sheet.showModal();
    sheet.scrollTop = 0;
    $('pomo-conf-title').focus(); // キーボードを出さない
  }
  const closeConf = () => { if (sheet.open) sheet.close(); };
  $('pomo-open').addEventListener('click', openConf);
  $('pomo-cancel').addEventListener('click', closeConf);
  sheet.addEventListener('click', (e) => { if (e.target === e.currentTarget) { Sound.play('close'); closeConf(); } }); // 枠の外を押すと「やめる」と同じ
  for (const [, id] of SWITCHES) $(id).addEventListener('click', () => setSwitch(id, $(id).getAttribute('aria-checked') !== 'true'));
  // − ＋：決まった刻みの次の値へ（25 → 30。23 → 25）
  sheet.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-step]');
    if (!btn) return;
    const input = btn.parentElement.querySelector('input');
    const step = Number(btn.dataset.step);
    const n = Number(input.value) || 0;
    const size = Math.abs(step);
    const next = step > 0 ? (Math.floor(n / size) + 1) * size : (Math.ceil(n / size) - 1) * size;
    input.value = String(Math.min(Number(input.max), Math.max(1, next)));
  });
  $('pomo-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const conf = {};
    for (const [k, label, max, unit] of FIELDS) {
      const n = Number(String($('pomo-' + k).value).trim());
      if (!inRange(n, max)) { $('pomo-conf-status').textContent = `${label}は1〜${max}${unit}で入力してください`; return; }
      conf[k] = n;
    }
    for (const [k, id] of SWITCHES) conf[k] = $(id).getAttribute('aria-checked') === 'true';
    if (!save({ ...load(), conf })) { $('pomo-conf-status').textContent = SAVE_FAILED; Sound.play('open'); return; }
    Sound.play('decide');
    closeConf();
    Timer.render();
  });

  $('pomo-start').addEventListener('click', start);
  document.addEventListener('visibilitychange', () => { if (seen()) sync(); }); // 届かなかった予約・取り消しをやり直す
  window.addEventListener('tonechange', () => sync()); // 通知の控えの文も、今の話し方に
  // 送信サーバーが変わったら（D-173）、新しい送信サーバーに予約し直す
  window.addEventListener('pushserverchange', () => { Store.write(DB.pomoNotify, {}); sync(); });

  return { view, main, quit, giveWay, sync, active: () => Boolean(load().run), load, after, plan };
})();
