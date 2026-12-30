// 声掛けの通知予約（D-015, D-049）。アプリは閉じている間に動けないので、記録や毎日の時刻が変わるたびに、
// 「今日このあと送る通知」を作り直して送信サーバーに予約・更新・取り消しする。サーバーは時刻が来たら送るだけ。
//   毎日の時刻の項目ごとに、設定で「時刻ちょうど」「30分後」「なし」を選ぶ（D-098）。記録か「今日はなし」で取り消す
//     食事 meal:<日付>:<項目>／就寝 sleep:<日付>／ほか call:<日付>:<項目>
//     セリフ：食事の30分後 midday_check.meal_overdue、就寝ちょうど before_sleep.default、ほかは call_on_time.<項目>・call_late.<項目>（文がなければ送らない。仮案は D-213）
//   （休憩の90分後の通知はやめた。休憩はアプリを開いたときにホームで促す：touch.js の BreakCall。D-194。予約済みの break:<日付> は次のすり合わせで取り消される）
//   夜     night:<日付>                 就寝の1時間前。夕食・入浴・歯磨きの残りの数でセリフを変え、残っているものの名前を {items} に入れる（D-241）。残りがなければ送らない。「ひかえめ」のときも送らない（D-225）
//   予定   event:<日付>:<印>            時刻のある予定の10分前（D-054・D-167）。予定の名前を本文に差し込む（メモは入れない）
// 本文・題名・押したときの URL は端末の控え（notice.js の Notice。IndexedDB）にだけ置き、送信サーバーにはキーと時刻と汎用の一言だけを渡す（D-171 ④）。
// 予定の印は予定の id だけから作る（名前・時刻は混ぜない。キーから予定が分からないように）
// 通知の種類（tag）はキーの最初の「:」より前（worker_v2.js）。同じ種類は新しい通知で置き換わる。
// app.js（Records・plannedMinutes・repairPush）、routine.js、dialogue.js、settings.js、notice.js の後に読み込む。

