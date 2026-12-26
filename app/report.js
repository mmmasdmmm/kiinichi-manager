// 日報画面（D-026 ②, D-027）。1日1件、「調子（3段階）・記録・知っておいてほしいこと・明日へのメモ」（欄は D-149・D-240。どれも任意）。
// 「知っておいてほしいこと」（know）は、その週の週報で必ず読む欄（weekly.js）。週報を使わない端末には出さない（読まれないため）。
// 完了して「日報に入れる」にしたタスクの名前は、本人が書いた文と分けて tasks に持つ（D-149。今までは「できたこと」に「・名前」を足していた）。
// 前の版の「やり残したこと」（left）と「気になったこと」（concern）は古い名前のまま残し、これまでの日報に出す（W-7・D-240）。
// 日付の区切りは朝4時（4時より前に書いた日報は前日の分。D-027, D-034）。
// 書きかけは入力のたびに端末に保存し、開き直したら戻す（D-033）。
// 保存は localStorage の db.reports（D-043。形は docs/data_schema.md）。util.js（日付・保存）、dialogue.js（セリフ）、ui.js を使う。

const Report = (() => {
  const KEY = DB.reports;
  const DRAFT_KEY = DB.reportDraft; // { date, mood, log, know, memo } … 保存前の書きかけ（1件だけ）
  const FIELDS = [['log', 'report-log'], ['know', 'report-know'], ['memo', 'report-memo']]; // 自由に書く欄
  const OLD = ['left', 'concern']; // 前の版の欄。書きかけに残っていたら、消さずに日報へ移す
  const HISTORY_STEP = 7; // 「これまでの日報」は7日分ずつ出す（D-031）。データは消さない
  const MOODS = { good: '元気', normal: 'ふつう', tired: '疲れた' };
  const $ = (id) => document.getElementById(id);

  function load() {
    const r = Store.read(KEY, {});
    return r && typeof r === 'object' && !Array.isArray(r) ? r : {};
  }
  function save(all) { return Store.write(KEY, all); }
  const reportDate = todayKey; // 日報の日付（4時より前は前日）
  function dateLabel(key) { return labelLong(parseDay(key)); }
  const tasksOf = (e) => (e && Array.isArray(e.tasks) ? e.tasks.filter((x) => typeof x === 'string' && x) : []);
  function hasContent(e) { return Boolean(e && (e.mood || e.log || e.know || e.concern || e.memo || e.left || tasksOf(e).length)); }

  // ---------- 書きかけ（D-033） ----------
  function loadDraft() {
    const d = Store.read(DRAFT_KEY);
    return d && typeof d === 'object' && typeof d.date === 'string' ? d : null;
  }
  function formEntry() {
    const e = { mood };
    for (const [k, id] of FIELDS) e[k] = $(id).value.trim();
    return e;
  }
  // 入力のたびに呼ぶ。iPhone は裏に回したアプリをよく終了させるので、保存ボタンを押す前の文も残す
  function saveDraft() {
    if (!shownDate) return;
    const d = { date: shownDate, mood };
    for (const [k, id] of FIELDS) d[k] = $(id).value;
    Store.write(DRAFT_KEY, d);
  }
  // 日付が変わったあとに前の日の書きかけが残っていたら、その日の日報として保存する（消さない）
  function keepOldDraft(today) {
    const d = loadDraft();
    if (!d || d.date === today) return;
    const entry = { mood: d.mood || null };
    for (const [k] of FIELDS) entry[k] = String(d[k] || '').trim();
    for (const k of OLD) if (d[k]) entry[k] = String(d[k]).trim();
    if (hasContent(entry)) {
      const all = load();
      all[d.date] = { ...(all[d.date] || {}), ...entry, savedAt: Date.now() }; // 完了したタスク（tasks）は残す
      if (!save(all)) return; // 保存できなければ書きかけを残す
    }
    Store.remove(DRAFT_KEY);
  }

  // ---------- 今日の日報のフォーム ----------
  let mood = null;
  function setMood(value) {
    mood = value;
    for (const b of document.querySelectorAll('#report-form .mood')) b.setAttribute('aria-pressed', String(b.dataset.mood === value));
  }
  // 記入完了（D-228）：この画面で、調子・記録・知っておいてほしいこと・明日へのメモのどれかを入れて「保存する」「更新する」を押した日。
  // 仕事終わりに答えた調子や、完了したタスクが入っただけの日は、日報があっても（savedAt があっても）まだ記入完了ではない
  const isFiled = (r) => Boolean(r && r.formAt);
  // 画面を開いたときの一言（Q-A）：今日の分がまだ／記入完了。保存した直後は、返事（report_saved.*）だけを出す（C10-02）
  const say = makeSay($('report-say-line'));
  function renderSay() {
    const replying = !$('report-reply').hidden;
    $('report-say').hidden = replying;
    if (!replying) say(isFiled(load()[shownDate]) ? 'report_status.saved' : 'report_status.not_yet');
  }

  let shownDate = null;
  function fillForm(now = new Date()) {
    const key = reportDate(now);
    if (key === shownDate) return; // 書きかけを消さないよう、日付が変わったときだけ入れ直す
    keepOldDraft(key);
    shownDate = key;
    const saved = load()[key] || {};
    const draft = loadDraft();
    const r = draft || saved; // 書きかけがあれば、そちらを出す
    $('report-date').textContent = dateLabel(key);
    setMood(r.mood || null);
    for (const [k, id] of FIELDS) $(id).value = r[k] || '';
    renderTasks(saved);
    $('report-status').textContent = draft ? '書きかけを戻しました（まだ保存していません）' : isFiled(saved) ? `保存済み（${hm(new Date(saved.savedAt))}）` : '';
    $('report-status').className = 'status';
    $('report-save').textContent = saved.savedAt ? '更新する' : '保存する';
    $('report-reply').hidden = true;
  }

  // その日に完了して日報に入れたタスク（D-149）。フォームの「記録」の下に小さく出す
  function renderTasks(r) {
    const list = tasksOf(r);
    $('report-tasks').hidden = !list.length;
    $('report-tasks').textContent = list.length ? `完了したタスク：${list.join('、')}` : '';
  }

  // ---------- これまでの日報 ----------
  function item(key, r) {
    const li = document.createElement('li');
    const det = document.createElement('details');
    det.className = 'report-item';
    const sum = document.createElement('summary');
    const date = document.createElement('span');
    date.className = 'report-item-date';
    date.textContent = dateLabel(key);
    sum.append(date);
    if (r.mood && MOODS[r.mood]) {
      const m = document.createElement('span');
      m.className = 'report-item-mood';
      m.textContent = MOODS[r.mood];
      sum.append(m);
    }
    det.append(sum);
    const dl = document.createElement('dl');
    const rows = [['記録', r.log], ['完了したタスク', tasksOf(r).join('、')], ['知っておいてほしいこと', r.know], ['明日へのメモ', r.memo], ['気になったこと', r.concern], ['やり残したこと', r.left]];
    for (const [label, value] of rows) {
      if (!value) continue;
      const dt = document.createElement('dt'); dt.textContent = label;
      const dd = document.createElement('dd'); dd.textContent = value;
      dl.append(dt, dd);
    }
    det.append(dl);
    li.append(det);
    return li;
  }
  // 調子の 7 日（CR-G03）：今日（4時区切り）までの 7 日。書いていない日は枠だけ
  const WEEK = ['日', '月', '火', '水', '木', '金', '土'];
  function renderMoodWeek(all, now = new Date()) {
    const base = logicalDay(now);
    const cells = [];
    const spoken = [];
    for (let i = 6; i >= 0; i -= 1) {
      const d = addDays(base, -i);
      const key = dateStr(d);
      const m = all[key] && MOODS[all[key].mood] ? all[key].mood : null;
      const cell = document.createElement('span');
      cell.className = 'mood-day';
      if (m) cell.dataset.mood = m;
      const mark = document.createElement('i');
      const day = document.createElement('b');
      day.textContent = WEEK[d.getDay()];
      cell.append(mark, day);
      cells.push(cell);
      spoken.push(`${d.getMonth() + 1}/${d.getDate()} ${m ? MOODS[m] : '記録なし'}`);
    }
    $('mood-week').replaceChildren(...cells);
    $('mood-week').setAttribute('aria-label', `直近7日の調子：${spoken.join('、')}`);
  }
  let historyShown = HISTORY_STEP;
  function renderHistory(now = new Date()) {
    const all = load();
    const today = shownDate || reportDate(now); // 入力欄に出している日は一覧に出さない
    const every = Object.keys(all).filter((k) => k !== today && /^\d{4}-\d{2}-\d{2}$/.test(k)).sort().reverse();
    const keys = every.slice(0, historyShown);
    $('report-list').replaceChildren(...keys.map((k) => item(k, all[k])));
    renderMoodWeek(all, now);
    const rest = every.length - keys.length;
    $('report-more').hidden = rest === 0;
    $('report-more').textContent = `もっと見る（残り${rest}日分）`;
    const empty = keys.length === 0;
    $('report-history-empty').hidden = !empty;
    if (empty) {
      dialogueReady.then(() => {
        const picked = pickLine('screen_empty.reports');
        $('report-history-empty').textContent = picked ? `キィニチ「${picked.text}」` : 'まだありません';
      });
    }
  }

  // ---------- 保存 ----------
  $('report-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const now = new Date();
    const entry = formEntry();
    if (!hasContent(entry)) {
      $('report-status').textContent = '調子を選ぶか、どれか1つの欄に書いてください';
      $('report-status').className = 'status ng';
      return;
    }
    const key = shownDate || reportDate(now); // 画面に出している日付の日報として保存する（4時をまたいで開いていても食い違わない）
    const all = load();
    const draft = loadDraft();
    if (draft && draft.date === key) for (const k of OLD) if (draft[k] && !(all[key] && all[key][k])) entry[k] = String(draft[k]).trim(); // 前の版の書きかけ
    // 完了したタスク・前の版の「やり残したこと」は残す。formAt：画面から保存した時点（日曜はこれで週報をその週の分にする。W-1）
    all[key] = { ...(all[key] || {}), ...entry, savedAt: now.getTime(), formAt: now.getTime() };
    if (!save(all)) {
      $('report-status').textContent = '保存できませんでした。もう一度押してください';
      $('report-status').className = 'status ng';
      Sound.play('open');
      return;
    }
    Sound.play('decide'); // 初めての保存も更新も決定ボタン（D-146）
    window.dispatchEvent(new Event('reportsaved')); // ホームに戻ったときの一言（D-162。touch.js の Scenes）
    Store.remove(DRAFT_KEY);
    $('report-status').textContent = `保存済み（${hm(now)}）`;
    $('report-status').className = 'status ok';
    $('report-save').textContent = '更新する';
    if (parseDay(key).getDay() === 0 && typeof Weekly !== 'undefined') Weekly.render(now); // 日曜の日報を保存したら、その週の週報を作る（W-1）
    dialogueReady.then(() => {
      const picked = pickLine('report_saved.' + (entry.mood === 'good' || entry.mood === 'tired' ? entry.mood : 'normal'));
      if (!picked) return;
      putLine($('report-reply-line'), kinichOnly(picked.text)); // アハウの合いの手はホームだけ（D-085）
      $('report-reply').hidden = false;
      renderSay();
    });
  });
  for (const b of document.querySelectorAll('#report-form .mood')) {
    b.addEventListener('click', () => { setMood(mood === b.dataset.mood ? null : b.dataset.mood); saveDraft(); }); // もう一度押すと解除
  }
  for (const [, id] of FIELDS) $(id).addEventListener('input', saveDraft);

  $('report-more').addEventListener('click', () => { historyShown += HISTORY_STEP; renderHistory(); });

  // ---------- 完了したタスクを日報に入れる・外す（D-059・D-149。tasks.js から呼ぶ） ----------
  // 完了した日（朝4時区切り）の日報の tasks に名前を足す。日報がなければ作る（保存済みにする）。その日を開いていればフォームの下にも出す
  function changeTasks(at, fn) {
    const key = todayKey(at);
    const all = load();
    const r = all[key] || { mood: null, log: '', know: '', memo: '' };
    const next = fn(r);
    if (hasContent(next)) all[key] = { ...next, savedAt: r.savedAt || Date.now() };
    else delete all[key]; // タスクだけだった日報から、そのタスクを外したら空になった
    if (!save(all)) return false;
    if (shownDate === key) {
      renderTasks(all[key]);
      const d = loadDraft();
      if (all[key]) {
        $('report-save').textContent = '更新する';
        if (isFiled(all[key]) && (!d || d.date !== key)) { $('report-status').textContent = `保存済み（${hm(new Date(all[key].savedAt))}）`; $('report-status').className = 'status'; }
      }
    }
    renderHistory();
    return true;
  }
  // 仕事終わりに聞いた今日の調子を入れる（D-073。app.js から呼ぶ）。日報がなければ作る（「できたこと」と同じ）。日報で直せる
  function setMoodFor(value, at = new Date()) {
    const key = todayKey(at);
    const all = load();
    const r = all[key] || { mood: null, log: '', know: '', memo: '' };
    all[key] = { ...r, mood: value, savedAt: r.savedAt || Date.now() };
    if (!save(all)) return false;
    window.dispatchEvent(new Event('moodchange')); // ホームの表情（face.js）
    const d = loadDraft();
    if (d && d.date === key) Store.write(DRAFT_KEY, { ...d, mood: value });
    if (shownDate === key) {
      setMood(value);
      $('report-save').textContent = '更新する';
      if (isFiled(all[key]) && (!d || d.date !== key)) { $('report-status').textContent = `保存済み（${hm(new Date(all[key].savedAt))}）`; $('report-status').className = 'status'; }
    }
    renderHistory();
    return true;
  }
  function addDone(title, at = new Date()) {
    return changeTasks(at, (r) => ({ ...r, tasks: [...tasksOf(r), title] }));
  }
  // 外す。見つからなければ、前の版で「今日の記録」（もとの「できたこと」）に足した「・名前」の行を外す
  function removeDone(title, at = new Date()) {
    return changeTasks(at, (r) => {
      const list = tasksOf(r);
      const i = list.lastIndexOf(title);
      if (i >= 0) { list.splice(i, 1); return { ...r, tasks: list }; }
      const lines = String(r.log || '').split('\n');
      const j = lines.lastIndexOf(`・${title}`);
      if (j >= 0) lines.splice(j, 1);
      return { ...r, log: lines.join('\n') };
    });
  }

  // 週報を使わない端末（権限がない・「週報の作成」がオフ）では、読まれない欄を出さない。書いてあれば出す
  function renderKnow() {
    $('report-know-field').hidden = !((Prefs.get('weekly') && Settings.weekly() !== 'none') || $('report-know').value);
  }
  for (const name of ['pushserverchange', 'pushrolechange']) window.addEventListener(name, renderKnow);

  function render(now = new Date()) {
    fillForm(now);
    renderKnow();
    renderHistory(now);
    renderSay();
    if (typeof Weekly !== 'undefined') Weekly.render(now); // 週報（weekly.js。入口のチップと、まだなら作る）
  }
  onShow('report', () => render());
  render();

  return { load, reportDate, render, addDone, removeDone, setMoodFor };
})();
