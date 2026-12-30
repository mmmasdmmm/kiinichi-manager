// 週次サマリー（D-102。docs/weekly_summary_design.md の段階2）。ホーム右上の入口から開く別の画面（#summary）。
//   ① ふりかえり：調子の7日・週報（weekly.js）・記録の数（日報を書いた日・完了したタスク・見込みと実際。割合は出さない。D-148・D-150）
//   ② 来週の予定：月曜〜日曜を1日1行（予定の数・起きている間の空き・気になる点の数）。押すとその日の中身を開く
//   ③ 気になる点：予定の重なり・予定の間の短さ（移動・準備）・毎日の時刻との重なり・休憩をはさめない続き
// 判断は端末の中の決まりだけで行い、外には送らない。
// 調整案（D-103。段階4のうち今のデータでできる分）：食事・入浴の時刻と予定が重なる日は「この日だけ◯◯を（予定の終わり）にする」を出す。
// 選んだ案だけを、確かめてから反映する（毎日の時刻の「その日だけの変更」。取り消せる）。予定は動かさない（A1）。
// 予定はアプリの中の予定（calendar.js。D-164）。
// 毎日の時刻の見直しの提案（D-159・D-255）：区分（平日・休日・足した型）ごとに直近の5日を見て、記録が同じ向きに1時間以上ずれた日が3日以上あれば、ふりかえりに変える案を出す（actual.js を使う）。
// util.js・routine.js・calendar.js・app.js（Records・RECORD_KINDS）・actual.js・tasks.js・report.js・weekly.js の後に読み込む。

