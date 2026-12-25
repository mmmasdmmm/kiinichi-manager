// タスク画面（D-026 ①, D-031, D-070）。1件は「名前・期限（日付。なくてもよい）・優先度・完了・ミニタスク」。
// 一覧は優先度ごと（▲高・●中・▼低・なし）の見出しで区切り、同じ優先度の中は期限の近い順（D-070）。
// 完了は行の右の四角を押す。行のそれ以外を押すと、下から操作の一覧（編集・削除）が出る。
// ミニタスクは親の中に1段だけ（名前と完了だけ、10個まで）。親を完了にすると残りも済んだ扱い（取り消しで戻る）。
// 完了したタスクは完了日を持つ。この画面には7日分だけ出し、予定の画面には90日残して、そのあと自動で消す（D-216）。削除は確認してから行う。
// 「完了したら日報に入れる」をオンにしたタスクは、完了したときにその日の日報の「できたこと」に「・名前」を足す（D-059。report.js）。
// 「今日」「完了日」は朝4時で区切る（D-034）。
// 保存は localStorage の db.tasks（D-043。形は docs/data_schema.md）。
// util.js（日付・保存）、dialogue.js（セリフ）、ui.js（確認・取り消しの表示・ごみ箱）を使う。

const Tasks = (() => {
  const KEY = DB.tasks;
  const KEEP_DONE_DAYS = 90; // 完了したタスクを残す日数（予定の画面で見返せるように、予定と同じ長さ。D-216）
  const LIST_DONE_DAYS = 7; // そのうち、この画面の「完了したタスク」に出す日数（完了日を1日目として7日間。D-031）

  // ---------- 保存 ----------
  const PRIORITIES = ['high', 'mid', 'low'];
  const SUB_MAX = 10; // 1つの親に足せるミニタスクの数（D-070）
  // 優先度・ミニタスクのない古いデータは「なし」「ミニタスクなし」として読む（D-070）
  // 見込み時間（分）とやる日（D-105）。ないもの・おかしな値は「なし」（やる日なし＝期限の日にやる）
  const ESTIMATES = [15, 30, 60, 120, 240];
  function normalize(t) {
    t.priority = PRIORITIES.includes(t.priority) ? t.priority : null;
    t.estimate = Number.isInteger(t.estimate) && t.estimate > 0 && t.estimate <= 24 * 60 ? t.estimate : null;
    t.plan = typeof t.plan === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(t.plan) ? t.plan : null;
    // くり返し（D-123）：曜日の番号（0＝日〜6＝土）と、同じくり返しの印（最初の1件の id）
    t.repeat = Array.isArray(t.repeat) ? [...new Set(t.repeat.filter((n) => Number.isInteger(n) && n >= 0 && n <= 6))].sort() : [];
    t.routineId = t.repeat.length && typeof t.routineId === 'string' ? t.routineId : t.repeat.length ? t.id : null;
    t.subtasks = Array.isArray(t.subtasks)
      ? t.subtasks.filter((s) => s && typeof s.title === 'string' && s.id).map((s) => ({ id: s.id, title: s.title, done: !!s.done, doneAt: s.doneAt || null }))
      : [];
    return t;
  }
  function load() {
    const list = Store.read(KEY, []);
    return Array.isArray(list) ? list.filter((t) => t && typeof t.title === 'string').map(normalize) : [];
  }
  // 保存できたら true。失敗したら画面に知らせて false（黙って消えたように見せない。D-033）
  function save(list) {
    if (Store.write(KEY, list)) return true;
    toast.show(SAVE_FAILED);
    return false;
  }

  // ---------- 期限 ----------
  // 期限の表示：期限切れ / 今日 / 明日 / 11/20(金)
  function dueInfo(due, now = new Date()) {
    if (!due) return null;
    const today = todayKey(now);
    const tomorrow = dateStr(addDays(logicalDay(now), 1));
    const label = labelShort(parseDay(due));
    if (due < today) return { text: `期限切れ（${label}）`, overdue: true };
    if (due === today) return { text: '今日まで', overdue: false };
    if (due === tomorrow) return { text: '明日まで', overdue: false };
    return { text: `${label}まで`, overdue: false };
  }
  // 見込み時間とやる日の表示（D-105）。やる日は期限の日と違うときだけ出す
  function estimateText(min) { const h = Math.floor(min / 60), m = min % 60; return h ? `${h}時間${m ? `${m}分` : ''}` : `${m}分`; }
  function planText(t, now = new Date()) {
    if (!t.plan || t.plan === t.due) return '';
    const today = todayKey(now);
    const tomorrow = dateStr(addDays(logicalDay(now), 1));
    return t.plan === today ? '今日やる' : t.plan === tomorrow ? '明日やる' : `${labelShort(parseDay(t.plan))}にやる`;
  }
  // 見込みと実際（D-117）：「見込み 2時間 ・ 実際 1時間30分（タイマー3回）」。どちらもなければ空
  function timeText(t) {
    const actual = typeof Timer !== 'undefined' ? Timer.actualFor(t.id) : { minutes: 0, count: 0 };
    return [t.estimate && `見込み ${estimateText(t.estimate)}`, actual.count && `実際 ${estimateText(actual.minutes)}（タイマー${actual.count}回）`].filter(Boolean).join(' ・ ');
  }
  // その日にやるタスク（未完了。やる日、なければ期限の日）（D-105）
  function onDay(key) { return allOn(key).filter((t) => !t.done); }
  // 予定の画面に出す分（D-216）：完了したものも、元の日に残す
  function allOn(key) { return load().filter((t) => (t.plan || t.due) === key); }
  // タイマーから選ぶ今日のタスク（D-217）：見込み時間のあるものだけ。優先度の高い順（タスクの画面と同じ）
  function timedToday(now = new Date()) {
    const rank = (t) => (t.priority ? PRIORITIES.indexOf(t.priority) : PRIORITIES.length);
    return onDay(todayKey(now)).filter((t) => t.estimate).sort((a, b) => rank(a) - rank(b));
  }
  // ---------- くり返し（D-123） ----------
  // 曜日を選んだタスクは、その曜日になったら今日のやる日に出す。くり返しごとに、いちばん新しい1件（latest）だけを見る：
  //   終わっていなければ、やる日を今日に移す（前の分を今日に。2件は並べない）／前の日に終わっていれば、同じ中身で新しい1件を作る
  const DAYS = ['日', '月', '火', '水', '木', '金', '土'];
  function repeatText(days) { return days.length === 7 ? '毎日' : days.length ? `毎週 ${days.map((n) => DAYS[n]).join('・')}` : ''; }
  // その日（含む）から、くり返しの曜日に当たる最初の日
  function nextDay(days, from) {
    for (let i = 0; i < 7; i++) { const d = addDays(from, i); if (days.includes(d.getDay())) return dateStr(d); }
    return null;
  }
  function latestOf(list) {
    const latest = new Map();
    for (const t of list) if (t.routineId && (!latest.has(t.routineId) || t.createdAt > latest.get(t.routineId).createdAt)) latest.set(t.routineId, t);
    return latest;
  }
  function roll(list, now = new Date()) {
    const today = logicalDay(now);
    const key = dateStr(today);
    let changed = false;
    for (const t of latestOf(list).values()) {
      if (!t.repeat.length || !t.repeat.includes(today.getDay())) continue;
      if (!t.done) {
        if (!t.plan || t.plan < key) { t.plan = key; t.updatedAt = now.getTime(); changed = true; } // 前の分を今日に移す
      } else if (t.doneAt && todayKey(new Date(t.doneAt)) < key) {
        const at = now.getTime();
        list.push({ id: newId(), title: t.title, due: null, priority: t.priority, estimate: t.estimate, plan: key, repeat: [...t.repeat], routineId: t.routineId,
          toReport: t.toReport, subtasks: t.subtasks.map((x) => ({ id: newId(), title: x.title, done: false, doneAt: null })), done: false, doneAt: null, createdAt: at, updatedAt: at });
        changed = true;
      }
    }
    return changed;
  }

  // 完了日から90日たったものを除く。完了日のない完了済み（古いデータ）は今日完了したことにする。くり返しのいちばん新しい1件は残す（次を作るもとになるため）
  function tidy(list, now = new Date()) {
    const limit = dateStr(addDays(logicalDay(now), -KEEP_DONE_DAYS)); // この日までに完了したものを消す
    let changed = roll(list, now);
    const latest = new Set(latestOf(list).values());
    const kept = list.filter((t) => {
      if (!t.done || (latest.has(t) && t.repeat.length)) return true;
      if (!t.doneAt) { t.doneAt = now.getTime(); changed = true; }
      return todayKey(new Date(t.doneAt)) > limit;
    });
    return { list: kept, changed: changed || kept.length !== list.length };
  }
  function dayLabel(ms) { return labelShort(logicalDay(new Date(ms))); }
  // 未完了の並び：期限切れ・期限の近い順、期限なしは最後、同じなら作った順
  function sortOpen(list) {
    return list.filter((t) => !t.done).sort((a, b) => {
      if (a.due && b.due && a.due !== b.due) return a.due < b.due ? -1 : 1;
      if (!!a.due !== !!b.due) return a.due ? -1 : 1;
      return (a.createdAt || 0) - (b.createdAt || 0);
    });
  }
  // 完了したタスク（この画面に出す7日分。新しい順）
  function sortDone(list, now = new Date()) {
    const limit = dateStr(addDays(logicalDay(now), -LIST_DONE_DAYS));
    return list.filter((t) => t.done && todayKey(new Date(t.doneAt)) > limit).sort((a, b) => b.doneAt - a.doneAt);
  }

  // ---------- 表示 ----------
  const $ = (id) => document.getElementById(id);

  function checkButton(cls, done, label) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = cls;
    btn.setAttribute('aria-pressed', String(!!done));
    btn.setAttribute('aria-label', label);
    const box = document.createElement('span');
    box.className = 'task-check';
    box.setAttribute('aria-hidden', 'true');
    box.textContent = done ? '✓' : '';
    btn.append(box);
    return btn;
  }
  let subOpen = null; // ミニタスクを開いている親。同時に開くのは1つ（D-134）
  let subDoneShown = null; // 「✓ 済み◯件」を開いている親
  function row(task, now) {
    const li = document.createElement('li');
    li.className = 'task-item' + (task.done ? ' done' : '');
    li.dataset.id = task.id;
    const line = document.createElement('div');
    line.className = 'task-row' + (task.done ? ' done' : '');

    // 行のそれ以外を押すと、操作の一覧（編集・削除）
    const main = document.createElement('button');
    main.type = 'button';
    main.className = 'task-main';
    main.setAttribute('aria-haspopup', 'dialog');
    const body = document.createElement('span');
    body.className = 'task-body';
    const title = document.createElement('span');
    title.className = 'task-title';
    title.textContent = task.title;
    body.append(title);
    const info = dueInfo(task.due, now);
    const plan = planText(task, now);
    // 見込み時間は見出しに出さず、ミニタスクを開いたときに出す（D-107）。「完了したら日報へ」も出さない（D-120）。くり返しの曜日は出す（D-123）
    if ((info || plan || task.repeat.length) && !task.done) {
      const due = document.createElement('span');
      due.className = 'task-due' + (info && info.overdue ? ' overdue' : '');
      due.textContent = [info && info.text, plan, repeatText(task.repeat)].filter(Boolean).join(' ・ ');
      body.append(due);
    }
    if (task.done && task.doneAt) {
      const at = document.createElement('span');
      at.className = 'task-due';
      at.textContent = `${dayLabel(task.doneAt)} に完了`;
      body.append(at);
    }
    main.append(body);
    main.addEventListener('click', () => openActions(task.id));
    // 完了は右の四角（D-070）
    const check = checkButton('task-done-btn', task.done, task.done ? `「${task.title}」を未完了に戻す` : `「${task.title}」を完了にする`);
    check.addEventListener('click', () => toggle(task.id));
    line.append(main, check);
    li.append(line);
    if (!task.done && task.subtasks.length) li.append(...subBlock(task));
    return li;
  }
  // ミニタスク：進み具合の細い帯と ▾。開くと親の下に並び、最後に「＋ ミニタスクを追加」
  function subBlock(task) {
    const subs = task.subtasks;
    const n = subs.filter((x) => x.done).length;
    const open = subOpen === task.id;
    const bar = document.createElement('button');
    bar.type = 'button';
    bar.className = 'sub-bar';
    bar.setAttribute('aria-expanded', String(open));
    bar.setAttribute('aria-label', `ミニタスク ${subs.length}個中 ${n}個 済み。${open ? 'たたむ' : '開く'}`);
    bar.innerHTML = '<span class="sub-track" aria-hidden="true"><span class="sub-fill"></span></span><span class="sub-count" aria-hidden="true"></span><span class="sub-caret" aria-hidden="true">▾</span>';
    bar.querySelector('.sub-fill').style.width = `${(100 * n) / subs.length}%`;
    bar.querySelector('.sub-count').textContent = `${n}/${subs.length}`;
    bar.addEventListener('click', () => {
      subOpen = open ? null : task.id; // 開くとほかの親はたたむ
      subFormAt = null; subDoneShown = null;
      const ul = bar.nextElementSibling;
      Sound.play(open ? 'close' : 'open'); // ミニタスクの欄を開ける・閉める（R8）
      if (open && ul && ul.classList.contains('sub-list')) { // たたむ：高さを縮めてから描き直す（D-136）
        bar.setAttribute('aria-expanded', 'false');
        foldHeight(ul, false).then(() => { if (subOpen !== task.id) render(); });
        return;
      }
      render();
      if (!open) { // 開く：高さを伸ばす
        const opened = document.querySelector(`#task-list .task-item[data-id="${task.id}"] .sub-list`);
        if (opened) foldHeight(opened, true);
      }
    });
    if (!open) return [bar];
    const ul = document.createElement('ul');
    ul.className = 'sub-list';
    ul.setAttribute('aria-label', `「${task.title}」のミニタスク`);
    const time = timeText(task);
    if (time) { // 見込み時間と実際の時間は、ミニタスクを開いたときにだけ出す（D-107・D-117）
      const meta = document.createElement('li');
      meta.className = 'sub-meta';
      meta.textContent = time;
      ul.append(meta);
    }
    // 済みの子は「✓ 済み◯件」の1行にたたむ（押すと見える。D-134）
    const doneN = subs.filter((x) => x.done).length, showDone = subDoneShown === task.id;
    const subRow = (sub) => {
      const li = document.createElement('li');
      li.className = 'sub-row' + (sub.done ? ' done' : '');
      li.dataset.sub = sub.id;
      const name = document.createElement('span');
      name.className = 'sub-title';
      name.textContent = sub.title;
      const check = checkButton('sub-check', sub.done, sub.done ? `「${sub.title}」を未完了に戻す` : `「${sub.title}」を済みにする`);
      check.addEventListener('click', () => toggleSub(task.id, sub.id));
      li.append(name, check);
      return li;
    };
    ul.append(...subs.filter((x) => !x.done).map(subRow));
    if (doneN) {
      const li = document.createElement('li');
      li.className = 'sub-done';
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'sub-done-btn';
      btn.setAttribute('aria-expanded', String(showDone));
      btn.textContent = `✓ 済み${doneN}件`;
      btn.addEventListener('click', () => { subDoneShown = showDone ? null : task.id; render(); });
      li.append(btn);
      ul.append(li);
      if (showDone) ul.append(...subs.filter((x) => x.done).map(subRow));
    }
    if (subs.length < SUB_MAX) ul.append(subAddRow(task.id));
    return [bar, ul];
  }
  // ミニタスクの開閉の動き（D-136）：高さを 180ms で伸び縮みさせる。動きを減らす設定・動かせない環境では、すぐ開く・たたむ
  function foldHeight(el, opening) {
    if (!el.animate || matchMedia('(prefers-reduced-motion: reduce)').matches) return Promise.resolve();
    const h = `${el.getBoundingClientRect().height}px`;
    const dur = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--dur-quick')) || 180;
    const anim = el.animate([{ height: opening ? '0px' : h, overflow: 'hidden' }, { height: opening ? h : '0px', overflow: 'hidden' }],
      { duration: dur, easing: 'cubic-bezier(0.2, 0.8, 0.2, 1)' });
    return anim.finished.catch(() => {});
  }
  // 「＋ ミニタスクを追加」の行。押すとその場で名前を入れる欄になり、足したあとも続けて入れられる。空のまま「追加」で閉じる
  let subFormAt = null; // 名前の欄を開いている親の id
  function focusSubInput(id) {
    const input = document.querySelector(`#task-list .task-item[data-id="${id}"] .sub-add-form input`);
    if (input) input.focus();
  }
  function subAddRow(id) {
    const li = document.createElement('li');
    li.className = 'sub-add';
    if (subFormAt !== id) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'sub-add-btn';
      btn.textContent = '＋ 追加';
      btn.setAttribute('aria-label', 'ミニタスクを追加');
      btn.addEventListener('click', () => { subFormAt = id; render(); focusSubInput(id); });
      li.append(btn);
      return li;
    }
    const form = document.createElement('form');
    form.className = 'sub-add-form';
    const input = document.createElement('input');
    input.type = 'text';
    input.maxLength = 100;
    input.enterKeyHint = 'done';
    input.setAttribute('aria-label', 'ミニタスクの名前（空のまま「追加」で閉じる）');
    input.autocomplete = 'off';
    const ok = document.createElement('button');
    ok.type = 'submit';
    ok.className = 'cut-btn quiet chip';
    ok.textContent = '追加';
    form.append(input, ok);
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      const title = input.value.trim();
      if (!title) { subFormAt = null; render(); return; }
      if (addSub(id, title.slice(0, 100))) { Sound.play('decide'); focusSubInput(id); } // 10個に届いたら欄ごと消える。足せたら決定の音（D-143）
    });
    li.append(form);
    return li;
  }

  // 一言の条件：0件 → 期限切れあり → 今日まであり → それ以外
  function sayKey(open, now) {
    if (open.length === 0) return 'screen_empty.tasks';
    const today = todayKey(now);
    if (open.some((t) => t.due && t.due < today)) return 'tasks_status.overdue';
    if (open.some((t) => t.due === today)) return 'tasks_status.today';
    return 'tasks_status.open';
  }
  // 優先度ごとの見出し（D-070、CR-G07）：記号＋文字の小さな札に件数と ▾。押すとたたむ。下に点線の「追加」の欄
  const GROUPS = [['high', '▲', '高'], ['mid', '●', '中'], ['low', '▼', '低'], [null, '', 'なし']];
  // 点線の欄の文字（H-024 で利用者が決めた）
  const SLOT_TEXT = { high: '集中が必要', mid: '通常の作業', low: '簡単な作業', none: 'タスクを追加' };
  // たたんでいる優先度（'high' など。なしは 'none'）。アプリを閉じても覚えておく（db.prefs.taskFolded。この端末だけ）
  const folded = new Set([].concat(Prefs.get('taskFolded')).filter((k) => typeof k === 'string'));
  const saveFolded = () => Prefs.set('taskFolded', [...folded]); // 覚えられなくても、たたむこと自体はできる
  const groupKey = (p) => p || 'none';
  function withGroups(open, now) {
    const out = [];
    for (const [id, mark, label] of GROUPS) {
      const key = groupKey(id);
      const items = open.filter((t) => t.priority === id);
      const isFolded = folded.has(key);
      const head = document.createElement('li');
      head.className = 'task-group';
      head.dataset.priority = key;
      const tag = document.createElement('button');
      tag.type = 'button';
      tag.className = 'prio-tag';
      tag.setAttribute('aria-expanded', String(!isFolded));
      tag.innerHTML = '<span class="prio-chip"><span class="prio-mark" aria-hidden="true"></span><span class="prio-name"></span><span class="prio-caret" aria-hidden="true">▾</span></span>';
      tag.querySelector('.prio-mark').textContent = mark;
      tag.querySelector('.prio-name').textContent = `${label}${items.length ? `（${items.length}）` : ''}`;
      if (!mark) tag.querySelector('.prio-mark').remove();
      tag.setAttribute('aria-label', `優先度 ${label}、${items.length}件。${isFolded ? '開く' : 'たたむ'}`);
      tag.addEventListener('click', () => {
        if (isFolded) folded.delete(key); else folded.add(key);
        if (!isFolded && formAt === key) closeForm(); // たたむ欄でフォームを開いていたら閉じる
        saveFolded();
        render();
      });
      head.append(tag);
      out.push(head);
      if (isFolded) continue;
      if (!items.length) { out.push(addSlot(id)); continue; } // 空の優先度は点線の欄
      // タスクがある優先度は、見出しの右（完了の四角の上）に小さな ＋。フォームは見出しのすぐ下に開く（2026-11-19 利用者の依頼）
      if (formAt !== key) head.append(addPlus(id));
      else { const li = document.createElement('li'); li.className = 'task-slot'; li.dataset.priority = key; li.append($('task-form')); out.push(li); }
      out.push(...items.map((t) => row(t, now)));
    }
    return out;
  }
  const slotLabel = (priority) => (priority ? `${SLOT_TEXT[priority]}（優先度 ${GROUPS.find((x) => x[0] === priority)[2]}）のタスクを追加` : '優先度なしのタスクを追加');
  function addPlus(priority) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'add-plus';
    btn.textContent = '＋';
    btn.setAttribute('aria-label', slotLabel(priority));
    btn.addEventListener('click', () => openForm(priority, groupKey(priority)));
    return btn;
  }
  // 点線の「追加」の欄。押すと、その優先度を選んだ追加のフォームがここに開く
  function addSlot(priority) {
    const li = document.createElement('li');
    li.className = 'task-slot';
    li.dataset.priority = groupKey(priority);
    if (formAt === groupKey(priority)) { li.append($('task-form')); return li; }
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'add-slot';
    btn.innerHTML = '<span></span><span class="add-slot-plus" aria-hidden="true">＋</span>';
    btn.firstChild.textContent = SLOT_TEXT[groupKey(priority)];
    btn.setAttribute('aria-label', slotLabel(priority));
    btn.addEventListener('click', () => openForm(priority, groupKey(priority)));
    li.append(btn);
    return li;
  }
  const say = makeSay($('tasks-say-line'));
  function render(now = new Date()) {
    const tidied = tidy(load(), now);
    if (tidied.changed) Store.write(KEY, tidied.list); // 整理の保存は、失敗しても次に開いたときにやり直せる
    const list = tidied.list;
    const open = sortOpen(list);
    const done = sortDone(list);
    if (formAt) $('task-add').append($('task-form')); // 描き直す前に外へ（消えないように）
    $('task-list').replaceChildren(...withGroups(open, now));
    $('done-list').replaceChildren(...done.map((t) => row(t, now)));
    $('done-count').textContent = String(done.length);
    $('done-section').hidden = done.length === 0;
    say(sayKey(open, now));
  }

  const toast = makeToast($('task-toast')); // 取り消し（5秒）と、保存の失敗の知らせ

  // ---------- 操作 ----------
  function update(id, fn, { later = false } = {}) {
    const list = load();
    const t = list.find((x) => x.id === id);
    if (!t) return null;
    const before = { ...t };
    fn(t);
    t.updatedAt = Date.now(); // 同期のときに「どちらが新しいか」を決めるため（D-043）
    if (!save(list)) return null;
    if (!later) render();
    return before;
  }
  // 完了にしたときだけの小さな反応（Q-B, C10-04, CR-M02）：押した行のチェックの印が入るのを見せてから、完了の一覧へ移す。
  // 開き直したとき・未完了に戻すときは動かさない。動きを減らす設定では待たずに移す
  const CHECK_HOLD_MS = 320; // 印が入る 180ms（--dur-quick）＋見える間
  let moveTimer = null;
  function showCheck(id) {
    const li = [...document.querySelectorAll('#task-list .task-item')].find((el) => el.dataset.id === id);
    if (!li || window.matchMedia('(prefers-reduced-motion: reduce)').matches) { render(); return; }
    li.classList.add('done');
    li.querySelector('.task-row').classList.add('done');
    li.querySelector('.task-done-btn').setAttribute('aria-pressed', 'true');
    const box = li.querySelector('.task-done-btn .task-check');
    box.textContent = '✓';
    box.classList.add('check-enter');
    clearTimeout(moveTimer);
    moveTimer = setTimeout(render, CHECK_HOLD_MS);
  }
  // 未完了に戻す。日報に入れていたら、その行を日報から外す（D-059）
  // subs を渡したら、ミニタスクも完了にする前の状態に戻す（完了の取り消し。D-070）
  function reopen(id, subs = null) {
    const before = update(id, (t) => { t.done = false; t.doneAt = null; if (subs) t.subtasks = subs; });
    if (before && before.toReport && before.done && before.doneAt) Report.removeDone(before.title, new Date(before.doneAt));
    return before;
  }
  function toggle(id) {
    const current = load().find((x) => x.id === id) || {};
    if (current.done) { // 完了→未完了に戻すのは、それ自体が取り消しなのでトーストは出さない
      reopen(id);
      toast.hide();
      return;
    }
    const r = finish(id);
    if (!r) return;
    showCheck(id);
    say.react('task_done.default'); // 区切りのよい操作への短い反応（D-059）
    toast.show(r.text, r.undo);
  }
  // 完了にする（保存・音・日報）。知らせの文と、取り消す処理を返す。保存できなければ null。予定の画面の四角からも使う（D-209）
  function finish(id) {
    const at = Date.now();
    const subsBefore = ((load().find((x) => x.id === id) || {}).subtasks || []).map((x) => ({ ...x }));
    // 親を完了にしたら、残りのミニタスクも済んだ扱い（D-070）
    const before = update(id, (t) => { t.done = true; t.doneAt = at; t.subtasks = t.subtasks.map((x) => (x.done ? x : { ...x, done: true, doneAt: at })); }, { later: true });
    if (!before) return null;
    Sound.play('decide'); // 完了は決定ボタン（D-146。きゅうすを閉めるは閉じる・たたむだけ）
    if (before.toReport) Report.addDone(before.title, new Date(at)); // 日報の「できたこと」に足す（D-059）
    return { text: `「${before.title}」を完了にしました${before.toReport ? '（日報に入れました）' : ''}`, undo: () => reopen(id, subsBefore) };
  }
  async function remove(id) {
    const target = load().find((x) => x.id === id);
    if (!target || !(await confirmDialog(`「${target.title}」を削除しますか？`))) return;
    const list = load();
    const index = list.findIndex((x) => x.id === id);
    if (index < 0) return;
    const [removed] = list.splice(index, 1);
    // くり返しのタスクを消したら、くり返しもやめる（前の回の完了済みから、また作られないように。D-123）
    if (removed.routineId) for (const t of list) if (t.routineId === removed.routineId) { t.repeat = []; t.routineId = null; }
    if (!save(list)) return;
    render();
    Sound.play('open'); // 削除はきゅうすのふたを開ける音（R8）
    toast.show(`「${removed.title}」を削除しました`, () => {
      const now = load();
      now.splice(Math.min(index, now.length), 0, removed);
      save(now);
      render();
    });
  }
  // ミニタスクを済み／未完了に（キィニチは何も言わない。チェックの動きだけ。D-070）
  function toggleSub(id, subId) {
    let nowDone = false;
    const before = update(id, (t) => {
      const sub = t.subtasks.find((x) => x.id === subId);
      if (!sub) return;
      sub.done = !sub.done;
      sub.doneAt = sub.done ? Date.now() : null;
      nowDone = sub.done;
    });
    if (before && nowDone) Sound.play('decide'); // ミニタスクの完了（D-146）
    if (!before || !nowDone || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const box = document.querySelector(`#task-list .task-item[data-id="${id}"] .sub-row[data-sub="${subId}"] .task-check`);
    if (box) box.classList.add('check-enter');
  }
  function addSub(id, title) {
    let added = false;
    update(id, (t) => {
      if (t.subtasks.length >= SUB_MAX) return;
      t.subtasks.push({ id: newId(), title, done: false, doneAt: null });
      added = true;
    });
    return added;
  }
  function add(title, due, toReport = false, priority = null, subtasks = [], estimate = null, plan = null, repeat = []) {
    const list = load();
    const at = Date.now();
    const id = newId();
    // くり返しがあれば、やる日は曜日に当たる最初の日（今日を含む）。同じくり返しの印は自分の id（D-123）
    if (repeat.length) plan = nextDay(repeat, logicalDay(new Date(at)));
    list.push({ id, title, due: due || null, priority: PRIORITIES.includes(priority) ? priority : null, subtasks, estimate, plan, repeat, routineId: repeat.length ? id : null, done: false, doneAt: null, createdAt: at, updatedAt: at, toReport });
    if (!Store.write(KEY, list)) return false;
    render();
    return true;
  }

  // ミニタスクの名前を並べて入れる欄（追加フォームと編集で共通。10個まで）。空の名前は保存しない
  function subEditor(ulId, addId, countId) {
    let subs = []; // { id, title, done, doneAt }
    function draw() {
      $(ulId).replaceChildren(...subs.map((sub, i) => {
        const li = document.createElement('li');
        li.className = 'edit-sub';
        const input = document.createElement('input');
        input.type = 'text';
        input.maxLength = 100;
        input.value = sub.title;
        input.setAttribute('aria-label', `ミニタスク ${i + 1} の名前`);
        input.addEventListener('input', () => { sub.title = input.value; });
        li.append(input, trashButton(`ミニタスク「${sub.title}」を消す`, () => { subs.splice(i, 1); draw(); }));
        return li;
      }));
      $(addId).hidden = subs.length >= SUB_MAX;
      $(countId).textContent = `${subs.length}/${SUB_MAX}`;
    }
    $(addId).addEventListener('click', () => {
      if (subs.length >= SUB_MAX) return;
      subs.push({ id: newId(), title: '', done: false, doneAt: null });
      draw();
      const inputs = $(ulId).querySelectorAll('input');
      inputs[inputs.length - 1].focus();
    });
    return {
      set(list) { subs = list.map((x) => ({ ...x })); draw(); },
      get: () => subs.map((x) => ({ ...x, title: x.title.trim().slice(0, 100) })).filter((x) => x.title).slice(0, SUB_MAX),
    };
  }

  // 帯の「日付…」の区画（D-132）：見込み時間の「時間を入力」と同じく、区画そのものが日付の入力。今日・明日でない日を選んだら「12/5(土)」と出す
  function paintDate(band, v, kind) {
    const box = band.querySelector('.seg-date');
    const custom = Boolean(v) && kind === '';
    box.classList.toggle('is-set', custom);
    box.querySelector('.seg-date-text').textContent = custom ? labelShort(parseDay(v)) : '日付…';
  }
  // 見込み時間・やる日の欄（追加フォームと編集で共通。D-105）。scope は '#task-form' か '#task-edit'、date はやる日の入力欄の id
  function extraFields(scope, date) {
    let est = null;
    let plan = null;
    // 見込み時間（D-125・D-127）：15分・30分・1時間と、そのまま分を入れられる「時間を入力」の枠。選んでいるものをもう一度押すと「なし」
    const FIXED = [15, 30, 60];
    const box = document.querySelector(`${scope} .est-input`);
    const otherInput = box.querySelector('input');
    const fixedChips = document.querySelectorAll(`${scope} .est-chips .chip[data-est]`);
    const paint = () => {
      const typed = otherInput.value !== '';
      for (const c of fixedChips) c.setAttribute('aria-pressed', String(!typed && Number(c.dataset.est) === est));
      box.classList.toggle('is-set', typed && est !== null);
    };
    const setEst = (v) => {
      est = v;
      otherInput.value = v !== null && !FIXED.includes(v) ? String(v) : '';
      paint();
    };
    for (const c of fixedChips) {
      c.addEventListener('click', () => { const n = Number(c.dataset.est); setEst(est === n && otherInput.value === '' ? null : n); });
    }
    otherInput.addEventListener('input', () => {
      const n = Math.round(Number(otherInput.value));
      est = otherInput.value !== '' && Number.isFinite(n) && n >= 1 && n <= 24 * 60 ? n : null;
      paint();
    });
    const planKind = (v, now = new Date()) => (!v ? 'none' : v === todayKey(now) ? 'today' : v === dateStr(addDays(logicalDay(now), 1)) ? 'tomorrow' : '');
    const setPlan = (v) => {
      plan = v;
      if (date) $(date).value = v || '';
      const k = planKind(v);
      for (const c of document.querySelectorAll(`${scope} .plan-chips .chip[data-plan]`)) c.setAttribute('aria-pressed', String(c.dataset.plan === k));
      paintDate(document.querySelector(`${scope} .plan-chips`), v, k);
    };
    for (const c of document.querySelectorAll(`${scope} .plan-chips .chip[data-plan]`)) {
      c.addEventListener('click', () => {
        const now = new Date();
        setPlan(c.dataset.plan === 'today' ? todayKey(now) : c.dataset.plan === 'tomorrow' ? dateStr(addDays(logicalDay(now), 1)) : null);
      });
    }
    if (date) $(date).addEventListener('change', () => setPlan($(date).value || null));
    return { set(e, p) { setEst(e); setPlan(p); }, get: () => ({ estimate: est, plan }) };
  }

  // ---------- 追加フォーム（ミニタスクも作るときに入れられる。D-092） ----------
  const newExtra = extraFields('#task-form', 'task-plan-date');
  // くり返しの曜日（D-123）。いくつでも選べる。並びは日〜土（予定・毎日の時刻と同じ）
  function repeatChips(scope) {
    let days = [];
    const draw = () => {
      for (const b of document.querySelectorAll(`${scope} .repeat-chips [data-day]`)) b.setAttribute('aria-pressed', String(days.includes(Number(b.dataset.day))));
      // くり返しのときは、やる日は曜日で決まる。やる日の帯は消さずに押せなくして、そう書く（D-132）
      const on = days.length > 0;
      const plan = document.querySelector(`${scope} .plan-chips`);
      plan.classList.toggle('is-off', on);
      for (const el of plan.querySelectorAll('button, input')) el.disabled = on;
      document.querySelector(`${scope} .plan-by-repeat`).hidden = !on;
    };
    for (const b of document.querySelectorAll(`${scope} .repeat-chips [data-day]`)) {
      b.addEventListener('click', () => {
        const n = Number(b.dataset.day);
        days = days.includes(n) ? days.filter((x) => x !== n) : [...days, n].sort();
        draw();
      });
    }
    return { set(v) { days = [...(v || [])]; draw(); }, get: () => [...days] };
  }
  const newRepeat = repeatChips('#task-form');
  const newSubs = subEditor('task-subs', 'task-sub-add', 'task-sub-count');
  let chosenDue = null; // 'YYYY-MM-DD' または null
  let chosenPriority = null; // 'high' | 'mid' | 'low' | null
  let formAt = null; // フォームを開いている優先度の欄（'high'・'mid'・'low'・'none'）
  function setPriorityChip(scope, p) {
    for (const c of document.querySelectorAll(`${scope} .prio-chips .chip`)) c.setAttribute('aria-pressed', String((c.dataset.priority || null) === (p || null)));
  }
  let toReport = true; // 完了したら日報に入れる（D-059）。作るたびにオンから（D-091）
  function setToReport(on) {
    toReport = on;
    $('task-report').setAttribute('aria-checked', String(on));
    $('task-report').textContent = on ? 'オン' : 'オフ';
  }
  $('task-report').addEventListener('click', () => setToReport(!toReport));
  function setDue(v) { // 期限（今日・明日・日付…・なし）
    chosenDue = v;
    $('task-due').value = v || '';
    const k = dueKind(v);
    for (const c of document.querySelectorAll('#task-form .due-chips .chip[data-due]')) c.setAttribute('aria-pressed', String(c.dataset.due === k));
    paintDate(document.querySelector('#task-form .due-chips'), v, k);
  }
  function openForm(priority, at) {
    Sound.play('open'); // 画面・欄を開ける（D-145）
    formAt = at;
    chosenPriority = priority;
    $('task-form').hidden = false;
    render(); // その優先度の欄にフォームを置く
    $('task-title').value = '';
    $('task-form-status').textContent = '';
    setDue(null);
    setPriorityChip('#task-form', priority);
    setToReport(true);
    newSubs.set([]);
    newExtra.set(null, null);
    newRepeat.set([]);
    $('task-title').focus();
    $('task-form').scrollIntoView({ block: 'nearest' }); // 見えていれば動かさない
  }
  function closeForm() {
    $('task-form').hidden = true;
    const was = formAt;
    formAt = null;
    $('task-add').append($('task-form'));
    if (was) render();
  }
  for (const chip of document.querySelectorAll('#task-form .prio-chips .chip')) {
    chip.addEventListener('click', () => { chosenPriority = chip.dataset.priority || null; setPriorityChip('#task-form', chosenPriority); });
  }
  $('task-cancel').addEventListener('click', closeForm);
  for (const chip of document.querySelectorAll('#task-form .due-chips .chip[data-due]')) {
    chip.addEventListener('click', () => {
      const now = new Date();
      setDue(chip.dataset.due === 'today' ? todayKey(now) : chip.dataset.due === 'tomorrow' ? dateStr(addDays(logicalDay(now), 1)) : null);
    });
  }
  $('task-due').addEventListener('change', () => setDue($('task-due').value || null));
  $('task-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const title = $('task-title').value.trim();
    if (!title) {
      $('task-form-status').textContent = 'やることを入力してください';
      return;
    }
    const extra = newExtra.get();
    if (!add(title.slice(0, 100), chosenDue, toReport, chosenPriority, newSubs.get(), extra.estimate, extra.plan, newRepeat.get())) { // 入力を残したまま知らせる
      $('task-form-status').textContent = SAVE_FAILED;
      Sound.play('open');
      return;
    }
    Sound.play('decide'); // 追加できた（R8）
    closeForm();
  });

  // ---------- 操作の一覧（行のチェック以外を押したとき。D-070） ----------
  let actionId = null;
  function openActions(id) {
    Sound.play('open'); // 画面・欄を開ける（D-145）
    const t = load().find((x) => x.id === id);
    if (!t) return;
    actionId = id;
    $('task-actions-title').textContent = t.title;
    const time = timeText(t);
    $('task-actions-time').textContent = time;
    $('task-actions-time').hidden = !time;
    $('task-act-start').hidden = t.done; // 完了したタスクは始めない
    $('task-act-start-min').textContent = t.estimate ? `見込み時間のタイマー ${estimateText(t.estimate)}` : `作業のタイマー ${Timer.workMinutes()}分`;
    $('task-actions').showModal();
  }
  $('task-actions-close').addEventListener('click', () => $('task-actions').close());
  $('task-actions').addEventListener('click', (e) => { if (e.target === e.currentTarget) $('task-actions').close(); });
  $('task-act-edit').addEventListener('click', () => { $('task-actions').close(); openEdit(actionId); });
  // タスクを開始（D-071）：タスクの名前で、見込み時間（なければ作業のタイマーの時間。D-217）のタイマーを始め、タイマーの画面へ。動いているタイマーがあれば確かめてから置き換える
  $('task-act-start').addEventListener('click', async () => {
    $('task-actions').close();
    const t = load().find((x) => x.id === actionId);
    if (!t) return;
    const running = Timer.runningName();
    if (running && !(await confirmDialog(`動いているタイマー「${running}」を終了して、「${t.title}」を始めますか？`, '始める', false))) return;
    if (Timer.startFor(t.title, t.id, t.estimate)) location.hash = '#timer'; // どのタスクかを覚え、実際の時間に数える（D-117）
  });
  $('task-act-delete').addEventListener('click', () => { $('task-actions').close(); remove(actionId); });

  // ---------- 編集（名前・期限・優先度・完了したら日報へ・ミニタスク） ----------
  let editId = null;
  let editDue = null;
  let editPriority = null;
  let editReport = false;
  const editSubs = subEditor('edit-subs', 'edit-sub-add', 'edit-sub-count');
  const editExtra = extraFields('#task-edit', 'edit-plan-date');
  const editRepeat = repeatChips('#task-edit');
  const editChips = () => document.querySelectorAll('#task-edit .due-chips .chip[data-due]');
  function setEditDue(v) {
    editDue = v;
    $('edit-due').value = v || '';
    const k = dueKind(v);
    for (const c of editChips()) c.setAttribute('aria-pressed', String(c.dataset.due === k));
    paintDate(document.querySelector('#task-edit .due-chips'), v, k);
  }
  function dueKind(due, now = new Date()) {
    if (!due) return 'none';
    if (due === todayKey(now)) return 'today';
    return due === dateStr(addDays(logicalDay(now), 1)) ? 'tomorrow' : '';
  }
  function setEditReport(on) {
    editReport = on;
    $('edit-report').setAttribute('aria-checked', String(on));
    $('edit-report').textContent = on ? 'オン' : 'オフ';
  }
  function openEdit(id) {
    Sound.play('open'); // 画面・欄を開ける（D-145）
    const t = load().find((x) => x.id === id);
    if (!t) return;
    editId = id;
    editPriority = t.priority;
    $('edit-title').value = t.title;
    setEditDue(t.due || null);
    setPriorityChip('#task-edit', editPriority);
    setEditReport(!!t.toReport);
    $('task-edit-status').textContent = '';
    editSubs.set(t.subtasks);
    editExtra.set(t.estimate, t.plan);
    editRepeat.set(t.repeat);
    $('task-edit').showModal();
  }
  for (const chip of editChips()) {
    chip.addEventListener('click', () => {
      const now = new Date();
      setEditDue(chip.dataset.due === 'today' ? todayKey(now) : chip.dataset.due === 'tomorrow' ? dateStr(addDays(logicalDay(now), 1)) : null);
    });
  }
  $('edit-due').addEventListener('change', () => setEditDue($('edit-due').value || null));
  for (const chip of document.querySelectorAll('#task-edit .prio-chips .chip')) {
    chip.addEventListener('click', () => { editPriority = chip.dataset.priority || null; setPriorityChip('#task-edit', editPriority); });
  }
  $('edit-report').addEventListener('click', () => setEditReport(!editReport));
  $('task-edit-cancel').addEventListener('click', () => $('task-edit').close());
  $('task-edit-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const title = $('edit-title').value.trim();
    if (!title) { $('task-edit-status').textContent = 'やることを入力してください'; return; }
    const subs = editSubs.get();
    const extra = editExtra.get();
    const repeat = editRepeat.get();
    const ok = update(editId, (t) => {
      t.estimate = extra.estimate;
      t.plan = extra.plan;
      // くり返し（D-123）：曜日を足したら、やる日は曜日に当たる最初の日（今日を含む）。外したらくり返しをやめる
      if (repeat.length && !t.repeat.length) t.plan = nextDay(repeat, logicalDay(new Date()));
      t.repeat = repeat;
      t.routineId = repeat.length ? t.routineId || t.id : null;
      t.title = title.slice(0, 100);
      t.due = editDue;
      t.priority = editPriority;
      t.toReport = editReport;
      t.subtasks = subs;
    });
    if (!ok) { $('task-edit-status').textContent = SAVE_FAILED; Sound.play('open'); return; }
    Sound.play('decide'); // 編集を保存できた（R8）
    $('task-edit').close();
  });

  // くり返しは、ほかの画面（ホーム・予定）を見ているときも、裏から戻ったら今日の分を出しておく（D-123）
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'visible') return;
    const list = load();
    if (roll(list)) Store.write(KEY, list);
  });
  // 画面を開いたとき・日付が変わりうるときに描き直す（期限の表示が日付に依存するため）
  onShow('tasks', render);
  render();

  // 今日まで（期限切れを含む）の未完了のタスクの数と、それを明日に回す（仕事終わりの提案。D-059）
  function dueLeft(now = new Date()) {
    const today = todayKey(now);
    return load().filter((t) => !t.done && t.due && t.due <= today).length;
  }
  function postponeToTomorrow(now = new Date()) {
    const today = todayKey(now);
    const tomorrow = dateStr(addDays(logicalDay(now), 1));
    const list = load();
    let n = 0;
    for (const t of list) {
      if (!t.done && t.due && t.due <= today) { t.due = tomorrow; t.updatedAt = Date.now(); n++; }
    }
    if (n && !save(list)) return -1;
    render(now);
    return n;
  }
  // やる日を変える（週次サマリーの調整案。D-106）。前のやる日を返す（取り消し用）。保存できなければ undefined
  function setPlan(id, plan) {
    const before = update(id, (t) => { t.plan = plan; });
    return before ? before.plan || null : undefined;
  }
  // 輪の時間にタスクを置く（D-112）：やる日をその日に。見込み時間が空なら置いた長さにそろえる。新しく作るときは id を返す
  function place(id, date, minutes) {
    const ok = update(id, (t) => { t.plan = date; if (!t.estimate) t.estimate = minutes; });
    return ok ? id : null;
  }
  function addFor(title, date, minutes) {
    if (!add(title.slice(0, 100), null, true, null, [], minutes, date)) return null;
    const list = load();
    return list[list.length - 1].id;
  }
  return { checkButton, finish, reopen, CHECK_HOLD_MS, load, dueInfo, sortOpen, tidy, render, dueLeft, postponeToTomorrow, onDay, estimateText, setPlan, place, addFor, allOn, timedToday };
})();
