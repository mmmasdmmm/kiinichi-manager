// キィニチに触ったときの反応と、ホームを開いたときの場面（D-083）。
// 文面はセリフ集（data/dialogue_template.yaml）の touch・hold・setup.done・home・rare。話し方ごとの文は D-082。
// 文面がまだない場面は何も言わずに次の候補へ進む（pickLine が null）。セリフは文字で出す（声の再生はしない。D-023）。
// app.js（showLine・periodOf・todayMood・Records）、stats.js、tasks.js、report.js、portrait.js の後に読み込む。

// ---------- 触ったとき ----------
// 段階は場所を問わず共通：通常 → 連続（3秒以内に3回）→ 注意 → 注意後も → 打ち切り（しばらく黙る。続けて打ち切りになるほど長く）→ 時間をおいて再訪。
// 通常タッチ・長押しだけ場所（頭・顔・首・手・体・足）ごと。通常タッチは時間帯のセリフと場所のセリフを交互に出す。
// 打ち切りのあいだ・夕方の提案中・部品（セリフの面・ボタンなど）の上を触ったときは何も言わない。
const Touch = (() => {
  // 数は仮の決め（D-083）。触り心地を見て直す
  const RAPID_N = 3;                  // この回数を
  const RAPID_MS = 3000;              // この時間のうちに触ると「連続」
  const STEP_TAPS = 2;                // 連続のあと、この回数触るごとに一段上がる（注意 → 注意後も → 打ち切り）
  const KEEP_MS = 10 * 1000;          // この間触らなければ、段階は通常に戻る（打ち切りのあとは別）
  // 打ち切りのあと黙る時間：5分。続けてまた打ち切りになるたびに倍（5 → 10 → 20 → 40 → 60分まで）。1時間触らなければ5分に戻る（D-087）
  const MUTE_MS = 5 * 60 * 1000;
  const MUTE_MAX_MS = 60 * 60 * 1000;
  const CALM_MS = 60 * 60 * 1000;
  const RETURN_MS = 60 * 60 * 1000;   // 黙る時間が明けてからこの時間のうちにまた触ったら「時間をおいて再訪」
  const HOLD_MS = 600;                // 長押し
  const MOVE_PX = 12;                 // これより動いたら、触ったのではなく動かした
  const STAGES = ['rapid', 'warn', 'after_warn', 'stop'];
  const PARTS = ['head', 'face', 'neck', 'hand', 'body', 'foot'];
  const $ = (id) => document.getElementById(id);

  let taps = [];        // 最近触った時刻
  let stage = -1;       // -1 は通常。0〜3 は STAGES の番号
  let inStage = 0;      // 今の段階に入ってから触った回数
  let mutedUntil = 0;
  let stoppedAt = 0;
  let muteLevel = 0;    // 続けて打ち切りになった回数（黙る時間を延ばす）
  let lastAt = 0;       // 最後に触った時刻
  let stopIndex = null; // 打ち切りで出した文の番号（黙っている間、開き直しても同じ文を出す。D-089）
  // 打ち切りの黙る時間は、アプリを閉じても覚えておく（開き直しで5分に戻らないように。D-088）
  (() => {
    const s = Store.read(DB.touch, {}) || {};
    mutedUntil = Number(s.mutedUntil) || 0; stoppedAt = Number(s.stoppedAt) || 0;
    muteLevel = Number(s.muteLevel) || 0; lastAt = Number(s.lastAt) || 0;
    stopIndex = Number.isInteger(s.stopIndex) ? s.stopIndex : null;
  })();
  const remember = () => Store.write(DB.touch, { mutedUntil, stoppedAt, muteLevel, lastAt, stopIndex });
  let placeFirst = true; // 通常タッチで、場所のセリフを先に出すか（交互）

  const say = (key, vars) => showLine(key, { vars });
  // 時間帯のセリフの候補（夕方は、夕方の文がなければ夜の文。深夜は D-195 で夜と分けた：深夜の文がなければ夜の文）
  function periodKeys(now) {
    const p = periodOf(new Date(now));
    return p === 'evening' ? ['touch.evening', 'touch.night'] : p === 'latenight' ? ['touch.latenight', 'touch.night'] : ['touch.' + p];
  }
  function sayFirst(keys) {
    for (const k of keys) if (say(k)) return k;
    return null;
  }
  // 通常のタッチ・長押し
  function normal(part, hold, now) {
    if (hold && part && say('hold.' + part)) return 'hold.' + part;
    const time = periodKeys(now);
    if (!part) return sayFirst(time);
    const place = 'touch.' + part;
    const keys = placeFirst ? [place, ...time] : [...time, place];
    placeFirst = !placeFirst;
    return sayFirst(keys);
  }
  // 触った（hold は長押し）。出したセリフのキー、黙ったときは null
  function touch(part = null, hold = false, now = Date.now()) {
    try { return touchStep(part, hold, now); } finally { remember(); }
  }
  function touchStep(part, hold, now) {
    if (lastAt && now - lastAt > CALM_MS) muteLevel = 0; // しばらく触らなかった：黙る時間は5分に戻る
    lastAt = now;
    if (now < mutedUntil) return null; // 打ち切りのあいだは黙る
    if (stoppedAt) { // 打ち切りのあと、時間をおいてまた触った
      const back = now - mutedUntil <= RETURN_MS;
      stoppedAt = 0; stage = -1; taps = [];
      if (back) { taps.push(now); return say('touch.return') ? 'touch.return' : null; }
    }
    const last = taps.length ? taps[taps.length - 1] : 0;
    if (stage >= 0 && now - last > KEEP_MS) stage = -1; // しばらく触らなかった：通常に戻る
    taps = taps.filter((t) => now - t <= KEEP_MS).concat(now);
    if (stage < 0) {
      if (taps.filter((t) => now - t <= RAPID_MS).length < RAPID_N) return normal(part, hold, now);
      stage = 0; inStage = 0;
    } else if (++inStage >= STEP_TAPS && stage < STAGES.length - 1) {
      stage += 1; inStage = 0;
    }
    const name = STAGES[stage];
    if (name === 'stop') {
      mutedUntil = now + Math.min(MUTE_MS * 2 ** muteLevel, MUTE_MAX_MS);
      muteLevel += 1;
      stoppedAt = now; taps = []; stage = -1;
    }
    const said = showLine('touch.' + name, name === 'stop' ? { faceUntil: mutedUntil } : {}); // 黙っている間は、打ち切りの文の表情のまま。明けたら戻す（D-221）
    if (name === 'stop') stopIndex = said ? lastLineIndex['touch.stop'] : null;
    return said ? 'touch.' + name : null;
  }
  // 黙っている間（打ち切りから5分など）なら、打ち切りの文をもう一度出して true。開き直し・裏から戻る・ホームに戻ったときに、
  // ほかのどの一言よりも先に呼ぶ（D-089）
  function showMuted(now = Date.now()) {
    if (now >= mutedUntil) return false;
    return showLine('touch.stop', { index: stopIndex === null ? undefined : stopIndex, faceUntil: mutedUntil });
  }

  // ---------- どこを触ったか ----------
  // 立ち絵：画像の上の位置（0〜1）で、部位の印（db.portrait.spots）に入っていればその部位。印の大きさは画像の幅に対する割合
  function partAt(fx, fy, rect) {
    const spots = Portrait.spots();
    let best = null;
    for (const part of PARTS) {
      for (const s of [].concat(spots[part] || [])) { // 手と足は2つまで
        const d = Math.hypot((fx - s.x) * rect.width, (fy - s.y) * rect.height);
        if (d <= s.r * rect.width && (!best || d < best.d)) best = { part, d };
      }
    }
    return best ? best.part : null;
  }
  // 触ってよい所か。部品（ボタン・セリフの面・次の予定・記録）の上・夕方の提案中・立ち絵の外は null。立ち絵の上なら { part }。
  // 時計の文字の上は触ってよい（全画面の立ち絵では、頭が時計の後ろに来ることが多いため）
  function hit(e) {
    if (document.body.dataset.state !== 'ready' || $('view-home').hidden) return null;
    const t = e.target;
    if (!(t instanceof Element) || t.closest('button, a, input, textarea, select, label, dialog, .dialogue, .next-strip, .record-dock, .toast, .portrait-editor')) return null;
    if (document.querySelector('#view-home .bubble-choices:not([hidden])')) return null; // 夕方の提案・見直しの提案の選択肢が出ている間
    const x = e.clientX, y = e.clientY;
    if (!$('portrait-layer').hidden) {
      const r = $('portrait-photo').getBoundingClientRect();
      const fx = (x - r.left) / r.width, fy = (y - r.top) / r.height;
      if (!(fx >= 0 && fx <= 1 && fy >= 0 && fy <= 1)) return null;
      return { part: partAt(fx, fy, r) };
    }
    const r = $('portrait').getBoundingClientRect(); // 紋章：場所なし
    return x >= r.left && x <= r.right && y >= r.top && y <= r.bottom ? { part: null } : null;
  }

  // 触った所に金の波紋を広げる（D-096）。動きを減らす設定では出さない。押しても反応しない所には出さない
  function ripple(x, y) {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const r = document.createElement('span');
    r.className = 'touch-ripple';
    r.setAttribute('aria-hidden', 'true');
    r.style.left = x + 'px';
    r.style.top = y + 'px';
    document.body.append(r);
    const gone = () => r.remove();
    r.addEventListener('animationend', gone);
    setTimeout(gone, 1000); // animationend が来なくても消す
  }

  let down = null;
  function cancel() { if (down) clearTimeout(down.timer); down = null; }
  const home = $('view-home');
  home.addEventListener('pointerdown', (e) => {
    if (!e.isPrimary) return;
    cancel();
    const h = hit(e);
    if (!h) return;
    ripple(e.clientX, e.clientY);
    down = { x: e.clientX, y: e.clientY, part: h.part, held: false };
    down.timer = setTimeout(() => { if (down) { down.held = true; touch(down.part, true); } }, HOLD_MS);
  });
  home.addEventListener('pointermove', (e) => { if (down && Math.hypot(e.clientX - down.x, e.clientY - down.y) > MOVE_PX) cancel(); });
  home.addEventListener('pointerup', () => {
    if (!down) return;
    clearTimeout(down.timer);
    if (!down.held) touch(down.part, false);
    down = null;
  });
  home.addEventListener('pointercancel', cancel);
  // 長押しで文字の選択や画像の保存の一覧が出ないように（iPhone）
  home.addEventListener('contextmenu', (e) => { if (hit(e)) e.preventDefault(); });

  const isMuted = (now = Date.now()) => now < mutedUntil;
  return { touch, partAt, PARTS, showMuted, isMuted };
})();

