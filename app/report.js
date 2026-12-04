// 日報画面（D-026 ②, D-027）。1日1件、「今日の調子（3段階）・できたこと・やり残したこと・明日いちばんにやること」。
// 日付の区切りは朝4時（4時より前に書いた日報は前日の分。D-027, D-034）。
// 書きかけは入力のたびに端末に保存し、開き直したら戻す（D-033）。
// 保存は localStorage の db.reports（D-043。形は docs/data_schema.md）。util.js（日付・保存）、dialogue.js（セリフ）、ui.js を使う。

const Report = (() => {
  const KEY = DB.reports;
  const DRAFT_KEY = DB.reportDraft; // { date, mood, done, left, tomorrow } … 保存前の書きかけ（1件だけ）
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
  function hasContent(e) { return Boolean(e && (e.mood || e.done || e.left || e.tomorrow)); }

  // ---------- 書きかけ（D-033） ----------
  function loadDraft() {
    const d = Store.read(DRAFT_KEY);
    return d && typeof d === 'object' && typeof d.date === 'string' ? d : null;
  }
  function formEntry() {
    return {
      mood,
      done: $('report-done').value.trim(),
      left: $('report-left').value.trim(),
      tomorrow: $('report-tomorrow').value.trim(),
    };
  }
  // 入力のたびに呼ぶ。iPhone は裏に回したアプリをよく終了させるので、保存ボタンを押す前の文も残す
  function saveDraft() {
    if (!shownDate) return;
    Store.write(DRAFT_KEY, { date: shownDate, mood, done: $('report-done').value, left: $('report-left').value, tomorrow: $('report-tomorrow').value });
  }
  // 日付が変わったあとに前の日の書きかけが残っていたら、その日の日報として保存する（消さない）
  function keepOldDraft(today) {
    const d = loadDraft();
    if (!d || d.date === today) return;
    const entry = { mood: d.mood || null, done: String(d.done || '').trim(), left: String(d.left || '').trim(), tomorrow: String(d.tomorrow || '').trim() };
    if (hasContent(entry)) {
      const all = load();
      all[d.date] = { ...entry, savedAt: Date.now() };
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
  // 画面を開いたときの一言（Q-A）：今日の分をまだ保存していない／保存済み。保存した直後は、返事（report_saved.*）だけを出す（C10-02）
  const say = makeSay($('report-say-line'));
  function renderSay() {
    const replying = !$('report-reply').hidden;
    $('report-say').hidden = replying;
    if (!replying) say((load()[shownDate] || {}).savedAt ? 'report_status.saved' : 'report_status.not_yet');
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
    $('report-date').textContent = `${dateLabel(key)}の日報`;
    setMood(r.mood || null);
    $('report-done').value = r.done || '';
    $('report-left').value = r.left || '';
    $('report-tomorrow').value = r.tomorrow || '';
    $('report-status').textContent = draft ? '書きかけを戻しました（まだ保存していません）' : saved.savedAt ? `保存済み（${hm(new Date(saved.savedAt))}）` : '';
    $('report-status').className = 'status';
    $('report-save').textContent = saved.savedAt ? '更新する' : '保存する';
    $('report-reply').hidden = true;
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
    for (const [label, value] of [['できたこと', r.done], ['やり残したこと', r.left], ['明日いちばんにやること', r.tomorrow]]) {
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
      $('report-status').textContent = '今日の調子か、どれか1つの項目を入れてください';
      $('report-status').className = 'status ng';
      return;
    }
    const key = shownDate || reportDate(now); // 画面に出している日付の日報として保存する（4時をまたいで開いていても食い違わない）
    const all = load();
    const first = !(all[key] && all[key].savedAt); // 「保存する」なら初めての保存、「更新する」なら2回目以降（ボタンの文字と同じ決め方）
    all[key] = { ...entry, savedAt: now.getTime() };
    if (!save(all)) {
      $('report-status').textContent = '保存できませんでした。もう一度押してください';
      $('report-status').className = 'status ng';
      Sound.play('open');
      return;
    }
    Sound.play(first ? 'close' : 'decide'); // その日の締めくくりはきゅうすのふたを閉める音、更新は決定の音（R8）
    Store.remove(DRAFT_KEY);
    $('report-status').textContent = `保存済み（${hm(now)}）`;
    $('report-status').className = 'status ok';
    $('report-save').textContent = '更新する';
    dialogueReady.then(() => {
      const picked = pickLine('report_saved.' + (entry.mood === 'good' || entry.mood === 'tired' ? entry.mood : 'normal'));
      if (!picked) return;
      $('report-reply-line').textContent = kinichOnly(picked.text); // アハウの合いの手はホームだけ（D-085）
      $('report-reply').hidden = false;
      renderSay();
    });
  });
  for (const b of document.querySelectorAll('#report-form .mood')) {
    b.addEventListener('click', () => { setMood(mood === b.dataset.mood ? null : b.dataset.mood); saveDraft(); }); // もう一度押すと解除
  }
  for (const id of ['report-done', 'report-left', 'report-tomorrow']) $(id).addEventListener('input', saveDraft);

  $('report-more').addEventListener('click', () => { historyShown += HISTORY_STEP; renderHistory(); });

  // ---------- 完了したタスクを「できたこと」に入れる・外す（D-059。tasks.js から呼ぶ） ----------
  // 完了した日（朝4時区切り）の日報に「・名前」を1行足す。日報がなければ作る（保存済みにする）。
  // 書きかけがあれば書きかけにも、その日の入力欄を開いていれば入力欄にも同じ行を足す
  function changeDone(at, fn) {
    const key = todayKey(at);
    const all = load();
    const r = all[key] || { mood: null, done: '', left: '', tomorrow: '' };
    const next = { ...r, done: fn(r.done || '') };
    if (hasContent(next)) all[key] = { ...next, savedAt: r.savedAt || Date.now() };
    else delete all[key]; // タスクの行だけだった日報から、その行を外したら空になった
    if (!save(all)) return false;
    const d = loadDraft();
    if (d && d.date === key) Store.write(DRAFT_KEY, { ...d, done: fn(d.done || '') });
    if (shownDate === key) {
      $('report-done').value = fn($('report-done').value);
      if (all[key]) {
        $('report-save').textContent = '更新する';
        if (!d || d.date !== key) { $('report-status').textContent = `保存済み（${hm(new Date(all[key].savedAt))}）`; $('report-status').className = 'status'; }
      }
    }
    renderHistory();
    return true;
  }
  // 仕事終わりに聞いた今日の調子を入れる（D-073。app.js から呼ぶ）。日報がなければ作る（「できたこと」と同じ）。日報で直せる
  function setMoodFor(value, at = new Date()) {
    const key = todayKey(at);
    const all = load();
    const r = all[key] || { mood: null, done: '', left: '', tomorrow: '' };
    all[key] = { ...r, mood: value, savedAt: r.savedAt || Date.now() };
    if (!save(all)) return false;
    const d = loadDraft();
    if (d && d.date === key) Store.write(DRAFT_KEY, { ...d, mood: value });
    if (shownDate === key) {
      setMood(value);
      $('report-save').textContent = '更新する';
      if (!d || d.date !== key) { $('report-status').textContent = `保存済み（${hm(new Date(all[key].savedAt))}）`; $('report-status').className = 'status'; }
    }
    renderHistory();
    return true;
  }
  const doneLine = (title) => `・${title}`;
  function addDone(title, at = new Date()) {
    const line = doneLine(title);
    return changeDone(at, (text) => (text ? `${text}\n${line}` : line));
  }
  function removeDone(title, at = new Date()) {
    const line = doneLine(title);
    return changeDone(at, (text) => {
      const lines = text.split('\n');
      const i = lines.lastIndexOf(line);
      if (i >= 0) lines.splice(i, 1);
      return lines.join('\n');
    });
  }

  // ---------- 週のひとこと（D-058・D-114） ----------
  // 週は月曜はじまり（日付は朝4時区切り）。日曜の18時からはその週、それまでは先週の日報が3日分以上あれば、送信サーバー経由で Claude に1回だけ書いてもらう。
  // 出すのは週次サマリー（日報の画面は入口だけ）
  const WEEKLY_MIN_REPORTS = 3;
  const MOOD_WORDS = { good: '元気', normal: 'ふつう', tired: '疲れた' };
  function weekStartOf(day) { return addDays(day, -((day.getDay() + 6) % 7)); }
  const WEEKLY_SUNDAY_FROM = 18; // 日曜のこの時刻から、その週のひとことを作る（G1）
  function lastWeek(now = new Date()) {
    const day = logicalDay(now);
    const thisWeek = day.getDay() === 0 && (now.getHours() >= WEEKLY_SUNDAY_FROM || now.getHours() < DAY_STARTS_AT); // 深夜0〜4時は日曜の夜の続き
    const start = addDays(weekStartOf(day), thisWeek ? 0 : -7);
    return { key: dateStr(start), days: [0, 1, 2, 3, 4, 5, 6].map((i) => addDays(start, i)), current: thisWeek };
  }
  // Claude に渡す1週間のまとめ（日報・記録・完了したタスクの数）。長い文は切る
  function weekSummary(week) {
    const reports = load();
    const records = Records.all();
    const cut = (t, n = 300) => String(t || '').replace(/\s+/g, ' ').slice(0, n);
    const lines = [];
    for (const d of week.days) {
      const key = dateStr(d);
      const r = reports[key];
      const rec = records[key] || {};
      const recText = RECORD_KINDS.map((k) => {
        const v = rec[k.id];
        if (Array.isArray(v)) return v.length ? `${k.label}${v.length}回` : '';
        if (v && v.skipped) return `${k.label}なし`;
        return v && v.time ? `${k.label}${v.time}` : '';
      }).filter(Boolean).join('、');
      const parts = [`${labelShort(d)}`];
      if (r) {
        parts.push(`調子：${MOOD_WORDS[r.mood] || '未記入'}`);
        if (r.done) parts.push(`できたこと：${cut(r.done)}`);
        if (r.left) parts.push(`やり残したこと：${cut(r.left)}`);
        if (r.tomorrow) parts.push(`明日いちばんにやること：${cut(r.tomorrow, 150)}`);
      } else {
        parts.push('日報なし');
      }
      parts.push(`記録：${recText || 'なし'}`);
      lines.push(parts.join(' ／ '));
    }
    const from = week.days[0].getTime();
    const to = addDays(week.days[6], 1).getTime();
    const doneTasks = (Store.read(DB.tasks, []) || []).filter((t) => t && t.done && t.doneAt >= from && t.doneAt < to).length;
    lines.push(`この週に完了したタスク：${doneTasks}件`);
    lines.push(...Stats.weekLines(week.days)); // 声掛けの数・記録が無かった分・使わなかった日（数だけ。D-060 ⑩）
    return lines.join('\n');
  }
  // ---------- 先週のひとことへの返事（D-060 ⑪） ----------
  const REPLY_MAX = 300;
  const REPLY_EDITS = 1; // 書いたあと書き直せる回数
  let replyWeek = null;
  function renderReply(weekKey, reply) {
    if (replyWeek !== weekKey) { $('weekly-reply-ack').hidden = true; $('weekly-reply-form').hidden = true; }
    replyWeek = weekKey;
    const has = Boolean(reply && reply.text);
    $('weekly-reply-text').hidden = !has;
    if (has) $('weekly-reply-text').textContent = `あなたの返事：${reply.text}`;
    const canEdit = !has || (reply.edits || 0) < REPLY_EDITS;
    $('weekly-reply-open').hidden = !canEdit || !$('weekly-reply-form').hidden;
    $('weekly-reply-open').textContent = has ? '返事を書き直す' : '返事をする';
  }
  $('weekly-reply-open').addEventListener('click', () => {
    const w = (Store.read(DB.weekly, {}) || {})[replyWeek] || {};
    $('weekly-reply-input').value = w.reply ? w.reply.text : '';
    $('weekly-reply-status').textContent = '';
    $('weekly-reply-form').hidden = false;
    $('weekly-reply-open').hidden = true;
    $('weekly-reply-input').focus();
  });
  $('weekly-reply-cancel').addEventListener('click', () => {
    $('weekly-reply-form').hidden = true;
    renderReply(replyWeek, ((Store.read(DB.weekly, {}) || {})[replyWeek] || {}).reply);
  });
  $('weekly-reply-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const text = $('weekly-reply-input').value.trim().slice(0, REPLY_MAX);
    if (!text) { $('weekly-reply-status').textContent = '返事を入れてください'; return; }
    const all = Store.read(DB.weekly, {}) || {};
    const w = all[replyWeek];
    if (!w) return;
    const edits = w.reply ? (w.reply.edits || 0) + 1 : 0;
    if (w.reply && (w.reply.edits || 0) >= REPLY_EDITS) return;
    all[replyWeek] = { ...w, reply: { text, at: Date.now(), edits } };
    if (!Store.write(DB.weekly, all)) { $('weekly-reply-status').textContent = SAVE_FAILED; Sound.play('open'); return; }
    Sound.play('decide'); // 返事を送った（R8）
    $('weekly-reply-form').hidden = true;
    renderReply(replyWeek, all[replyWeek].reply);
    // 定型の短い受け答え（LLM は使わない）
    dialogueReady.then(() => {
      const picked = pickLine('weekly_reply.thanks');
      if (!picked) return;
      $('weekly-reply-ack').textContent = picked.text;
      $('weekly-reply-ack').hidden = false;
    });
  });

  let weeklyTried = null; // この画面を開いている間に作ろうとした週（失敗しても続けて呼ばない）
  function renderWeekly(now = new Date()) {
    const week = lastWeek(now);
    const saved = (Store.read(DB.weekly, {}) || {})[week.key];
    const on = Prefs.get('weekly');
    const which = week.current ? '今週' : '先週';
    $('weekly').hidden = !(on && saved);
    $('weekly-entry').hidden = !(on && saved); // 日報の画面の入口（D-114）
    $('weekly-entry').firstChild.textContent = `${which}のひとこと`; // 短く小さく（D-115）
    $('weekly-entry').setAttribute('aria-label', `${which}のひとことを週次サマリーで見る`);
    if (on && saved) {
      $('weekly-title').textContent = `${which}のひとこと（${labelShort(week.days[0])}〜${labelShort(week.days[6])}）`;
      $('weekly-line').textContent = saved.text;
      // 何から作ったかを添える（CR-G05。人と AI の関わりの指針 G1・G11）
      const reportsAll = load();
      const n = week.days.filter((d) => reportsAll[dateStr(d)]).length;
      $('weekly-basis').textContent = `${which}の日報 ${n} 日分と記録から、Claude（AI）が書いています`;
      renderReply(week.key, saved.reply);
    }
    if (!on || saved || weeklyTried === week.key) return;
    const reports = load();
    const count = week.days.filter((d) => reports[dateStr(d)]).length;
    if (count < WEEKLY_MIN_REPORTS || !Settings.get('appToken').trim()) return;
    weeklyTried = week.key;
    $('weekly-status').className = 'status';
    $('weekly-status').textContent = `${week.current ? '今週' : '先週'}のひとことを書いてもらっています…`;
    // 前の週のひとことに返事があれば、一緒に送る（言い回しの好み・不満を反映してもらう。D-060 ⑪）
    const prev = (Store.read(DB.weekly, {}) || {})[dateStr(addDays(week.days[0], -7))];
    const previous = prev && prev.reply && prev.reply.text ? { comment: String(prev.text || '').slice(0, 600), reply: prev.reply.text.slice(0, REPLY_MAX) } : undefined;
    Settings.api('/api/weekly', { method: 'POST', body: { week: week.key, summary: weekSummary(week), previous, tone: currentTone() } }) // tone：話し方（D-082）
      .then((r) => {
        const all = Store.read(DB.weekly, {}) || {};
        all[week.key] = { text: r.text, at: Date.now() };
        Store.write(DB.weekly, all);
        $('weekly-status').textContent = '';
        renderWeekly();
      })
      .catch((e) => {
        $('weekly-status').className = 'status ng';
        $('weekly-status').textContent = `${week.current ? '今週' : '先週'}のひとことを作れませんでした（${e.message}）。次に開いたときにもう一度試します`;
      });
  }

  function render(now = new Date()) {
    fillForm(now);
    renderHistory(now);
    renderSay();
    renderWeekly(now);
  }
  onShow('report', () => render());
  render();

  return { load, reportDate, render, lastWeek, weekSummary, addDone, removeDone, setMoodFor, renderWeekly };
})();
