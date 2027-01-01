// 予定画面（D-026 ④, D-030, D-032）。予定を足す・直す・消す（D-054。アプリの中の予定：D-164〜D-166）。表示は2つで、上のボタンで切り替える（選んだ表示は端末に覚える）。
//   1日 … 1日の輪と、その日の予定の一覧（D-108・D-109）。過ぎた予定は薄く、次の予定に金の線と「あと何分」
//   月  … マス目に日付を並べ、その日の予定（kind が event のもの）をタグで出す。マスを押すと下にその日の予定を出す
// データはどちらも SampleData.eventsOn（毎日の時刻＋calendar.js の予定）だけを読む。
// 日付は暦どおり（0時区切り）。朝4時区切り（D-034）は使わない。
// util.js（日付）、dialogue.js（セリフ）、app.js の restText / nextEvent を使う。

const Schedule = (() => {
  const LIST_DAYS = 8;   // 今日を含めて8日分
  const CELL_TAGS = 2;   // 月表示の1マスに出すタグの数。入りきらない分は「+n」
  const MODE_KEY = 'schedule.view';
  const WEEKDAYS = ['日', '月', '火', '水', '木', '金', '土'];
  const $ = (id) => document.getElementById(id);

  function dayAt(d, n) { return addDays(startOfDay(d), n); } // n 日後の 0 時
  const dayLabel = labelLong;
  function sameEvent(a, b) { return a && b && a.at.getTime() === b.at.getTime() && a.title === b.title; }

  let mode = 'day';
  try { if (localStorage.getItem(MODE_KEY) === 'month') mode = 'month'; } catch (_) {} // 「リスト」はなくした（D-109）。前にリストを選んでいた人は「1日」
  let dayShown = null; // 1日の輪で見ている日（0時）
  let cursor = null;   // 月表示で見ている月の1日
  let selected = null; // 月表示で選んでいる日

  // 予定1件の行（リストと、月表示の下の一覧で共通）
  function row(ev, now, next) {
    const li = document.createElement('li');
    const isNext = !ev.allDay && sameEvent(ev, next);
    const past = !ev.allDay && ev.at <= now;
    li.className = 'schedule-row' + (past ? ' past' : '') + (isNext ? ' next' : '');
    const time = document.createElement('span');
    time.className = 'schedule-time' + (ev.allDay ? ' allday' : '');
    time.textContent = ev.allDay ? '終日' : hm(ev.at);
    let when = time;
    if (ev.ref && !ev.allDay && ev.ref.endHm) { // 予定は始まりの下に終わりの時刻を小さく（D-168）
      when = document.createElement('span');
      when.className = 'schedule-when';
      const end = document.createElement('small');
      end.className = 'schedule-end';
      end.textContent = `〜${ev.ref.endHm}`;
      when.append(time, end);
    }
    const title = document.createElement('span');
    title.className = 'schedule-title';
    title.textContent = ev.title;
    if (ev.plan) { // 記録の時刻で出した生活の時刻には、予定の時刻を添える（D-158）
      const note = document.createElement('small');
      note.className = 'plan-note';
      note.textContent = `（予定 ${ev.plan}）`;
      title.append(note);
    }
    if (ev.ref) { // 予定のくり返しとメモ（D-165 ③・D-166 ⑥）。名前の下に小さく。くり返しは印つき（D-168）
      const every = Calendar.repeatText(ev.ref.repeat);
      if (every || ev.ref.memo) {
        const small = document.createElement('small');
        small.className = 'event-sub';
        if (every) {
          const rep = document.createElement('span');
          rep.className = 'event-repeat-mark';
          rep.innerHTML = REPEAT_ICON;
          rep.append(every);
          small.append(rep);
        }
        if (ev.ref.memo) {
          const memo = document.createElement('span');
          memo.className = 'event-memo';
          memo.textContent = ev.ref.memo;
          small.append(memo);
        }
        title.append(small);
      }
    }
    li.append(when, title);
    if (past) { // 色だけで伝えない（V3-07）
      const done = document.createElement('span');
      done.className = 'sr-only';
      done.textContent = '（過ぎた予定）';
      li.append(done);
    }
    if (isNext) {
      const rest = document.createElement('span');
      rest.className = 'schedule-rest';
      rest.textContent = `次 ・ ${restText(ev.at - now)}`;
      li.append(rest);
    }
    if (ev.kind === 'routine' && ev.day) routineRow(li, ev); // 「›」は行の右端（次の予定の「あと何分」の右）
    if (ev.ref && ev.ref.editable) eventRow(li, ev); // 予定は行のどこを押しても直す・消す画面が開く（D-054・D-168）
    return li;
  }
  // 予定の行：行全体が「直す」のボタン。右に「›」（鉛筆はやめた。D-168）
  const REPEAT_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.5 4.5v4h-4"/></svg>';
  function eventRow(li, ev) {
    li.classList.add('event-row');
    li.tabIndex = 0;
    li.setAttribute('role', 'button');
    const when = ev.allDay ? '終日' : `${hm(ev.at)}〜${ev.ref.endHm}`;
    li.setAttribute('aria-label', `${ev.title} ${when}${ev.ref.repeat.length ? `（${Calendar.repeatText(ev.ref.repeat)}）` : ''}。編集`);
    const go = document.createElement('span');
    go.className = 'row-go';
    go.setAttribute('aria-hidden', 'true');
    go.textContent = '›';
    li.append(go);
    refs.set(li, ev.ref);
    li.addEventListener('click', () => { if (!li.classList.contains('memo-row')) { openForm(ev.ref); return; } openMemo(li, !openMemos.has(ev.ref.id)); showRow(li); });
    li.addEventListener('keydown', (e) => { if (e.target === li && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); openForm(ev.ref); } });
  }
  // 長いメモ（D-205）：2行に入りきらないメモの行は、押すと編集の画面ではなく、その場で全文を開く。直すのは開いた中の「編集 ›」から（D-209）。
  // 入りきるかは画面に出してから測る（render のあと）。入りきるメモ・メモのない行は、今までどおり押すと直す画面
  const refs = new WeakMap();  // 行 → 予定
  const openMemos = new Set(); // メモを開いている予定の id（アプリを開き直すとたたむ）
  function foldMemos() {
    for (const memo of document.querySelectorAll('#view-schedule .event-row:not(.memo-row) .event-memo')) {
      const short = memo.getBoundingClientRect().height;
      memo.classList.add('whole');
      const cut = memo.getBoundingClientRect().height > short + 1;
      memo.classList.remove('whole');
      if (cut) memoRow(memo.closest('.event-row'), memo.textContent);
    }
  }
  function memoRow(li, text) {
    const ref = refs.get(li);
    li.classList.add('memo-row');
    for (const a of ['role', 'tabindex', 'aria-label']) li.removeAttribute(a); // 押す相手は中のボタン2つ（行のどこを押しても開くのは同じ）
    const toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = 'memo-toggle';
    const side = document.createElement('span'); // 「次 ・ あと◯」があれば、その下に置く（名前の幅を狭めない）
    side.className = 'memo-side';
    const rest = li.querySelector('.schedule-rest');
    if (rest) side.append(rest);
    side.append(toggle);
    li.querySelector('.row-go').replaceWith(side);
    const full = document.createElement('div');
    full.className = 'memo-full';
    const p = document.createElement('p');
    p.textContent = text;
    const edit = document.createElement('button');
    edit.type = 'button';
    edit.className = 'memo-edit';
    edit.textContent = '編集 ›';
    edit.setAttribute('aria-label', `${ref.title}を編集`);
    edit.addEventListener('click', () => openForm(ref));
    full.append(p, edit);
    full.addEventListener('click', (e) => e.stopPropagation()); // 読んでいる所を押しても閉じない
    li.append(full);
    openMemo(li, openMemos.has(ref.id));
  }
  function openMemo(li, open) {
    const ref = refs.get(li);
    if (open) openMemos.add(ref.id); else openMemos.delete(ref.id);
    li.classList.toggle('open', open);
    li.querySelector('.memo-full').hidden = !open;
    const toggle = li.querySelector('.memo-toggle');
    toggle.textContent = open ? '閉じる ▴' : '開く ▾';
    toggle.setAttribute('aria-expanded', String(open));
    toggle.setAttribute('aria-label', `${ref.title}のメモを${open ? '閉じる' : '開く'}`);
  }
  // 開いた行が下のタブに隠れるときは、隠れる分だけページを送る（行の頭が上に消えない所まで）。scrollIntoView を使わないのは routine.js と同じ理由
  function showRow(li) {
    const r = li.getBoundingClientRect();
    const hidden = r.bottom + 16 - document.querySelector('.tabbar').getBoundingClientRect().top;
    const room = r.top - parseFloat(getComputedStyle(document.body).paddingTop);
    if (hidden > 0 && room > 0) window.scrollTo(0, window.scrollY + Math.min(hidden, room));
  }
  // 生活の時刻の行は、押すとその日だけ変えられる（D-060 ⑭）。右の「›」は押せることを示す印（行のどこを押してもよい。予定の行とそろえた。D-169）
  function routineRow(li, ev) {
    li.classList.add('routine-row-item');
    li.tabIndex = 0;
    li.setAttribute('role', 'button');
    li.setAttribute('aria-label', `${ev.title}${ev.skipped ? '（この日はなし）' : ` ${hm(ev.at)}`}。この日だけ変える`);
    const mark = document.createElement('span');
    mark.className = 'row-go';
    mark.setAttribute('aria-hidden', 'true');
    mark.textContent = '›';
    li.append(mark);
    const go = () => RoutineDay.open(ev);
    li.addEventListener('click', go);
    li.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } });
  }
  // この日だけ「なし」にした生活の時刻の行（押すと元に戻せる）
  function skippedRow(s) {
    const li = document.createElement('li');
    li.className = 'schedule-row past routine-skipped';
    const time = document.createElement('span');
    time.className = 'schedule-time allday';
    time.textContent = 'なし';
    const title = document.createElement('span');
    title.className = 'schedule-title';
    title.textContent = s.title;
    li.append(time, title); // 「この日だけ」の札は出さない（D-131）
    routineRow(li, { ...s, skipped: true });
    return li;
  }

  // タスク（D-095）：期限の日に行・月のマスの札で出す。予定の数や一言には数えない。完了したものも消さず、線を引いて灰色で同じ日に残す（D-216）
  // やる日（D-105）があれば、期限の日ではなくやる日に出す。どちらも終日の予定として「終日」の行（時刻・見込み時間は出さない。D-107）
  function dueTasks(date) {
    if (typeof Tasks === 'undefined') return [];
    return Tasks.allOn(dateStr(date));
  }
  // bl は、輪でその時間に置いたとき（D-112）の時間。見た目は時間を決めていないタスクと同じで、名前の下に小さく時刻を足し、押すと時間を直す（D-223）
  function taskRow(t, bl = null, date = null) {
    const li = document.createElement('li');
    li.className = 'schedule-row task-due' + (t.done ? ' done' : '');
    const time = document.createElement('span');
    time.className = 'schedule-time allday';
    const tag = document.createElement('small'); // 時刻・「終日」の場所に「タスク」の札（D-210）。いつも同じ位置にあり、名前の長さで動かない
    tag.className = `task-tag hue ${RingColors.of('task')}`; // 縁は、設定で選んだタスクの色。マスの札と同じ（D-211）
    tag.textContent = 'タスク';
    time.append(tag);
    const title = document.createElement('span');
    title.className = 'schedule-title';
    title.textContent = t.title;
    if (bl) {
      const when = document.createElement('small');
      when.className = 'routine-summary-sub task-when';
      when.textContent = `${bl.start}〜${bl.end}`;
      title.append(when);
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'routine-summary-btn block-btn';
      btn.setAttribute('aria-label', `${t.title} ${bl.start}〜${bl.end}。時間を編集`);
      btn.append(time, title);
      btn.addEventListener('click', () => Slot.open(date, bl));
      li.append(btn);
      if (!t.id) return li; // 元のタスクを消したあとに残っている時間（完了の四角はない）
    } else li.append(time, title);
    // 右の四角で完了（D-209）。もう一度押すと未完了に戻る（タスクの画面の四角と同じ）
    const check = Tasks.checkButton('task-done-btn', t.done, t.done ? `「${t.title}」を未完了に戻す` : `「${t.title}」を完了にする`);
    const redraw = () => render(new Date(), true);
    check.addEventListener('click', () => {
      if (t.done) {
        if (Tasks.reopen(t.id)) { toast.hide(); redraw(); } else toast.show(SAVE_FAILED);
        return;
      }
      if (li.classList.contains('done')) return; // 印を見せている間の2度押し
      const r = Tasks.finish(t.id);
      if (!r) { toast.show(SAVE_FAILED); return; }
      li.classList.add('done');
      check.setAttribute('aria-pressed', 'true');
      const box = check.querySelector('.task-check');
      box.textContent = '✓';
      box.classList.add('check-enter');
      if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) redraw(); else setTimeout(redraw, Tasks.CHECK_HOLD_MS);
      toast.show(r.text, () => { r.undo(); redraw(); });
    });
    li.append(check);
    return li;
  }

  // その日のタスクの行：時間を決めていないもの → 決めたもの（時刻順）。同じタスクを2回出さず、続けて並べる（D-223）
  function taskRows(date) {
    const placed = Blocks.on(date).filter((b) => b.kind === 'task');
    const ids = new Set(placed.map((b) => b.taskId));
    const all = Tasks.load();
    return [...dueTasks(date).filter((t) => !ids.has(t.id)).map((t) => taskRow(t)),
      ...placed.map((b) => taskRow(all.find((t) => t.id === b.taskId) || { title: b.title }, b, date))];
  }
  // 輪に置いた自由時間・そのほかの行（D-112）。押すと直す・消す。時刻は予定の行と同じ形（始まりの下に終わり）
  function blockRow(date, bl) {
    const li = document.createElement('li');
    li.className = 'schedule-row block-row';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'routine-summary-btn block-btn';
    const time = document.createElement('span');
    time.className = 'schedule-time';
    time.textContent = bl.start;
    const end = document.createElement('small');
    end.className = 'schedule-end';
    end.textContent = `〜${bl.end}`;
    const when = document.createElement('span');
    when.className = 'schedule-when';
    when.append(time, end);
    const title = document.createElement('span');
    title.className = 'schedule-title';
    title.textContent = bl.title;
    if (bl.title !== BLOCK_KINDS[bl.kind]) { // 自由時間は名前と種類が同じなので、札を付けない
      const tag = document.createElement('small');
      tag.className = 'tag routine-tag';
      tag.textContent = BLOCK_KINDS[bl.kind];
      title.append(tag);
    }
    btn.append(when, title);
    btn.addEventListener('click', () => Slot.open(date, bl));
    li.append(btn);
    return li;
  }

  function noneRow() {
    const li = document.createElement('li');
    li.className = 'schedule-row none';
    li.textContent = '予定なし';
    return li;
  }

  // ---------- 一言（Q-A, D-041）：8日とも予定なし → 今日は予定なし → 今日の予定が残っている → 今日の予定は過ぎた ----------
  // 数えるのは予定画面で足した予定（kind が event）だけ。毎日の生活の時刻（起床・就寝など）は予定に数えない（月表示と同じ）
  const say = makeSay($('schedule-say-line'));
  function plans(date) { return SampleData.eventsOn(date).filter((e) => e.kind === 'event'); }
  function sayKey(now) {
    let total = 0;
    for (let i = 0; i < LIST_DAYS; i++) total += plans(dayAt(now, i)).length;
    if (total === 0) return 'screen_empty.schedule';
    const today = plans(now);
    if (today.length === 0) return 'schedule_status.today_none';
    // 終日の予定は「残っている」に数えない。時刻のある予定がこの先にあるときだけ残っている（終日だけの日は済んだ側。D-093）
    return today.some((e) => !e.allDay && e.at > now) ? 'schedule_status.today_left' : 'schedule_status.today_done';
  }

  // ---------- リスト ----------
  // 毎日の時刻は、いつも「毎日の時刻 ◯件」の1行にまとめ、押すと開く（D-101。選ぶ所は D-169 でなくした）
  const openDays = new Set(); // まとめた行を開いている日（開き直すとたたむ）
  // まとめた1行：「起床・食事など ◯件」と、最初と最後、次の項目、その日だけの変更の有無。押すと開く・たたむ
  function routineSummaryRow(date, routines, skipped, now, next) {
    const key = dateStr(date);
    const open = openDays.has(key);
    const li = document.createElement('li');
    li.className = 'schedule-row routine-summary';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'routine-summary-btn';
    btn.setAttribute('aria-expanded', String(open));
    const time = document.createElement('span');
    time.className = 'schedule-time allday';
    time.textContent = '毎日';
    // 2行：「起床・食事など ◯件」と、その下に最初〜最後・次の項目（小さく）
    const title = document.createElement('span');
    title.className = 'schedule-title';
    const main = document.createElement('span');
    main.className = 'routine-summary-main';
    main.textContent = `起床・食事など ${routines.length}件`; // 呼び名は D-274
    title.append(main);
    const nx = routines.find((r) => sameEvent(r, next));
    const sub = [routines.length ? `${hm(routines[0].at)}〜${hm(routines[routines.length - 1].at)}` : '', nx ? `次 ${nx.title} ${hm(nx.at)}` : ''].filter(Boolean).join(' ・ ');
    if (sub) {
      const s2 = document.createElement('span');
      s2.className = 'routine-summary-sub';
      s2.textContent = sub;
      title.append(s2);
    }
    const parts = [time, title];
    // 押すと開くことが分かるように、右に「開く ▾」（開いているときは「閉じる ▴」。D-169）
    const mark = document.createElement('span');
    mark.className = 'routine-summary-mark';
    mark.setAttribute('aria-hidden', 'true');
    mark.textContent = open ? '閉じる ▴' : '開く ▾';
    parts.push(mark);
    btn.append(...parts);
    btn.addEventListener('click', () => {
      if (openDays.has(key)) openDays.delete(key); else openDays.add(key);
      render(new Date(), true);
    });
    li.append(btn);
    return li;
  }

  // その日の予定の行（D-109。1日の輪の下の一覧）：タスク → 終日の予定 → 毎日の時刻（まとめた1行）→ 時刻のある予定
  function dayRows(date, now, next) {
    // 生活の時刻は記録の時刻を反映したもの（D-158。actual.js）
    const shownOf = new Map();
    const events = SampleData.eventsOn(date).map((e) => {
      if (e.kind !== 'routine' || !e.day) return e;
      if (!shownOf.has(e.day)) shownOf.set(e.day, Actual.eventsFor(parseDay(e.day)));
      return shownOf.get(e.day).find((x) => x.id === e.id) || e;
    }).sort((a, b) => (a.allDay !== b.allDay ? (a.allDay ? -1 : 1) : a.at - b.at));
    const skipped = Routine.skippedFor(date);
    const routines = events.filter((e) => e.kind === 'routine');
    const others = events.filter((e) => e.kind !== 'routine');
    const rows = taskRows(date);
    rows.push(...others.filter((e) => e.allDay).map((e) => row(e, now, next))); // 終日 → まとめた行 → 時刻のある予定
    if (routines.length || skipped.length) {
      rows.push(routineSummaryRow(date, routines, skipped, now, next));
      if (openDays.has(dateStr(date))) rows.push(...routines.map((e) => row(e, now, next)).map((li) => { li.classList.add('routine-open'); return li; }), ...skipped.map(skippedRow));
    }
    // 時刻のある予定と、輪に置いた自由時間・そのほか（D-112）を時刻順に
    const timed = [...others.filter((e) => !e.allDay).map((e) => ({ at: e.allDay ? -1 : e.at.getTime(), li: row(e, now, next) })),
      ...Blocks.on(date).filter((bl) => bl.kind !== 'task').map((bl) => ({ at: Blocks.range(bl).start, li: blockRow(date, bl) }))].sort((x, y) => x.at - y.at);
    rows.push(...timed.map((x) => x.li));
    if (!rows.length) rows.push(noneRow());
    return rows;
  }


  // ---------- 月（D-032・D-203） ----------
  // その週の7日分：{ date, events, tasks, lanes }。lanes は段ごとの帯で、続く日には同じ帯が同じ段に入る。
  // 同じ名前・同じ色の終日の予定が続く日は1本の帯にする（1つの予定の期間も、別々に入れた予定も）。週をまたいだら、次の週の頭にもう一度名前を出す
  const plansOn = (date) => SampleData.eventsOn(date).filter((e) => e.kind === 'event');
  const sameBand = (x, e) => e.allDay && e.title === x.text && RingColors.ofEvent(e.ref) === x.color;
  function weekOf(first) {
    const days = Array.from({ length: 7 }, (_, i) => { const date = dayAt(first, i); return { date, events: plansOn(date), tasks: dueTasks(date), lanes: [] }; });
    const bands = [];
    days.forEach((day, i) => {
      for (const e of day.events) {
        const run = bands.find((x) => x.allDay && x.col + x.len === i && sameBand(x, e));
        if (run) run.len++;
        else bands.push({ col: i, len: 1, text: e.title, color: RingColors.ofEvent(e.ref), allDay: e.allDay });
      }
      // 完了したタスクは下の段へ。マスに入る数は限られるので、これからの予定・タスクを先に見せる（D-216）
      for (const t of [...day.tasks].sort((a, b) => !!a.done - !!b.done)) bands.push({ col: i, len: 1, text: t.title, color: RingColors.of('task'), task: true, done: !!t.done });
    });
    bands.sort((a, b) => a.col - b.col || b.len - a.len); // 同じ日に始まるものは、長い帯を上の段に
    for (const x of bands) {
      const span = days.slice(x.col, x.col + x.len);
      let lane = 0;
      while (span.some((d) => d.lanes[lane])) lane++;
      for (const d of span) d.lanes[lane] = x;
      // 前の週から続く・次の週へ続く帯は、その側の角を丸めない
      x.before = x.allDay && x.col === 0 && plansOn(dayAt(first, -1)).some((e) => sameBand(x, e));
      x.after = x.allDay && x.col + x.len === 7 && plansOn(dayAt(first, 7)).some((e) => sameBand(x, e));
    }
    return days;
  }
  const count = (name, list) => (list.length ? `${name}${list.length}件` : '');
  function cell({ date, events, tasks, lanes }, col, now) {
    const b = document.createElement('button');
    b.type = 'button';
    const today = dateStr(date) === dateStr(now);
    const picked = dateStr(date) === dateStr(selected);
    b.className = 'cal-cell' + (date.getMonth() !== cursor.getMonth() ? ' out' : '') + (today ? ' today' : '') + (Routine.typeOf(date) === 'holiday' ? ' off' : '');
    b.dataset.date = dateStr(date);
    b.setAttribute('aria-pressed', String(picked));
    b.setAttribute('aria-label', `${today ? '今日 ' : ''}${dayLabel(date)} 予定${events.length}件${count(' タスク', tasks.filter((t) => !t.done))}${count(' 完了したタスク', tasks.filter((t) => t.done))}`);
    const num = document.createElement('span');
    num.className = 'cal-date';
    num.textContent = String(date.getDate());
    b.append(num);
    // その日だけ区分を変えた日（D-190）：いつもは休日の出勤日に「出」、休みの日に「休」。足した型（D-251）は名前の1文字め、型の日を平日にしたら「平」
    const own = Routine.load().days[dateStr(date)];
    if (own) {
      const mark = document.createElement('span');
      mark.className = 'cal-daytype';
      mark.textContent = own === 'holiday' ? '休' : own !== 'weekday' ? [...Routine.nameOf(own)][0] : Routine.usualTypeOf(date) === 'holiday' ? '出' : '平';
      num.append(mark);
      b.setAttribute('aria-label', `${b.getAttribute('aria-label')} この日だけ${Routine.nameOf(own)}`);
    }
    for (let lane = 0; lane < CELL_TAGS; lane++) {
      const x = lanes[lane];
      const tag = document.createElement('span');
      if (x && x.col === col) { // 帯は始まりの日のマスに置き、続く日の上まで伸ばす
        tag.className = `cal-tag hue ${x.color}` + (x.task ? ' task' : '') + (x.done ? ' done' : '') + (x.before ? ' before' : '') + (x.after ? ' after' : '');
        tag.style.setProperty('--n', x.len);
        tag.textContent = x.text;
      } else tag.className = 'cal-gap'; // 続きの帯が通る段・空いている段
      b.append(tag);
    }
    const rest = lanes.slice(CELL_TAGS).filter(Boolean).length;
    if (rest) {
      const more = document.createElement('span');
      more.className = 'cal-more';
      more.textContent = `+${rest}`;
      b.append(more);
    }
    b.addEventListener('click', () => {
      selected = date;
      if (date.getMonth() !== cursor.getMonth()) cursor = new Date(date.getFullYear(), date.getMonth(), 1);
      render(new Date(), true);
    });
    return b;
  }
  // 選んだ日の予定の行：1日の一覧と同じ行に、予定の色の線と、続く終日の期間を足す
  function monthRow(e, now, next) {
    const li = row(e, now, next);
    li.classList.add('hue', RingColors.ofEvent(e.ref));
    if (e.allDay && e.ref && e.ref.endDate !== e.ref.date) {
      const title = li.querySelector('.schedule-title');
      let sub = title.querySelector('.event-sub');
      if (!sub) { sub = document.createElement('small'); sub.className = 'event-sub'; title.append(sub); }
      const span = document.createElement('span');
      span.textContent = `${labelShort(parseDay(e.ref.date))}〜${labelShort(parseDay(e.ref.endDate))}`;
      sub.prepend(span);
    }
    return li;
  }
  function renderMonth(now) {
    $('cal-title').textContent = `${cursor.getFullYear()}年${cursor.getMonth() + 1}月`;
    const first = dayAt(cursor, -cursor.getDay()); // 日曜はじまり
    const daysInMonth = new Date(cursor.getFullYear(), cursor.getMonth() + 1, 0).getDate();
    const weeks = Math.ceil((cursor.getDay() + daysInMonth) / 7);
    const cells = [];
    for (let w = 0; w < weeks; w++) cells.push(...weekOf(dayAt(first, w * 7)).map((day, i) => cell(day, i, now)));
    $('cal-grid').replaceChildren(...cells);

    const next = nextEvent(now);
    $('cal-day-title').textContent = dayLabel(selected);
    renderDayType();
    const rows = [...dueTasks(selected).map((t) => taskRow(t)), ...plansOn(selected).map((e) => monthRow(e, now, next))];
    $('cal-day-list').replaceChildren(...(rows.length ? rows : [noneRow()]));
  }
  // ---------- その日だけの区分（D-190） ----------
  // 足した型（D-251）があれば、平日・休日の右に並べる（その分、日付の下の行に移す）。なければ今までどおり
  const typeBox = $('cal-daytype');
  // 下の1行は、いつもの区分と違う日だけ（D-203）。変えた直後の知らせも兼ねる
  function renderDayType() {
    const type = Routine.typeOf(selected), usual = Routine.usualTypeOf(selected);
    const r = Routine.load();
    typeBox.parentElement.classList.toggle('many', r.types.length > 0);
    for (const b of [...typeBox.querySelectorAll('[data-daytype^="t"]')]) b.remove();
    typeBox.append(...r.types.map((t) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'cut-btn quiet chip';
      b.dataset.daytype = t.id;
      b.textContent = t.name;
      return b;
    }));
    for (const b of typeBox.children) b.setAttribute('aria-pressed', String(b.dataset.daytype === type));
    $('cal-daytype-status').textContent = type === usual ? '' : `この日だけ${Routine.nameOf(type, r)}（いつもは${Routine.nameOf(usual, r)}）`;
  }
  typeBox.addEventListener('click', (e) => {
    const b = e.target.closest('[data-daytype]');
    if (!b || b.dataset.daytype === Routine.typeOf(selected)) return;
    if (!Routine.setDayType(selected, b.dataset.daytype)) { $('cal-daytype-status').textContent = SAVE_FAILED; Sound.play('open'); return; }
    Sound.play('select');
    window.dispatchEvent(new Event('routinechange')); // ホームの記録ボタン・声掛けの予約・予定の画面を決め直す
  });
  // ---------- 1日の輪（D-108） ----------
  // 描く順（あとのものが上）と色（D-111。そのほかは置いたときに選んだ色）
  const order = { sleep: 0, work: 1, meal: 2, bath: 2, task: 3, free: 3, other: 3, event: 4 };
  const colorOf = (b) => (b.kind === 'other' ? (RING_COLORS[b.block && b.block.color] ? b.block.color : 'c6') : b.kind === 'event' ? RingColors.ofEvent(b.ref) : RingColors.of(b.kind));
  const SVG = 'http://www.w3.org/2000/svg';
  const RING = { c: 160, r0: 86, r1: 134, label: 150 }; // 輪の太さ 48（D-133）
  const SUB_W = 150; // 中央の名前の行に使える幅（輪の内側）
  // 輪の縮み（D-264）：背の低い端末では輪の幅（CSS の --size-day-ring）が 320 → 260 になる。輪の座標は 320 四方のままなので、
  // 札・数字・つまみの寸法をこの値で割って、見える大きさと押せる大きさを変えない
  const ringScale = () => parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--size-day-ring')) / 320 || 1;
  const LIFE_MIN = 30; // 食事・入浴の長さが取れないときの長さ（ふだんは設定の長さ。D-155）
  function svg(tag, attrs = {}) {
    const e = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    return e;
  }
  const pt = (min, r) => { const a = (min / 1440) * 2 * Math.PI - Math.PI / 2; return [RING.c + r * Math.cos(a), RING.c + r * Math.sin(a)]; };
  function arc(m0, m1, r0 = RING.r0, r1 = RING.r1, at = pt, k = 1) { // at・k：輪の座標を画面の座標に直すとき（D-261）
    const span = Math.min(m1 - m0, 1439.9);
    const large = span > 720 ? 1 : 0;
    const [x0, y0] = at(m0, r1), [x1, y1] = at(m0 + span, r1), [x2, y2] = at(m0 + span, r0), [x3, y3] = at(m0, r0);
    return `M${x0} ${y0}A${r1 * k} ${r1 * k} 0 ${large} 1 ${x1} ${y1}L${x2} ${y2}A${r0 * k} ${r0 * k} 0 ${large} 0 ${x3} ${y3}Z`;
  }
  // 'HH:MM' → その日（朝4時区切りの日）の時点。深夜0〜4時は次の暦日
  function routineAt(day, hhmm) {
    if (!hhmm) return null;
    const [h, m] = hhmm.split(':').map(Number);
    const d = new Date(day);
    if (h < DAY_STARTS_AT) d.setDate(d.getDate() + 1);
    d.setHours(h, m, 0, 0);
    return d.getTime();
  }
  // その暦日（0〜24時）に描く弧：{ kind, title, start, end, ref?, routine? }。重なるものは後ろのものが上に描かれる
  function dayBlocks(date) {
    const d0 = startOfDay(date).getTime(), d1 = addDays(startOfDay(date), 1).getTime();
    const out = [];
    // cut：その日の0時・24時で切った端（毎日の時刻の端を動かせるかどうか。D-126）
    const push = (b) => { const start = Math.max(b.start, d0), end = Math.min(b.end, d1); if (end > start) out.push({ ...b, start, end, cut: { start: b.start < d0, end: b.end > d1 } }); };
    const key = dateStr(date);
    // 記録が予定と1時間以上ずれたものは記録の時刻で描く（表示だけ。D-158。actual.js）。fixed：記録で決まった端（動かせない）
    const shown = (day) => Actual.shownFor(day);
    for (const day of [addDays(startOfDay(date), -1), startOfDay(date)]) { // 前の日の就寝〜この日の起床、この日の就寝〜次の日の起床
      const a = shown(day), z = shown(addDays(day, 1));
      const sleep = routineAt(day, a.times.sleep);
      const wake = routineAt(addDays(day, 1), z.times.wake);
      // rt：毎日の時刻のどの項目か（端ごと。その日だけの変更に書く。D-126）
      const rt = { key: `sleep:${dateStr(day)}`, start: { day: dateStr(day), id: 'sleep' }, end: { day: dateStr(addDays(day, 1)), id: 'wake' } };
      if (sleep !== null && wake !== null && wake > sleep) push({ kind: 'sleep', title: '睡眠', start: sleep, end: wake, rt, fixed: { start: Boolean(a.moved.sleep), end: Boolean(z.moved.wake) } });
    }
    const today = shown(startOfDay(date)), t = today.times;
    const ws = routineAt(startOfDay(date), t.work_start), we = routineAt(startOfDay(date), t.work_end);
    if (ws !== null && we !== null && we > ws) push({ kind: 'work', title: DAYTIME.band, start: ws, end: we, rt: { key: 'work', start: { day: key, id: 'work_start' }, end: { day: key, id: 'work_end' } },
      fixed: { start: Boolean(today.moved.work_start), end: Boolean(today.moved.work_end) } });
    for (const [id, title] of [['breakfast', '朝食'], ['lunch', '昼食'], ['dinner', '夕食'], ['bath', '入浴']]) {
      const at = routineAt(startOfDay(date), t[id]);
      const len = today.len[id] || LIFE_MIN; // 設定の長さ（D-155）。その日だけ変えられる（D-129）
      const mv = Boolean(today.moved[id]);
      if (at !== null) push({ kind: id === 'bath' ? 'bath' : 'meal', title, start: at, end: at + len * 60000, routine: { id, title, day: key }, rt: { key: id, start: { day: key, id }, end: { day: key, id, len: true } },
        fixed: { start: mv, end: mv } });
    }
    for (const b of Blocks.on(date)) push({ kind: b.kind, title: b.title, ...Blocks.range(b), block: b }); // 輪に置いた時間（D-112）
    for (const e of SampleData.eventsOn(date)) {
      if (e.kind !== 'event' || e.allDay) continue;
      const start = e.ref ? e.ref.start : e.at.getTime();
      const end = e.ref ? Math.max(e.ref.end, start) : start + 60 * 60000;
      push({ kind: 'event', title: e.title, start, end, ref: e.ref || null });
    }
    return out;
  }
  // ---------- 輪の上で動かす（D-124） ----------
  const SNAP = 5; // 分
  // 選んでいる予定 { key, date, kind, title, start, end, orig: { start, end }, ref, block, rt, routine, movable, canMove, handles, bounds }
  // orig は保存してある時刻。長押しで選び（D-129）、離したらすぐ保存する（D-127）
  let sel = null;
  let saving = false;
  let selSeg = null; // その弧の要素（描き直すたびに取り直す）
  let dragged = false;
  const keyOf = (b) => (b.kind === 'event' ? `e:${b.ref ? b.ref.id || '' : ''}:${b.title}:${b.ref ? b.ref.start : b.start}` : b.block ? `b:${b.block.id}` : b.rt ? `r:${b.rt.key}` : null);
  // 毎日の時刻の端が取れる範囲：その日（朝4時〜次の日の朝4時の手前）の中。深夜0〜4時は次の暦日の時点になるので、それを越えると別の日の時刻になってしまう
  function edgeRange(edge, d0) {
    const lo = parseDay(edge.day).getTime() + DAY_STARTS_AT * 3600000;
    return [Math.max(d0, lo), Math.min(d0 + 1440 * 60000, lo + 1440 * 60000 - SNAP * 60000)];
  }
  // 輪の上の位置 → その日の何分か。輪から遠い所は null
  function minuteAt(root, e, loose = false) {
    const r = root.getBoundingClientRect();
    const x = ((e.clientX - r.left) / r.width) * 320 - RING.c, y = ((e.clientY - r.top) / r.height) * 320 - RING.c;
    const dist = Math.hypot(x, y);
    if (!loose && (dist < RING.r0 - 8 || dist > RING.r1 + 12)) return null;
    return ((Math.atan2(y, x) + Math.PI / 2 + 2 * Math.PI) % (2 * Math.PI)) / (2 * Math.PI) * 1440;
  }
  function select(b, date) {
    const d0 = startOfDay(date).getTime(), whole = [d0, d0 + 1440 * 60000];
    const movable = b.kind === 'event' ? Boolean(b.ref && b.ref.editable) : true;
    let handles = ['start', 'end'], canMove = true, bounds = { start: whole, end: whole };
    if (b.rt) { // 毎日の時刻（D-126）：0時・24時で切れていない端だけ伸び縮み、両端が見えていれば動かせる。食事・入浴の終わりの端は長さ（D-129）
      const fx = b.fixed || {}; // 記録の時刻で描いた端・ずらした帯は動かさない（D-158）
      handles = handles.filter((n) => !b.cut[n] && !fx[n]);
      canMove = !b.cut.start && !b.cut.end && !fx.start && !fx.end;
      bounds = { start: b.cut.start ? whole : edgeRange(b.rt.start, d0), end: b.rt.end && !b.rt.end.len && !b.cut.end ? edgeRange(b.rt.end, d0) : whole };
    }
    sel = { key: keyOf(b), date: dateStr(date), kind: b.kind, title: b.title, start: b.start, end: b.end, orig: { start: b.start, end: b.end }, ref: b.ref || null, block: b.block || null,
      rt: b.rt || null, routine: b.routine || null, movable, canMove, handles, bounds };
    render(new Date(), true);
  }
  function clearSel() { sel = null; render(new Date(), true); }
  // つまみの位置（分）。短い弧は、つまみを弧の外へずらして、真ん中を持って動かせる所を残す（D-129。押せる所は直径44px＝弧の約45分）。縮めた輪では、同じ幅が長い時間にあたる（D-264）
  function handleMin(name, d0) {
    const len = (sel.end - sel.start) / 60000, apart = 90 / ringScale(), pad = Math.min((apart - 30) / 2, Math.max(0, (apart - len) / 2));
    return (sel[name] - d0) / 60000 + (name === 'start' ? -pad : pad);
  }
  // つまみ W2（D-133）：輪の向きに長い六角形の白い札。その時刻の向きに回して置く
  const handleAt = (m) => { const [x, y] = pt(m, (RING.r0 + RING.r1) / 2); return `translate(${x} ${y}) rotate(${(m / 1440) * 360 - 90}) scale(${1 / ringScale()})`; };
  function edgeLine(line, m) {
    const [x1, y1] = pt(m, RING.r0 - 3), [x2, y2] = pt(m, RING.r1 + 3);
    line.setAttribute('x1', x1); line.setAttribute('y1', y1); line.setAttribute('x2', x2); line.setAttribute('y2', y2);
  }
  function drawHandles(root, d0) {
    if (!sel.movable) return;
    for (const name of ['start', 'end']) { // 弧の端に、輪をまたぐ白い細い線
      const line = svg('line', { class: 'ring-edge', 'data-edge': name });
      edgeLine(line, (sel[name] - d0) / 60000);
      root.append(line);
    }
    const L = 14, W = 5.5;
    for (const name of sel.handles) {
      const g = svg('g', { class: 'ring-handle', 'data-drag': name, transform: handleAt(handleMin(name, d0)) });
      // 見える札は小さめ、押せる所は指の大きさ（半径22＝直径44px。縮めた輪でも同じ大きさ：handleAt）
      g.append(svg('circle', { cx: 0, cy: 0, r: 22, class: 'ring-handle-hit', 'data-drag': name }),
        svg('polygon', { points: `${-L},0 ${-L + W},${-W} ${L - W},${-W} ${L},0 ${L - W},${W} ${-L + W},${W}`, class: 'ring-handle-dot', 'data-drag': name }),
        svg('line', { x1: -7, y1: 0, x2: 7, y2: 0, class: 'ring-handle-groove' }));
      root.append(g);
    }
  }
  // 重なり：ほかの予定と輪に置いた時間（毎日の時刻は数えない。毎日の時刻を動かすときは出さない）
  function overlaps(blocks) {
    if (sel.rt) return [];
    return blocks.filter((b) => (b.kind === 'event' || b.block) && keyOf(b) !== sel.key && b.start < sel.end && sel.start < b.end).map((b) => b.title);
  }
  const span = (a, b) => `${hm(new Date(a))}〜${hm(new Date(b))}`;
  function durText(ms) { const m = Math.round(ms / 60000), h = Math.floor(m / 60); return h ? `${h}時間${m % 60 ? `${m % 60}分` : ''}` : `${m}分`; }
  // 選んでいるときの見た目（D-129：下の欄は出さない）。ほかの予定と重なる弧は印を付け、輪の中央に名前と時刻を出す
  function paintSel(root, blocks) {
    if (!sel || !selSeg) return;
    selSeg.classList.toggle('overlap', overlaps(blocks).length > 0);
    const center = root.querySelector('.ring-center'), sub = root.querySelector('.ring-sub');
    if (center) { center.textContent = span(sel.start, sel.end); center.setAttribute('font-size', 21); } // 長いので小さく（輪の内側に収める）
    if (sub) {
      sub.textContent = `${sel.title}（${durText(sel.end - sel.start)}）`;
      const fs = 12 / ringScale(); // 縮めた輪でも同じ大きさに見せる。輪の内側に入りきらない長い名前だけ、輪に合わせて小さくする（D-264）
      sub.setAttribute('font-size', fs);
      sub.setAttribute('font-size', Math.max(12, Math.min(fs, (fs * SUB_W) / sub.getComputedTextLength())));
    }
  }
  function startDrag(root, e, d0, blocks) {
    if (!sel || !sel.movable || saving || sel.date !== dateStr(new Date(d0))) return false;
    const target = e.target.closest ? e.target.closest('[data-drag], .ring-seg.selected') : null;
    if (!target) return false;
    const mode = target.dataset.drag || 'move';
    if (mode === 'move' && !sel.canMove) return false;
    const startMin = minuteAt(root, e, true);
    const base = { start: sel.start, end: sel.end };
    e.preventDefault();
    root.setPointerCapture(e.pointerId);
    const snap = (m) => Math.round(m / SNAP) * SNAP;
    const day0 = d0, day1 = d0 + 1440 * 60000;
    // つまみが1時間の目盛りをまたいだら、ごく短い音（R8。120ms に1回まで）。動かしているのは始まり（移動・始まりのつまみ）か終わり
    const edgeKey = mode === 'end' ? 'end' : 'start';
    const hourOf = () => Math.floor((sel[edgeKey] - d0) / 3600000);
    let hour = hourOf();
    const move = (ev) => {
      let m = minuteAt(root, ev, true);
      // 0時をまたいで回り込んだときは、近いほうに直す
      let delta = m - startMin;
      if (delta > 720) delta -= 1440; else if (delta < -720) delta += 1440;
      const dms = snap(delta) * 60000;
      const B = sel.bounds;
      const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), hi);
      if (mode === 'start') sel.start = clamp(base.start + dms, B.start[0], Math.min(B.start[1], sel.end - SNAP * 60000));
      else if (mode === 'end') sel.end = clamp(base.end + dms, Math.max(B.end[0], sel.start + SNAP * 60000), B.end[1]);
      else {
        const len = base.end - base.start;
        const s = clamp(base.start + dms, Math.max(B.start[0], B.end[0] - len, day0), Math.min(B.start[1], B.end[1] - len, day1 - len));
        sel.start = s; sel.end = s + len;
      }
      dragged = true;
      if (hourOf() !== hour) { hour = hourOf(); Sound.play('tick'); }
      selSeg.setAttribute('d', arc((sel.start - d0) / 60000, (sel.end - d0) / 60000));
      for (const g of root.querySelectorAll('.ring-handle')) g.setAttribute('transform', handleAt(handleMin(g.dataset.drag, d0)));
      for (const line of root.querySelectorAll('.ring-edge')) edgeLine(line, (sel[line.dataset.edge] - d0) / 60000);
      paintSel(root, blocks);
    };
    const up = () => {
      setTimeout(() => { dragged = false; }, 0); // 離した直後の押した扱いだけを無視する（そのあとの押す操作は効く）
      root.removeEventListener('pointermove', move);
      root.removeEventListener('pointerup', up);
      root.removeEventListener('pointercancel', up);
      const changed = sel && (sel.start !== sel.orig.start || sel.end !== sel.orig.end);
      if (changed && practice) { practice.moved = true; practice.on.moved(); render(new Date(), true); } // 練習は保存しない（D-261）
      else if (changed) saveSel(); // 離したらすぐ保存（D-127）
      else render(new Date(), true);
    };
    root.addEventListener('pointermove', move);
    root.addEventListener('pointerup', up);
    root.addEventListener('pointercancel', up);
    return true;
  }
  // 今の sel の時刻を保存する。保存できたら、描き直した輪の同じものを選び直す（続けて動かせる・元に戻せる）。できなければ保存前の時刻に戻す
  async function saveSel() {
    if (!sel || saving) return;
    const s = sel;
    saving = true;
    let ok = false;
    try {
      if (s.kind === 'event') {
        const r = s.ref; // 輪の上で動かしたときは、くり返しの予定も「この回だけ」（D-166 ④）
        Calendar.update(r.id, { title: r.title, memo: r.memo, color: r.color, allDay: false, date: dateStr(new Date(s.start)), start: hm(new Date(s.start)), end: hm(new Date(s.end)), repeat: r.repeat }, 'one');
      } else if (s.rt) { // 毎日の時刻：その日だけの変更に書く（平日・休日の時刻と同じなら上書きを消す。D-126）
        for (const name of ['start', 'end']) {
          const edge = s.rt[name];
          if (!edge || edge.len || s[name] === s.orig[name]) continue;
          const day = parseDay(edge.day);
          const v = hm(new Date(s[name]));
          if (!Routine.setOverride(day, edge.id, v === Routine.baseTimesFor(day)[edge.id] ? undefined : v)) throw new Error(SAVE_FAILED);
        }
        const len = s.rt.end && s.rt.end.len ? Math.round((s.end - s.start) / 60000) : null; // 食事・入浴の長さ（D-129）
        if (len !== null && len !== Math.round((s.orig.end - s.orig.start) / 60000)
          && !Routine.setLength(parseDay(s.rt.end.day), s.rt.end.id, len)) throw new Error(SAVE_FAILED);
      } else if (!Blocks.put({ ...s.block, start: hm(new Date(s.start)), end: hm(new Date(s.end)) })) throw new Error(SAVE_FAILED);
      $('routine-msg').className = 'status ok';
      // 前の時刻 → 新しい時刻（D-133。取り消すボタンは付けない）
      const when = (a, b) => (s.rt && !s.rt.end ? hm(new Date(a)) : span(a, b));
      $('routine-msg').textContent = `${s.rt ? `${labelShort(parseDay(s.date))}の${s.title}` : `「${s.title}」`}を ${when(s.orig.start, s.orig.end)} → ${when(s.start, s.end)} にしました`;
      ok = true;
      Sound.play('decide'); // 離して時間が変わった（R8）
    } catch (err) {
      $('routine-msg').className = 'status ng';
      $('routine-msg').textContent = err.message;
      Sound.play('open'); // 保存できなかった（R8）
      s.start = s.orig.start; s.end = s.orig.end;
    }
    saving = false;
    if (sel !== s) return; // 保存している間にほかを選んだ
    if (ok) { // 描き直した輪の同じものを選び直す（予定は始まりの時刻が名前の一部なので、id で探す）
      const date = parseDay(s.date);
      const same = (b) => (s.kind === 'event' ? b.kind === 'event' && b.ref && b.ref.id === s.ref.id
        : s.block ? b.block && b.block.id === s.block.id : b.rt && b.rt.key === s.rt.key);
      const again = dayBlocks(date).find(same);
      sel = null;
      if (again && !s.drop) select(again, date); // 保存の途中で輪の外を押していたら、選び直さない（D-131）
      if (s.rt) window.dispatchEvent(new Event('routinechange')); // ホームの記録ボタン・声掛けの予約も、変えた時刻に合わせる（予定の画面もこれで描き直す）
      else render(new Date(), true);
    } else render(new Date(), true);
  }
  // 押したものを直す・入れる画面（D-129）：予定は予定の画面、食事・入浴は「その日だけ変える」、睡眠・仕事はその時刻に予定などを入れる、輪に置いた時間はその画面
  function openItem(b, date, min, blocks) {
    if (b.kind === 'event') { if (b.ref && b.ref.editable) openForm(b.ref); } else if (b.routine) RoutineDay.open(b.routine);
    else if (b.rt) openSlotAt(date, min, blocks);
    else if (b.block) Slot.open(date, b.block);
  }
  const LONG_PRESS = 450; // ms。長押しで選ぶ（伸び縮み・移動のつまみを出す）
  // 輪の外を押したら選ぶのをやめる（D-131）。動かした時刻は離したときに保存済みなので、つまみを消して確定の見た目にする。
  // 押したもの（ボタンなど）の動きを先に済ませるよう、押した所より後（document の click）で外す
  document.addEventListener('click', (e) => {
    if (!sel || practice || (e.target instanceof Element && e.target.closest('#day-ring'))) return;
    if (saving) sel.drop = true; else clearSel();
  });

  // ---------- 初めての人の練習（D-261。案内の表示は guide.js） ----------
  // 今日の輪で、動かせるものを1つだけ動かしてもらう。動かした時刻はどこにも保存せず、声掛けの予約も変えない
  let practice = null; // { key, moved, on: { drawn, moved, refused } }
  const PRACTICE_MIN = 75; // 分。短い項目でも、名前の札が欠けず、指で押せる幅を明るく残す
  const PRACTICE_FIRST = ['lunch', 'dinner', 'breakfast', 'bath']; // この順に探し、なければほかの動かせるもの
  function practiceBlock(blocks) {
    const free = (b) => (b.rt ? !b.cut.start && !b.cut.end && !(b.fixed && (b.fixed.start || b.fixed.end)) : b.kind !== 'event' || Boolean(b.ref && b.ref.editable));
    const onTop = (b) => blocks.every((o) => o === b || order[o.kind] < order[b.kind] || o.end <= b.start || o.start >= b.end); // 上に何も重なっていない
    const rank = (b) => { const i = PRACTICE_FIRST.indexOf(b.routine && b.routine.id); return i < 0 ? PRACTICE_FIRST.length : i; };
    return blocks.filter((b) => free(b) && onTop(b)).sort((a, b) => rank(a) - rank(b))[0] || null;
  }
  // 始める。動かせるものがなければ null。「月」を開いていた人にも「1日」を見せる（選んだ見せ方は変えず、次に開いたら「月」に戻す）
  function startPractice(on) {
    const b = practiceBlock(dayBlocks(startOfDay(new Date())));
    if (!b) return null;
    if (mode !== 'day') { mode = 'day'; backToMonth = true; }
    dayShown = startOfDay(new Date());
    sel = null;
    practice = { key: keyOf(b), moved: false, on };
    render(new Date(), true);
    return { title: b.title, area: practiceArea, end: () => { const done = practice.moved; practice = null; clearSel(); if (done) say.react('schedule_practice.done'); } };
  }
  const canPractice = () => Boolean(practiceBlock(dayBlocks(startOfDay(new Date()))));
  let backToMonth = false;
  function practiceSpan(b, d0) {
    const m0 = (b.start - d0) / 60000, m1 = (b.end - d0) / 60000, pad = Math.max(SNAP, (PRACTICE_MIN / ringScale() - (m1 - m0)) / 2);
    return [m0 - pad, m1 + pad];
  }
  // 明るく残す所（画面の座標）：選ぶ前はその弧だけ、選んだあとは動かす先が見えるように輪の全体。box は輪の全体
  function practiceArea() {
    const box = $('day-ring').firstElementChild.getBoundingClientRect(), k = box.width / 320, d0 = dayShown.getTime();
    const b = dayBlocks(dayShown).find((x) => keyOf(x) === practice.key);
    const R = RING.c * k;
    if (sel || !b) return { box, path: `M${box.left} ${box.top + R}a${R} ${R} 0 1 1 ${R * 2} 0a${R} ${R} 0 1 1 ${-R * 2} 0Z` };
    const at = (m, r) => { const [x, y] = pt(m, r); return [box.left + x * k, box.top + y * k]; };
    const [m0, m1] = practiceSpan(b, d0);
    return { box, at: at((m0 + m1) / 2, RING.r1)[0], path: arc(m0, m1, RING.r0 - 4, RING.r1 + 4, at, k) }; // at：三角が指す所
  }

  function renderDay(now) {
    selSeg = null;
    const date = dayShown;
    const d0 = date.getTime();
    const isToday = dateStr(date) === dateStr(now);
    $('day-title').textContent = labelShort(date); // 今日かどうかは「今日」のボタンで示す（D-133）
    $('day-today').setAttribute('aria-pressed', String(isToday));
    if (isToday) $('day-today').setAttribute('aria-current', 'date'); else $('day-today').removeAttribute('aria-current');
    const blocks = dayBlocks(date);
    const K = ringScale();
    const root = svg('svg', { viewBox: '0 0 320 320', class: 'day-ring-svg', role: 'img', 'aria-label': `${dayLabel(date)}の1日の輪。${blocks.map((b) => `${b.title} ${hm(new Date(b.start))}〜${hm(new Date(b.end))}`).join('、') || '予定なし'}` });
    root.append(svg('path', { d: arc(0, 1439.99), class: 'ring-seg empty' }));
    // 空き時間（D-122）：何も入っていない時間を、斜線の模様で出す（8色の見本のどれとも違う見た目）。2時間以上なら「空き」と書く
    const defs = svg('defs');
    const pat = svg('pattern', { id: 'ring-gap-pat', patternUnits: 'userSpaceOnUse', width: 6, height: 6, patternTransform: 'rotate(45)' });
    pat.append(svg('rect', { width: 6, height: 6, class: 'gap-bg' }), svg('line', { x1: 0, y1: 0, x2: 0, y2: 6, class: 'gap-line' }));
    const grad = svg('linearGradient', { id: 'ring-handle-grad', x1: 0, y1: 0, x2: 0, y2: 1 }); // つまみの札の幅の向きに白→生成り
    grad.append(svg('stop', { offset: 0, class: 'ring-handle-top' }), svg('stop', { offset: 1, class: 'ring-handle-bottom' }));
    const shadow = svg('filter', { id: 'ring-handle-shadow', x: '-50%', y: '-50%', width: '200%', height: '200%' });
    shadow.append(svg('feDropShadow', { dx: 0, dy: 1, stdDeviation: 1.3, class: 'ring-handle-fe' }));
    defs.append(pat, grad, shadow);
    root.append(defs);
    const covered = blocks.map((b) => [(b.start - d0) / 60000, (b.end - d0) / 60000]).sort((a, c) => a[0] - c[0]);
    let from = 0;
    const gaps = [];
    for (const [a, c] of [...covered, [1440, 1440]]) {
      if (a > from + 1) gaps.push([from, a]);
      from = Math.max(from, c);
    }
    for (const [a, c] of gaps) {
      root.append(svg('path', { d: arc(a, Math.min(c, 1439.99)), class: 'ring-seg gap', fill: 'url(#ring-gap-pat)' }));
      if (c - a >= 120) {
        const [x, y] = pt((a + c) / 2, (RING.r0 + RING.r1) / 2);
        const t = svg('text', { x, y, class: 'ring-name gap-name', 'font-size': 10 / K, 'text-anchor': 'middle', 'dominant-baseline': 'central' });
        t.textContent = '空き';
        root.append(t);
      }
    }
    const labels = [];
    for (const b of [...blocks].sort((a, c) => order[a.kind] - order[c.kind])) {
      const k = keyOf(b);
      const moving = sel && k === sel.key && sel.date === dateStr(date); // 選んで動かしている予定は、保存前の新しい時刻で描く（D-124）
      const m0 = ((moving ? sel.start : b.start) - d0) / 60000, m1 = ((moving ? sel.end : b.end) - d0) / 60000;
      const seg = svg('path', { d: arc(m0, m1), class: `ring-seg ${b.kind} ${colorOf(b)}` });
      if (k) seg.dataset.key = k;
      if (sel && k === sel.key) { seg.classList.add('selected'); selSeg = seg; }
      root.append(seg);
      // 名前の札の位置：上に重なるもの（睡眠・仕事の上の予定や食事）を除いた、いちばん長い所の真ん中
      const bs = moving ? sel.start : b.start, be = moving ? sel.end : b.end;
      const covers = blocks.filter((o) => order[o.kind] > order[b.kind] && o.end > bs && o.start < be && keyOf(o) !== (sel && sel.key)).sort((x, y) => x.start - y.start);
      let best = [bs, bs], from = bs;
      for (const o of [...covers, { start: be, end: be }]) {
        if (o.start - from > best[1] - best[0]) best = [from, Math.min(o.start, be)];
        from = Math.max(from, o.end);
      }
      const l0 = (best[0] - d0) / 60000, l1 = (best[1] - d0) / 60000;
      if (l1 - l0 >= SNAP) labels.push({ m: (l0 + l1) / 2, w: l1 - l0, title: b.title, color: colorOf(b), key: k, sleep: b.kind === 'sleep' });
    }
    // 名前はすべて横書きの角丸の札（D-133）。広いものから置き、ほかの札と重なれば半径の向きに +13 → −13 → +26 → −26 とずらし、どこも重なれば出さない。
    // 選んでいる間は、選んだ予定の札と、つまみの近く（半径26以内）の札は出さない
    const editing = sel && sel.movable && sel.date === dateStr(date);
    const grips = editing ? sel.handles.map((n) => pt(handleMin(n, d0), (RING.r0 + RING.r1) / 2)) : [];
    const CHIP_H = 17 / K, CHIP_FS = 11.5 / K, CHIP_NEAR = 26 / K;
    for (const t of root.querySelectorAll('.gap-name')) if (grips.some(([x, y]) => Math.hypot(t.getAttribute('x') - x, t.getAttribute('y') - y) < CHIP_NEAR)) t.remove(); // 「空き」も同じ
    const boxes = [{ x: RING.c, y: RING.c + 10, w: 140, h: 76 }]; // 中央の時刻と名前の行には重ねない
    for (let h = 0; h < 24; h += 3) { const [x, y] = pt(h * 60, RING.label); boxes.push({ x, y, w: 14 / K, h: 12 / K }); } // 時刻の数字にも重ねない
    const hit = (p) => boxes.some((q) => Math.abs(p.x - q.x) < (p.w + q.w) / 2 && Math.abs(p.y - q.y) < (p.h + q.h) / 2);
    let sleepShown = false;
    for (const n of labels.sort((x, y) => y.w - x.w)) {
      if (n.sleep && sleepShown) continue; // 朝と夜の睡眠は、広いほうにだけ書く
      if (editing && n.key === sel.key) continue;
      const label = n.title.length > 6 ? n.title.slice(0, 5) + '…' : n.title;
      const w = label.length * CHIP_FS + 10 / K;
      let p = null;
      for (const dr of [0, 13, -13, 26, -26].map((v) => v / K)) {
        const [x, y] = pt(n.m, (RING.r0 + RING.r1) / 2 + dr);
        const c = { x, y, w, h: CHIP_H };
        if (!hit(c)) { p = c; break; }
      }
      if (!p || grips.some(([x, y]) => Math.hypot(p.x - x, p.y - y) < CHIP_NEAR)) continue;
      boxes.push(p);
      if (n.sleep) sleepShown = true;
      root.append(svg('rect', { x: p.x - w / 2, y: p.y - CHIP_H / 2, width: w, height: CHIP_H, rx: 4.5 / K, class: `ring-chip ${n.color}` }));
      const text = svg('text', { x: p.x, y: p.y, class: 'ring-name', 'font-size': CHIP_FS, 'text-anchor': 'middle', 'dominant-baseline': 'central' });
      text.textContent = label;
      root.append(text);
    }
    for (let h = 0; h < 24; h++) { // 目盛りと、3時間ごとの数字
      const [x0, y0] = pt(h * 60, RING.r1 + 2), [x1, y1] = pt(h * 60, RING.r1 + (h % 3 ? 5 : 8));
      root.append(svg('line', { x1: x0, y1: y0, x2: x1, y2: y1, class: 'ring-tick' }));
      if (h % 3 === 0) {
        const [x, y] = pt(h * 60, RING.label);
        const t = svg('text', { x, y, class: 'ring-hour', 'font-size': 11 / K, 'text-anchor': 'middle', 'dominant-baseline': 'central' });
        t.textContent = String(h);
        root.append(t);
      }
    }
    const center = svg('text', { x: RING.c, y: RING.c - 6, class: 'ring-center', 'font-size': 40, 'text-anchor': 'middle', 'dominant-baseline': 'central' });
    const sub = svg('text', { x: RING.c, y: RING.c + 26, class: 'ring-sub', 'font-size': 12, 'text-anchor': 'middle', 'dominant-baseline': 'central' });
    if (isToday) { // 今の時刻：中央の時刻と、輪の上の金の印
      center.textContent = hm(now);
      const m = (now - d0) / 60000;
      const [x0, y0] = pt(m, RING.r0 - 6), [x1, y1] = pt(m, RING.r1 + 2);
      root.append(svg('line', { x1: x0, y1: y0, x2: x1, y2: y1, class: 'ring-now' }), svg('circle', { cx: x1, cy: y1, r: 4, class: 'ring-now-dot' }));
    } // 今日以外の日は中央に何も書かない。予定の件数も出さない（D-133）
    root.append(center, sub);
    // 選んだ予定（D-124）：両端に大きなつまみ。つまみで伸び縮み、弧を持って時間帯ごと動かす
    if (sel && sel.date === dateStr(date) && selSeg) drawHandles(root, d0);
    root.classList.toggle('editing', Boolean(practice || (sel && sel.movable && sel.date === dateStr(date))));
    // 押した所（D-129）：予定・輪に置いた時間・毎日の時刻は、押すと直す・入れる画面、長押しで選んで伸び縮み・移動。空いている所は何を入れるかを選ぶ
    const hitAt = (min) => { const at = d0 + min * 60000; return [...blocks].sort((a, c) => order[c.kind] - order[a.kind]).find((b) => b.start <= at && at < b.end); };
    root.addEventListener('click', (e) => {
      if (dragged) { dragged = false; return; } // ドラッグ・長押しのあとの押した扱いは無視
      if (practice) { practice.on.refused(); return; } // 練習では、押しただけでは何も開かない（D-261）
      const min = minuteAt(root, e);
      if (min === null) { if (sel) clearSel(); return; } // 輪の真ん中など、輪から離れた所を押しても選ぶのをやめる（D-131）
      const hit = hitAt(min);
      if (sel) { clearSel(); if (!hit) return; } // 選んでいるときに空いている所を押したら、選ぶのをやめるだけ
      if (hit) openItem(hit, date, min, blocks); else openSlotAt(date, min, blocks);
    });
    let press = null;
    const endPress = () => { if (press) { clearTimeout(press.timer); press = null; } };
    root.addEventListener('pointerdown', (e) => {
      dragged = false; // 新しく押したら、前のドラッグの印は消す（離した直後のタイマーより先に次の押す操作が届くことがある）
      endPress();
      const min = minuteAt(root, e);
      let hit = min === null ? null : hitAt(min);
      if (practice && !sel && min !== null) { // 練習：明るく残した所なら、その項目を押したことにする
        const b = blocks.find((x) => keyOf(x) === practice.key), [m0, m1] = b ? practiceSpan(b, d0) : [0, 0];
        hit = min >= m0 && min <= m1 ? b : null;
      }
      if (practice && (practice.moved || !(e.target.closest('[data-drag]') || (hit && keyOf(hit) === practice.key) || (sel && e.target.closest('.ring-seg.selected'))))) { dragged = true; practice.on.refused(); return; }
      if (startDrag(root, e, d0, blocks)) return;
      if (min === null) return;
      if (!hit || (hit.kind === 'event' && !(hit.ref && hit.ref.editable))) return; // 動かせない予定は選ばない
      press = { x: e.clientX, y: e.clientY, timer: setTimeout(() => { press = null; dragged = true; select(hit, date); Sound.play('cursor'); }, LONG_PRESS) }; // 長押しで選んだ（R8）
    });
    root.addEventListener('pointermove', (e) => { if (press && Math.hypot(e.clientX - press.x, e.clientY - press.y) > 10) endPress(); });
    for (const type of ['pointerup', 'pointercancel', 'pointerleave']) root.addEventListener(type, endPress);
    root.addEventListener('contextmenu', (e) => e.preventDefault()); // 長押しで出るメニューを出さない
    $('day-ring').replaceChildren(root);
    paintSel(root, blocks);
    // 下の一覧：その日の予定（毎日の時刻の出し方の設定に従う。行を押すと直す・その日だけ変える）
    const sec = document.createElement('section');
    sec.className = 'schedule-day';
    sec.dataset.date = dateStr(date);
    // タスクと、それ以外（終日の予定・テンプレートの時刻・時刻のある予定）の頭に小見出しを置く（D-264）。並び順は dayRows のまま（D-223）
    const rows = dayRows(date, now, nextEvent(now)), isTask = (li) => li.classList.contains('task-due');
    for (const [id, title, list] of [['day-tasks-title', isToday ? '今日のタスク' : 'タスク', rows.filter(isTask)], ['day-plans-title', '予定', rows.filter((li) => !isTask(li))]]) {
      if (!list.length) continue;
      const h = document.createElement('h3');
      h.id = id;
      h.className = 'day-group';
      h.textContent = title;
      const ul = document.createElement('ul');
      ul.className = 'schedule-list';
      ul.setAttribute('aria-labelledby', id);
      ul.append(...list);
      sec.append(h, ul);
    }
    $('schedule-days').replaceChildren(sec);
    if (practice) practice.on.drawn();
  }
  // 空いている所（と睡眠・仕事の時間）：何を入れるかを選ぶ（D-112）。押した時刻（30分単位）から1時間、次に何かある時刻の手前まで
  function openSlotAt(date, min, blocks) {
    const d0 = date.getTime();
    const startMin = Math.floor(min / 30) * 30;
    const nextBusy = blocks.filter((b) => b.kind !== 'sleep' && b.kind !== 'work' && b.start > d0 + startMin * 60000).map((b) => (b.start - d0) / 60000).sort((a, c) => a - c)[0];
    const endMin = Math.min(startMin + 60, nextBusy || Infinity, 1439);
    Slot.open(date, null, startMin, endMin);
  }
  // その日を「1日」で見せる（週次サマリーなどから。テストでも使う）
  function showDay(key) { dayShown = parseDay(key); setMode('day'); }
  function moveDay(n) { dayShown = addDays(dayShown, n); render(new Date(), true); }

  function moveMonth(n, now = new Date()) {
    cursor = new Date(cursor.getFullYear(), cursor.getMonth() + n, 1);
    // 今月なら今日、ほかの月なら1日を選ぶ
    selected = cursor.getFullYear() === now.getFullYear() && cursor.getMonth() === now.getMonth() ? startOfDay(now) : new Date(cursor);
    render(now, true);
  }

  // ---------- 切り替えと描き直し ----------
  let shownKey = null;
  function render(now = new Date(), force = false) {
    if (!cursor) { cursor = new Date(now.getFullYear(), now.getMonth(), 1); selected = startOfDay(now); }
    // 分が変わるか、表示・月・選んだ日が変わったときだけ作り直す（P3-04）
    if (!dayShown) dayShown = startOfDay(now);
    const key = [mode, hm(now), dateStr(now), dateStr(cursor), dateStr(selected), dateStr(dayShown), ringScale()].join('|');
    if (key === shownKey && !force) return;
    shownKey = key;
    $('schedule-month-view').hidden = mode !== 'month';
    $('schedule-day-view').hidden = mode !== 'day';
    $('schedule-mode-day').setAttribute('aria-pressed', String(mode === 'day'));
    $('schedule-mode-month').setAttribute('aria-pressed', String(mode === 'month'));
    say(sayKey(now));
    if (mode === 'day') renderDay(now); else renderMonth(now);
    foldMemos();
  }
  function setMode(next) {
    mode = next;
    backToMonth = false;
    try { localStorage.setItem(MODE_KEY, mode); } catch (_) {}
    render(new Date(), true);
  }

  // 色の見本のボタンを8つ並べる（輪に入れる「そのほか」と、予定の色で使う）
  function drawSwatches(box, picked, onPick) {
    box.replaceChildren(...Object.entries(RING_COLORS).map(([c, name]) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'swatch-btn';
      b.setAttribute('aria-label', name);
      b.setAttribute('aria-pressed', String(c === picked));
      const sw = document.createElement('span');
      sw.className = 'swatch ' + c;
      b.append(sw);
      b.addEventListener('click', () => onPick(c));
      return b;
    }));
  }

  // ---------- 輪の空いている所に入れる（D-112） ----------
  const SLOT_TASKS = 5; // 「やるタスク」にはじめに出す数
  const Slot = (() => {
    const dlg = $('slot');
    let day = null;     // 入れる日（0時）
    let editing = null; // 直している輪の時間（Blocks の1件）。新しく入れるときは null
    let kind = null;
    let taskId = null;
    let more = false;   // タスクを全部出しているか
    let color = 'c6';
    const hhmm = (min) => `${pad(Math.floor(min / 60))}:${pad(min % 60)}`;
    function setKind(k) {
      kind = k;
      for (const b of dlg.querySelectorAll('.slot-kinds [data-kind]')) b.setAttribute('aria-pressed', String(b.dataset.kind === k));
      $('slot-event-note').hidden = k !== 'event';
      $('slot-task').hidden = k !== 'task';
      $('slot-other').hidden = k !== 'other';
      $('slot-save').textContent = k === 'event' ? '次へ' : editing ? '保存' : '入れる';
    }
    function renderTasks() {
      // その日のタスクを先に、あとは期限の近い順。多いときは5件まで出し、残りは「ほか◯件」で開く
      const key = dateStr(day);
      const isHere = (t) => (t.plan || t.due) === key;
      const all = Tasks.sortOpen(Tasks.load()).sort((a, b) => isHere(b) - isHere(a));
      const shown = more || all.length <= SLOT_TASKS + 1 ? all : all.filter((t, i) => i < SLOT_TASKS || t.id === taskId);
      const rows = shown.map((t) => {
        const name = document.createElement('span');
        name.className = 'slot-task-name';
        name.textContent = t.title;
        const when = document.createElement('span');
        when.className = 'slot-task-when';
        const d = t.plan || t.due;
        when.textContent = !d ? '' : d === todayKey(new Date()) ? '今日' : `${labelShort(parseDay(d))}${t.plan ? '' : 'まで'}`;
        const b = taskButton([name, when], () => { taskId = t.id; showNew(false); renderTasks(); });
        b.setAttribute('aria-pressed', String(t.id === taskId));
        return b;
      });
      if (shown.length < all.length) {
        const b = taskButton([`ほか${all.length - shown.length}件 ▾`], () => { more = true; renderTasks(); });
        b.classList.add('slot-task-more');
        rows.push(b);
      }
      $('slot-tasks').replaceChildren(...rows);
    }
    function taskButton(parts, onPick) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'slot-task-row';
      b.append(...parts);
      b.addEventListener('click', onPick);
      return b;
    }
    // 新しいタスクの名前の欄を出す・しまう
    function showNew(on) {
      $('slot-task-add').hidden = on;
      $('slot-task-new').hidden = !on;
      if (!on) $('slot-task-new').value = '';
    }
    function renderColors() { drawSwatches($('slot-colors'), color, (c) => { color = c; renderColors(); }); }
    function open(date, block = null, startMin = 0, endMin = 60) {
      Sound.play('open'); // 画面・欄を開ける（D-145）
      day = startOfDay(date);
      editing = block;
      taskId = block && block.taskId ? block.taskId : null;
      color = block && block.color ? block.color : 'c6';
      $('slot-heading').textContent = block ? `${labelShort(day)}の${BLOCK_KINDS[block.kind]}を編集` : `${labelShort(day)} この時間に入れる`;
      $('slot-start').value = block ? block.start : hhmm(startMin);
      $('slot-end').value = block ? block.end : hhmm(endMin);
      more = false;
      showNew(false);
      $('slot-name').value = block && block.kind === 'other' ? block.title : '';
      $('slot-status').textContent = '';
      $('slot-delete').hidden = !block;
      dlg.querySelector('[data-kind=event]').hidden = Boolean(block); // 輪に置いた時間を直すときは、予定に変えられない
      setKind(block ? block.kind : null);
      renderTasks();
      renderColors();
      dlg.showModal();
    }
    for (const b of dlg.querySelectorAll('.slot-kinds [data-kind]')) b.addEventListener('click', () => setKind(b.dataset.kind));
    $('slot-task-add').addEventListener('click', () => { taskId = null; renderTasks(); showNew(true); $('slot-task-new').focus(); });
    $('slot-cancel').addEventListener('click', () => dlg.close());
    dlg.addEventListener('click', (e) => { if (e.target === e.currentTarget) dlg.close(); });
    function done(message) {
      dlg.close();
      $('routine-msg').textContent = message;
      render(new Date(), true);
      window.dispatchEvent(new Event('blockschange'));
    }
    $('slot-delete').addEventListener('click', () => {
      if (!editing || !Blocks.remove(editing.id)) { $('slot-status').textContent = SAVE_FAILED; Sound.play('open'); return; }
      Sound.play('open'); // 削除（R8）
      done(`「${editing.title}」を削除しました`);
    });
    $('slot-form').addEventListener('submit', (e) => {
      e.preventDefault();
      const start = $('slot-start').value, end = $('slot-end').value;
      if (!ROUTINE_TIME.test(start) || !ROUTINE_TIME.test(end) || end <= start) { $('slot-status').textContent = '終わりは、同じ日のうちで、始まりより後の時刻にしてください'; return; }
      if (!kind) { $('slot-status').textContent = '種類を選んでください'; return; }
      const toMin = (v) => { const [h, m] = v.split(':').map(Number); return h * 60 + m; };
      const minutes = toMin(end) - toMin(start);
      const date = dateStr(day);
      if (kind === 'event') { // 予定は「予定を足す」のフォームへ（名前・くり返し・メモを入れる）
        dlg.close();
        openForm(null, { date, start, end });
        return;
      }
      let title = BLOCK_KINDS[kind];
      let tid = null;
      if (kind === 'task') {
        const name = $('slot-task-new').value.trim();
        tid = name ? Tasks.addFor(name, date, minutes) : taskId && Tasks.place(taskId, date, minutes);
        if (!name && !taskId) { $('slot-status').textContent = 'タスクを選ぶか、新しく作ってください'; return; }
        if (!tid) { $('slot-status').textContent = SAVE_FAILED; Sound.play('open'); return; }
        title = (Tasks.load().find((t) => t.id === tid) || {}).title || name;
      } else if (kind === 'other') {
        title = $('slot-name').value.trim();
        if (!title) { $('slot-status').textContent = '名前を入力してください'; return; }
      }
      const saved = Blocks.put({ ...(editing ? { id: editing.id } : {}), date, start, end, kind, title, taskId: tid, color: kind === 'other' ? color : null });
      if (!saved) { $('slot-status').textContent = SAVE_FAILED; Sound.play('open'); return; }
      Sound.play('decide'); // 輪にタスク・自由時間・そのほかを置いた（R8）
      done(`${labelShort(day)} ${start}〜${end} に「${title}」を入れました`);
    });
    return { open };
  })();

  // ---------- 予定を足す・直す・消す（D-054。アプリの中の予定：D-164〜D-167）。下から出る画面で開く（D-168） ----------
  let editing = null; // 直している予定（Calendar の ref）。足すときは null
  let allDay = false;
  const sheet = $('event-sheet');
  const isDay = (v) => /^\d{4}-\d{2}-\d{2}$/.test(v);
  const daysBetween = (a, b) => Math.round((parseDay(b) - parseDay(a)) / 86400000);
  const toast = makeToast($('schedule-toast'));
  // 日付の欄の見た目：「2026/12/15(火)」。今日なら右に小さく「今日」（D-168）
  function fullDate(key) { const d = parseDay(key); return `${d.getFullYear()}/${pad(d.getMonth() + 1)}/${pad(d.getDate())}(${WEEKDAYS[d.getDay()]})`; }
  function drawDates() {
    const start = $('event-date').value, end = $('event-end-date').value;
    $('event-date-text').textContent = isDay(start) ? fullDate(start) : '日付を選ぶ';
    $('event-date-today').hidden = start !== dateStr(new Date());
    $('event-end-date-text').textContent = isDay(end) ? fullDate(end) : '日付を選ぶ';
  }
  // くり返しの曜日（D-166）。タスクのくり返しと同じ帯。見出しの右に今の選び方。くり返す終日の予定は1日だけなので、終わりの日の欄を隠す
  let repeat = [];
  function drawRepeat() {
    for (const b of document.querySelectorAll('#event-repeat [data-day]')) b.setAttribute('aria-pressed', String(repeat.includes(Number(b.dataset.day))));
    $('event-repeat-now').textContent = Calendar.repeatText(repeat);
    $('event-days').hidden = !allDay || repeat.length > 0;
  }
  function setRepeat(days) { repeat = [...(days || [])].sort(); drawRepeat(); }
  for (const b of document.querySelectorAll('#event-repeat [data-day]')) {
    b.addEventListener('click', () => {
      const n = Number(b.dataset.day);
      setRepeat(repeat.includes(n) ? repeat.filter((x) => x !== n) : [...repeat, n]);
    });
  }
  // 色（D-203）：設定の「予定」の色のままなら null を保存する（あとで設定の色を変えたら付いていく）
  let color = null;
  function setColor(c) {
    color = c === RingColors.of('event') ? null : c;
    const now = color || RingColors.of('event');
    $('event-color-now').textContent = RING_COLORS[now];
    drawSwatches($('event-colors'), now, setColor);
  }
  function setAllDay(on) {
    allDay = on;
    $('event-allday').setAttribute('aria-checked', String(on));
    $('event-allday').textContent = on ? 'オン' : 'オフ';
    $('event-times').hidden = on;
    // 終日のときは、始まりの日と終わりの日で期間を入れる（D-077）
    $('event-date-label').textContent = on ? '始まりの日' : '日付';
    const start = $('event-date').value;
    if (on && isDay(start) && (!isDay($('event-end-date').value) || $('event-end-date').value < start)) $('event-end-date').value = start;
    drawRepeat();
    drawDates();
  }
  // 始まりの日を動かしたら、終わりの日も同じ日数だけ動かす（期間の長さを保つ）
  let shownStart = '';
  function followStart() {
    const start = $('event-date').value;
    const end = $('event-end-date').value;
    if (isDay(start) && isDay(shownStart) && isDay(end)) $('event-end-date').value = dateStr(addDays(parseDay(end), daysBetween(shownStart, start)));
    if (isDay(start)) shownStart = start;
    drawDates();
  }
  // iPhone は選んでいる途中に input、閉じたときに change が来る。両方で呼んでも、2回目は動かす日数が 0 になる
  $('event-date').addEventListener('input', followStart);
  $('event-date').addEventListener('change', followStart);
  $('event-end-date').addEventListener('input', drawDates);
  $('event-end-date').addEventListener('change', drawDates);
  // 時間の長さ（D-168）：初めは1時間。始まりを変えると、終わりも同じ長さのまま動く。終わりを自分で直したら、その長さを保つ。
  // 終わりが始まりより前（同じ時刻は除く）なら次の日に終わる（D-165。データは今までと同じ start・end）
  const toMin = (v) => (/^\d{2}:\d{2}$/.test(v) ? Number(v.slice(0, 2)) * 60 + Number(v.slice(3)) : null);
  const fromMin = (m) => { const n = ((m % 1440) + 1440) % 1440; return `${pad(Math.floor(n / 60))}:${pad(n % 60)}`; };
  let length = 60; // 分
  function lengthNow() {
    const s = toMin($('event-start').value), e = toMin($('event-end').value);
    return s === null || e === null ? null : (e - s + 1440) % 1440;
  }
  function drawLength() {
    const n = lengthNow();
    const end = $('event-end').value;
    $('event-dur').textContent = n === null ? '' : n === 0 ? '始まりと終わりが同じ時刻です'
      : `${durText(n * 60000)}${toMin(end) < toMin($('event-start').value) ? `・次の日の ${end} まで` : ''}（始まりをずらすと終わりもずれます）`;
  }
  function followTime() {
    const s = toMin($('event-start').value);
    if (s !== null && length > 0) $('event-end').value = fromMin(s + length);
    drawLength();
  }
  function keepLength() {
    const n = lengthNow();
    if (n) length = n;
    drawLength();
  }
  $('event-start').addEventListener('input', followTime);
  $('event-start').addEventListener('change', followTime);
  $('event-end').addEventListener('input', keepLength);
  $('event-end').addEventListener('change', keepLength);
  // 開く。ref は直す予定（足すときは null）。at は輪で選んだ日と時刻（{ date, start, end }）。
  // 足すときの日付：1日の表示なら見ている日、月の表示ならマス目で選んでいる日（選んでいなければ今日。D-169。D-168 の「初めは今日」を改める）
  function openForm(ref = null, at = null) {
    Sound.play('open'); // 下から出る画面を開ける（D-145）
    editing = ref;
    const now = new Date();
    $('event-form-title').textContent = ref ? '予定を編集' : '予定を追加';
    $('event-delete').hidden = !ref;
    $('event-form-status').textContent = '';
    $('event-status').textContent = '';
    if (ref) {
      $('event-title').value = ref.title;
      $('event-memo').value = ref.memo || '';
      $('event-date').value = ref.date;
      $('event-start').value = ref.allDay ? '' : ref.startHm;
      $('event-end').value = ref.allDay ? '' : ref.endHm;
      $('event-end-date').value = ref.allDay ? ref.endDate : ref.date;
      setRepeat(ref.repeat);
      setColor(RingColors.ofEvent(ref));
      setAllDay(ref.allDay);
    } else {
      const day = at ? at.date : dateStr(mode === 'month' ? selected || now : dayShown || now);
      const h = Math.min(22, now.getHours() + 1);
      $('event-title').value = '';
      $('event-memo').value = '';
      $('event-date').value = day;
      $('event-end-date').value = day;
      $('event-start').value = at ? at.start : `${pad(h)}:00`;
      $('event-end').value = at ? at.end : `${pad(h + 1)}:00`;
      setRepeat([]);
      setColor(RingColors.of('event'));
      setAllDay(false);
    }
    length = lengthNow() || 60; // 終日の予定を直して時刻を入れるときも1時間から
    drawLength();
    shownStart = $('event-date').value;
    drawDates();
    sheet.showModal();
    sheet.scrollTop = 0;
    $('event-title').focus();
  }
  function closeForm() { if (sheet.open) sheet.close(); }
  sheet.addEventListener('close', () => { editing = null; });
  sheet.addEventListener('click', (e) => { if (e.target === e.currentTarget) { Sound.play('close'); closeForm(); } }); // 枠の外を押すと「やめる」と同じ
  // 入力から予定の中身を作る（確かめるのは Calendar.add・update。だめなら理由の文で例外）
  function formData() {
    return { title: $('event-title').value, memo: $('event-memo').value, color, allDay, date: $('event-date').value,
      endDate: $('event-end-date').value, start: $('event-start').value, end: $('event-end').value, repeat: [...repeat] };
  }
  const sameDays = (a, b) => a.length === b.length && a.every((n, i) => n === b[i]);
  function showError(message) {
    $('event-form-status').className = 'status ng';
    $('event-form-status').textContent = message;
    if (message === SAVE_FAILED) Sound.play('open'); // 保存・削除できなかった（R8。入力の誤りでは鳴らさない）
  }
  // くり返しの予定の範囲を選ぶ画面の文（D-168）：その回の日付と、何が変わるか
  function scopeTexts(target, s) {
    const d = labelShort(parseDay(target.date));
    return { d, every: Calendar.repeatText(s.days), name: `「${target.title}」（${Calendar.repeatText(s.days)}）` };
  }
  $('event-add-open').addEventListener('click', () => openForm());
  $('event-cancel').addEventListener('click', closeForm);
  $('event-allday').addEventListener('click', () => setAllDay(!allDay));
  $('event-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const data = formData();
    const target = editing;
    let scope = 'one';
    const s = target ? Calendar.seriesOf(target) : null;
    if (s) { // くり返しの予定：この回だけ／これ以降すべて（曜日を変えたときは、これ以降すべてだけ。D-166 ③）
      const changed = !sameDays(data.repeat, s.days);
      const { d, every, name } = scopeTexts(target, s);
      const nextEvery = Calendar.repeatText(data.repeat);
      scope = await scopeDialog(changed
        ? { title: 'くり返しの予定を編集', name, note: '曜日を変えるときは、この回から先をまとめて変えます',
          after: nextEvery ? `${d} から先を、${nextEvery}にします` : `${d} から先のくり返しをやめて、この回だけにします` }
        : { title: 'くり返しの予定を編集', name, one: `${d} の${target.title}だけを編集します`, after: `${d} から先の、${every}の${target.title}を編集します` });
      if (!scope) return;
    }
    let out;
    try {
      out = target ? Calendar.update(target.id, data, scope) : Calendar.add(data);
    } catch (err) {
      showError(err.message);
      return;
    }
    Sound.play(target ? 'open' : 'decide'); // 足した＝決定（D-146）、直した＝開ける（D-143）
    const name = (out.event && out.event.title) || data.title.trim();
    const every = out.series ? Calendar.repeatText(out.series.days) : '';
    const rep = s && scope === 'one' ? '（この回だけ）' : s ? (every ? `（この回から ${every}）` : '（くり返しを終えました）') : every ? `（${every}）` : '';
    closeForm();
    $('event-status').textContent = target ? `「${name}」を編集しました${rep}` : `「${name}」を追加しました${rep}`;
    render(new Date(), true);
  });
  // 消す：確かめてから。消したあと5秒は取り消せる（D-165 ⑥）
  $('event-delete').addEventListener('click', async () => {
    if (!editing) return;
    const target = editing;
    let scope = 'one';
    const s = Calendar.seriesOf(target);
    if (s) {
      const { d, every, name } = scopeTexts(target, s);
      scope = await scopeDialog({ title: 'くり返しの予定を削除', name, danger: true,
        one: `${d} の${target.title}だけを削除します`, after: `${d} から先の、${every}の${target.title}を削除します` });
      if (!scope) return;
    } else if (!(await confirmDialog(`「${target.title}」を削除しますか？`))) return;
    const snap = Calendar.snapshot();
    try {
      Calendar.remove(target.id, scope);
    } catch (err) {
      showError(err.message);
      return;
    }
    Sound.play('open'); // 消した（R8）
    closeForm();
    render(new Date(), true);
    toast.show(scope === 'after' ? `「${target.title}」をこの回から削除しました` : `「${target.title}」を削除しました`, () => { Calendar.restore(snap); render(new Date(), true); });
  });

  $('schedule-mode-month').addEventListener('click', () => setMode('month'));
  $('schedule-mode-day').addEventListener('click', () => setMode('day'));
  $('day-prev').addEventListener('click', () => moveDay(-1));
  $('day-next').addEventListener('click', () => moveDay(1));
  $('day-today').addEventListener('click', () => { dayShown = startOfDay(new Date()); render(new Date(), true); });
  $('cal-prev').addEventListener('click', () => moveMonth(-1));
  $('cal-next').addEventListener('click', () => moveMonth(1));
  $('cal-today').addEventListener('click', () => { cursor = null; render(new Date(), true); });

  onShow('schedule', () => { if (backToMonth && !practice) { backToMonth = false; mode = 'month'; } render(new Date(), true); }); // 開くたびに作り直す（ほかの画面でタスクの期限を変えたときも合うように）
  setInterval(() => { if (location.hash === '#schedule') render(); }, 1000);
  window.addEventListener('routinechange', () => render(new Date(), true)); // 毎日の時刻を変えたら描き直す
  window.addEventListener('routinetoast', (e) => toast.show(e.detail.message, e.detail.undo)); // 足した型を消した知らせ（取り消せる。D-251）
  window.addEventListener('routineday', (e) => { $('routine-msg').textContent = e.detail; }); // その日だけ変えた知らせ // 「あと何分」と過ぎた予定を、分が変わったら直す
  render();

  return { render, refresh: () => render(new Date(), true), showDay, startPractice, canPractice };
})();
