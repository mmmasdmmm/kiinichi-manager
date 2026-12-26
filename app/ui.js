// 各画面が共通で使う画面部品（確認ダイアログ・取り消しの表示・ごみ箱・画面を開いたときの描き直し）。

// 変わったときだけ書き換える（P3-04）
function setIfChanged(el, text) { if (el.textContent !== text) el.textContent = text; }

// 削除の前の確認（I1-04, D-031）。「やめる」に最初のフォーカスを置く。枠の外を押す・Esc は「やめる」と同じ
// danger を false にすると「OK」を赤にしない（消す操作でない確認。例：タスクを開始で動いているタイマーを置き換える）
function confirmDialog(message, okLabel = '削除する', danger = true) {
  const dlg = document.getElementById('confirm');
  document.getElementById('confirm-text').textContent = message;
  document.getElementById('confirm-ok').textContent = okLabel;
  document.getElementById('confirm-ok').classList.toggle('danger', danger);
  return new Promise((resolve) => {
    dlg.returnValue = '';
    dlg.addEventListener('close', () => resolve(dlg.returnValue === 'ok'), { once: true });
    dlg.showModal();
    document.getElementById('confirm-cancel').focus();
  });
}
document.getElementById('confirm').addEventListener('click', (e) => { if (e.target === e.currentTarget) e.currentTarget.close(); });

// くり返しの予定を直す・消すときの範囲（D-166 ③）。'one'（この回だけ）・'after'（これ以降すべて）・null（やめる）。
// 下から出る画面に、2つの選び方を「何が変わるか」の説明つきの行で出す（D-168）。one に null を渡すと「この回だけ」を出さない（くり返しの曜日を変えたとき）。
// danger は消すとき（選び方の名前を注意の色に）。「やめる」に最初のフォーカス
function scopeDialog({ title, name, one = null, after, note = '', danger = false }) {
  const $ = (id) => document.getElementById(id);
  const dlg = $('event-scope');
  $('event-scope-title').textContent = title;
  $('event-scope-text').textContent = name;
  $('event-scope-note').textContent = note;
  $('event-scope-note').hidden = !note;
  $('event-scope-one').hidden = !one;
  $('event-scope-one-sub').textContent = one || '';
  $('event-scope-after-sub').textContent = after;
  for (const b of [$('event-scope-one'), $('event-scope-after')]) b.classList.toggle('danger', danger);
  return new Promise((resolve) => {
    dlg.returnValue = '';
    dlg.addEventListener('close', () => resolve(['one', 'after'].includes(dlg.returnValue) ? dlg.returnValue : null), { once: true });
    dlg.showModal();
    $('event-scope-cancel').focus();
  });
}
document.getElementById('event-scope').addEventListener('click', (e) => { if (e.target === e.currentTarget) e.currentTarget.close(); });

// 5秒で消える知らせ。undo を渡すと「取り消す」が付く（I3-02）。渡さなければ文だけ（保存の失敗など）
function makeToast(el) {
  let timer = null;
  let undoAction = null;
  function hide() {
    el.hidden = true;
    undoAction = null;
    clearTimeout(timer);
  }
  function show(message, undo = null) {
    if (message === SAVE_FAILED) Sound.play('open'); // 押した操作が保存できなかった（R8。知らせの帯が出ること自体では鳴らさない）
    undoAction = undo; // 前の知らせの操作はそのまま確定する
    const msg = document.createElement('span');
    msg.textContent = message;
    const parts = [msg];
    if (undo) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'undo';
      btn.textContent = '取り消す';
      btn.addEventListener('click', () => {
        const fn = undoAction;
        hide();
        if (fn) { fn(); Sound.play('open'); } // 取り消したらきゅうすを開ける音（R8）
      });
      parts.push(btn);
    }
    el.replaceChildren(...parts);
    el.hidden = false;
    clearTimeout(timer);
    timer = setTimeout(hide, 5000);
  }
  return { show, hide };
}

// キィニチの文を出す（D-231）。行は面の端まで使い、最後の3文字だけは離さない（「い。」だけが次の行に残らないように）。
// text-wrap: pretty は使わない：iOS 26 の Safari は全部の行の長さをそろえるため、面の端よりずっと手前で折り返す
const LINE_TAIL = 3;
function putLine(el, text) {
  const chars = [...text];
  const tail = document.createElement('span');
  tail.className = 'line-tail';
  tail.textContent = chars.slice(-LINE_TAIL).join('');
  el.replaceChildren(chars.slice(0, -LINE_TAIL).join(''), tail);
}

// 画面の一言（1 画面に 1 つ。C10-02）。状況（セリフ集のキー）が変わったときだけ選び直す。開くたびには変えない（D-031 ②）
// say.react(key, vars) … 区切りのよい操作のあとの短い反応（D-059）。状況が変わるまで、反応のセリフを残す
// say.fixed(id, text) … 決まった文を出す（通知と同じ文を画面にも出すとき。ポモドーロの区切り。D-207）。id が同じ間は書き換えない
function makeSay(lineEl) {
  let shown = null;
  let reacting = false;
  // 話し方を変えたら、次に画面を描くときに今の話し方で選び直す（開き直さなくても切り替わる。D-090）
  window.addEventListener('tonechange', () => { shown = null; reacting = false; });
  const say = (key) => {
    if (key === shown) return; // 同じ状況なら選び直さない（反応を出していれば、それを残す）
    shown = key;
    reacting = false;
    dialogueReady.then(() => {
      if (shown !== key || reacting) return;
      const picked = pickLine(key);
      putLine(lineEl, picked ? kinichOnly(picked.text) : '…'); // アハウの合いの手はホームだけ（D-085）
    });
  };
  say.react = (key, vars = {}) => {
    reacting = true;
    dialogueReady.then(() => {
      const picked = pickLine(key); // 候補が2つ以上なら、続けて同じ言い回しにしない（C1-02）
      if (picked) putLine(lineEl, kinichOnly(fillLine(picked.text, vars)));
    });
  };
  say.fixed = (id, text) => {
    if (id === shown) return;
    shown = id;
    reacting = true; // 前の状況のセリフが遅れて届いても、上書きしない
    putLine(lineEl, text);
  };
  return say;
}

