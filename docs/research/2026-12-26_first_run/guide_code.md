# 案内のコードの控え（おためし版 2026-12-26 時点）

おためし版で動いている、まわりを暗くする案内のコードです。考え方と使い方は `README.md` にあります。このフォルダの中では動きません。

## 通常版に入れるときに直す所

- **`STEPS`**：案内の文と、明るく見せる所。`#notice-try`（通知の見本のボタン）と `#notice-banner`（見本の通知）は通常版にありません。
- **始めるきっかけ**：おためし版は「始める」を押した直後に `Guide.start()` を呼びます。通常版では、設定を終えて画面が読み直されたあとも始まり、2回は出ないように、出したことを端末に覚えます。
- **記録のボタン**：押すと本物の記録が残ります（`README.md` の6章の2）。
- **見た目**：`.guide-say` の角丸は、通常版の決まり（CR-S03）の例外になります。大きさや色は `docs/design.md` のトークンにそろえます。

## おためし版の検査で確かめていること

- 明るい所だけが押せて、押すと返事のあとに2つめが出る
- 暗い所を押すと、案内がすべて終わる
- 何時に始めても1つめが出る。記録のボタンが出ない時間帯は「…」を見せ、一覧を閉じてから2つめを出す
- 連休の質問などに答えるまで、次の案内は待つ

## JavaScript

```js
// はじめの案内：まわりを暗くして、押す所だけを明るく見せる。1つめは記録のボタン、2つめは通知の見本。
// 明るい所はそのまま押せる。暗い所を押すと、案内をすべて終える
const Guide = (() => {
  const GAP = 5, ROUND = 12;     // 明るい所の、まわりの余白と角の丸み
  const SIDE = 14, TIP = 14;     // 吹き出しの、画面の端との間と、明るい所との間
  const FIRST_MS = 600;          // ホームが見えてから、1つめを出すまで
  const REPLY_MS = 2600;         // 記録の返事を読む間。これを待ってから2つめを出す
  const $ = (id) => document.getElementById(id);
  const STEPS = [
    { text: '押してみてください', target: () => document.querySelector('#record-acts .act.primary') || document.querySelector('#record-acts .act:not(.done)') || $('records-more') }, // 記録ボタンの出ない時間帯は「…」（記録の一覧）
    { text: 'キィニチからの通知を試せます', target: () => $('notice-try') },
  ];
  let step = -1;      // 次に出す、または出している案内。-1 は終わり
  let target = null;  // 出している間だけ、明るく見せているボタン
  let timer = null;

  const roundRect = (x, y, w, h, r) => `M${x + r} ${y}h${w - 2 * r}a${r} ${r} 0 0 1 ${r} ${r}v${h - 2 * r}a${r} ${r} 0 0 1 ${-r} ${r}h${2 * r - w}a${r} ${r} 0 0 1 ${-r} ${-r}v${2 * r - h}a${r} ${r} 0 0 1 ${r} ${-r}z`;
  function place() {
    if (!target) return;
    const next = STEPS[step].target(); // 記録のボタンは、時間がたつと作り直されることがある
    if (!next) { end(); return; }
    target = next;
    const b = target.getBoundingClientRect(), W = document.documentElement.clientWidth, H = window.innerHeight;
    $('guide-shade').setAttribute('d', `M0 0H${W}V${H + 200}H0z${roundRect(b.left - GAP, b.top - GAP, b.width + 2 * GAP, b.height + 2 * GAP, ROUND)}`);
    const say = $('guide-say'), mid = b.left + b.width / 2, below = b.top < H / 2;
    const left = Math.max(SIDE, Math.min(mid - say.offsetWidth / 2, W - SIDE - say.offsetWidth));
    say.classList.toggle('below', below);
    say.style.left = `${left}px`;
    say.style.top = `${below ? b.bottom + TIP : b.top - TIP - say.offsetHeight}px`;
    say.style.setProperty('--tip', `${mid - left}px`);
  }
  // ホームが見えていて、質問や一覧が開いていないとき
  const free = () => document.visibilityState === 'visible' && !$('view-home').hidden && $('notice-banner').hidden
    && !document.querySelector('dialog[open], #view-home .bubble-choices:not([hidden])') && !document.body.classList.contains('portrait-edit');
  function wait(ms) {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (!free()) { wait(400); return; }
      target = STEPS[step].target();
      if (!target) { end(); return; }
      $('guide-say').textContent = STEPS[step].text;
      $('guide').hidden = false;
      place();
    }, ms);
  }
  function hide() { target = null; $('guide').hidden = true; }
  function end() { clearTimeout(timer); hide(); step = -1; }
  function start() { step = 0; wait(FIRST_MS); }

  document.addEventListener('click', (e) => {
    if (step < 0) return;
    if (e.target === $('guide-shade') || (e.target.closest && e.target.closest('#notice-try'))) { end(); return; } // 通知は、2つめを待たずに押してもよい
    if (target && target.contains(e.target)) { hide(); step += 1; wait(REPLY_MS); }
  }, true);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && target) end(); });
  window.addEventListener('hashchange', () => { if (target) end(); });
  window.addEventListener('resize', place);
  new MutationObserver(place).observe($('record-acts'), { childList: true });
  return { start, end };
})();
```

## HTML

```html
<div id="guide" class="guide" hidden><svg aria-hidden="true"><path id="guide-shade" class="guide-shade" fill-rule="evenodd"/></svg><p id="guide-say" class="guide-say" role="status"></p></div>
```

## CSS

```css
.guide { position: fixed; inset: 0; z-index: calc(var(--z-edit) + 1); pointer-events: none; animation: guide-in var(--dur-base) var(--ease-out); }
.guide svg { position: absolute; inset: 0; width: 100%; height: 100%; }
.guide-shade { fill: var(--color-ink); fill-opacity: 0.76; pointer-events: fill; } /* 穴の所は、下のボタンがそのまま押せる */
.guide-say { --tip: 50%; position: absolute; margin: 0; padding: var(--space-3) 18px; border-radius: 18px; background: var(--color-text); color: var(--color-ink); font-size: var(--fs-subhead); font-weight: 700; line-height: var(--lh-tight); white-space: nowrap; }
.guide-say::after { content: ""; position: absolute; left: var(--tip); top: 100%; margin-left: -9px; border: 9px solid transparent; border-bottom-width: 0; border-top-color: var(--color-text); }
.guide-say.below::after { top: auto; bottom: 100%; border-width: 0 9px 9px; border-color: transparent transparent var(--color-text); }
@keyframes guide-in { from { opacity: 0; } }
```