// ---------- ホームを開いたときの場面（D-083 ④の優先順） ----------
// 通知から開いた ＞ 夕方の提案 ＞ 明日へのメモ ＞ 休憩の声掛け（D-194）＞ 初回起動 ＞ 翌日の再訪・疲れた日 ＞ 記録のくせ ＞ 節目 ＞ タスクの進み具合 ＞ レア ＞ 時間帯の一言。
// 通知と夕方の提案は app.js（applyOpenParams・offerEvening）、時間帯の一言は app.js の showIdle が受け持つ。ここはその間
const Scenes = (() => {
  const MILESTONES = [7, 30, 100];   // 使い始めて何日目か（使い始めた日を1日目）
  const LATE_MIN = 30;               // 就寝の記録が予定よりこの分を超えて遅ければ「遅かった」
  const RARE = 1 / 50;               // ホームを開いたときのレアの確率（1日1回まで）

  function load() {
    const s = Store.read(DB.scenes, {});
    return s && typeof s === 'object' && !Array.isArray(s) ? { shown: {}, ...s, shown: s.shown && typeof s.shown === 'object' ? s.shown : {} } : { shown: {} };
  }
  function save(s) { return Store.write(DB.scenes, s); }
  const yesterdayKey = (now) => dateStr(addDays(logicalDay(now), -1));

  // 使い始めた日：記録・日報・タスクのいちばん古い日（なければ今日）。一度決めたら覚える
  function since(s, now) {
    if (s.since) return s.since;
    const days = [...Object.keys(Records.all()), ...Object.keys(Report.load())].filter((k) => /^\d{4}-\d{2}-\d{2}$/.test(k));
    for (const t of Tasks.load()) if (t.createdAt) days.push(todayKey(new Date(t.createdAt)));
    days.push(todayKey(now));
    s.since = days.sort()[0];
    return s.since;
  }
  // 初回起動：初期設定を終えて、はじめてホームに着いたとき1回だけ（D-225）。初期設定の画面が出ている間は決めない（見えない所で済ませたことにしない）。
  // この仕組みより前から使っている人には出さない（記録・日報・タスクがある）
  function firstLaunch(s, now) {
    if (s.first || document.body.dataset.state !== 'ready') return null;
    const used = Object.keys(Records.all()).length || Object.keys(Report.load()).length || Tasks.load().length;
    s.first = todayKey(now);
    return used ? null : 'setup.done';
  }
  // 「昨日の「◯◯」」と読む予定の名前（D-214）：前の日の時刻のある予定のうち、いちばん長いもの（同じ長さなら早く始まるほう）。
  // 7日たつまでに読んだ名前は飛ばして次に長いもの。まだ終わっていない予定（日をまたぐもの）は読まない。なければ null（出さない）
  const READ_AGAIN_DAYS = 7; // ちょうど7日後は読む（毎週の予定は毎週読む。利用者の答え 2026-12-24）
  const daysSince = (key, now) => Math.round((parseDay(todayKey(now)) - parseDay(key)) / 86400000);
  const readTitles = (s) => (s.eventRead && typeof s.eventRead === 'object' && !Array.isArray(s.eventRead) ? s.eventRead : {});
  function eventToRead(s, now) {
    const read = readTitles(s);
    const len = (e) => e.ref.end - e.ref.start;
    const list = Calendar.eventsOn(parseDay(yesterdayKey(now))).filter((e) => !e.allDay && e.ref.end <= now.getTime())
      .sort((a, b) => len(b) - len(a) || a.ref.start - b.ref.start);
    const hit = list.find((e) => !(Object.hasOwn(read, e.title) && daysSince(read[e.title], now) < READ_AGAIN_DAYS));
    return hit ? hit.title : null;
  }
  // 読んだ名前と日を残す（db.scenes の eventRead。この端末だけ）。7日たったものは消す
  function rememberTitle(s, title, now) {
    const keep = Object.entries(readTitles(s)).filter(([, day]) => daysSince(day, now) < READ_AGAIN_DAYS);
    s.eventRead = { ...Object.fromEntries(keep), [title]: todayKey(now) };
  }
  // 前日の引き継ぎ（D-083 ④・D-162。2026-12-14 の依頼 7・Q11 A）と疲れた日。それぞれ1日1回。前日の分だけ見る。
  // 前日の引き継ぎ（after_◯◯）は、同じ場面を2日続けて出さない。自由に書いた文は中身を読まない（「楽しみ」の言葉があるかだけ）
  function careKeys(s, now) {
    const keys = [];
    const y = yesterdayKey(now);
    const yr = Report.load()[y] || null;
    if (yr && yr.mood === 'tired') keys.push({ key: 'home.after_tired' });
    const sleep = Records.all()[y] && Records.all()[y].sleep;
    const planned = Routine.timesFor(parseDay(y)).sleep;
    if (sleep && sleep.time && planned && routineMinutes(sleep.time) > routineMinutes(planned) + LATE_MIN) keys.push({ key: 'home.after_late' });
    const left = Tasks.load().filter((t) => !t.done && t.due === y).length;
    if (left) keys.push({ key: 'home.after_tasks_left', vars: { n: left } });
    if (yr && String(yr.concern || '').trim()) keys.push({ key: 'home.after_concern' });
    const looking = yr && [yr.log, yr.concern, yr.memo].some((t) => String(t || '').includes('楽しみ'));
    if (looking && Calendar.eventsOn(logicalDay(now)).length) keys.push({ key: 'home.after_looking_forward' });
    const title = eventToRead(s, now);
    if (title) keys.push({ key: 'home.after_event', vars: { title }, title });
    if (todayMood(now) === 'tired') keys.push({ key: 'home.tired_today' });
    return keys;
  }
  // 節目：使い始めて 7・30・100 日目（その日1回）
  function milestone(s, now) {
    const n = Math.round((parseDay(todayKey(now)) - parseDay(since(s, now))) / 86400000) + 1;
    return MILESTONES.includes(n) ? `rare.day${n}` : null;
  }
  // タスクの進み具合：今日（朝4時区切り）完了した数が、前にホームを見たときより増えていたら
  function tasksProgress(s, now) {
    const today = todayKey(now);
    const list = Tasks.load();
    const done = list.filter((t) => t.done && t.doneAt && todayKey(new Date(t.doneAt)) === today).length;
    const seen = s.tasksSeen && s.tasksSeen.date === today ? s.tasksSeen.done : null;
    s.tasksSeen = { date: today, done };
    if (seen === null || done <= seen) return null;
    const left = list.filter((t) => !t.done && t.due && t.due <= today).length;
    return { key: left ? 'home.tasks_some' : 'home.tasks_all', vars: { done, left } };
  }
  // まだ0件（D-199）：今日までのタスクが残っていて、今日はまだ1件も終わっていなければ残りの件数。夜・深夜は休む時間なので言わない
  const NONE_DONE = 'home.tasks_none_done';
  function noneDone(now) {
    if (!['morning', 'day', 'evening'].includes(periodOf(now))) return 0;
    const today = todayKey(now);
    const list = Tasks.load();
    if (list.some((t) => t.done && t.doneAt && todayKey(new Date(t.doneAt)) === today)) return 0;
    return list.filter((t) => !t.done && t.due && t.due <= today).length;
  }
  const W = LINE_WEIGHT; // 一言の重さ（app.js。D-161）

  // ---------- 明日へのメモ（D-161。2026-12-14 の依頼 1・確認事項 Q4・Q5 は A） ----------
  // 前の日（朝4時区切り）の日報の「明日へのメモ」を、朝4〜10時に、その日はじめてホームを開いたとき1回だけ読む（重さ1）。
  // その前に「起きた」を押したら、起きたの返事に添える（今日の予定を言う日は、次の記録の返事か、次にホームに戻ったときに回す。D-224）。1行を1件と数え、時刻のある行のうち一番早いものを取り上げる（項目名は16文字まで）。
  // 時刻のある行がなければ最初の行。残りは「他にも◯件ある」。メモの中身はこの端末の中だけで読む（外には送らない）
  const MEMO_FROM = DAY_STARTS_AT, MEMO_UNTIL = 10, MEMO_CUT = 16, MEMO_SHOWN = 'memo';
  const ZEN = (t) => t.replace(/[０-９]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xfee0)).replace(/：/g, ':');
  const cut = (t) => { const a = [...t]; return a.length > MEMO_CUT ? a.slice(0, MEMO_CUT).join('') + '…' : t; };
  // 時刻：「10時」「10:00」「10時半」「10時15分」「午後3時」。「3時間」は時刻にしない
  const TIME_RE = /(午前|午後)?\s*(\d{1,2})(?:時(?!間)(?:(半)|(\d{1,2})分)?|:([0-5]\d))/;
  // 時刻のすぐ後ろの言葉（D-224）。ABOUT_RE は時刻の一部として読む（「10時までに『…』」）。PARTICLE_RE は項目名に入れない（「10時に布団を干す」→「布団を干す」）。
  // ひらがなが続くときは項目名の頭かもしれないので外さない（「10時にんじんを買う」「10時はいしゃ」「10時前田さんと会う」）
  const ABOUT_RE = /^(?:まで(?=に)|(?:ごろ|ころ|頃|過ぎ|すぎ)(?=[にのは]|から|[^ぁ-ん]|$)|前(?=[にのは]|から|[\s　、,：:]|$))/;
  const PARTICLE_RE = /^(?:(?:に(?!ん)|から|より)(?:は(?![ぁ-ん]))?|の|[はで](?![ぁ-ん]))/;
  // 時刻のある行を { m, about, before, after } に分ける。時刻がない行と「10時まで◯◯」（いつまで続くか）は null
  function splitTime(line) {
    const z = ZEN(line), m = TIME_RE.exec(z);
    if (!m) return null;
    const rest = z.slice(m.index + m[0].length);
    if (/^[\s　]*まで(?!に)/.test(rest)) return null;
    const about = (ABOUT_RE.exec(rest) || [''])[0], tail = rest.slice(about.length);
    const cutTail = PARTICLE_RE.test(tail) ? tail.replace(PARTICLE_RE, '') : tail.replace(/^[\s　]*(から|〜|～|~|ー|-)/, '');
    return { m, about, before: z.slice(0, m.index).replace(/[\s　、,は]+$/, ''), after: cutTail.replace(/^[\s　、,：:]+/, '') };
  }
  // 件に分ける：改行のほか「、」「。」「／」でも区切る（日報の欄は1行の入力なので）。時刻だけの切れ端（「10時、歯医者」の「10時」）は次とつなぐ
  function memoItems(text) {
    const parts = String(text || '').split(/[\r\n、，,。．／/]+/).map((l) => l.replace(/^[\s　]*[・\-*•●○◯□■☐]+/, '').trim()).filter(Boolean);
    const out = [];
    for (const p of parts) {
      const last = out[out.length - 1];
      const t = last !== undefined && splitTime(last);
      if (t && !t.before && !t.after) out[out.length - 1] = `${last} ${p}`;
      else out.push(p);
    }
    return out;
  }
  function memoTime(line) {
    const t = splitTime(line);
    if (!t) return null;
    const { m, about, before, after } = t;
    let h = Number(m[2]);
    const min = m[3] ? 30 : Number(m[4] || m[5] || 0);
    if (m[1] === '午後' && h < 12) h += 12;
    if (h > 24 || min > 59) return null;
    // 項目名：時刻の後ろ。なければ前
    const item = (after || before).replace(/(の予定|予定)?[。．.！!]*$/, '').trim();
    return { at: h * 60 + min, time: `${h}時${min === 30 ? '半' : min ? `${min}分` : ''}${about}`, item };
  }
  // 前の日のメモから、読むセリフ { key, vars, more }（more は「他にも◯件ある」の文）。なければ null
  function memoLine(now) {
    const r = Report.load()[yesterdayKey(now)];
    const lines = memoItems(r && r.memo);
    if (!lines.length) return null;
    const timed = lines.map((l, i) => ({ i, t: memoTime(l) })).filter((x) => x.t && x.t.item).sort((a, b) => a.t.at - b.t.at || a.i - b.i)[0];
    const p = lines.length > 1 ? pickLine('morning_memo.more') : null;
    const more = p ? kinichOnly(fillLine(p.text, { n: lines.length - 1 })) : '';
    return timed ? { key: 'morning_memo.timed', vars: { time: timed.t.time, item: cut(timed.t.item) }, more }
      : { key: 'morning_memo.plain', vars: { item: cut(lines[0]) }, more };
  }
  // 文だけ（起きたの返事に添える・確かめる用）
  function memoText(now = new Date()) {
    const m = memoLine(now);
    const p = m && pickLine(m.key);
    return p ? kinichOnly(fillLine(p.text, m.vars)) + m.more : '';
  }
  const memoHour = (now) => now.getHours() >= MEMO_FROM && now.getHours() < MEMO_UNTIL;
  // ホームを開いたとき（Scenes.show から）
  function memo(s, now) {
    if (!memoHour(now) || s.shown[MEMO_SHOWN] === todayKey(now)) return false;
    const m = memoLine(now);
    if (!m || !showLine(m.key, { vars: m.vars, extra: m.more, weight: W.notice })) return false;
    s.shown[MEMO_SHOWN] = todayKey(now);
    return true;
  }
  // 記録を押したとき：まだ出していなければ、返事に添える文（'' はなし）
  function memoForRecord(now = new Date()) {
    const s = load();
    if (!memoHour(now) || s.shown[MEMO_SHOWN] === todayKey(now)) return '';
    const text = memoText(now);
    if (text) { s.shown[MEMO_SHOWN] = todayKey(now); save(s); }
    return text;
  }

  const shownToday = (s, key, now) => s.shown[key] === todayKey(now);
  function mark(s, key, now) { s.shown[key] = todayKey(now); }

  // ホームを開いたとき（app.js の showIdle から）。出したら true
  function show(now = new Date()) {
    const s = load();
    try {
      const first = firstLaunch(s, now);
      if (memo(s, now)) return true; // 明日へのメモ（重さ1。D-161）
      if (typeof BreakCall !== 'undefined' && BreakCall.offer(now, s.shown)) return true; // 休憩の声掛け（D-194。前回使ってから3時間）
      if (first && showLine(first, { weight: W.carry })) return true;
      for (const { key, vars, title } of careKeys(s, now)) {
        if (shownToday(s, key, now) || (key.startsWith('home.after_') && s.shown[key] === yesterdayKey(now))) continue; // 2日続けて出さない
        if (showLine(key, { vars, weight: W.carry })) { mark(s, key, now); if (title) rememberTitle(s, title, now); return true; }
      }
      const pattern = typeof Stats !== 'undefined' ? Stats.patternLine(now) : null; // 記録のくせ（D-060 ⑩）
      if (pattern && showLine(pattern, { weight: W.carry })) { Stats.markShown(pattern, now); return true; }
      if (typeof Season !== 'undefined' && Season.offer(now)) return true; // 夏と年末の連休を聞く（D-191。2週間前から）
      if (typeof Summary !== 'undefined' && Summary.offerHome(now, s.shown)) return true; // 毎日の時刻の見直しの提案（D-160。夜に1日1回）
      const ms = milestone(s, now);
      if (ms && !s.shown[ms] && showLine(ms, { weight: W.normal })) { s.shown[ms] = todayKey(now); return true; }
      const tp = tasksProgress(s, now);
      if (tp && showLine(tp.key, { vars: tp.vars, weight: W.after })) return true;
      const left = noneDone(now);
      if (left && !shownToday(s, NONE_DONE, now) && showLine(NONE_DONE, { vars: { left }, weight: W.normal })) { mark(s, NONE_DONE, now); return true; }
      if (!shownToday(s, 'rare.open', now) && Math.random() < RARE && showLine('rare.open', { weight: W.normal })) { mark(s, 'rare.open', now); return true; }
      return false;
    } finally {
      save(s);
    }
  }
  // タスクの画面などからホームに戻ったとき：まだ出していない明日へのメモと、タスクの進み具合だけを見る（夕方の提案・通知の強調中は出さない）
  function backHome(now = new Date()) {
    if (Touch.showMuted(now.getTime())) return true; // 黙っている間は打ち切りの文のまま（D-089）
    if (document.querySelector('#view-home .bubble-choices:not([hidden])')) return false; // 選択肢が出ている間はそのまま
    if (document.body.classList.contains('from-notification')) return false;
    const s = load();
    if (memo(s, now)) { save(s); return true; } // 「起きた」の返事で言わなかった明日へのメモ（D-224）
    const tp = tasksProgress(s, now);
    save(s);
    // 日報を保存して戻ったら1回だけ「今日のことは把握した」（D-162。重さ2）。タスクの進み具合より先
    if (reportSaved) { reportSaved = false; if (showLine('home.after_report', { weight: W.after })) return true; }
    return Boolean(tp && showLine(tp.key, { vars: tp.vars, weight: W.after }));
  }
  let reportSaved = false; // 日報を保存してから、まだホームに戻っていない
  window.addEventListener('reportsaved', () => { reportSaved = true; });
  window.addEventListener('hashchange', () => { if (location.hash === '#home' || location.hash === '') backHome(); });
  return { show, backHome, load, memoForRecord, memoText };
})();