// ごみ箱のボタン（タスクなど）
function trashButton(label, onClick) {
  const del = document.createElement('button');
  del.type = 'button';
  del.className = 'task-del';
  del.setAttribute('aria-label', label);
  del.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 7h14M10 7V5h4v2M7 7l1 13h8l1-13"/></svg>';
  del.addEventListener('click', onClick);
  return del;
}

// その画面のタブを開いたときと、裏から戻ったときに描き直す
function onShow(view, render) {
  window.addEventListener('hashchange', () => { if (location.hash === '#' + view) render(); });
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') render(); });
}

// 帯で選んだ・スイッチを切り替えたときの音（R8。D-139）。document で受けるので、それぞれの押したときの処理（設定の保存）のあとに鳴る。
// 効果音をオンにしたときは鳴り、オフにしたときは鳴らない
document.addEventListener('click', (e) => {
  const b = e.target.closest && e.target.closest('button');
  if (!b || b.disabled) return;
  if (b.getAttribute('role') === 'switch' || b.closest('.seg, .schedule-modes')) Sound.play('select');
});

// 押しただけで決まる操作の音（R8 の2回目。D-145）。押した所が合う最初の決まりの音を鳴らす。
// 押したときの処理より先に受けるので、開く・たたむは押す前の状態で決める（開いていれば閉める、たたんでいれば開ける）。
// 保存・送る・記録などの結果の音（決定・完了・失敗）と、下から出る画面・入力の欄を開ける音は、それぞれの処理の中で鳴らす
const toggleSound = (attr) => (el) => (el.getAttribute(attr) === 'true' ? 'close' : 'open');
const SOUND_RULES = [
  // 移る（カーソル移動9。「選ぶときの音」をオフにすると止まる）：タブ・右上のボタン・戻るのリンク・前後の日と月・今日・カレンダーの日
  ['a[href^="#"], #day-prev, #day-next, #day-today, #cal-prev, #cal-next, #cal-today, .cal-cell', 'move'],
  // 「詳しく」・前の日報などのたたむ所
  ['summary', (el) => (el.parentElement && el.parentElement.open ? 'close' : 'open')],
  ['#routine-open, .routine-summary-btn, .prio-tag, .summary-day-btn, .sub-done-btn', toggleSound('aria-expanded')],
  // 予定の長いメモ：行のどこを押しても開く・たたむ（D-205）。開いた中を押しても鳴らさない（「編集 ›」は開く画面の音）
  ['.memo-full', () => null],
  ['.memo-row', (el) => toggleSound('aria-expanded')(el.querySelector('.memo-toggle'))],
  ['#records-sheet-edit', toggleSound('aria-pressed')],
  // 閉じる・やめる（保存して閉じるときは保存の音だけ）
  ['#records-sheet-close, #event-cancel, #event-scope-cancel, #slot-cancel, #routine-day-close, #routine-band-close, #task-actions-close, #task-cancel, #task-edit-cancel, #confirm-cancel, '
    + '#timer-new-cancel, #timer-close, #timer-tasks-close, #pomo-cancel, #weekly-reply-cancel, #ring-color-close, #portrait-cancel, #portrait-editor-hide, #faces-close, #face-check-cancel, #face-check-close', 'close'],
  // 開ける・戻す
  ['#report-more, #weekly-reply-open, #ring-color-reset, #portrait-center, #portrait-spot-clear, #portrait-editor-show, #portrait-reset, '
    + '#portrait-adjust, #faces-open, button.face-row, #face-check-remove, .sub-add-btn', 'open'],
  // 週報を今の話し方で書き直してもらう（送る＝決定。D-148）
  ['#weekly-redo', 'decide'],
  // 立ち絵の「写真から選ぶ」・表情ごとの画像の「選ぶ」（写真を選ぶ画面へ移る。カーソル移動9。D-146・D-219）
  ['label.file-btn, label.face-row', 'cursor'],
  // 選ぶ（帯・スイッチのほかに。財布）
  ['#ring-color-pick .swatch-btn, .slot-kinds [data-kind], #slot-tasks button, #slot-colors button, #event-colors button, #report-form .mood, .summary-fix, #portrait-spot-parts button, .step-btn', 'select'],
];
document.addEventListener('click', (e) => {
  if (!e.target.closest) return;
  for (const [sel, id] of SOUND_RULES) {
    const el = e.target.closest(sel);
    if (!el || el.disabled) continue;
    const s = typeof id === 'function' ? id(el) : id;
    if (s) Sound.play(s);
    return;
  }
}, true);
// 帯の「日付…」で日付を選んだ・見込み時間の「入力…」で分を入れた（入力を確定したとき）
document.addEventListener('change', (e) => {
  if (e.target.closest && e.target.closest('.seg-date, .est-input')) Sound.play('select');
}, true);
