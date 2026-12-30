// 週報（週次サマリーの「ふりかえり」。D-058・D-114・D-148）。設計は docs/research/2026-12-05_weekly_report/ の weekly_report_spec.md と
// weekly_report_prompt.md（AI への指示文 weekly-v2・入力の形・確かめの決まり）。
//   ・どの週か（W-1）：日曜（朝4時区切り）に日報を画面から保存したあとはその週、それまでは先週。月曜の朝4時を過ぎたら先週の分
//   ・記録の量で3段階（W-2）：書いた日が0日 → 決まった一言（AI を呼ばない）／1〜2日か合わせて80字未満 → 短い版／それ以外 → 通常版
//   ・作るのは、週次サマリーか日報の画面を開いたとき。日曜の日報を保存したあとのその週の分は、週次サマリーを開いたときだけ（D-244）。通知は増やさない
//   ・控えは端末の db.weekly[週]（parts・話し方・版）。話し方を変えた週は「今の話し方で書き直す」を1回だけ（W-6）
//   ・タイマーとポモドーロは、最後まで進んだ回数だけを送る（D-212・D-233。いつも数えていて、選ぶ所はない。分数・途中でやめた回数・自分で付けた名前は送らない）
//   ・日報の「気分」（D-259）は、何を拾うかを選ぶときに先に見てもらう（「必ず」ではない。指示は送信サーバー）
//   ・今週の話題（D-244。欄は D-259 でなくした）が前の版で書いてある週は、今までどおり入力のいちばん上に入れ、「この週のこと」の1つ目で必ず触れさせる
//   ・予定は、その日に入れてあった名前だけを送る（D-240。時刻・メモは送らない）
//   ・送らないもの：声掛けの通知の数・記録が無かった分・タスクにかかった時間・毎日の時刻の設定（spec §6-2）
// 古い送信サーバー（貼り替える前）は summary（前の形の文）を読んで text を返すので、両方を送り、text だけが返ってきたら1段落で出す。
// util.js・dialogue.js・app.js（Records・RECORD_KINDS）・tasks.js・topic.js・report.js の後、summary.js の前に読み込む。
const Weekly = (() => {
  const $ = (id) => document.getElementById(id);
  const V = 'weekly-v2';
  const W = ['月', '火', '水', '木', '金', '土', '日'];
  const wOf = (d) => W[(d.getDay() + 6) % 7];
  const MOODS = { good: '元気', normal: 'ふつう', tired: '疲れた' };
  // 週報を書く側に渡す名前（worker_v2.js の <mode name> と同じにする。D-250）。画面には出さない
  const TONE_NAMES = { client: '依頼人', friend: '友人', sweet: '身内' };
  const CUT = 1000; // 1つの欄で送る長さ。日報の欄に書ける長さと同じにする（D-240。前は400字で切っていて、続きが黙って抜け落ちていた）
  const NAMES_MAX = 10; // 1日に送るタスク・予定の名前の数。超えた分は「ほか◯件」
  const WEEKS_BACK = 3; // 数週間の流れで見る、前の週の数
  const NORMAL_CHARS = 80; // 通常版にする自由記述の合計（spec §5）
  // つらい言葉について聞いたときの本人の答え（D-260。report.js の heavyOf）。「言葉のあや」の日は、ふつうの日として扱ってもらう
  const ANSWERS = { yes: 'そういう気持ちがある', no: '言葉のあや', none: '答えていない' };
  const MEDICAL_WEEKS = 4; // 受診を勧めるのは4週間に1回まで
  const LIMIT = { headline: 90, item: 90, next: 90, aside: 50 }; // 受け取る長さの上限。送信サーバー（WEEKLY_LIMIT）と同じ値にする（D-242）

  function load() { const w = Store.read(DB.weekly, {}); return w && typeof w === 'object' && !Array.isArray(w) ? w : {}; }
  function save(all) { return Store.write(DB.weekly, all); }
  const weekStartOf = (day) => addDays(day, -((day.getDay() + 6) % 7));
  const weekDays = (start) => [0, 1, 2, 3, 4, 5, 6].map((i) => addDays(start, i));
  const span = (days) => `${labelShort(days[0])}〜${labelShort(days[6])}`;

  // どの週のふりかえりを出すか（W-1）。current：日曜の日報を保存したあとのその週
  function target(now = new Date()) {
    const day = logicalDay(now);
    const r = Report.load()[dateStr(day)];
    const current = day.getDay() === 0 && Boolean(r && r.formAt);
    const start = addDays(weekStartOf(day), current ? 0 : -7);
    return { key: dateStr(start), days: weekDays(start), current, label: current ? '今週' : '先週' };
  }

  // 見ている週（D-234）。null＝いちばん新しい週（target）。‹ › で移り、画面を開き直したら新しい週に戻す
  let viewKey = null;
  window.addEventListener('hashchange', () => { viewKey = null; });
  function shown(now = new Date()) {
    const latest = target(now);
    if (!viewKey || viewKey >= latest.key) return { ...latest, past: false };
    const start = parseDay(viewKey);
    const ago = Math.round((weekStartOf(logicalDay(now)) - start) / (7 * 86400000));
    return { key: viewKey, days: weekDays(start), current: false, past: true, label: ago === 1 ? '先週' : `${ago}週前` };
  }
  // さかのぼれるいちばん古い週：日報か週報が残っている、いちばん古い日の週
  function oldestKey() {
    const key = [...Object.keys(load()), ...Object.keys(Report.load())].filter((k) => /^\d{4}-\d{2}-\d{2}$/.test(k)).sort()[0];
    return key ? dateStr(weekStartOf(parseDay(key))) : null;
  }
  function move(n, now = new Date()) { viewKey = dateStr(addDays(shown(now).days[0], 7 * n)); }

  // ---------- 入力（prompt §3） ----------
  const flat = (t, n = CUT) => String(t || '').replace(/\s+/g, ' ').trim().slice(0, n);
  const names = (list) => [...list.slice(0, NAMES_MAX).map((x) => flat(x, 40)), ...(list.length > NAMES_MAX ? [`ほか${list.length - NAMES_MAX}件`] : [])].join('、');
  const freeText = (r) => (r ? [r.feel, r.log, r.know, r.concern, r.memo, r.left, r.done, r.tomorrow].filter(Boolean).join('').trim() : '');
  // 記録の量で3段階（W-2。spec §5）
  function levelOf(days, reports = Report.load()) { // 今週の話題だけを書いた週は、短い週報にする
    const texts = days.map((d) => freeText(reports[dateStr(d)])).filter(Boolean);
    if (!texts.length) return Topic.text(dateStr(days[0])) ? 'short' : 'none';
    return texts.length >= 3 && texts.join('').length >= NORMAL_CHARS ? 'normal' : 'short';
  }
  // 押した記録だけ（押していない項目は書かない。P-05）
  const LIFE_NAMES = { wake: '起床', sleep: '就寝' };
  function lifeOf(rec) {
    if (!rec) return '';
    return RECORD_KINDS.map((k) => {
      const v = rec[k.id];
      const name = LIFE_NAMES[k.id] || k.label;
      if (Array.isArray(v)) return v.length ? `${name}${v.length}回` : '';
      if (v && v.skipped) return `${name}なし（本人が選んだ）`;
      if (!v || !v.time) return '';
      return LIFE_NAMES[k.id] ? `${name} ${v.time}` : name;
    }).filter(Boolean).join('、');
  }
  // 最後まで進んだタイマー（D-212）。使った分だけを書き、使っていないことは書かない
  const timersText = (keys) => Stats.timers(keys).map(([name, n]) => `${name}${n}回`).join('、');
  const lifeLine = (key, records) => [lifeOf(records[key]), timersText([key])].filter(Boolean).join('、');
  // 就寝が1時を過ぎた（朝4時より前の深夜）
  const lateSleep = (rec) => Boolean(rec && rec.sleep && rec.sleep.time && (([h]) => h >= 1 && h < DAY_STARTS_AT)(rec.sleep.time.split(':').map(Number)));
  // だいたいの時刻：朝4時を1日の始まりとして真ん中の値をとり、10分単位にする。3日分に満たなければ出さない
  const fromStart = (t) => { const [h, m] = t.split(':').map(Number); return (h * 60 + m - DAY_STARTS_AT * 60 + 1440) % 1440; };
  function typical(times) {
    if (times.length < 3) return '';
    const m = times.map(fromStart).sort((a, b) => a - b);
    const mid = m.length % 2 ? m[(m.length - 1) / 2] : (m[m.length / 2 - 1] + m[m.length / 2]) / 2;
    const at = (Math.round(mid / 10) * 10 + DAY_STARTS_AT * 60) % 1440;
    return `${Math.floor(at / 60)}:${String(at % 60).padStart(2, '0')}`;
  }
  const recordTime = (records, d, id) => { const v = records[dateStr(d)] && records[dateStr(d)][id]; return v && v.time ? v.time : null; };
  const timesOf = (days, records, id) => days.map((d) => recordTime(records, d, id)).filter(Boolean);
  const topicTag = (week) => { const t = flat(Topic.text(week)); return t ? `<topic>${esc(t)}</topic>` : ''; }; // 今週の話題（D-244）
  const eventNames = (d) => Calendar.eventsOn(d).map((e) => e.title).filter(Boolean);
  const taskNames = (r) => (r && Array.isArray(r.tasks) ? r.tasks.filter((x) => typeof x === 'string' && x) : []);
  const esc = (t) => String(t).replace(/[<>]/g, (c) => (c === '<' ? '＜' : '＞')); // 印（タグ）と混ざらないように

  // アプリが数える数（AI に数えさせない。spec §6-1）
  function facts(week, reports, records) {
    const wrote = week.days.filter((d) => reports[dateStr(d)]);
    const content = week.days.filter((d) => freeText(reports[dateStr(d)]));
    const moodOf = (d) => (reports[dateStr(d)] || {}).mood;
    const count = (m) => week.days.filter((d) => moodOf(d) === m).length;
    let run = 0, best = 0, bestEnd = -1;
    week.days.forEach((d, i) => { run = moodOf(d) === 'tired' ? run + 1 : 0; if (run > best) { best = run; bestEnd = i; } });
    const runDays = best ? week.days.slice(bestEnd - best + 1, bestEnd + 1).map(wOf).join('・') : '';
    const slept = week.days.filter((d) => records[dateStr(d)] && records[dateStr(d)].sleep && records[dateStr(d)].sleep.time);
    const late = week.days.filter((d) => lateSleep(records[dateStr(d)]));
    const from = week.days[0].getTime(), to = addDays(week.days[6], 1).getTime();
    const named = week.days.flatMap((d) => taskNames(reports[dateStr(d)]));
    const doneN = Math.max(named.length, Tasks.load().filter((t) => t.done && t.doneAt >= from && t.doneAt < to).length); // 完了したタスクは90日で消えるので、日報に入れた名前の数も見る
    const lines = [
      `日報を書いた日：${wrote.length}日${wrote.length ? `（${wrote.map(wOf).join('・')}）` : ''}`,
      `中身のある日：${content.length}日`,
      `調子：元気${count('good')}・ふつう${count('normal')}・疲れた${count('tired')}・未記入${7 - count('good') - count('normal') - count('tired')}`,
      `調子の並び：${week.days.map((d) => `${wOf(d)} ${MOODS[moodOf(d)] || '未記入'}`).join('／')}`,
      `「疲れた」の最長の連続：${best}日${best ? `（${runDays}）` : ''}`,
      `就寝の記録：${slept.length}日分。1時を過ぎた日：${late.length}日${late.length ? `（${late.map(wOf).join('・')}）` : ''}`,
      `完了したタスク：${doneN}件${named.length ? `（日報に入れたもの：${names(named)}）` : ''}`,
    ];
    // 食事と入浴の時刻（D-240）：だいたいの時刻と、遅かった日だけ。押していない日のことは書かない
    const meals = [['breakfast', '朝食'], ['lunch', '昼食'], ['dinner', '夕食'], ['bath', '入浴']]
      .map(([id, name]) => { const t = timesOf(week.days, records, id); return typical(t) ? `${name} ${typical(t)}（${t.length}日分）` : ''; }).filter(Boolean);
    if (meals.length) lines.push(`食事と入浴のだいたいの時刻：${meals.join('、')}`);
    for (const [id, hour, name] of [['dinner', 22, '22時以降の夕食'], ['bath', 24, '0時以降の入浴']]) {
      const on = week.days.filter((d) => { const t = recordTime(records, d, id); return t && fromStart(t) >= (hour - DAY_STARTS_AT) * 60; });
      if (on.length) lines.push(`${name}：${on.length}日（${on.map(wOf).join('・')}）`);
    }
    const timers = timersText(week.days.map(dateStr));
    if (timers) lines.push(`最後まで進んだタイマー（使った分だけ）：${timers}`);
    // 前の週との違い（前の週に日報が1日でもあるときだけ）
    const prevDays = weekDays(addDays(week.days[0], -7));
    const prevWrote = prevDays.filter((d) => reports[dateStr(d)]).length;
    if (prevWrote) {
      const prevTired = prevDays.filter((d) => (reports[dateStr(d)] || {}).mood === 'tired').length;
      lines.push(`前の週との違い：日報を書いた日 ${prevWrote}日→${wrote.length}日、疲れた ${prevTired}日→${count('tired')}日`);
    }
    return lines;
  }
  // 数週間の流れ（D-240）：この週までの4週の、調子・起床と就寝のだいたいの時刻。前の週の記録がなければ出さない
  function weeksBack(week, reports, records) {
    const lines = [];
    for (let i = WEEKS_BACK; i >= 0; i -= 1) {
      const days = weekDays(addDays(week.days[0], -7 * i));
      const moods = days.map((d) => (reports[dateStr(d)] || {}).mood).filter((m) => MOODS[m]);
      const parts = [];
      if (moods.length) parts.push(`調子を書いた${moods.length}日のうち、疲れた${moods.filter((m) => m === 'tired').length}日・元気${moods.filter((m) => m === 'good').length}日`);
      for (const [id, name] of [['sleep', '就寝'], ['wake', '起床']]) {
        const t = typical(timesOf(days, records, id));
        if (t) parts.push(`${name}はだいたい${t}`);
      }
      if (parts.length) lines.push({ i, text: `${i ? `${i}週前` : 'この週'}：${parts.join('、')}` });
    }
    return lines.some((x) => x.i) ? lines.map((x) => x.text) : [];
  }
  // 根拠の曜日にしてよい日（日報か記録か予定がある日。prompt §5-2）
  function knownDays(week, reports, records) {
    return week.days.filter((d) => reports[dateStr(d)] || lifeLine(dateStr(d), records) || eventNames(d).length).map(wOf);
  }
  // 前の週の週報（言い回しを変えるため毎回送る。P-08）
  function previousOf(week, all = load()) {
    const p = all[dateStr(addDays(week.days[0], -7))];
    if (!p) return null;
    const parts = p.parts || {};
    return { consult: consulted(parts), headline: parts.headline || p.text || '', next: parts.next ? parts.next.text : '', aside: parts.aside || '', reply: p.reply && p.reply.text ? p.reply.text : '' };
  }
  // 相談を勧めた週報か（この印がない前の週報は、safety なら勧めている）・受診を勧めた週報か（印がなければ文で見る）
  function consulted(parts) { return Boolean(parts) && (parts.consult === true || (parts.safety === true && parts.consult === undefined)); }
  function toldMedical(w) {
    const parts = w && w.parts;
    if (!parts) return false;
    if (parts.medical !== undefined) return parts.medical === true;
    return /医療機関|受診|病院|診てもら/.test([parts.headline, ...(parts.items || []).map((x) => x.text), parts.next ? parts.next.text : ''].join('\n'));
  }
  // つらい言葉の扱い（D-260）。days：受け止める日（「言葉のあや」を除く）。recent：週報を作る日とその前の日のうち、この週の日。
  // consult：相談を勧める（recent に書いてあるか、2日以上あるとき）。6つの言葉にない書き方は、AI が同じ決まりで読む
  function heavyWeek(week, reports, now = new Date()) {
    const today = logicalDay(now);
    const near = [dateStr(today), dateStr(addDays(today, -1))];
    const days = week.days.filter((d) => { const h = Report.heavyOf(reports[dateStr(d)]); return h && h.answer !== 'no'; });
    const recent = week.days.filter((d) => near.includes(dateStr(d)));
    return { days, recent, safety: days.length > 0 || Report.heavyIn(Topic.text(week.key)).length > 0, consult: days.length >= 2 || days.some((d) => recent.includes(d)) };
  }
  function input(week, { tone = currentTone(), level, now = new Date() } = {}) {
    const reports = Report.load();
    const records = Records.all();
    const prev = previousOf(week);
    const out = ['次の一週間の記録から、週報を書いてください。', ''];
    out.push(`<week start="${week.key}" end="${dateStr(week.days[6])}" label="${week.label}" />`);
    out.push(`<mode>${TONE_NAMES[tone] || TONE_NAMES.client}</mode>`);
    out.push(`<level>${level}</level>`);
    out.push(`<aside_allowed>${prev && prev.aside ? 'no' : 'yes'}</aside_allowed>`); // 添えは2週に1回くらい
    out.push(`<unfinished>${week.current && logicalDay(now).getDay() === 0 ? '日（日報まで。夜の記録はまだ）' : 'なし'}</unfinished>`);
    const heavy = heavyWeek(week, reports, now);
    out.push(`<recent_days>${heavy.recent.map(wOf).join('・') || 'なし'}</recent_days>`);
    out.push(`<consulted_last_week>${prev && prev.consult ? 'yes' : 'no'}</consulted_last_week>`);
    const all = load();
    const told = Array.from({ length: MEDICAL_WEEKS - 1 }, (_, i) => all[dateStr(addDays(week.days[0], -7 * (i + 1)))]).some(toldMedical);
    out.push(`<medical_allowed>${told ? 'no' : 'yes'}</medical_allowed>`);
    if (topicTag(week.key)) out.push(topicTag(week.key));
    out.push('<facts>', ...facts(week, reports, records), '</facts>');
    const back = weeksBack(week, reports, records);
    if (back.length) out.push('<weeks>', ...back, '</weeks>');
    out.push('<days>');
    for (const d of week.days) {
      const r = reports[dateStr(d)];
      const life = lifeLine(dateStr(d), records);
      out.push(`<day w="${wOf(d)}" date="${d.getMonth() + 1}/${d.getDate()}">`);
      if (r) {
        out.push(`<mood>${MOODS[r.mood] || '未記入'}</mood>`);
        const field = (tag, label, v) => { if (v && String(v).trim()) out.push(`<${tag} label="${label}">${esc(flat(v))}</${tag}>`); };
        field('feeling', '気分', r.feel);
        const h = Report.heavyOf(r);
        if (h) out.push(`<words answer="${ANSWERS[h.answer]}">${h.words.join('、')}</words>`);
        field('log', 'できごと', r.log);
        field('log', 'できたこと（旧）', r.done);
        field('concern', '知っておいてほしいこと（旧）', r.know);
        field('concern', '気になったこと（旧）', r.concern);
        field('left', 'やり残したこと（旧）', r.left);
        field('memo', '明日へのメモ', r.memo);
        field('memo', '明日いちばんにやること（旧）', r.tomorrow);
        const tasks = taskNames(r);
        if (tasks.length) out.push(`<tasks>${esc(names(tasks))}</tasks>`);
      } else {
        out.push('<report>なし</report>');
      }
      if (life) out.push(`<life>${life}</life>`);
      const events = eventNames(d);
      if (events.length) out.push(`<events>${esc(names(events))}</events>`);
      out.push('</day>');
    }
    out.push('</days>');
    if (prev) {
      out.push('<previous_week>', `<headline>${esc(flat(prev.headline, 200))}</headline>`, `<next>${esc(flat(prev.next, 100)) || 'なし'}</next>`,
        `<aside>${esc(flat(prev.aside, 60)) || 'なし'}</aside>`, `<reply>${esc(flat(prev.reply, 300)) || 'なし'}</reply>`, '</previous_week>');
    }
    return out.join('\n');
  }
  // ---------- 返ってきた週報の確かめ（prompt §5。送信サーバーでも確かめる。古い送信サーバーのままでも最低限守る） ----------
  function clean(p, days) {
    if (!p || typeof p !== 'object' || typeof p.headline !== 'string' || !p.headline.trim() || !Array.isArray(p.items)) return null;
    const one = (x) => String(x).replace(/[\r\n]+/g, '').trim();
    const okPart = (x, limit) => x && typeof x.text === 'string' && one(x.text) && one(x.text).length <= limit && !/[？?]\s*$/.test(x.text)
      && Array.isArray(x.days) && (x.days.length || x.topic === true) && x.days.every((w) => days.includes(w));
    const part = (x) => ({ text: one(x.text), days: W.filter((w) => x.days.includes(w)) });
    const safety = p.safety === true;
    const headline = one(p.headline).slice(0, LIMIT.headline);
    const items = p.items.filter((x) => okPart(x, LIMIT.item)).slice(0, safety ? 2 : 3).map(part); // 受け止める週は、ほかの出来事を2つまで（D-260）
    const next = !safety && okPart(p.next, LIMIT.next) ? part(p.next) : null;
    const aside = !safety && typeof p.aside === 'string' && one(p.aside) && one(p.aside).length <= LIMIT.aside ? one(p.aside) : null;
    // consult・medical を返さない送信サーバー（貼り替える前）の分は、印を付けない
    const flag = (k) => (typeof p[k] === 'boolean' ? { [k]: p[k] } : {});
    return { headline, items, next, aside, safety, ...flag('consult'), ...flag('medical') };
  }

  // ---------- 表示（spec §4-2） ----------
  function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }
  const daysText = (days) => (days.length ? `（${days.join('・')}）` : ''); // 今週の話題は、曜日がないことがある
  let lineKey = null; // 決まった一言を出しているときのキー
  function showParts(p) {
    lineKey = null;
    putLine($('weekly-line'), p.headline);
    $('weekly-item-list').replaceChildren(...p.items.map((x) => { const li = el('li'); putLine(li, x.text); li.append(el('span', 'weekly-days', daysText(x.days))); return li; }));
    $('weekly-items').hidden = !p.items.length;
    $('weekly-next').hidden = !p.next;
    if (p.next) { putLine($('weekly-next-text'), p.next.text); $('weekly-next-text').append(el('span', 'weekly-days', daysText(p.next.days))); }
    $('weekly-aside').hidden = !p.aside;
    putLine($('weekly-aside'), p.aside || '');
  }
  function showLine(key) {
    $('weekly-items').hidden = true;
    $('weekly-next').hidden = true;
    $('weekly-aside').hidden = true;
    $('weekly-line').textContent = '';
    lineKey = key;
    if (!key) return;
    dialogueReady.then(() => {
      const picked = lineKey === key ? pickLine(key) : null;
      if (picked) putLine($('weekly-line'), kinichOnly(picked.text));
    });
  }

  // 週報を作ったあとに、今週の話題を書いた・書き直したか
  const newTopic = (saved, week) => Boolean(Topic.text(week)) && Topic.text(week) !== saved.topic;

  // ---------- 未読の印（D-258）：ホームの右上の入口は、まだ読んでいない週報を読める間だけ光らせる ----------
  //   ・作った週報に unread を付け、週次サマリーで見せたら消す（印のない前からの週報は、読んだものとして扱う）
  //   ・日曜の日報を保存したあとは、開けば今週の週報が読めるので、作る前でも光らせる（D-244）。作れなかったあとは光らせない
  //   ・いちばん新しい週だけ。週報を使わない人・使う前の同意がまだの人・日報のない週は光らせない
  const isShown = () => location.hash === '#summary' && document.visibilityState === 'visible';
  function unread(now = new Date()) {
    if (!Prefs.get('weekly')) return false;
    const week = target(now);
    const saved = load()[week.key];
    if (saved) return saved.unread === true;
    return week.current && failed !== week.key && Settings.weekly() === 'ok' && levelOf(week.days) !== 'none';
  }
  function mark(now = new Date()) { $('summary-entry').classList.toggle('attention', unread(now)); }
  function read(key) {
    const all = load();
    if (!all[key] || !all[key].unread) return;
    delete all[key].unread;
    save(all);
  }

  // ---------- ひとこと（利用者が週報に書く返事。D-060 ⑪・D-258。データの名前は reply のまま） ----------
  const REPLY_MAX = 300;
  const REPLY_EDITS = 1; // 書いたあと書き直せる回数
  let replyWeek = null;
  function renderReply(weekKey, reply, can = true, readOnly = false) { // readOnly：過ぎた週（書いた返事を見せるだけ。返事は次の週の週報に使うので、あとからは書かない）
    if (replyWeek !== weekKey) { $('weekly-reply-ack').hidden = true; $('weekly-reply-form').hidden = true; }
    replyWeek = weekKey;
    $('weekly-reply').hidden = !can;
    const has = Boolean(reply && reply.text);
    $('weekly-reply-text').hidden = !has;
    if (has) $('weekly-reply-text').textContent = `あなたのひとこと：${reply.text}`;
    const canEdit = !has || (reply.edits || 0) < REPLY_EDITS;
    $('weekly-reply-open').hidden = readOnly || !canEdit || !$('weekly-reply-form').hidden;
    $('weekly-reply-open').textContent = has ? 'ひとことを書き直す' : 'キィニチにひとこと書く';
  }
  $('weekly-reply-open').addEventListener('click', () => {
    const w = load()[replyWeek] || {};
    $('weekly-reply-input').value = w.reply ? w.reply.text : '';
    $('weekly-reply-status').textContent = '';
    $('weekly-reply-form').hidden = false;
    $('weekly-reply-open').hidden = true;
    $('weekly-reply-input').focus();
  });
  $('weekly-reply-cancel').addEventListener('click', () => {
    $('weekly-reply-form').hidden = true;
    renderReply(replyWeek, (load()[replyWeek] || {}).reply);
  });
  $('weekly-reply-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const text = $('weekly-reply-input').value.trim().slice(0, REPLY_MAX);
    if (!text) { $('weekly-reply-status').textContent = 'ひとことを書いてください'; return; }
    const all = load();
    const w = all[replyWeek];
    if (!w) return;
    if (w.reply && (w.reply.edits || 0) >= REPLY_EDITS) return;
    const edits = w.reply ? (w.reply.edits || 0) + 1 : 0;
    all[replyWeek] = { ...w, reply: { text, at: Date.now(), edits } };
    if (!save(all)) { $('weekly-reply-status').textContent = SAVE_FAILED; Sound.play('open'); return; }
    Sound.play('decide'); // 返事を送った（R8）
    $('weekly-reply-form').hidden = true;
    renderReply(replyWeek, all[replyWeek].reply);
    dialogueReady.then(() => { // 定型の短い受け答え（LLM は使わない）
      const picked = pickLine('weekly_reply.thanks');
      if (!picked) return;
      putLine($('weekly-reply-ack'), picked.text);
      $('weekly-reply-ack').hidden = false;
    });
  });

  // ---------- 作る（送信サーバー経由で Claude に） ----------
  const tried = new Set(); // この画面を開いている間に作ろうとした「週|話し方」（失敗しても続けて呼ばない）
  let failed = null; // 作れなかった週（決まった一言を出す）
  function request(week, level, redo = false) {
    const tone = currentTone();
    const all = load();
    const prev = all[dateStr(addDays(week.days[0], -7))];
    const reports = Report.load();
    const topic = Topic.text(week.key);
    const heavy = heavyWeek(week, reports);
    const body = {
      v: V, week: week.key, tone, level, input: input(week, { tone, level }), days: knownDays(week, reports, Records.all()),
      asideAllowed: !(prev && prev.parts && prev.parts.aside), redo, topic: Boolean(topic),
      safety: heavy.safety, consult: heavy.consult,
    };
    $('weekly-status').className = 'status';
    $('weekly-status').textContent = `${week.label}の週報を作成しています…`;
    return Settings.api('/api/weekly', { method: 'POST', body }).then((r) => {
      const parts = r.parts ? clean(r.parts, body.days) : null;
      if (r.parts && !parts) throw new Error('決まった形になっていません');
      const now = load();
      const before = now[week.key] || {};
      now[week.key] = parts
        ? { parts, tone, v: V, level, at: Date.now(), unread: true, ...(topic ? { topic } : {}), ...(before.reply ? { reply: before.reply } : {}), ...(redo ? { redone: true } : {}) }
        : { text: String(r.text || ''), at: Date.now(), unread: true }; // 古い送信サーバー：話し方は覚えない（書き直しても同じ文が返るため）
      if (!parts && !now[week.key].text) throw new Error('空でした');
      save(now);
      failed = null;
      $('weekly-status').textContent = '';
      render();
    }).catch((e) => {
      failed = week.key;
      $('weekly-status').className = 'status ng';
      $('weekly-status').textContent = `${week.label}の週報を作成できませんでした（${e.message}）。次に開いたときに、もう一度作成します`;
      render();
    });
  }
  $('weekly-redo').addEventListener('click', () => {
    const week = target();
    $('weekly-redo').hidden = true;
    request(week, (load()[week.key] || {}).level || levelOf(week.days), true);
  });

  function render(now = new Date()) {
    const latest = target(now);
    const week = shown(now); // 過ぎた週（past）は見るだけ：作る・書き直す・同意を聞くことはしない（D-234）
    const all = load();
    const saved = all[week.key];
    const on = Prefs.get('weekly');
    const reports = Report.load();
    const level = levelOf(week.days, reports);
    const allow = Settings.weekly(); // ok / consent（使う前の同意がまだ）/ none（鍵がない・週報の権限がない。D-171 ⑤）
    $('summary-review-week').textContent = `${week.label}のふりかえり`;
    $('summary-review-span').textContent = span(week.days);
    const oldest = oldestKey();
    $('review-nav').hidden = !(oldest && oldest < latest.key);
    $('review-prev').disabled = !(oldest && oldest < week.key);
    $('review-next').disabled = !week.past;
    // 日報の画面の入口（D-114・D-115）。いつもいちばん新しい週。日曜の日報を保存したあとは、週報がまだなくても出す（開くと作る。D-244）
    const canMake = latest.current && allow !== 'none' && levelOf(latest.days, reports) !== 'none';
    $('weekly-entry').hidden = !(on && (all[latest.key] || canMake));
    $('weekly-entry').firstChild.textContent = `${latest.label}のふりかえり`;
    $('weekly-entry').setAttribute('aria-label', `${latest.label}のふりかえりを週次サマリーで見る`);
    const showFixed = on && !saved && !week.past && (level === 'none' || failed === week.key);
    $('weekly').hidden = !(on && (saved || showFixed));
    $('weekly-none').hidden = !(on && !saved && week.past);
    $('weekly-help').hidden = !(on && saved && consulted(saved.parts)); // 相談できる所：相談を勧めた週報の下にだけ（D-260）
    $('weekly-status').hidden = week.past; // 作成中・失敗の知らせは、いちばん新しい週のこと
    $('weekly-redo').hidden = true;
    if (on && saved) {
      if (saved.parts) showParts(saved.parts);
      else { showLine(null); putLine($('weekly-line'), saved.text || ''); } // 前の形（1段落。古い送信サーバー）
      const n = week.days.filter((d) => reports[dateStr(d)]).length;
      $('weekly-basis').hidden = false;
      $('weekly-basis').textContent = `${week.past ? '' : `${week.label}の`}日報 ${n} 日分と記録から書いています`; // CR-G05（AI の名前は出さない。D-169）
      // 話し方を変えた週は、今の話し方で1回だけ書き直せる（W-6）。作ったあとに今週の話題を書いた週も同じ（D-244）
      const newTone = saved.tone && saved.tone !== currentTone();
      const added = newTopic(saved, week.key);
      $('weekly-redo').textContent = added ? '今週の話題を入れて書き直す' : '今の話し方で書き直す';
      $('weekly-redo').hidden = week.past || !(saved.parts && (newTone || added) && !saved.redone && allow === 'ok');
      renderReply(week.key, saved.reply, !week.past || Boolean(saved.reply && saved.reply.text), week.past);
    } else if (showFixed) {
      showLine(level === 'none' ? 'weekly_empty.none' : 'weekly_empty.failed'); // 決まった一言（spec §5）
      $('weekly-basis').hidden = true;
      renderReply(week.key, null, false);
    }
    if (on && saved && isShown()) read(week.key); // 裏にいる間に作り終えた分は、戻って見えたとき（onShow がここを呼ぶ）
    mark(now);
    const topicLeft = Topic.left(dateStr(addDays(weekStartOf(logicalDay(now)), -7))); // 前の版で書いた今週の話題を、これから送るかもしれない間だけ、送るものに書く（D-259）
    for (const e of document.querySelectorAll('.topic-written')) e.hidden = !topicLeft;
    $('weekly-consent-more').hidden = !(Settings.device() && Settings.device().consent); // 前の内容に同意した端末にだけ、増えたものを書く
    $('weekly-consent-old').hidden = Boolean(Settings.device()) && Settings.device().consent === 2; // D-240 で増えた分は、そのあとに同意した端末には書かない
    $('weekly-consent').hidden = !(on && !saved && !week.past && level !== 'none' && allow === 'consent' && !declined);
    if (!on || saved || week.past || level === 'none' || allow !== 'ok') return;
    if (week.current && location.hash !== '#summary') return; // 日曜は、「今週のふりかえり」を開いてから作る（D-244）
    const key = `${week.key}|${currentTone()}`;
    if (tried.has(key)) return;
    tried.add(key);
    request(week, level);
  }

  // 使う前の同意（D-171 ⑤）。「作成しない」はこの画面を開いている間だけ（次に開いたときにまた聞く）
  let declined = false;
  $('weekly-consent-yes').addEventListener('click', () => {
    Settings.consentWeekly();
    render();
  });
  $('weekly-consent-no').addEventListener('click', () => { declined = true; render(); });
  window.addEventListener('pushserverchange', () => render());
  window.addEventListener('pushrolechange', () => render());
  onShow('home', () => mark());
  setInterval(() => mark(), 60 * 1000); // 開いたまま週が変わったとき

  // 起動時（report.js の最初の描画はこのファイルより前に走るため、ここで入口のチップと、まだなら作る）。閉じている間に終わったタイマーを数えたあとにする
  document.addEventListener('DOMContentLoaded', () => render());

  return { target, shown, move, levelOf, input, facts, lifeOf, clean, render, load, unread };
})();
