// 立ち絵（D-066、D-067、D-222）。
// ①写真から選んだ画像（この端末の IndexedDB。置き方は db.portrait）②最初から入っている立ち絵（portrait-default.js）③紋章、の順に出す。
// 画像はホームの画面いっぱいに、部品（時計・セリフの面・記録など）の後ろに敷く。
// 位置と大きさ・部品の透け具合は、ホームの画面そのものの上で合わせる（部品と重なる見えかたを確かめながら。D-067）。
// 表情ごとの画像（D-219）は、置き方と触る場所を通常の画像と共通にして、画像だけを差し替える（どれを出すかは face.js）。
// 写真の画像は送信サーバー・スプレッドシートには送らない。
const Portrait = (() => {
  const MAX_SIDE = 1200;      // 保存する画像の長いほうの辺
  const SCALE_MIN = 0.5, SCALE_MAX = 3;
  const SHIFT_MAX = 100;      // 位置のずれ（画面の幅・高さに対する %）
  const CLEAR_MAX = 90;       // 部品の地の透け具合（%）の上限。0 は今までどおり
  const $ = (id) => document.getElementById(id);

  // ---------- 保存（画像は IndexedDB、置き方は localStorage） ----------
  function idb() {
    return new Promise((resolve, reject) => {
      if (!window.indexedDB) { reject(new Error('この端末では画像を保存できません')); return; }
      const req = indexedDB.open('kiinichi', 1);
      req.onupgradeneeded = () => req.result.createObjectStore('images');
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error || new Error('画像の保存先を開けませんでした'));
    });
  }
  async function idbDo(mode, fn) {
    const db = await idb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction('images', mode);
      let req;
      try { req = fn(tx.objectStore('images')); } catch (e) { reject(e); tx.abort(); db.close(); return; } // 途中まで書いた分も取り消す
      tx.oncomplete = () => { db.close(); resolve(req && req.result); };
      tx.onerror = tx.onabort = () => { db.close(); reject(tx.error || new Error('画像を保存できませんでした')); };
    });
  }
  // 画像の鍵：通常の立ち絵は portrait、表情差分は face:morning など（face.js。D-219）
  const BASE = 'portrait';
  const faceKey = (id) => `face:${id}`;
  const getBlob = (key = BASE) => idbDo('readonly', (s) => s.get(key)).catch(() => null);
  // 保存する前に中身を写し取る。IndexedDB から読んだ画像をそのまま入れ直すと、iPhone（Safari）で
  // 中身が消えて表示できなくなることがある（2026-11-19 の実機報告。「位置と大きさ」→「保存」のあと）
  const putBlob = (blob, key = BASE) => putAll({ [key]: blob });
  // まとめて1回で書く（全部書けるか、1つも変えないか）。images は { 鍵: 画像（null なら消す） }
  async function putAll(images) {
    const list = [];
    for (const [key, blob] of Object.entries(images)) list.push([key, blob && new Blob([await blob.arrayBuffer()], { type: blob.type || 'image/png' })]);
    const done = await idbDo('readwrite', (s) => { for (const [key, blob] of list) { if (blob) s.put(blob, key); else s.delete(key); } });
    for (const [key] of list) forget(key);
    return done;
  }

  let lost = false; // 写真から選んだ画像が読めないので、この起動の間は、最初から入っている立ち絵を出す
  const saved = () => { const c = Store.read(DB.portrait, null); return c && typeof c === 'object' ? c : null; };
  // 写真から選んだ画像の置き方（選んでいなければ null）
  function own() {
    const c = saved();
    return c && !c.builtin && c.w > 0 && c.h > 0 ? { ui: 0, ...c } : null;
  }
  // 最初から入っている立ち絵の置き方（D-222）。自分で合わせてあれば、その置き方（絵が替わっていたら使わない）
  const START = PORTRAIT_DEFAULT && { scale: 1, x: 0, y: 0, ui: 0, spots: {}, ...PORTRAIT_DEFAULT };
  function startPlace() { const { scale, x, y } = START; return { scale, x, y }; }
  function builtin() {
    if (!START) return null;
    const { w, h, alpha, src } = START.base;
    const c = saved();
    const mine = c && c.builtin === src ? { scale: c.scale, x: c.x, y: c.y, ui: c.ui, spots: c.spots } : { ...startPlace(), ui: START.ui, spots: START.spots };
    return { ...mine, w, h, alpha: Boolean(alpha), builtin: src };
  }
  const conf = () => (lost ? null : own()) || builtin();
  // 表情ごとの画像 { id: … }。写真を選んだ人は自分で入れた分だけ（別の絵が混ざらないように）、ほかは最初から入っている分
  function ownFaces() {
    const v = Store.read(DB.faces, null);
    return v && typeof v === 'object' && !Array.isArray(v) ? v : {};
  }
  const faces = () => { const c = conf(); return !c ? {} : c.builtin ? START.faces || {} : ownFaces(); };

  // ---------- 画像を縮めて、透過があるかを調べる ----------
  function loadImage(src) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => reject(new Error('この画像は読み込めませんでした'));
      img.src = src;
    });
  }
  async function prepare(file) {
    const url = URL.createObjectURL(file);
    try {
      const img = await loadImage(url);
      const k = Math.min(1, MAX_SIDE / Math.max(img.naturalWidth, img.naturalHeight));
      const w = Math.max(1, Math.round(img.naturalWidth * k)), h = Math.max(1, Math.round(img.naturalHeight * k));
      const canvas = document.createElement('canvas');
      canvas.width = w; canvas.height = h;
      const ctx = canvas.getContext('2d');
      ctx.drawImage(img, 0, 0, w, h);
      // 透過している点があれば、背景のない絵として扱う（画面に収め、足元を下にそろえる）
      let alpha = false;
      if (file.type !== 'image/jpeg') {
        const data = ctx.getImageData(0, 0, w, h).data;
        for (let i = 3; i < data.length; i += 4 * 7) { if (data[i] < 250) { alpha = true; break; } }
      }
      const type = alpha ? 'image/png' : 'image/jpeg';
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, type, 0.9));
      if (!blob) throw new Error('この画像は読み込めませんでした');
      return { blob, w, h, alpha };
    } finally { URL.revokeObjectURL(url); }
  }

  // ---------- 画面いっぱいの枠の中の置き方 ----------
  function frameAspect() {
    const r = $('portrait-layer').getBoundingClientRect();
    return r.width > 0 && r.height > 0 ? r.width / r.height : window.innerWidth / window.innerHeight;
  }
  // 枠いっぱいにしたときの大きさ（枠に対する %）。背景のある絵は画面を覆い、透過の絵は画面に収める
  function baseSize(c, fa = frameAspect()) {
    const ia = c.w / c.h;
    const wide = ia > fa;
    if (wide === !c.alpha) return { w: (100 * ia) / fa, h: 100 };
    return { w: 100, h: (100 * fa) / ia };
  }
  // 初めの位置：背景のある絵は真ん中、透過の絵は足元を画面の下にそろえる
  function defaults(c) {
    const b = baseSize(c);
    return { scale: 1, x: 0, y: c.alpha ? (100 - b.h) / 2 : 0 };
  }
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  function place(img, c) {
    const b = baseSize(c);
    img.style.width = `${b.w}%`;
    img.style.height = `${b.h}%`;
    img.style.left = `${50 + c.x}%`;
    img.style.top = `${50 + c.y}%`;
    img.style.transform = `translate(-50%, -50%) scale(${c.scale})`;
    // 表情差分の縦横比が通常の画像と違っても、ゆがめない（通常の画像は枠と同じ比なので変わらない。D-219）
    img.style.objectFit = c.alpha ? 'contain' : 'cover';
    img.style.objectPosition = c.alpha ? 'center bottom' : 'center';
  }
  // 部品の地の透け具合（0〜CLEAR_MAX %）。style.css の --ui-clear（0〜1）で使う
  function applyClear(ui) {
    document.body.style.setProperty('--ui-clear', String(clamp(Number(ui) || 0, 0, CLEAR_MAX) / 100));
  }

  // ---------- ホーム ----------
  let shown = null; // ホームに出している置き方
  function showEmblem(el) {
    el.dataset.art = 'none';
    el.removeAttribute('role');
    el.removeAttribute('aria-label');
    el.setAttribute('aria-hidden', 'true');
  }
  function labelArt(el, label) {
    el.setAttribute('role', 'img');
    el.setAttribute('aria-label', label);
    el.removeAttribute('aria-hidden');
  }
  // 画面いっぱいの層に画像を出す（c が null なら消す）
  function showPhoto(url, c) {
    const layer = $('portrait-layer');
    const img = $('portrait-photo');
    shown = c;
    document.body.classList.toggle('has-photo', Boolean(c));
    layer.hidden = !c;
    if (!c) { img.removeAttribute('src'); applyClear(0); return; }
    $('portrait').dataset.art = 'photo'; // 枠の紋章は消し、写真の後ろの紋章（#portrait-emblem）に出す（合わせている途中も。D-131）
    if (img.getAttribute('src') !== url) img.src = url;
    place(img, c);
    placeEmblem();
    applyClear(c.ui);
  }
  let face = null;    // 出す表情（null は通常）。どれにするかは face.js が決める（D-219）
  let preview = null; // 表情の画像を確かめている間に出している画像の URL
  let renderNo = 0;   // 続けて呼ばれたら、最後の1回だけを出す
  let waiting = Object.keys(faces()).length > 0; // 表情の画像があれば、最初の表情が決まる（setFace）まで出さない
  // 読んだ画像は URL のまま持っておく（セリフのたびに表情が替わるので、毎回読み直して待たせない。D-220）。書き換えたら捨てる
  const kept = new Map(); // 鍵 → { url, img }
  let old = [];           // 捨てた画像の URL。次の画像に替えてから片づける
  let writes = 0;
  function forget(key) {
    writes += 1;
    if (kept.has(key)) old.push(kept.get(key).url);
    kept.delete(key);
  }
  // 出す画像の鍵（id は表情。なければ通常の画像）。最初から入っている立ち絵は builtin: で始め、アプリのファイルから読む
  const imageKey = (c, id) => (c.builtin ? `builtin:${id || ''}` : id ? faceKey(id) : BASE);
  function readImage(key) {
    if (!key.startsWith('builtin:')) return getBlob(key);
    const item = key === 'builtin:' ? START.base : (START.faces || {})[key.slice('builtin:'.length)];
    return item ? fetch(item.src).then((res) => (res.ok ? res.blob() : null)).catch(() => null) : null;
  }
  // なければ null。読めない画像は、表情なら null（通常の画像を出す）、通常の画像ならそのまま返す（下の error で選び直しを頼む）
  async function imageUrl(key) {
    if (kept.has(key)) return kept.get(key).url;
    const no = writes;
    const blob = await readImage(key);
    if (!blob) return null;
    const url = URL.createObjectURL(blob);
    const img = await loadImage(url).catch(() => null);
    if (img && no === writes && !kept.has(key)) { kept.set(key, { url, img }); return url; }
    old.push(url);
    return kept.has(key) ? kept.get(key).url : img || key === BASE ? url : null;
  }
  async function renderHome() {
    const el = $('portrait');
    if (!el || waiting) return;
    const no = ++renderNo;
    const c = conf();
    const url = c ? (face && await imageUrl(imageKey(c, face))) || await imageUrl(imageKey(c)) : null;
    if (no !== renderNo || draft || preview) return; // 新しい呼び出し・合わせている途中を上書きしない
    if (!url && c && !c.builtin && START) { losePhoto(); return; }
    if (!url) {
      showPhoto(null, null);
      showEmblem(el);
    } else {
      el.dataset.art = 'photo';
      labelArt(el, c.builtin ? 'キィニチの立ち絵' : '立ち絵（写真から選んだ画像）');
      showPhoto(url, c);
    }
    for (const u of old) if (u !== url) URL.revokeObjectURL(u); // 次の画像に替えてから片づける
    old = old.filter((u) => u === url);
  }
  // 写真から選んだ画像が読めないときは、選び直しを頼み、最初から入っている立ち絵（なければ紋章）を出す（「？」の印のままにしない）
  function losePhoto() {
    lost = Boolean(START);
    for (const key of [...kept.keys()]) forget(key);
    $('portrait-status').textContent = '保存した画像を読み込めませんでした。もう一度「写真から選ぶ」で選んでください';
    if (!START) { showPhoto(null, null); showEmblem($('portrait')); return; }
    window.dispatchEvent(new Event('portraitchange')); // 表情を決め直す（face.js）
    renderHome();
  }
  function setFace(id) {
    if (!waiting && face === id) return;
    waiting = false;
    face = id;
    renderHome();
  }
  // 表情の画像を選んだとき、ホームで通常の画像と見比べる（face.js）。url が null なら終わり
  function setPreview(url) {
    preview = url;
    if (url) showPhoto(url, conf()); else renderHome();
  }
  // 画面の向き・大きさが変わったら置き直す（位置は画面に対する % なので、同じ見えかたになる）。
  // iPhone は、横向きのまま通知から開いたときや裏から戻ったときに、向きが変わっても合図が来ない・来ても大きさがまだ古いことがある
  // （横向きの比で計算したまま縦に戻り、立ち絵が細くなった。2026-11-21 の実機報告）。合図のたびに、次の描画と少しあとの2回置き直す
  // 写真の後ろの紋章（D-131）：写真なしのときの紋章の枠（#portrait）と同じ所に置く。ホームが隠れている間（大きさ 0）は置き直さない
  function placeEmblem() {
    const r = $('portrait').getBoundingClientRect();
    if (!r.width || !r.height) return;
    const st = $('portrait-emblem').style;
    st.left = `${r.left}px`; st.top = `${r.top}px`; st.width = `${r.width}px`; st.height = `${r.height}px`;
  }
  function relayout() {
    if (shown) { place($('portrait-photo'), shown); placeEmblem(); }
    if (draft) renderSpots(); // 合わせている途中なら印も
  }
  const relayoutSoon = () => { requestAnimationFrame(relayout); setTimeout(relayout, 300); };
  window.addEventListener('resize', relayoutSoon);
  window.addEventListener('orientationchange', relayoutSoon);
  window.addEventListener('pageshow', relayoutSoon);
  window.addEventListener('hashchange', relayoutSoon); // ほかの画面からホームへ戻ったとき（隠れている間は紋章の場所を測れない）
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') relayoutSoon(); });
  if (window.visualViewport) window.visualViewport.addEventListener('resize', relayoutSoon);

  // ---------- 設定 ----------
  function renderSettings() {
    const mine = own(), start = builtin();
    $('portrait-state').textContent = mine ? '写真から選んだ画像を出しています'
      : start ? '最初から入っている立ち絵です。自分の画像にも替えられます。'
        : '初期設定の紋章を出しています（画像を選ぶと、ホームの画面いっぱいに出ます）';
    $('portrait-adjust').hidden = !mine && !start;
    $('portrait-reset').hidden = !mine && !(start && saved() && saved().builtin === start.builtin); // 初期設定から変えたときだけ
    window.dispatchEvent(new Event('portraitchange')); // 「表情ごとの画像」の行（face.js）
  }

  // ---------- 触る場所の印（D-083 ②） ----------
  // { head: [ { x, y, r } ], hand: [ …2つまで ], … }。x・y は画像の上の位置（0〜1）、r は画像の幅に対する半径
  const SPOT_PARTS = [['head', '頭'], ['face', '顔'], ['neck', '首'], ['hand', '手'], ['body', '体'], ['foot', '足']];
  const SPOT_MAX = { hand: 2, foot: 2 }; // ほかは1つ
  const SPOT_R_MIN = 0.03, SPOT_R_MAX = 0.4; // 印の半径（画像の幅に対する割合）。スライダーで 3〜40%（D-087）
  const SPOT_DEFAULT = { head: 0.08, face: 0.05, neck: 0.05, hand: 0.05, body: 0.13, foot: 0.05 }; // まだ印がない部位の、次に置く印の大きさ
  function normalizeSpots(raw) {
    const out = {};
    if (!raw || typeof raw !== 'object') return out;
    for (const [part] of SPOT_PARTS) {
      const list = [].concat(raw[part] || []).filter((s) => s && [s.x, s.y, s.r].every(Number.isFinite) && s.r > 0)
        .map((s) => ({ x: clamp(s.x, 0, 1), y: clamp(s.y, 0, 1), r: clamp(s.r, SPOT_R_MIN, SPOT_R_MAX) }));
      if (list.length) out[part] = list.slice(0, SPOT_MAX[part] || 1);
    }
    return out;
  }
  function spots() { const c = conf(); return normalizeSpots(c && c.spots); }

  // ---------- ホームの上で合わせる ----------
  let draft = null; // 合わせている途中 { blob, w, h, alpha, scale, x, y, ui, spots, url }
  let editMode = 'place'; // 'place'（位置と大きさ）／'spots'（触る場所）
  let spotPart = 'head';
  function renderSpots() {
    const layer = $('portrait-spot-layer');
    layer.hidden = !draft || editMode !== 'spots';
    if (layer.hidden) { layer.replaceChildren(); return; }
    const r = $('portrait-photo').getBoundingClientRect();
    const base = $('portrait-editor').getBoundingClientRect();
    const marks = [];
    for (const [part, label] of SPOT_PARTS) {
      for (const s of draft.spots[part] || []) {
        const el = document.createElement('span');
        el.className = 'portrait-spot' + (part === spotPart ? ' on' : '');
        el.dataset.part = part;
        const d = 2 * s.r * r.width;
        el.style.width = `${d}px`;
        el.style.height = `${d}px`;
        el.style.left = `${r.left - base.left + s.x * r.width}px`;
        el.style.top = `${r.top - base.top + s.y * r.height}px`;
        el.textContent = label;
        marks.push(el);
      }
    }
    layer.replaceChildren(...marks);
    for (const b of document.querySelectorAll('#portrait-spot-parts [data-part]')) b.setAttribute('aria-pressed', String(b.dataset.part === spotPart));
    const list = draft.spots[spotPart] || [];
    const pct = Math.round((list.length ? list[0].r : SPOT_DEFAULT[spotPart]) * 100);
    $('portrait-spot-size').value = String(pct);
    $('portrait-spot-size-value').textContent = `${pct}%`;
    $('portrait-spot-clear').disabled = !list.length;
    renderSpotHint();
  }
  // 「全体を見る」で板を隠しているとき、どの部位の印を置くかを上に出す
  function renderSpotHint() {
    const hint = $('portrait-spot-hint');
    hint.hidden = !draft || editMode !== 'spots' || !$('portrait-editor-panel').hidden;
    if (!hint.hidden) hint.textContent = `「${SPOT_PARTS.find(([p]) => p === spotPart)[1]}」の印を置きます`;
  }
  function setEditMode(mode) {
    editMode = mode;
    document.body.classList.toggle('portrait-spots', mode === 'spots');
    $('portrait-mode-place').setAttribute('aria-pressed', String(mode === 'place'));
    $('portrait-mode-spots').setAttribute('aria-pressed', String(mode === 'spots'));
    $('portrait-place-panel').hidden = mode !== 'place';
    $('portrait-spots-panel').hidden = mode !== 'spots';
    $('portrait-editor-status').textContent = '';
    renderSpots();
    renderSpotHint();
  }
  // 押した所に、選んでいる部位の印を置く。1つまでの部位は置き直し、2つまでの部位は足すか近いほうを置き直す
  function placeSpot(clientX, clientY) {
    const r = $('portrait-photo').getBoundingClientRect();
    const x = (clientX - r.left) / r.width, y = (clientY - r.top) / r.height;
    if (!(x >= 0 && x <= 1 && y >= 0 && y <= 1)) { $('portrait-editor-status').textContent = '画像の上を押してください'; return; }
    $('portrait-editor-status').textContent = '';
    const list = draft.spots[spotPart] || [];
    const rr = list.length ? list[0].r : SPOT_DEFAULT[spotPart];
    const mark = { x, y, r: rr };
    const max = SPOT_MAX[spotPart] || 1;
    if (list.length < max) list.push(mark);
    else {
      const near = list.reduce((a, s, i) => (Math.hypot(s.x - x, s.y - y) < Math.hypot(list[a].x - x, list[a].y - y) ? i : a), 0);
      list[near] = mark;
    }
    draft.spots[spotPart] = list;
    renderSpots();
  }
  function renderDraft() {
    showPhoto(draft.url, draft);
    $('portrait-scale').value = String(Math.round(draft.scale * 100));
    $('portrait-scale-value').textContent = `${Math.round(draft.scale * 100)}%`;
    $('portrait-clear').value = String(Math.round(draft.ui));
    $('portrait-clear-value').textContent = `${Math.round(draft.ui)}%`;
    renderSpots(); // 印は画像に付いているので、位置と大きさを変えると一緒に動く
  }
  function startEdit(d) {
    if (draft && draft.url) URL.revokeObjectURL(draft.url);
    draft = { ui: 0, ...d, spots: d.fresh ? {} : normalizeSpots(d.spots), url: URL.createObjectURL(d.blob) }; // 画像を選び直したら印は消す（絵が違うため）
    if (location.hash !== '#home') location.hash = '#home';
    document.body.classList.add('portrait-edit'); // 部品を押せないようにして、画面全体で絵を動かせるようにする
    $('portrait-editor').hidden = false;
    $('portrait-editor-panel').hidden = false;
    $('portrait-editor-show').hidden = true;
    $('portrait-editor-status').textContent = '';
    setEditMode('place');
    renderDraft();
  }
  function endEdit() {
    document.body.classList.remove('portrait-edit', 'portrait-spots');
    $('portrait-editor').hidden = true;
    if (draft && draft.url) URL.revokeObjectURL(draft.url);
    draft = null;
  }
  const editing = () => Boolean(draft);

  function bind() {
    $('portrait-file').addEventListener('change', async (e) => {
      const file = e.target.files && e.target.files[0];
      e.target.value = '';
      if (!file) return;
      $('portrait-status').textContent = '';
      try {
        const p = await prepare(file);
        const keep = conf();
        startEdit({ ...p, ...defaults(p), ui: keep ? keep.ui : 0, fresh: true }); // 透け具合は前の画像のものを引き継ぐ
      } catch (err) { $('portrait-status').textContent = err.message; }
    });
    $('portrait-adjust').addEventListener('click', async () => {
      const c = own() || builtin();
      const blob = c && await readImage(imageKey(c));
      if (!blob) { $('portrait-status').textContent = '画像が見つかりませんでした。もう一度選んでください'; return; }
      startEdit({ ...c, blob });
    });
    $('portrait-reset').addEventListener('click', async () => {
      const ids = Object.keys(ownFaces());
      const ask = own() ? `選んだ画像を外して、初期設定に戻しますか？（位置・大きさ・透け具合・触る場所の設定${ids.length ? 'と、表情ごとの画像' : ''}も消えます）`
        : '位置・大きさ・透け具合・触る場所を、初期設定に戻しますか？';
      if (!(await confirmDialog(ask, '初期設定に戻す'))) return;
      try { await putAll(Object.fromEntries([BASE, ...ids.map(faceKey)].map((k) => [k, null]))); } catch (_) {}
      for (const key of [DB.portrait, DB.faces, DB.faceNow]) Store.remove(key);
      lost = false;
      $('portrait-status').textContent = '';
      renderSettings();
      renderHome();
    });
    $('portrait-scale').addEventListener('input', (e) => {
      if (!draft) return;
      draft.scale = clamp(Number(e.target.value) / 100, SCALE_MIN, SCALE_MAX);
      renderDraft();
    });
    $('portrait-clear').addEventListener('input', (e) => {
      if (!draft) return;
      draft.ui = clamp(Number(e.target.value), 0, CLEAR_MAX);
      renderDraft();
    });
    $('portrait-center').addEventListener('click', () => {
      if (!draft) return;
      Object.assign(draft, draft.builtin ? startPlace() : defaults(draft));
      renderDraft();
    });
    // 位置と大きさ／触る場所（D-083 ②）
    $('portrait-mode-place').addEventListener('click', () => setEditMode('place'));
    $('portrait-mode-spots').addEventListener('click', () => setEditMode('spots'));
    $('portrait-spot-parts').replaceChildren(...SPOT_PARTS.map(([part, label]) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'cut-btn quiet chip';
      b.dataset.part = part;
      b.textContent = label;
      b.setAttribute('aria-pressed', String(part === spotPart));
      b.addEventListener('click', () => { spotPart = part; renderSpots(); });
      return b;
    }));
    $('portrait-spot-size').addEventListener('input', (e) => {
      if (!draft) return;
      const r = clamp(Number(e.target.value) / 100, SPOT_R_MIN, SPOT_R_MAX);
      const list = draft.spots[spotPart] || [];
      if (list.length) for (const s of list) s.r = r;
      else SPOT_DEFAULT[spotPart] = r; // まだ印がなければ、次に置く印の大きさ
      renderSpots();
    });
    $('portrait-spot-clear').addEventListener('click', () => {
      if (!draft) return;
      delete draft.spots[spotPart];
      renderSpots();
    });
    // 操作の板を隠して、画面全体の見えかたを確かめる
    $('portrait-editor-hide').addEventListener('click', () => {
      $('portrait-editor-panel').hidden = true;
      $('portrait-editor-show').hidden = false;
      renderSpotHint();
    });
    $('portrait-editor-show').addEventListener('click', () => {
      $('portrait-editor-panel').hidden = false;
      $('portrait-editor-show').hidden = true;
      renderSpotHint();
    });
    // 指で動かして位置を合わせる（画面のどこを触ってもよい）
    const pad = $('portrait-drag');
    let drag = null;
    pad.addEventListener('pointerdown', (e) => {
      if (!draft) return;
      if (editMode === 'spots') { placeSpot(e.clientX, e.clientY); e.preventDefault(); return; } // 触る場所：押した所に印
      drag = { id: e.pointerId, sx: e.clientX, sy: e.clientY, x: draft.x, y: draft.y };
      pad.setPointerCapture(e.pointerId);
      e.preventDefault();
    });
    pad.addEventListener('pointermove', (e) => {
      if (!drag || !draft || e.pointerId !== drag.id) return;
      const r = $('portrait-layer').getBoundingClientRect();
      draft.x = clamp(drag.x + ((e.clientX - drag.sx) / r.width) * 100, -SHIFT_MAX, SHIFT_MAX);
      draft.y = clamp(drag.y + ((e.clientY - drag.sy) / r.height) * 100, -SHIFT_MAX, SHIFT_MAX);
      renderDraft();
    });
    const end = (e) => { if (drag && e.pointerId === drag.id) drag = null; };
    pad.addEventListener('pointerup', end);
    pad.addEventListener('pointercancel', end);

    $('portrait-cancel').addEventListener('click', () => {
      endEdit();
      renderHome();
      location.hash = '#settings';
    });
    $('portrait-save').addEventListener('click', async () => {
      if (!draft) return;
      // 画像を選び直したときだけ画像を保存する（位置と大きさだけ変えたときは、保存済みの画像に触らない）
      if (draft.fresh) {
        try { await putBlob(draft.blob); } catch (err) { $('portrait-editor-status').textContent = SAVE_FAILED; Sound.play('open'); return; }
      }
      const r = (v) => Math.round(v * 10) / 10;
      const ok = Store.write(DB.portrait, {
        ...(draft.builtin ? { builtin: draft.builtin } : { w: draft.w, h: draft.h, alpha: draft.alpha }), scale: r(draft.scale), x: r(draft.x), y: r(draft.y), ui: Math.round(draft.ui), at: Date.now(),
        spots: Object.fromEntries(Object.entries(draft.spots).map(([k, list]) => [k, list.map((s) => ({ x: Math.round(s.x * 1000) / 1000, y: Math.round(s.y * 1000) / 1000, r: s.r }))])),
      });
      if (!ok) { $('portrait-editor-status').textContent = SAVE_FAILED; Sound.play('open'); return; }
      Sound.play('decide'); // 保存（D-145）
      if (draft.fresh) lost = false;
      endEdit();
      renderSettings();
      renderHome();
    });
    $('portrait-photo').addEventListener('error', () => {
      if (editing() || !$('portrait-photo').getAttribute('src')) return;
      if (shown && !shown.builtin) { losePhoto(); return; }
      showPhoto(null, null);
      showEmblem($('portrait'));
    });
    // 合わせている途中でほかの画面へ移ったら（戻る操作など）、保存せずにやめる
    window.addEventListener('hashchange', () => {
      if (editing() && location.hash !== '#home') { endEdit(); renderHome(); }
    });
  }

  bind();
  renderSettings();
  renderHome();
  return { renderHome, baseSize, defaults, spots, conf, own, faces, ownFaces, prepare, getBlob, putBlob, putAll, faceKey, setFace, setPreview }; // getBlob・putAll は引っ越し（move.js。D-152）でも使う
})();