const Summary = (() => {
  const $ = (id) => document.getElementById(id);
  const GAP_MIN = 15;    // 予定と予定の間がこれより短いと、移動・準備が足りないかもしれない（仮の答え C1）
  const BREAK_RUN = 90;  // 仕事の時間に、空きなく続く予定がこれを超えると休憩をはさめない（D-049 の 90 分。休憩の通知をやめたあとも、この決まりはそのまま。D-194）
  const MOODS = { good: '元気', normal: 'ふつう', tired: '疲れた' };
  const ROUTINE_CHECK = [['breakfast', '朝食'], ['lunch', '昼食'], ['dinner', '夕食'], ['bath', '入浴']]; // 予定と重なると困る毎日の時刻
  const MIN = 60000;

  const weekStart = (day) => addDays(day, -((day.getDay() + 6) % 7)); // 月曜はじまり（日報の週と同じ）
  const weekOf = (start) => Array.from({ length: 7 }, (_, i) => addDays(start, i));
  // 'HH:MM' → その日（朝4時区切り）の時点。深夜0〜4時は次の暦日
  function atOf(day, hhmm) {
    if (!hhmm) return null;
    const [h, m] = hhmm.split(':').map(Number);
    const d = new Date(day);
    if (h < DAY_STARTS_AT) d.setDate(d.getDate() + 1);
    d.setHours(h, m, 0, 0);
    return d.getTime();
  }
  function dur(ms) {
    const mins = Math.round(ms / MIN);
    const h = Math.floor(mins / 60), m = mins % 60;
    return h ? `${h}時間${m ? `${m}分` : ''}` : `${m}分`;
  }
  const span = (e) => `${hm(new Date(e.start))}〜${hm(new Date(e.end))}`;

  // その日の時刻のある予定。終わりが始まりより前のものは始まりにそろえる
  function timedEvents(day) {
    return Calendar.eventsOn(day).filter((e) => !e.allDay && e.ref)
      .map((e) => ({ title: e.title, start: e.ref.start, end: Math.max(e.ref.end, e.ref.start) }))
      .sort((a, b) => a.start - b.start || a.end - b.end);
  }
  // 重なる・続く区間をまとめる（joinMs 未満の間はつなぐ）
  function merge(list, joinMs = 0) {
    const out = [];
    for (const e of list) {
      const last = out[out.length - 1];
      if (last && e.start - last.end < joinMs) last.end = Math.max(last.end, e.end);
      else out.push({ start: e.start, end: e.end });
    }
    return out;
  }

  // その日を調べる。events は timedEvents の形、times は毎日の時刻（Routine.timesFor）
  // 返す値：{ busy（起きている間の予定の時間）, free（空き）, problems: [{ kind, text, impact }] }
  // held：輪に置いた自由時間・そのほか（D-112）。気になる点には数えず、空き・作業に使える時間からだけ引く（予定がある時間として数える）
  function analyze(day, events, times, held = []) {
    const problems = [];
    // say：キィニチの言い方（D-193）。セリフ集 summary_problem の場面と差し込む値。セリフがなければ text と impact を出す
    const add = (kind, text, impact, fix = null, say = null) => problems.push({ kind, text, impact, fix, say });
    const sleep = atOf(day, times.sleep);
    const wake = atOf(day, times.wake);
    // 予定の重なり
    for (let i = 0; i < events.length; i++) {
      for (let j = i + 1; j < events.length; j++) {
        const a = events[i], b = events[j];
        if (b.start >= a.end) continue;
        const over = Math.min(a.end, b.end) - b.start;
        if (over > 0) add('overlap', `「${a.title}」（${span(a)}）と「${b.title}」（${span(b)}）が${dur(over)}重なっています`, 'どちらかに遅れるか、出られないかもしれません', null,
          { id: 'overlap', vars: { a: a.title, b: b.title, a_span: span(a), b_span: span(b), over: dur(over) } });
      }
    }
    // 予定の間が短い（移動・準備）。重なっていないものだけ
    const merged0 = merge([...events, ...held].sort((a, b) => a.start - b.start));
    for (let i = 0; i < events.length - 1; i++) {
      const a = events[i], b = events[i + 1];
      const gap = b.start - a.end;
      if (gap >= 0 && gap < GAP_MIN * MIN) {
        add('gap', `「${a.title}」が終わってから「${b.title}」まで${gap ? dur(gap) : '間が'}${gap ? 'しかありません' : 'ありません'}`, '移動や準備が間に合わないかもしれません', null,
          { id: gap ? 'gap' : 'no_gap', vars: { a: a.title, b: b.title, gap: dur(gap) } });
      }
    }
    // 毎日の時刻との重なり（食事・入浴）。就寝より遅い・起床より早い予定
    for (const [id, label] of ROUTINE_CHECK) {
      const t = atOf(day, times[id]);
      if (t === null) continue;
      const hit = events.find((e) => e.start <= t && t < e.end);
      if (!hit) continue;
      // 案：予定が終わった時刻（5分単位に切り上げ）にずらす。就寝より後になるなら案は出さない
      const to = Math.ceil(hit.end / (5 * MIN)) * 5 * MIN;
      const fix = sleep === null || to < sleep ? { id, label, day: dateStr(day), from: times[id], value: hm(new Date(to)) } : null;
      add('routine', `「${hit.title}」（${span(hit)}）が${label}の時刻（${times[id]}）と重なっています`, `${label}が遅れるか、取れないかもしれません`, fix,
        { id: id === 'bath' ? 'bath' : 'meal', vars: { title: hit.title, span: span(hit), label, time: times[id] } });
    }
    const late = sleep === null ? null : events.find((e) => e.end > sleep);
    if (late) add('routine', `「${late.title}」（${span(late)}）が就寝の時刻（${times.sleep}）より遅くまであります`, '寝る時間が短くなります', null,
      { id: 'sleep_late', vars: { title: late.title, span: span(late), time: times.sleep } });
    const early = wake === null ? null : events.find((e) => e.start < wake);
    if (early) add('routine', `「${early.title}」（${span(early)}）が起床の時刻（${times.wake}）より前に始まります`, '起きる時間を早める必要があります', null,
      { id: 'wake_early', vars: { title: early.title, span: span(early), time: times.wake } });
    // 休憩をはさめない続き（仕事の時間の中だけ）
    const ws = atOf(day, times.work_start), we = atOf(day, times.work_end);
    if (ws !== null && we !== null) {
      const inWork = events.map((e) => ({ start: Math.max(e.start, ws), end: Math.min(e.end, we) })).filter((e) => e.end > e.start);
      for (const run of merge(inWork, GAP_MIN * MIN)) {
        if (run.end - run.start > BREAK_RUN * MIN) {
          add('break', `${hm(new Date(run.start))}〜${hm(new Date(run.end))}の${dur(run.end - run.start)}、休憩をはさむ空きがありません`, '集中が切れやすく、疲れがたまります', null,
            { id: 'break', vars: { span: `${hm(new Date(run.start))}〜${hm(new Date(run.end))}`, len: dur(run.end - run.start) } });
        }
      }
    }
    // 起きている間（起床〜就寝）の予定の時間と空き
    let busy = 0, free = 0;
    if (wake !== null && sleep !== null && sleep > wake) {
      busy = merged0.reduce((s, e) => s + Math.max(0, Math.min(e.end, sleep) - Math.max(e.start, wake)), 0);
      free = sleep - wake - busy;
    }
    // 作業に使える時間（D-105）：仕事の時間（なければ起床〜就寝）から予定を引いたもの
    const [cs, ce] = ws !== null && we !== null && we > ws ? [ws, we] : [wake, sleep];
    let cap = 0;
    if (cs !== null && ce !== null && ce > cs) {
      cap = ce - cs - merged0.reduce((s, e) => s + Math.max(0, Math.min(e.end, ce) - Math.max(e.start, cs)), 0);
    }
    return { busy, free, cap, problems };
  }

  // ---------- タスクの見込み（D-105・D-106） ----------
  // 1日に入れてよいのは、作業に使える時間の8割まで（残りは段取り・休憩・遅れの分）。見込み時間のないタスクは数えない
  const FILL = 0.8;
  const RANK = { low: 0, null: 1, mid: 2, high: 3 }; // 動かす案を出す順（優先度の低いものから）
  const est = (list) => list.reduce((s, t) => s + (t.estimate || 0) * MIN, 0);
  // 来週のタスクの気になる点と案。results は日ごとの analyze の結果（day・cap を使う）。today より前の日には動かさない
  function taskProblems(results, today) {
    const out = [];
    const byDay = results.map((r) => ({ ...r, key: dateStr(r.day), tasks: Tasks.onDay(dateStr(r.day)) }));
    const room = (d) => d.cap * FILL - est(d.tasks);
    for (const d of byDay) {
      const need = est(d.tasks);
      if (!need || need <= d.cap * FILL) continue;
      const counted = d.tasks.filter((t) => t.estimate).length;
      const p = { day: d.day, kind: 'load', text: `作業に使える時間${dur(d.cap)}に、タスクの見込みが${dur(need)}（${counted}件）入っています`, impact: 'やり切れずに残るか、夜まで延びるかもしれません', fix: null,
        say: { id: 'load', vars: { cap: dur(d.cap), need: dur(need), n: counted } } };
      // 案：優先度の低いもの（同じなら期限の遅いもの）から1件、期限までで空きのいちばん大きい日へ
      const movable = d.tasks.filter((t) => t.estimate).sort((a, b) => RANK[a.priority] - RANK[b.priority] || String(b.due || '9').localeCompare(String(a.due || '9')));
      for (const t of movable) {
        const targets = byDay.filter((x) => x !== d && x.day >= today && (!t.due || x.key <= t.due) && room(x) >= t.estimate * MIN);
        if (!targets.length) continue;
        // 平日を先に（休日は起床〜就寝を全部数えるので空きが大きく見えるため）。同じなら空きの大きい日、早い日
        const weekday = (x) => (Routine.typeOf(x.day) === 'holiday' ? 1 : 0);
        const to = targets.sort((a, b) => weekday(a) - weekday(b) || room(b) - room(a) || a.day - b.day)[0];
        p.fix = { type: 'task', id: t.id, label: t.title, day: to.key, from: t.plan, value: to.key };
        break;
      }
      out.push(p);
    }
    // 期限までの見込みの合計が、それまでに使える時間を超える（最初の日だけ）
    let cap = 0, need = 0;
    for (const d of byDay) {
      cap += d.cap * FILL;
      need += est(Tasks.load().filter((t) => !t.done && t.due === d.key));
      if (need > cap) {
        out.push({ day: d.day, kind: 'short', text: `${labelShort(d.day)}までが期限のタスクの見込みが${dur(need)}で、それまでに使える時間（${dur(cap)}）を超えています`, impact: '期限に間に合わないかもしれません。期限を延ばすか、優先度の低いものを後に回してください', fix: null,
          say: { id: 'short', vars: { day: labelShort(d.day), need: dur(need), cap: dur(cap) } } });
        break;
      }
    }
    return out;
  }

  // ---------- ふりかえりの数（D-148・D-150）：週報と同じ週（日曜の日報を保存したあとはその週、それまでは先週。‹ › で前の週も見られる。Weekly.shown） ----------
  // 割合（記録 ◯%）は採点に見えるのでやめ、数だけにする（P-11）
  function review(now = new Date()) {
    const week = Weekly.shown(now);
    const days = week.days;
    const reports = Report.load();
    const from = days[0].getTime(), to = addDays(days[6], 1).getTime();
    const doneList = Tasks.load().filter((t) => t.done && t.doneAt >= from && t.doneAt < to);
    const named = days.flatMap((d) => { const r = reports[dateStr(d)]; return r && Array.isArray(r.tasks) ? r.tasks : []; });
    const tasksDone = Math.max(doneList.length, named.length); // 完了したタスクは90日で消えるので（D-216）、日報に入れた名前の数も見る
    // 見込みと実際（D-117）：その週に完了したタスクのうち、見込み時間とタイマーの記録の両方があるもの
    let estSum = 0, actSum = 0, paired = 0;
    for (const t of doneList) {
      const a = Timer.actualFor(t.id);
      if (!t.estimate || !a.count) continue;
      estSum += t.estimate; actSum += a.minutes; paired++;
    }
    const moods = days.map((d) => ({ day: d, mood: (reports[dateStr(d)] || {}).mood || null }));
    return { week, estSum, actSum, paired, days, reportDays: days.filter((d) => reports[dateStr(d)]).length, tasksDone, moods };
  }

  // 見込みに対して実際にかかった時間の言い方（D-117）：「見込みより2割多い（3件）」など。1割未満の差は「ほぼ見込みどおり」
  function ratioText(r, n) {
    const tenth = Math.round(Math.abs(r - 1) * 10);
    if (tenth === 0) return `ほぼ見込みどおり（${n}件）`;
    if (tenth >= 10) return `見込みの${Math.round(r * 10) / 10}倍（${n}件）`; // 2倍以上
    return `見込みより${tenth}割${r > 1 ? '多い' : '少ない'}（${n}件）`;
  }


  // ---------- 描く ----------
  const openDays = new Set(); // 中身を開いている来週の日（開き直すとたたむ）
  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }
  function renderReview(now) {
    const r = review(now);
    const facts = [
      ['日報を書いた日', `${r.reportDays}日`],
      ['完了したタスク', `${r.tasksDone}件`],
      ...(r.paired ? [['見込みと実際', ratioText(r.actSum / r.estSum, r.paired)]] : []),
    ];
    $('summary-facts').replaceChildren(...facts.flatMap(([k, v]) => [el('dt', '', k), el('dd', '', v)]));
    $('summary-moods').replaceChildren(...r.moods.map(({ day, mood }) => {
      const li = el('li', 'summary-mood' + (mood ? ' ' + mood : ''));
      li.append(el('span', 'summary-mood-day', WEEK_LABELS[day.getDay()]), el('span', 'summary-mood-word', mood ? MOODS[mood] : '—'));
      return li;
    }));
    Weekly.render(now); // 週報（AI）。なければここで作ってもらう（D-114・D-148）
    renderSuggestions(now); // 毎日の時刻の見直しの提案（D-159）
  }
  for (const [id, n] of [['review-prev', -1], ['review-next', 1]]) {
    $(id).addEventListener('click', () => { Weekly.move(n); renderReview(new Date()); });
  }
  function dayRow(day, result, now) {
    const key = dateStr(day);
    const open = openDays.has(key);
    const li = el('li', 'summary-day' + (result.problems.length ? ' has-problem' : ''));
    li.dataset.date = key;
    const btn = el('button', 'summary-day-btn');
    btn.type = 'button';
    btn.setAttribute('aria-expanded', String(open));
    const events = Calendar.eventsOn(day);
    const typeLabel = Routine.nameOf(Routine.typeOf(day));
    // 日付 ｜ 1行目「予定◯件 ・ 空き◯」、2行目「気になる点 ◯」（あるときだけ）
    const body = el('span', 'summary-day-body');
    const taskN = Tasks.onDay(key).length;
    body.append(el('span', 'summary-day-info', [`予定${events.length}件`, taskN && `タスク${taskN}件`].filter(Boolean).join(' ・ '))); // 空き時間は出さない（D-107）
    if (result.problems.length) body.append(el('span', 'summary-day-flag', `気になる点 ${result.problems.length}`));
    btn.append(el('span', 'summary-day-date', labelShort(day)), body);
    btn.append(el('span', 'summary-day-mark', open ? '▴' : '▾'));
    btn.querySelector('.summary-day-mark').setAttribute('aria-hidden', 'true');
    btn.addEventListener('click', () => { if (openDays.has(key)) openDays.delete(key); else openDays.add(key); render(now); });
    li.append(btn);
    if (open) {
      const ul = el('ul', 'summary-day-items');
      const times = Routine.timesFor(day);
      const first = ROUTINE_ITEMS.find(([id]) => times[id]);
      const last = [...ROUTINE_ITEMS].reverse().find(([id]) => times[id]);
      if (first) ul.append(el('li', 'summary-item routine', `テンプレートの時刻（${typeLabel}）：${first[1]} ${times[first[0]]} 〜 ${last[1]} ${times[last[0]]}`));
      for (const e of events) ul.append(el('li', 'summary-item', e.allDay ? `終日　${e.title}` : `${span(e.ref)}　${e.title}`));
      for (const t of Tasks.onDay(key)) ul.append(el('li', 'summary-item task', `終日　${t.title}（タスク）`));
      if (!ul.children.length) ul.append(el('li', 'summary-item', '予定なし'));
      li.append(ul);
    }
    return li;
  }
  function emptyRow(days, whole) {
    const li = el('li', 'summary-none', whole ? '来週は予定なし' : undefined);
    if (!whole) li.append(...days.flatMap((d, i) => [...(i ? ['・'] : []), el('span', '', labelShort(d))]), ' は予定なし'); // 日付の途中では折り返さない
    return li;
  }
  function render(now = new Date()) {
    renderReview(now);
    const days = weekOf(addDays(weekStart(logicalDay(now)), 7));
    $('summary-next-title').textContent = `来週の予定（${labelShort(days[0])}〜${labelShort(days[6])}）`;
    const held = (d) => Blocks.on(d).filter((b) => b.kind !== 'task').map((b) => Blocks.range(b)); // タスクの時間は見込みで数えるので重ねない
    const results = days.map((d) => ({ day: d, ...analyze(d, timedEvents(d), Routine.timesFor(d), held(d)) }));
    // 予定・タスク・気になる点のどれもない日は行を作らず、最後の1行にまとめる（押しても開かない。D-265）
    const isEmpty = (r) => !r.problems.length && !Calendar.eventsOn(r.day).length && !Tasks.onDay(dateStr(r.day)).length;
    const empty = results.filter(isEmpty);
    $('summary-next').replaceChildren(...results.filter((r) => !isEmpty(r)).map((r) => dayRow(r.day, r, now)), ...(empty.length ? [emptyRow(empty.map((r) => r.day), empty.length === results.length)] : []));
    const all = [...results.flatMap((r) => r.problems.map((p) => ({ ...p, day: r.day }))), ...taskProblems(results, logicalDay(now))]
      .sort((a, b) => a.day - b.day);
    $('summary-problems-count').textContent = String(all.length);
    // 選んでいる案のうち、今も出ているものだけ残す
    const fixes = all.filter((p) => p.fix).map((p) => fixKey(p.fix));
    for (const k of [...chosen]) if (!fixes.includes(k)) chosen.delete(k);
    $('summary-problems').replaceChildren(...(all.length ? all.map((p) => {
      const li = el('li', 'summary-problem ' + p.kind);
      const said = sayOf(p);
      li.append(el('p', 'summary-problem-day', labelShort(p.day)));
      if (said) { const line = el('p', 'summary-problem-text line'); putLine(line, said); li.append(line); } // キィニチの言い方（D-193）
      else li.append(el('p', 'summary-problem-text', p.text), el('p', 'summary-problem-impact', p.impact));
      if (p.fix) {
        const k = fixKey(p.fix);
        const b = el('button', 'cut-btn quiet chip summary-fix', fixText(p.fix));
        b.type = 'button';
        b.dataset.fix = k;
        b.setAttribute('aria-pressed', String(chosen.has(k)));
        b.addEventListener('click', () => { if (chosen.has(k)) chosen.delete(k); else chosen.add(k); render(now); });
        li.append(b);
      }
      return li;
    }) : [el('li', 'summary-problem none', sayOf({ say: { id: 'none' } }) || '来週の予定に、気になる点は見つかりませんでした。')]));
    lastFixes = all.filter((p) => p.fix).map((p) => p.fix);
    $('summary-apply').hidden = !fixes.length;
    $('summary-apply').disabled = chosen.size === 0;
    $('summary-apply').textContent = chosen.size ? `選んだ案を反映する（${chosen.size}件）` : '案を選ぶと反映できます';
  }

  // キィニチの言い方（D-193）：セリフ集の summary_problem から。案を押して描き直しても文が変わらないように、
  // 同じ気になる点（日付・種類・中身）にはいつも同じ候補を選ぶ。セリフがなければ null（今までの文を出す）
  function sayOf(p) {
    if (!p.say) return null;
    const key = `summary_problem.${p.say.id}`;
    const lines = candidates(key);
    if (!lines) return null;
    const seed = `${p.day ? dateStr(p.day) : ''}|${p.kind || ''}|${p.text || ''}`;
    let h = 0;
    for (const c of seed) h = (h * 31 + c.charCodeAt(0)) >>> 0;
    return kinichOnly(fillLine(lines[h % lines.length], p.say.vars || {}));
  }

  // ---------- 調整案の反映（D-103） ----------
  const chosen = new Set(); // 選んでいる案（fixKey）
  let lastFixes = [];
  const fixKey = (f) => `${f.day}|${f.type === 'task' ? 'task:' : ''}${f.id}|${f.value}`;
  const fixText = (f) => (f.type === 'task' ? `案：「${f.label}」を${labelShort(parseDay(f.value))}にやる` : `案：この日だけ${f.label}を${f.value}にする`);
  const fixLine = (f) => (f.type === 'task' ? `・「${f.label}」のやる日 → ${labelShort(parseDay(f.value))}` : `・${labelShort(parseDay(f.day))} ${f.label} ${f.from} → ${f.value}`);
  const toast = makeToast($('summary-toast'));
  $('summary-apply').addEventListener('click', async () => {
    const picked = lastFixes.filter((f) => chosen.has(fixKey(f)));
    if (!picked.length) return;
    if (!(await confirmDialog(`次のように変えます。\n${picked.map(fixLine).join('\n')}`, '反映する', false))) return;
    // 毎日の時刻はその日だけの変更、タスクはやる日（D-103・D-106）。取り消せるように前の値を覚えておく
    const undo = [];
    let ok = true;
    for (const f of picked) {
      if (f.type === 'task') {
        const prev = Tasks.setPlan(f.id, f.value);
        if (prev === undefined) { ok = false; continue; }
        undo.push(() => Tasks.setPlan(f.id, prev));
      } else {
        const prev = Routine.overrideOf(parseDay(f.day), f.id);
        if (!Routine.setOverride(parseDay(f.day), f.id, f.value)) { ok = false; continue; }
        undo.push(() => Routine.setOverride(parseDay(f.day), f.id, prev ? prev.value : undefined));
      }
    }
    chosen.clear();
    window.dispatchEvent(new Event('routinechange')); // 予定・ホーム・声掛けを決め直す
    render();
    if (!ok) { toast.show(SAVE_FAILED); return; }
    Sound.play('decide'); // 反映した（D-143）
    toast.show(`${picked.length}件を反映しました`, () => {
      for (const fn of undo.reverse()) fn();
      window.dispatchEvent(new Event('routinechange'));
      render();
    });
  });

  // ---------- 毎日の時刻の見直しの提案（D-159。2026-12-14 の依頼 2・確認事項 Q7 は A） ----------
  // 区分（平日・休日・足した型）ごとに、その区分の直近の5日のうち、同じ項目が同じ向きに1時間以上ずれた記録が3日以上あれば、その区分の時刻を変える案を出す（D-255）。
  //   週に1〜2日しかない区分でも出るように、日数ではなくその区分の日で数える。8週間より前は見ない
  //   就寝は次の日の区分（睡眠は起きる日の区分で決めるため。D-155）。今日は、記録したものだけ数える
  //   時刻や曜日を変えた・型を足したときは、そのあとの記録だけを数える（Routine.countFrom）
  //   新しい時刻＝ずれた記録の時刻の真ん中（中央値）を30分単位に丸めたもの
  //   動かすのは記録した側の端だけ：起床→睡眠の長さ、就寝→睡眠の始まり（起床はそのまま）、仕事開始→始まり（終わりはそのまま）、
  //   仕事終わり→仕事の長さ、食事・入浴→始まり（長さはそのまま）
  // 自動では変えない。「変える」「このまま」を選ぶ。「このまま」はその週（月曜はじまり）はもう出さず、次の週からも、新しくずれた記録が増えるまでは出さない（db.routineReview）
  const REVIEW_LAST = 5, REVIEW_TIMES = 3, REVIEW_BACK = 56;
  const REVIEW_ITEMS = ['wake', 'sleep', 'work_start', 'work_end', 'breakfast', 'lunch', 'dinner', 'bath'];
  const itemLabel = (id) => (ROUTINE_ITEMS.find(([k]) => k === id) || [id, id])[1];
  const median = (list) => { const a = [...list].sort((x, y) => x - y); const n = a.length; return n % 2 ? a[(n - 1) / 2] : (a[n / 2 - 1] + a[n / 2]) / 2; };
  const reviewKey = (s) => `${s.type}|${s.id}`;
  function keptNow(now) {
    const v = Store.read(DB.routineReview, null);
    const week = dateStr(weekStart(logicalDay(now)));
    return { week, kept: v && v.week === week && Array.isArray(v.kept) ? v.kept : [], seen: v && v.seen && typeof v.seen === 'object' ? v.seen : {} };
  }
  // 帯の今の値から、その項目の今の時刻（区分の中の8つの時刻）
  const currentOf = (r, s) => Routine.pointsOf(Routine.patternOf(s.type, r))[s.id];
  function suggestions(now = new Date()) {
    const today = logicalDay(now);
    const r = Routine.load(), records = Records.all();
    const looked = {}; // '区分|項目' → 見た日の数
    const groups = {}; // '区分|項目|向き' → [{ min: 記録の時刻（分）, at: その時点 }]
    let next = Routine.typeOf(addDays(today, 1)); // 1つ後の日の区分
    for (let i = 0; i < REVIEW_BACK; i++) {
      const day = addDays(today, -i);
      const own = Routine.typeOf(day);
      const plan = Routine.timesFor(day);
      const rec = Actual.recorded(day, records);
      for (const id of REVIEW_ITEMS) {
        if (!plan[id] || (i === 0 && !rec[id])) continue;
        const type = id === 'sleep' ? next : own;
        const k = `${type}|${id}`;
        if ((looked[k] || 0) >= REVIEW_LAST) continue;
        looked[k] = (looked[k] || 0) + 1;
        const d = Actual.diff(plan[id], rec[id]);
        if (d === null || Math.abs(d) < Actual.GAP) continue;
        const min = routineMinutes(rec[id]);
        const at = new Date(day).setMinutes(min);
        if (at <= Routine.countFrom(type, id, r)) continue;
        const g = `${k}|${d > 0 ? 'later' : 'earlier'}`;
        (groups[g] = groups[g] || []).push({ min, at });
      }
      next = own;
    }
    const { kept, seen } = keptNow(now);
    const out = [];
    for (const [k, list] of Object.entries(groups)) {
      if (list.length < REVIEW_TIMES) continue;
      const [type, id, dir] = k.split('|');
      const mins = list.map((x) => x.min);
      const s = { type, id, dir, count: list.length, last: Math.max(...list.map((x) => x.at)) };
      if (kept.includes(reviewKey(s)) || seen[reviewKey(s)] >= s.last) continue;
      const from = currentOf(r, s);
      if (!from) continue; // その区分に帯がない（休日の仕事など）
      const mid = median(mins);
      const value = clockHm(Math.round(mid / 30) * 30);
      if (value === from) continue;
      out.push({ ...s, label: itemLabel(id), typeLabel: Routine.nameOf(type, r), from, value, hour: Number(clockHm(Math.floor(mid)).slice(0, 2)) });
    }
    // 平日・休日・足した型の順、その中は1日の中の順（REVIEW_ITEMS の順ではなく毎日の時刻の並び）
    const order = ROUTINE_ITEMS.map(([id]) => id), kinds = Routine.kinds(r).map(([id]) => id);
    return out.sort((a, b) => kinds.indexOf(a.type) - kinds.indexOf(b.type) || order.indexOf(a.id) - order.indexOf(b.id));
  }
  // 案を毎日の時刻に当てた帯（r を変える）。当てられなければ false
  function applyTo(r, s) {
    const p = Routine.patternOf(s.type, r);
    const v = clockMin(s.value);
    const span = (a, b) => ((b - a) % 1440 + 1440) % 1440;
    if (s.id === 'wake' || s.id === 'sleep') {
      if (!p.sleep) return false;
      const end = clockMin(bandEnd(p.sleep));
      p.sleep = s.id === 'wake' ? { start: p.sleep.start, min: clampBandMin('sleep', span(clockMin(p.sleep.start), v)) } : { start: s.value, min: clampBandMin('sleep', span(v, end)) };
    } else if (s.id === 'work_start' || s.id === 'work_end') {
      if (!p.work) return false;
      const end = clockMin(bandEnd(p.work));
      p.work = s.id === 'work_end' ? { start: p.work.start, min: clampBandMin('work', span(clockMin(p.work.start), v)) } : { start: s.value, min: clampBandMin('work', span(v, end)) };
    } else {
      if (!p[s.id]) return false;
      p[s.id] = { start: s.value, min: p[s.id].min };
    }
    return true;
  }
  const reviewNote = (s) => (s.id === 'wake' ? '（睡眠の長さを変えます）' : s.id === 'sleep' ? '（起床はそのまま）' : s.id === 'work_start' ? `（${DAYTIME.end}はそのまま）` : s.id === 'work_end' ? `（${DAYTIME.band}の長さを変えます）` : '');
  // 案を当てる。保存できたら取り消しの関数、できなければ null
  function change(s) {
    const prev = Routine.load();
    const r = Routine.load();
    if (!applyTo(r, s) || !Routine.save(r)) return null;
    window.dispatchEvent(new Event('routinechange')); // 予定・ホーム・声掛けを決め直す
    return () => { Routine.save(prev, true); window.dispatchEvent(new Event('routinechange')); if (location.hash === '#summary') renderSuggestions(); };
  }
  // このまま：その週はもう出さない（週次サマリーとホームの両方）。seen は、そのとき見ていたいちばん新しいずれた記録の時点
  function keep(s) {
    const k = keptNow(new Date());
    return Store.write(DB.routineReview, { week: k.week, kept: [...new Set([...k.kept, reviewKey(s)])], seen: { ...k.seen, [reviewKey(s)]: s.last } });
  }
  const changedText = (s) => `${s.typeLabel}の${s.label}を${s.value}にしました`;
  const reviewVars = (s) => ({ label: s.label, hour: s.hour, value: s.value });
  const reviewToast = makeToast($('routine-review-toast'));
  function renderSuggestions(now = new Date()) {
    const list = Weekly.shown(now).past ? [] : suggestions(now); // 今の時刻の話なので、過ぎた週では出さない（D-234）
    $('routine-review').hidden = !list.length;
    $('routine-review-list').replaceChildren(...list.map((s) => {
      const li = el('li', 'routine-review-item');
      li.dataset.review = reviewKey(s);
      const picked = pickLine('routine_review.suggest');
      const line = el('p', 'line');
      putLine(line, picked ? kinichOnly(fillLine(picked.text, reviewVars(s))) : `${s.label}、最近${s.hour}時台が多い。${s.value}に変えるか？`);
      const what = el('p', 'routine-review-what', `${s.typeLabel}・${s.label} ${s.from} → ${s.value}${reviewNote(s)}`);
      const row = el('div', 'routine-review-actions');
      const changeBtn = el('button', 'cut-btn quiet chip routine-review-change', '変える');
      const keepBtn = el('button', 'cut-btn quiet chip routine-review-keep', 'このまま');
      changeBtn.type = 'button'; keepBtn.type = 'button';
      changeBtn.addEventListener('click', () => {
        const undo = change(s);
        if (!undo) { reviewToast.show(SAVE_FAILED); return; }
        Sound.play('decide');
        renderSuggestions();
        reviewToast.show(changedText(s), undo);
      });
      keepBtn.addEventListener('click', () => {
        if (!keep(s)) { reviewToast.show(SAVE_FAILED); return; }
        Sound.play('decide'); // キィニチへの答え（D-145）
        renderSuggestions();
      });
      row.append(changeBtn, keepBtn);
      li.append(line, what, row);
      return li;
    }));
  }

  // ---------- ホームのセリフでも出す（D-160。利用者の依頼 2026-12-15） ----------
  // 夕食の予定の時刻（なければ19時）を過ぎて、その日はじめてホームを開いたときに1回だけ（Scenes.show から。重さ3）。
  // 今日の調子が「疲れた」の日は出さない。黙っている間は Scenes まで来ない。いちばん上の案を1つだけ、「変える」「このまま」と出す
  const REVIEW_SHOWN = 'routine_review'; // db.scenes の shown のキー
  let homeOffer = null;
  function eveningNow(now) {
    const t = Routine.timesFor(logicalDay(now)).dinner || '19:00';
    return logicalMinutes(now) >= routineMinutes(t);
  }
  // 出したら true。shown は Scenes の「出した日」の控え（呼ぶ側で保存する）
  function offerHome(now, shown) {
    const today = todayKey(now);
    if (shown[REVIEW_SHOWN] === today || !eveningNow(now) || todayMood(now) === 'tired') return false;
    const s = suggestions(now)[0];
    if (!s) return false;
    if (!showLine('routine_review.suggest', { vars: reviewVars(s), extra: `（${s.typeLabel}の${s.label} ${s.from} → ${s.value}）`, weight: LINE_WEIGHT.carry })) return false;
    shown[REVIEW_SHOWN] = today;
    homeOffer = s;
    $('bubble-review').hidden = false;
    return true;
  }
  $('choice-review-change').addEventListener('click', () => {
    const s = homeOffer;
    if (!s) return;
    const undo = change(s);
    if (!undo) { homeToast.show(SAVE_FAILED); return; }
    homeOffer = null;
    Sound.play('decide');
    showLine('routine_review.changed', { vars: reviewVars(s) });
    homeToast.show(changedText(s), undo);
  });
  $('choice-review-keep').addEventListener('click', () => {
    const s = homeOffer;
    if (!s) return;
    if (!keep(s)) { homeToast.show(SAVE_FAILED); return; }
    homeOffer = null;
    Sound.play('decide'); // キィニチへの答え（D-145）
    showLine('routine_review.kept', { vars: reviewVars(s) });
  });

  onShow('summary', () => render());
  dialogueReady.then(() => { if (location.hash === '#summary') render(); }); // セリフ集が後から届いたら、キィニチの言い方で描き直す
  if (location.hash === '#summary') render(); // 週次サマリーのまま開き直したとき
  window.addEventListener('calendarchange', () => { if (location.hash === '#summary') render(); });
  return { analyze, review, render, suggestions, applyTo, offerHome };
})();
