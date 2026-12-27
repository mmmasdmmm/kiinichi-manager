// 今週の話題（D-244）。日報の画面のいちばん下の欄。週報の「この週のこと」の1つ目で必ず触れる（weekly.js・送信サーバー）。
// 日報の欄とは違い、週（月曜の朝4時から）に1つ。書くたびに保存するので「保存する」を押さなくても残り、週が替わるまで何度でも書き直せる。
// 保存は localStorage の db.topic。スプレッドシートには控えない（週報と同じ）。
const Topic = (() => {
  const $ = (id) => document.getElementById(id);
  const input = $('report-topic');
  const load = () => { const t = Store.read(DB.topic, {}); return t && typeof t === 'object' && !Array.isArray(t) ? t : {}; };
  // その日の入る週の初め（月曜）。day は 'YYYY-MM-DD'
  function weekOf(day) { const d = parseDay(day); return dateStr(addDays(d, -((d.getDay() + 6) % 7))); }
  const text = (week) => String((load()[week] || {}).text || '').trim();
  let week = null; // 欄に出している週
  // 週報を使わない端末（権限がない・「週報の作成」がオフ）では、使われない欄を出さない。書いてあれば出す
  function renderField() {
    $('report-topic-field').hidden = !((Prefs.get('weekly') && Settings.weekly() !== 'none') || input.value);
    $('report-topic-full').hidden = input.value.length < input.maxLength;
  }
  function show(day) {
    const next = weekOf(day);
    if (next !== week) { week = next; input.value = (load()[week] || {}).text || ''; }
    renderField();
  }
  input.addEventListener('input', () => {
    const all = load();
    if (input.value.trim()) all[week] = { text: input.value, at: Date.now() }; else delete all[week];
    if (!Store.write(DB.topic, all)) { $('report-status').textContent = SAVE_FAILED; $('report-status').className = 'status ng'; }
    $('report-topic-full').hidden = input.value.length < input.maxLength;
  });
  for (const name of ['pushserverchange', 'pushrolechange']) window.addEventListener(name, renderField);
  return { text, show, of: (day) => text(weekOf(day)) };
})();