// ---------- 放置セリフ（D-162。2026-12-14 の依頼 5・Q10 A） ----------
// ホームで IDLE_MS のあいだ押す・触る・スクロールがなければ、その滞在で1回だけ（home_idle.default。一言の重さ4）。
// 滞在：ホームを出す（開く・ほかの画面から戻る・裏から戻る）から、ほかの画面へ移る・裏に回すまで。戻ったら新しい滞在。
// 選択肢が出ているとき・黙っている間は出さない。今の一言のほうが重いとき（記録の返事・明日へのメモ・前日の引き継ぎなど）も入れ替えない（D-161）。
// タイマーなどほかの動きは止めない（見張るだけ）
const IdleLine = (() => {
  const IDLE_MS = 60 * 1000;
  let timer = null;
  let done = false; // この滞在で出した
  const onHome = () => (location.hash === '' || location.hash === '#home') && document.visibilityState === 'visible' && document.body.dataset.state === 'ready';
  function stop() { clearTimeout(timer); timer = null; }
  function arm() {
    stop();
    if (!done && onHome()) timer = setTimeout(fire, IDLE_MS);
  }
  function fire() {
    timer = null;
    if (!onHome() || done) return;
    const blocked = document.querySelector('#view-home .bubble-choices:not([hidden])') || Touch.isMuted() || !canShowLine(LINE_WEIGHT.idle);
    if (blocked) { arm(); return; } // 今は出さない。もう一度待つ
    if (showLine('home_idle.default', { weight: LINE_WEIGHT.idle })) done = true; else arm();
  }
  function startStay() { done = false; arm(); }
  for (const type of ['pointerdown', 'keydown', 'wheel', 'touchstart']) document.addEventListener(type, () => { if (timer) arm(); }, { capture: true, passive: true });
  document.addEventListener('scroll', () => { if (timer) arm(); }, { capture: true, passive: true });
  window.addEventListener('hashchange', () => { if (onHome()) startStay(); else stop(); });
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') { if (onHome()) startStay(); } else stop(); });
  dialogueReady.then(() => startStay());
  return { IDLE_MS, startStay };
})();

