// 表情差分（D-219・D-220）。今の表情を1つ決めて、ホームの立ち絵を差し替える。
// ・出ているセリフに表情が決めてあれば、そのセリフが出ている間はその表情（割り当てはセリフ集の face。data/dialogue_template.yaml）
// ・「おまかせ」のセリフなら、時刻と記録から決める。その条件と優先順はこのファイルだけに置く
// ・画像は設定の「立ち絵」→「表情ごとの画像」で写真から選ぶ。置き方・触る場所は通常の画像と共通（portrait.js）
// ・画像がないとき：セリフの表情は近い表情（INSTEAD）か通常の画像。時刻と記録の表情は飛ばして、次に当てはまるもの
// app.js（Records・todayMood・plannedMinutes）、tasks.js、report.js、routine.js、portrait.js の後に読み込む。
const Face = (() => {
  const $ = (id) => document.getElementById(id);
  const MIN = 60 * 1000;
  const MORNING_MIN = 90;      // 朝：起床から
  const WORK_OVER_MIN = 120;   // 仕事中：仕事終わりの記録がなければ、予定の終わりからこの時間で戻す
  const TIRED_MS = 120 * MIN;  // 心配：「疲れた」を選んでから
  const SOFT_MS = 30 * MIN;    // 柔らかい：日報の保存・タスクの完了から
  const SLEEP_OVER_MIN = 30;   // 深夜：就寝の予定からこの時間が過ぎても、就寝の記録がないとき
  const SLEEP_MAX_MIN = 360;   // 　　　長くてもこの時間まで（朝方に寝る人で、昼も深夜の顔にならないように）
  const HOLD_MS = 10 * MIN;    // 弱い表情へ戻すのは、変えてからこの時間がたってから（行ったり来たりしない）
  const FACES = [
    { id: 'morning', name: '朝', when: '起床から1時間半' },
    ...(DAYTIME.uses ? [{ id: 'work', name: DAYTIME.kind === 'school' ? '授業中' : '仕事中', when: `${DAYTIME.start}から${DAYTIME.end}まで` }] : []),
    { id: 'worried', name: '心配', when: '疲れた日と、気づかうセリフ' },
    { id: 'soft', name: '柔らかい', when: '完了・日報のあと、褒めるセリフ' },
    { id: 'late', name: '深夜', when: '0〜4時と、寝る前のセリフ' },
    { id: 'trouble', name: '困り', when: '触りすぎたときなどのセリフ' },
    { id: 'shy', name: '照れ', when: '照れるセリフ（主に甘やかし版）' },
  ];
  // セリフの表情の画像がないときの代わり（なければ通常の画像）。警戒・節目は文が少ないので、画像の枠は作らない
  const INSTEAD = { guard: ['work'], shy: ['soft'], fest: ['soft'] }; // 警戒は、目をそらす「困り」ではなく、まっすぐ見る「仕事中」（D-221）
  const START_MS = 1500;       // 開いたとき、最初の一言をこの時間まで待つ（時間帯の顔が一瞬出てから替わらないように）
  const ORDER = ['worried', 'soft', 'late', 'work', 'morning']; // 時刻と記録で決めるときの強さ（前ほど強い）

  // ---------- 今の表情を決める ----------
  // 時刻は「朝4時を 240、深夜1時を 1500」と数える分（logicalMinutes・plannedMinutes と同じ）
  function inMorning(day, plan, m) {
    const wake = Records.status('wake', day);
    const from = wake.state === 'done' ? routineMinutes(wake.time) : wake.state === 'skipped' ? null : plan.wake;
    return from !== null && m >= from && m < from + MORNING_MIN;
  }
  function inWork(day, plan, m) {
    if (!DAYTIME.uses) return false;
    const start = Records.status('work_start', day);
    if (Records.status('work_end', day).state === 'done' || start.state === 'skipped') return false;
    const planned = plan.work_start !== null && plan.work_end !== null;
    const planEnd = planned ? plan.work_end + (plan.work_end > plan.work_start ? 0 : 1440) : null; // 夜勤は日をまたぐ
    if (start.state !== 'done') return planned && m >= plan.work_start && m < planEnd;
    const from = routineMinutes(start.time);
    const end = planned && planEnd > from ? planEnd : from + BAND_DEFAULT_MIN.work; // 予定のない日は8時間とみなす
    return m >= from && m < end + WORK_OVER_MIN;
  }
  function isLate(day, plan, m) {
    if (m >= 1440) return true; // 0:00〜3:59
    if (plan.sleep === null || Records.status('sleep', day).state !== 'none') return false;
    return m >= plan.sleep + SLEEP_OVER_MIN && m < plan.sleep + SLEEP_OVER_MIN + SLEEP_MAX_MIN;
  }
  function isSoft(now) {
    const recent = (at) => at > 0 && now - at >= 0 && now - at < SOFT_MS;
    const reports = Report.load();
    return [logicalDay(now), addDays(logicalDay(now), -1)].some((d) => recent((reports[dateStr(d)] || {}).formAt))
      || Tasks.load().some((t) => t.done && recent(t.doneAt));
  }
  // 「疲れた」に初めて気づいた時刻を state に残し、そこから2時間。次の朝は、その日の調子をまだ選んでいなければ「朝」の間だけ
  function isWorried(now, day, plan, m, state) {
    const key = todayKey(now);
    const mood = todayMood(now);
    if (mood !== 'tired') delete state.tired;
    else if (!state.tired || state.tired.key !== key) state.tired = { key, at: now.getTime() };
    if (mood === 'tired') return now - state.tired.at < TIRED_MS;
    const yesterday = Report.load()[dateStr(addDays(logicalDay(now), -1))];
    return mood === null && Boolean(yesterday && yesterday.mood === 'tired') && inMorning(day, plan, m);
  }
  // 画像のある表情のうち、当てはまるいちばん強いもの（なければ null）
  function pick(now, images, state) {
    const day = Records.day(now), plan = plannedMinutes(now), m = logicalMinutes(now);
    const on = {
      worried: isWorried(now, day, plan, m, state), soft: isSoft(now), late: isLate(day, plan, m),
      work: inWork(day, plan, m), morning: inMorning(day, plan, m),
    };
    return ORDER.find((id) => images[id] && on[id]) || null;
  }
  const rank = (id) => (id ? ORDER.indexOf(id) : ORDER.length);
  function images() {
    const v = Store.read(DB.faces, null);
    return v && typeof v === 'object' && !Array.isArray(v) ? v : {};
  }
  let started = false;
  const put = (face) => { if (started) Portrait.setFace(face); return face; };
  // セリフの表情（通常と決めてあるとき・画像も代わりもないときは null＝通常の画像）
  const forLine = (id, have) => [id, ...(INSTEAD[id] || [])].find((x) => have[x]) || null;
  function update(now = new Date()) {
    const have = images();
    if (!Portrait.conf() || !Object.keys(have).length) return put(null);
    const saved = Store.read(DB.faceNow, null) || {};
    const state = { ...saved };
    const next = pick(now, have, state);
    const cur = saved.face && have[saved.face] ? saved.face : null;
    const since = now - (saved.at || 0);
    const hold = rank(next) > rank(cur) && since >= 0 && since < HOLD_MS; // 強い表情へはすぐ、弱い表情へは10分たってから
    if (!hold && next !== cur) Object.assign(state, { face: next, at: now.getTime() });
    if (JSON.stringify(state) !== JSON.stringify(saved)) Store.write(DB.faceNow, state);
    const line = homeFace && now.getTime() < homeFace.until ? homeFace.id : null;
    return put(line ? forLine(line, have) : hold ? cur : next);
  }

  // ---------- 設定の「表情ごとの画像」 ----------
  const sheet = $('faces');
  const nameOf = (id) => FACES.find((f) => f.id === id).name;
  let thumbs = []; // 一覧の小さな画像の URL（閉じたら片づける）
  const drop = (urls) => { for (const u of urls) URL.revokeObjectURL(u); };
  function renderEntry() {
    $('faces-open').hidden = !Portrait.conf(); // 通常の画像を選んでから
    $('faces-count').textContent = `${FACES.filter((f) => images()[f.id]).length}枚`;
  }
  function fileInput(label, onPick) {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = 'image/*';
    input.className = 'sr-only';
    input.setAttribute('aria-label', label);
    input.addEventListener('change', () => {
      const file = input.files && input.files[0];
      input.value = '';
      if (file) onPick(file);
    });
    return input;
  }
  // 1行：［小さな画像 名前・出る場面 …… 選ぶ／見る］。行のどこを押してもよい
  function row(f, url) {
    const li = document.createElement('li');
    li.dataset.id = f.id;
    const main = document.createElement(url ? 'button' : 'label');
    main.className = 'face-row' + (url ? '' : ' face-pick');
    const thumb = document.createElement(url ? 'img' : 'span');
    thumb.className = 'face-thumb';
    if (url) { thumb.src = url; thumb.alt = ''; } else { thumb.textContent = '＋'; thumb.setAttribute('aria-hidden', 'true'); }
    const body = document.createElement('span');
    body.className = 'sheet-body';
    const name = document.createElement('span');
    name.className = 'sheet-name';
    name.textContent = f.name;
    const when = document.createElement('span');
    when.className = 'sheet-state';
    when.textContent = f.when;
    body.append(name, when);
    const act = document.createElement('span');
    act.className = 'face-act';
    act.textContent = url ? '見る ›' : '選ぶ ›';
    main.append(thumb, body, act);
    if (url) {
      main.type = 'button';
      main.addEventListener('click', async () => { const blob = await Portrait.getBlob(Portrait.faceKey(f.id)); if (blob) openCheck(f.id, { ...images()[f.id], blob }, false); });
    } else main.prepend(fileInput(`「${f.name}」の画像を選ぶ`, (file) => choose(f.id, file)));
    li.append(main);
    return li;
  }
  async function renderSheet() {
    const have = images();
    const blobs = await Promise.all(FACES.map((f) => (have[f.id] ? Portrait.getBlob(Portrait.faceKey(f.id)) : null)));
    drop(thumbs);
    const urls = blobs.map((b) => b && URL.createObjectURL(b));
    thumbs = urls.filter(Boolean);
    $('faces-list').replaceChildren(...FACES.map((f, i) => row(f, urls[i])));
  }
  async function openSheet() {
    $('faces-status').textContent = '';
    await renderSheet();
    if (!sheet.open) sheet.showModal();
    sheet.scrollTop = 0;
  }
  async function choose(id, file) {
    const out = check ? $('face-check-status') : $('faces-status');
    out.textContent = '';
    try { openCheck(id, await Portrait.prepare(file), true); } catch (err) { out.textContent = err.message; }
  }

  // ---------- ホームで、通常の画像と見比べる ----------
  let check = null; // { id, blob, w, h, alpha, fresh, url, baseUrl }
  // 通常の画像と形が違うと位置がずれるので、先に知らせる
  function mismatch(p) {
    const c = Portrait.conf();
    if (c.alpha && !p.alpha) return 'この画像には背景があります。通常の画像は背景が透明です。';
    if (!c.alpha && p.alpha) return 'この画像は背景が透明です。通常の画像には背景があります。';
    return Math.abs((p.w / p.h) / (c.w / c.h) - 1) > 0.01 ? '通常の画像と縦横比が違います。顔や触る場所がずれることがあります。' : '';
  }
  function showSide(face) {
    $('face-check-face').setAttribute('aria-pressed', String(face));
    $('face-check-base').setAttribute('aria-pressed', String(!face));
    Portrait.setPreview(face ? check.url : check.baseUrl);
  }
  async function openCheck(id, p, fresh) {
    const base = await Portrait.getBlob();
    if (!base) { $('faces-status').textContent = '通常の画像が見つかりませんでした。設定の「写真から選ぶ」で選び直してください'; return; }
    if (check) drop([check.url, check.baseUrl]);
    check = { ...p, id, fresh, url: URL.createObjectURL(p.blob), baseUrl: URL.createObjectURL(base) };
    if (sheet.open) sheet.close();
    if (location.hash !== '#home') location.hash = '#home';
    const name = nameOf(id);
    $('face-check-title').textContent = `「${name}」の画像`;
    $('face-check-face').textContent = name;
    $('face-check-status').textContent = mismatch(p);
    $('face-check-other').replaceChildren(fileInput(`「${name}」の別の画像を選ぶ`, (file) => choose(id, file)), '別の画像');
    $('face-check-remove').hidden = fresh;
    $('face-check-cancel').hidden = !fresh;
    $('face-check-save').hidden = !fresh;
    $('face-check-close').hidden = fresh;
    $('face-check').hidden = false;
    document.body.classList.add('face-checking'); // 画像だけを見せる（セリフの面などで顔が隠れないように）
    showSide(true);
  }
  function endCheck(back = true) {
    if (!check) return;
    const old = check;
    check = null;
    $('face-check').hidden = true;
    document.body.classList.remove('face-checking');
    Portrait.setPreview(null);
    drop([old.url, old.baseUrl]);
    if (back) { location.hash = '#settings'; openSheet(); } // 続けてほかの表情を入れられるように、一覧へ戻る
  }
  async function saveCheck() {
    if (!check) return;
    const { id, blob, w, h, alpha } = check;
    try {
      await Portrait.putBlob(blob, Portrait.faceKey(id));
      if (!Store.write(DB.faces, { ...images(), [id]: { w, h, alpha, at: Date.now() } })) throw new Error();
    } catch (_) { $('face-check-status').textContent = SAVE_FAILED; Sound.play('open'); return; }
    Sound.play('decide'); // 保存（D-145）
    done();
  }
  async function removeCheck() {
    if (!check) return;
    const { id } = check;
    if (!(await confirmDialog(`「${nameOf(id)}」の画像を外しますか？`, '外す'))) return;
    const { [id]: _, ...rest } = images();
    if (!Store.write(DB.faces, rest)) { $('face-check-status').textContent = SAVE_FAILED; return; }
    try { await Portrait.putAll({ [Portrait.faceKey(id)]: null }); } catch (_) {}
    done();
  }
  function done() { update(); renderEntry(); endCheck(); }

  $('faces-open').addEventListener('click', openSheet);
  $('faces-close').addEventListener('click', () => sheet.close());
  sheet.addEventListener('click', (e) => { if (e.target === e.currentTarget) { Sound.play('close'); sheet.close(); } }); // 枠の外を押すと「閉じる」と同じ
  sheet.addEventListener('close', () => { drop(thumbs); thumbs = []; });
  $('face-check-face').addEventListener('click', () => showSide(true));
  $('face-check-base').addEventListener('click', () => showSide(false));
  $('face-check-cancel').addEventListener('click', () => endCheck());
  $('face-check-close').addEventListener('click', () => endCheck());
  $('face-check-save').addEventListener('click', saveCheck);
  $('face-check-remove').addEventListener('click', removeCheck);

  // ---------- 決め直すとき ----------
  // セリフが替わったとき（すぐ）、記録・日報・調子が変わったとき、ホームに戻ったとき、アプリに戻ったとき、開いている間は30秒ごと
  for (const type of ['recordschange', 'reportsaved', 'moodchange', 'routinechange', 'pageshow']) window.addEventListener(type, () => update());
  window.addEventListener('hashchange', () => {
    if (check && location.hash !== '#home') endCheck(false); // 確かめている途中でほかの画面へ移ったら、保存せずにやめる
    update();
  });
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') update(); });
  setInterval(() => { if (document.visibilityState === 'visible') update(); }, 30 * 1000);
  window.addEventListener('portraitchange', () => { renderEntry(); update(); });

  function start() { started = true; update(); }
  window.addEventListener('homeline', start);
  setTimeout(() => { if (!started) start(); }, START_MS); // セリフ集が読めないときも、立ち絵は出す

  renderEntry();
  return { FACES, update };
})();