const Voice = (() => {
  const LATE_AFTER = 30;   // 分。「30分後」の声掛け（D-098）
  const NIGHT_BEFORE = 60; // 分
  const EVENT_BEFORE = 10; // 分（D-167）
  const MIN_LEAD_MS = 60 * 1000; // これより近い時刻の予約は作らない（届くのが間に合わない）
  const MEALS = [['breakfast', '朝食'], ['lunch', '昼食'], ['dinner', '夕食']];
  const NIGHT_ITEMS = { dinner: ['夕食', '晩飯'], bath: ['入浴', '風呂'], brush: ['歯磨き', '歯磨き'] }; // 就寝1時間前の声掛けで見るもの。呼び方は [依頼人, 友人・甘やかし]（D-241）

  // 朝4時区切りの分 → その日の時点（ミリ秒）
  function atOf(now, minutes) {
    const d = logicalDay(now);
    d.setMinutes(minutes);
    return d.getTime();
  }
  // セリフ集から1本（同じキーなら同じ候補。通知の本文と、開いたときのセリフをそろえる）
  function lineFor(trigger, key) {
    const lines = candidates(trigger);
    if (!lines) return null;
    let h = 0;
    for (const c of key) h = (h * 31 + c.charCodeAt(0)) >>> 0;
    const index = h % lines.length;
    return { text: lines[index], index, trigger };
  }
  // about：その通知の項目 { id, label }。URL に項目と日付を付け、押したときの動きを分ける（D-099・D-256）。
  //   RECORD_ON_TAP の項目（起床）は record：押すとその場で記録する。本文の下の行に「押すと◯◯を記録」と書く（題名はどの通知も同じ。D-245）
  //   ほかは act：アプリを開くだけ。通知と同じセリフを出し、その項目の記録ボタンを主ボタンにする（app.js）。どちらも、別の日に押したら何もしない
  // D-256 は試しなので、戻すときは RECORD_ON_TAP に項目を足す
  const RECORD_ON_TAP = ['wake'];
  function item(key, at, trigger, vars = null, about = null) {
    const line = lineFor(trigger, key);
    if (!line) return null;
    let extra = vars && vars.title ? `&title=${encodeURIComponent(vars.title)}` : '';
    if (vars && vars.ids) extra += `&items=${vars.ids.join(',')}`;
    const record = Boolean(about) && RECORD_ON_TAP.includes(about.id);
    if (about) extra += `&${record ? 'record' : 'act'}=${about.id}&day=${todayKey(new Date(at))}`;
    const url = new URL(`index.html?source=webpush&trigger=${trigger}&line=${line.index}&h=${lineHash(line.text)}${extra}`, location.href).href;
    const note = record ? `\n押すと${about.label}を記録` : '';
    return [key, { at, title: Notice.TITLE, body: kinichOnly(fillLine(line.text, vars || {})) + note, url }]; // 通知にはアハウを入れない（D-085）
  }
  // 就寝1時間前の声掛け：まだ記録のないもの（ids）から、場面と差し込む名前を決める。1つもなければ null
  const unrecorded = (ids, now) => ids.filter((id) => Records.status(id, Records.day(now)).state === 'none');
  function nightCall(ids) {
    if (!ids.length) return null;
    const items = ids.map((id) => NIGHT_ITEMS[id][currentTone() === 'client' ? 0 : 1]).join('と');
    return { trigger: ids.length >= 3 ? 'night_check.many_left' : 'night_check.some_left', vars: { items, ids } };
  }
  function nightNow(now) {
    const planned = plannedMinutes(now);
    return nightCall(unrecorded(Object.keys(NIGHT_ITEMS).filter((id) => id === 'brush' || planned[id] !== null), now));
  }
  // その通知から開いたとき：通知に出した名前（URL の items）から、開くまでに記録したものを除く
  function nightOpened(list, now = new Date()) {
    const ids = Object.keys(NIGHT_ITEMS).filter((id) => String(list || '').split(',').includes(id));
    return ids.length ? nightCall(unrecorded(ids, now)) : nightNow(now); // 前の版の通知には items がない
  }
  // 予定の印（キーに使える文字だけ）。予定の id（作ったときの乱数）だけから作り、名前や時刻は混ぜない（D-171 ④）
  function mark(ev) {
    let h = 0;
    for (const c of String(ev.id)) h = (h * 31 + c.charCodeAt(0)) >>> 0;
    return h.toString(36);
  }

  // 今日このあと送る通知 { キー: { at, title, body, url } }
  function plan(now = new Date()) {
    const out = {};
    if (!Prefs.get('voice')) return out;
    const date = todayKey(now);
    const day = Records.day(now);
    const planned = plannedMinutes(now);
    const st = (id) => Records.status(id, day).state; // none / done / skipped
    const add = (entry) => { if (entry && entry[1].at > now.getTime() + MIN_LEAD_MS) out[entry[0]] = entry[1]; };
    for (const [id, label] of ROUTINE_ITEMS) {
      const mode = Prefs.callMode(id);
      if (mode === 'off' || planned[id] === null || st(id) !== 'none') continue;
      const meal = MEALS.some(([m]) => m === id);
      const key = meal ? `meal:${date}:${id}` : id === 'sleep' ? `sleep:${date}` : `call:${date}:${id}`;
      const trigger = meal && mode === 'late' ? 'midday_check.meal_overdue'
        : id === 'sleep' && mode === 'on' ? 'before_sleep.default' : `call_${mode === 'on' ? 'on_time' : 'late'}.${id}`;
      add(item(key, atOf(now, planned[id] + (mode === 'late' ? LATE_AFTER : 0)), trigger, null, { id, label }));
    }
    if (Prefs.callLevel() !== 'low' && planned.sleep !== null && st('sleep') === 'none') {
      const night = nightNow(now);
      if (night) add(item(`night:${date}`, atOf(now, planned.sleep - NIGHT_BEFORE), night.trigger, night.vars));
    }
    // 時刻のある予定（今日のこのあと。朝4時まで）の10分前（D-054・D-167）。終日の予定には掛けない
    const dayEnd = atOf(now, (24 + DAY_STARTS_AT) * 60);
    for (const ev of Calendar.timedBetween(now.getTime(), dayEnd)) {
      add(item(`event:${date}:${mark(ev)}`, ev.start - EVENT_BEFORE * 60000, 'event_before.default', { title: ev.title.slice(0, 60) }));
    }
    return out;
  }

  // ---------- 送信サーバーとのすり合わせ ----------
  // db.notify = { 予約したキー: { at, body, w } }。届かなかった呼び出しは、次にすり合わせるときにやり直す。
  // w は送信サーバーに渡した形の版（1＝キーと時刻と汎用の一言だけ。D-171 ④）。w のない控えは本文ごと送った前の形なので、送り直して置き換える
  const WIRE = 1;
  function sent() { const s = Store.read(DB.notify, {}); return s && typeof s === 'object' && !Array.isArray(s) ? s : {}; }
  let chain = Promise.resolve();
  let timer = null;
  function sync(now = new Date()) {
    chain = chain.then(async () => {
      if (document.body.dataset.state !== 'ready' || !Settings.ready() || !pushAllowed()) return; // 通知を断った端末の予約は入れない（D-225）
      const want = plan(now);
      const have = sent();
      // 先に端末の控えを書く（届いた通知の本文はここから出す）。書けなくても予約は続ける（届けば汎用の一言になる）
      await Notice.put(want).catch(() => {});
      let lost = false;
      for (const [key, v] of Object.entries(want)) {
        if (have[key] && have[key].at === v.at && have[key].body === v.body && have[key].w === WIRE) continue;
        try {
          const r = await Settings.api('/api/schedule', { method: 'POST', body: Notice.wire(key, v, location.href) });
          have[key] = { at: v.at, body: v.body, w: WIRE };
          Store.write(DB.notify, have);
          if (r.subscribed === false) lost = true;
        } catch (_) { return; } // 通信できない：次の機会にやり直す
      }
      if (lost) repairPush(); // 購読が切れていたら登録し直す（D-033）
      for (const key of Object.keys(have)) {
        if (want[key]) continue;
        if (have[key].at > Date.now()) {
          try { await Settings.api('/api/cancel', { method: 'POST', body: { key } }); } catch (_) { return; }
        }
        else Stats.countNotified(key); // 取り消されないまま時刻を過ぎた＝送った（内部の記録。D-060 ⑩）
        delete have[key]; // 過ぎたものは取り消さずに忘れる
        Store.write(DB.notify, have);
      }
    }).catch(() => {});
    return chain;
  }
  // 記録を続けて押したときにまとめるため、少し待ってからすり合わせる
  function soon() {
    clearTimeout(timer);
    timer = setTimeout(() => sync(), 800);
  }
  window.addEventListener('recordschange', soon);
  window.addEventListener('routinechange', soon);
  window.addEventListener('calendarchange', soon); // 予定を足す・直す・消したら、予定の前の声掛けを付け替える（消した予定の分は取り消す）
  window.addEventListener('tonechange', soon);
  // 送信サーバーか端末が変わった（招待制に移った・戻した・登録し直した。D-173）：前の控えは新しい送信サーバーには無いので、忘れて全部入れ直す
  window.addEventListener('pushserverchange', () => { chain = chain.then(() => Store.write(DB.notify, {})); sync(); }); // 話し方を変えたら、通知の文をその話し方で選び直す（D-082）
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') soon(); });
  dialogueReady.then(() => sync());
  return { plan, sync, nightOpened };
})();