// ---------- 休憩の声掛け（D-194。2026-12-22 の依頼 D。90分の通知の代わり） ----------
// アプリを開いていない時間を「続けて作業していたかもしれない時間」とみなし（推定）、仕事・学校の時間の中で、
// 前回アプリを使ってから3時間以上たって開いたとき、ホームでキィニチが休憩を促す（通知はしない。通知の許可がなくても出る）。
//   ・数え始め：前回使った時刻・今日の仕事開始の予定時刻・昼食の終わり（昼食の時間を過ぎていれば）のうち一番遅いもの
//     （昼食をはさんだら、そこで休んだとみなして昼食の後から数える。昼食の時間の中に開いたときは出さない）
//   ・仕事開始の予定時刻 ≦ 今 ＜ 仕事終わりの予定時刻で、「仕事終わり」をまだ押していないときだけ。休日・日中の過ごし方が「なし」の日は出さない
//   ・同じ空き時間には1回だけ（db.scenes の shown.break_gap に、数え始めた前回の時刻を残す）
// 前回使った時刻は db.lastSeen（この端末だけ。スプレッドシート・引っ越しには入れない）。表示中は1分ごと・裏に回すときに書く。
// 2分半より長く間が空いていたら「その間は使っていなかった」とみなす（iPhone が知らせずに止めたときも、次に動いたときに気づく）
const BreakCall = (() => {
  const GAP_MIN = 180;            // 前回使ってからこの分以上（3時間。利用者の希望値）
  const AWAY_MS = 150 * 1000;     // これより長く間が空いたら、使っていなかったとみなす
  const SHOWN = 'break_gap';
  const read = () => { const v = Store.read(DB.lastSeen, null); return v && Number.isFinite(v.at) ? v.at : null; };
  let alive = read();             // 最後に使っていたと分かっている時刻
  let before = null;              // 今の利用の前に、最後に使っていた時刻（数え始めの候補）
  // 使っている合図：間が空いていたら、空く前の時刻を before にする
  function refresh(now = Date.now()) {
    if (alive !== null && now - alive > AWAY_MS) before = alive;
    alive = now;
    Store.write(DB.lastSeen, { at: now });
  }
  refresh(); // 読み込んだとき（前の利用の最後の時刻を before に）
  setInterval(() => { if (document.visibilityState === 'visible') refresh(); }, 60 * 1000);
  const away = () => { alive = Date.now(); Store.write(DB.lastSeen, { at: alive }); };
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'hidden') away(); });
  window.addEventListener('pagehide', away);

  // 声を掛けるなら数え始めの時刻（ミリ秒）、掛けないなら null
  function due(now = new Date()) {
    refresh(now.getTime());
    if (!DAYTIME.uses || before === null) return null;
    const day = logicalDay(now);
    const times = Routine.timesFor(day);
    const ws = routineMinutes(times.work_start), we = routineMinutes(times.work_end);
    if (ws === null || we === null) return null;
    const at = (min) => day.getTime() + min * 60000;
    const t = now.getTime();
    if (t < at(ws) || t >= at(we) || Records.status('work_end', Records.day(now)).state === 'done') return null;
    let from = Math.max(before, at(ws));
    const ls = routineMinutes(times.lunch);
    if (ls !== null) {
      const band = Routine.load()[Routine.typeOf(day)];
      const le = ls + ((band && band.lunch && band.lunch.min) || BAND_DEFAULT_MIN.lunch);
      if (t >= at(ls) && t < at(le)) return null; // 昼食の時間の中
      if (t >= at(le)) from = Math.max(from, at(le));
    }
    return t - from >= GAP_MIN * 60000 ? before : null;
  }
  // ホームを開いたとき（Scenes.show から）。出したら true。shown は Scenes の控え（呼ぶ側で保存する）
  function offer(now, shown) {
    const b = due(now);
    if (b === null || shown[SHOWN] === String(b)) return false;
    if (!showLine('break_gap.default', { weight: LINE_WEIGHT.carry })) return false;
    shown[SHOWN] = String(b);
    return true;
  }
  return { due, offer, refresh, GAP_MIN };
})();
