// 初期設定（D-225）。ホーム画面のアプリをはじめて開いたときに、1画面に1つずつ聞く。
//   話し方 → 招待コード → 声掛けの量 → 起床と就寝 → 日中 → 食事（「ひかえめ」は食事を聞かない） → 曜日で時刻が変わる日があるか
//   「変わる日がある」なら、もう1画面だけ、休日の時刻か新しい型（名前・曜日・時刻）を直す（D-251・D-252）
// 招待コードは2つめの画面で登録まで済ませ、最後の画面で通知の許可を聞く。許可しなくてもホームに進む。
// 話し方は選んだときに、ほかは最後にまとめて保存する。キィニチの文はセリフ集の setup（1つめの画面だけ first_launch の1つめの文）。
// app.js（enablePush・renderPush・renderCalls・applyTone・showIdle）の後に読み込む。
const Setup = (() => {
  const $ = (id) => document.getElementById(id);
  const HOUR = 60;
  const WAIT_PUSH_MS = 8000; // 通知の登録を待つ長さ。これより長ければ先にホームへ進む（登録は checkPush がやり直す）
  // 声が掛かるもの（1日の順）と、量ごとに光るもの。中身は CALL_LEVELS（util.js）から決める
  const LAMPS = [['wake', '起床'], ['breakfast', '朝食'], ['work_start', '始業'], ['lunch', '昼食'], ['work_end', '終業'], ['dinner', '夕食'], ['bath', '入浴'], ['sleep', '就寝']];
  const asksTimes = Store.read(DB.routine) === null; // 毎日の時刻を保存済みの端末には聞かない（上書きしない）
  const asksCode = !Settings.ready();
  const s = {
    page: 'tone',
    level: (!asksTimes && Prefs.callLevel()) || 'normal',
    daytime: DAYTIME.kind,
    times: Routine.pointsOf(Routine.defaults().weekday),
    breakfastSet: false, // 朝食を自分で動かしたか。動かすまでは起床の30分後についてくる
    vary: false,         // 曜日で時刻が変わる日があるか（D-251）
    kind: 'holiday',     // 変わる日の画面で直しているもの：'holiday'（休日の時刻）か 'type'（新しい型）
    diff: { holiday: {}, type: {} }, // 先に入れた時刻と違う所だけ { 項目: 'HH:MM' }
    open: 'wake',        // −と＋が出ている行（1つだけ。D-252）
    name: '', days: [],  // 新しい型の名前と曜日（曜日は決めなくてもよい）
  };
  const high = () => s.level === 'high';
  const flow = () => ['tone', ...(asksCode ? ['code'] : []), 'level', ...(asksTimes ? ['sleep', 'day', ...(s.level === 'low' ? [] : ['meal']), 'vary', ...(s.vary ? ['types'] : [])] : [])];
  const isLast = () => flow().indexOf(s.page) === flow().length - 1;
  const calls = (id) => CALL_LEVELS[s.level][id] !== 'off' && (s.daytime !== 'none' || !id.startsWith('work_'));

  // ---------- 曜日で時刻が変わる日（D-251） ----------
  // 直した所だけを上に重ねた時刻。朝食は、どこでも自分で決めていなければ、起床の30分後についてくる
  function timesOf(kind) {
    const d = s.diff[kind], t = { ...s.times, ...d };
    if (d.wake && !d.breakfast && !s.breakfastSet) t.breakfast = clockHm(clockMin(d.wake) + 30);
    return t;
  }
  // 出す項目：先の画面で聞いたものと、新しい型なら始業・終業（休日は仕事なし）
  const asksDiff = (id) => (id.startsWith('work_') ? s.kind === 'type' && s.daytime !== 'none' : id === 'bath' ? high() : id === 'wake' || id === 'sleep' || s.level !== 'low');
  function drawDiff() {
    const t = timesOf(s.kind);
    if (!asksDiff(s.open)) s.open = 'wake'; // 開いていた行が、この区分では出ない
    for (const li of document.querySelectorAll('#onboard-setup [data-diff]')) {
      const id = li.dataset.diff;
      const same = t[id] === s.times[id], open = id === s.open;
      li.hidden = !asksDiff(id);
      li.classList.toggle('same', same);
      const row = li.querySelector('.diff-row');
      row.hidden = open;
      li.querySelector('.diff-edit').hidden = !open;
      row.setAttribute('aria-label', `${li.dataset.label} ${clock(t[id])}${same ? '' : `（平日は${clock(s.times[id])}）`}。直す`);
      row.querySelector('small').textContent = same ? '' : `平日 ${clock(s.times[id])}`;
      row.querySelector('.diff-time').textContent = clock(t[id]);
      li.querySelector('.setup-time span').textContent = clock(t[id]);
      const input = li.querySelector('input');
      if (input !== document.activeElement) input.value = t[id];
    }
  }
  function drawTypes() {
    press('#setup-vary', 'vary', s.vary ? 'yes' : 'no');
    press('#setup-kind', 'kind', s.kind);
    $('setup-type').hidden = s.kind !== 'type';
    for (const b of $('setup-type-days').children) b.setAttribute('aria-pressed', String(s.days.includes(Number(b.dataset.day))));
    drawDiff();
  }
  function setDiff(id, hhmm) {
    if (hhmm === s.times[id]) delete s.diff[s.kind][id]; else s.diff[s.kind][id] = hhmm;
    say('次に出る確認で「許可」を押してください'); // 直したら、前の「〜にしてください」を消す
    drawDiff();
  }
  // 1つの時刻＝1行。閉じているときは行全体がボタン（名前・平日の時刻・時刻）、押すと前の画面と同じ − 時刻 ＋ になる
  const DIFF_KIND = { wake: 'sleep', sleep: 'sleep', work_start: 'work', work_end: 'work', bath: 'bath' }; // 毎日の時刻と同じ色
  function diffRow(li) {
    const id = li.dataset.diff, label = li.textContent, now = () => timesOf(s.kind)[id];
    li.dataset.label = label;
    const el = (tag, cls, ...inside) => { const e = document.createElement(tag); e.className = cls; e.append(...inside); return e; };
    const mark = () => { const m = el('span', 'band-color'); m.style.setProperty('background', `var(--ring-${RingColors.of(DIFF_KIND[id] || 'meal')})`); return m; };
    const row = el('button', 'diff-row', mark(), el('b', '', label), el('small', ''), el('span', 'diff-time'));
    row.type = 'button';
    const less = moveButton(label, -HOUR, now, (v) => setDiff(id, v));
    row.addEventListener('click', () => { Sound.play('select'); s.open = id; drawDiff(); less.focus({ preventScroll: true }); });
    li.replaceChildren(row, el('div', 'diff-edit', mark(), el('b', '', label), less, timeBox(label, (v) => setDiff(id, v), now), moveButton(label, HOUR, now, (v) => setDiff(id, v))));
  }
  // 型の名前が決まっているか。だめなら理由。曜日は決めなくてもよい（予定の「月」で日ごとに選ぶ。D-252）
  const badType = () => Routine.badTypeName(Routine.defaults(), s.name);
  // 変わる日の画面で、進めない理由。名前は、新しい型を開いているときだけ確かめる。時刻がおかしければ、その時刻のある方を開く
  function badTypes() {
    if (s.kind === 'type' && badType()) return badType();
    for (const kind of badType() ? ['holiday'] : [s.kind, s.kind === 'type' ? 'holiday' : 'type']) {
      const bad = badSleep(timesOf(kind));
      if (bad) { s.kind = kind; draw(); return bad; }
    }
    return '';
  }
  // 毎日の時刻に、休日の違う所と新しい型を足す
  function withTypes(r) {
    if (!s.vary) return r;
    const patternOf = ({ wake, sleep, ...rest }) => Routine.defaults(wake, sleep, s.daytime, rest).weekday;
    r.holiday = { ...patternOf(timesOf('holiday')), work: null };
    if (!badType()) Routine.addType(r, s.name, s.days, patternOf(timesOf('type')));
    return r;
  }

  // ---------- 表示 ----------
  function lineKey() {
    if (s.page === 'tone') return 'first_launch.default';
    if (high() && s.page === 'day') return 'setup.day_time';
    if (high() && s.page === 'meal') return 'setup.meal_bath';
    return 'setup.' + s.page;
  }
  function drawLine() {
    const lines = candidates(lineKey());
    putLine($('setup-line'), lines ? kinichOnly(lines[0]) : '');
  }
  function levelNote() {
    if (!high()) return callLevelText(s.level);
    return `「ふつう」に加えて、${s.daytime === 'none' ? '' : '始業・終業・'}入浴も時刻になったら声をかけます。`;
  }
  const press = (box, name, value) => { for (const b of document.querySelectorAll(`${box} [data-${name}]`)) b.setAttribute('aria-pressed', String(b.dataset[name] === value)); };
  const clock = (hhmm) => hhmm.replace(/^0/, '');
  function drawTimes() {
    for (const li of document.querySelectorAll('#onboard-setup [data-time]')) {
      const t = s.times[li.dataset.time];
      li.querySelector('.setup-time span').textContent = clock(t);
      const input = li.querySelector('input');
      if (input !== document.activeElement) input.value = t; // 開いている時刻のホイールを閉じない
    }
  }
  function draw() {
    const pages = flow();
    $('onboard-setup').dataset.page = s.page;
    for (const el of document.querySelectorAll('#onboard-setup [data-setup]')) el.hidden = el.dataset.setup !== s.page;
    $('setup-say').classList.toggle('dialogue-mini', s.page !== 'tone');
    $('setup-back').hidden = s.page === pages[0];
    $('setup-steps').setAttribute('aria-label', `${pages.length}画面のうち${pages.indexOf(s.page) + 1}つめ`);
    $('setup-steps').replaceChildren(...pages.map((_, i) => { const m = document.createElement('i'); m.classList.toggle('on', i <= pages.indexOf(s.page)); return m; }));
    press('#setup-tone', 'tone', currentTone());
    press('#setup-level', 'level', s.level);
    press('#setup-daytime', 'daytime', s.daytime);
    $('setup-lamps').replaceChildren(...LAMPS.map(([id, label]) => { const li = document.createElement('li'); li.dataset.id = id; li.textContent = label; li.classList.toggle('on', calls(id)); return li; }));
    putLine($('setup-level-note'), levelNote());
    $('setup-work').hidden = !(high() && s.daytime !== 'none');
    for (const li of document.querySelectorAll('#onboard-setup [data-time="bath"]')) li.hidden = !high();
    $('setup-invite').readOnly = Settings.ready(); // 登録が済んだあとに戻ってきたとき
    drawTimes();
    drawTypes();
    drawLine();
    $('setup-start').textContent = isLast() ? '通知をオンにして始める' : '次へ';
    say(isLast() ? '次に出る確認で「許可」を押してください' : '');
  }
  function say(text, bad = false) {
    $('setup-status').textContent = text;
    $('setup-status').className = bad ? 'status ng' : 'status';
  }
  function fail(text) { Sound.play('open'); say(text, true); }
  function busy(on) { $('setup-start').disabled = $('setup-back').disabled = on; }
  function go(step) {
    const pages = flow();
    s.page = pages[pages.indexOf(s.page) + step];
    draw();
    window.scrollTo(0, 0);
  }

  // ---------- 時刻 ----------
  function setTime(id, hhmm) {
    s.times[id] = hhmm;
    if (id === 'breakfast') s.breakfastSet = true;
    if (id === 'wake' && !s.breakfastSet) s.times.breakfast = clockHm(clockMin(hhmm) + 30);
    if (s.page === 'sleep') say(''); // 直したら、前の「〜にしてください」を消す
    drawTimes();
  }
  function timeRow(li) {
    const { time: id, label } = li.dataset, now = () => s.times[id], set = (v) => setTime(id, v);
    const name = document.createElement('b');
    name.textContent = label;
    li.append(name, moveButton(label, -HOUR, now, set), timeBox(label, set, now), moveButton(label, HOUR, now, set));
  }
  // 時刻の左右の − と ＋（1時間ずつ）
  function moveButton(label, min, now, set) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'cut-btn quiet chip';
    b.textContent = min < 0 ? '−' : '＋';
    b.setAttribute('aria-label', `${label}を1時間${min < 0 ? '早く' : '遅く'}`);
    b.addEventListener('click', () => {
      if (document.activeElement && document.activeElement !== b) document.activeElement.blur();
      Sound.play('select');
      set(clockHm(clockMin(now()) + min));
    });
    return b;
  }
  // 数字を大きく出し、その上に透明な時刻の欄を重ねる（押すと時刻のホイールが開く）
  function timeBox(label, set, now) {
    const box = document.createElement('label');
    box.className = 'setup-time';
    const input = document.createElement('input');
    input.type = 'time';
    input.setAttribute('aria-label', `${label}の時刻`);
    input.addEventListener('input', () => { if (HHMM.test(input.value)) set(input.value); });
    input.addEventListener('blur', () => { input.value = now(); }); // 空にしたら、元の時刻に戻す
    box.append(document.createElement('span'), input);
    return box;
  }
  // 就寝から起床までの長さを確かめる。だめなら理由を返す
  function badSleep(t = s.times) {
    const [lo, hi] = BAND_RANGE.sleep;
    const len = ((clockMin(t.wake) - clockMin(t.sleep)) % 1440 + 1440) % 1440;
    return len < lo || len > hi ? `就寝から起床までは、${lo / 60}〜${hi / 60}時間にしてください` : '';
  }

  // ---------- 進む ----------
  // 招待コード（管理者は管理者用の鍵。D-173）を確かめて、この端末を登録する
  function register() {
    const invite = $('setup-invite').value.trim();
    if (!invite) { fail('招待コードを入力してください'); return; }
    busy(true);
    say('確認しています…');
    Settings.register(invite)
      .then(() => { Sound.play('open'); go(1); })
      .catch((e) => fail(e.status ? e.message : '通信できませんでした。電波の届く所で、もう一度押してください'))
      .finally(() => busy(false));
  }
  function save() {
    if (asksTimes) {
      const { wake, sleep, ...rest } = s.times;
      if (!Prefs.set('daytime', s.daytime) || !Routine.save(withTypes(Routine.defaults(wake, sleep, s.daytime, rest)))) return false;
    }
    if (!Prefs.setCallLevel(s.level)) return false;
    return Store.write(DB.scenes, { ...Store.read(DB.scenes, {}), setup: todayKey() }); // この日は、記録の返事で早い・遅いに触れない（app.js の recordTrigger）
  }
  async function finish() {
    if (!save()) { fail(SAVE_FAILED); return; }
    busy(true);
    say('設定しています…');
    // iPhone の確認は、押した直後でないと出せない。断っても、対応していなくても、ホームに進む
    const asked = 'Notification' in window ? Notification.requestPermission() : null;
    let on = false;
    try {
      await asked;
      if (pushAllowed()) await Promise.race([enablePush().then(() => { on = true; }), new Promise((r) => setTimeout(r, WAIT_PUSH_MS))]);
    } catch (_) { /* 通知だけ使えない。設定の「通知を有効にする」でやり直せる */ }
    Sound.play('decide');
    try { localStorage.setItem(SETUP_DONE_KEY, '1'); } catch (_) {}
    Guide.enroll(); // これから使い始める人にだけ出す案内（D-269）
    if (s.daytime !== DAYTIME.kind) { location.reload(); return; } // 日中の過ごし方の名前・記録を読み直す（D-187）
    document.body.dataset.state = 'ready';
    window.scrollTo(0, 0);
    if (on) setText('push-status', '有効（送信サーバーに登録済み）', 'ok');
    renderPush();
    renderCalls();
    window.dispatchEvent(new Event('routinechange'));
    Settings.announce(); // 声掛けの予約を入れる
    resetHomeLine();
    showIdle(); // ホームに着いたときの一言（setup.done。touch.js の Scenes）
  }
  function next() {
    if (s.page === 'code' && !Settings.ready()) { register(); return; }
    const bad = s.page === 'sleep' ? badSleep() : s.page === 'types' ? badTypes() : '';
    if (bad) { fail(bad); return; }
    if (isLast()) { finish(); return; }
    Sound.play('open');
    go(1);
  }

  if (document.body.dataset.state === 'setup') {
    for (const li of document.querySelectorAll('#onboard-setup [data-time]')) timeRow(li);
    const pick = (box, name, set) => { for (const b of document.querySelectorAll(`${box} [data-${name}]`)) b.addEventListener('click', () => { Sound.play('select'); set(b.dataset[name]); draw(); }); };
    pick('#setup-tone', 'tone', (v) => { Prefs.set('tone', v); applyTone(); window.dispatchEvent(new Event('tonechange')); });
    pick('#setup-level', 'level', (v) => { s.level = v; });
    pick('#setup-daytime', 'daytime', (v) => {
      if (v === s.daytime) return;
      s.daytime = v;
      const { work_start, work_end } = Routine.pointsOf(Routine.defaults(s.times.wake, s.times.sleep, v).weekday);
      Object.assign(s.times, { work_start, work_end });
    });
    for (const li of document.querySelectorAll('#onboard-setup [data-diff]')) diffRow(li);
    pick('#setup-vary', 'vary', (v) => { s.vary = v === 'yes'; });
    pick('#setup-kind', 'kind', (v) => { s.kind = v; });
    $('setup-type-days').append(...WEEK_LABELS.map((w, n) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'cut-btn quiet chip';
      b.dataset.day = n;
      b.textContent = w;
      b.setAttribute('aria-label', `${w}曜日`);
      return b;
    }));
    pick('#setup-type-days', 'day', (v) => { const n = Number(v); s.days = s.days.includes(n) ? s.days.filter((k) => k !== n) : [...s.days, n]; });
    $('setup-type-name').addEventListener('input', () => { s.name = $('setup-type-name').value; });
    $('setup-start').addEventListener('click', next);
    $('setup-back').addEventListener('click', () => { Sound.play('close'); go(-1); });
    $('setup-invite').addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.isComposing && !$('setup-start').disabled) next(); });
    draw();
    dialogueReady.then(drawLine);
  }
  return { state: s, flow };
})();
