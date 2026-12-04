// 効果音（R8。D-139・D-145・D-146）。音は効果音ラボのファイル5つだけ（app/sounds/。出典と使い方の決まりは app/sounds/README.md）。
// 鳴らすのは、自分で押したときだけ（時間の経過・背景の処理・通知・アプリを開いたとき・節目・キィニチに触るでは鳴らさない）。
// どの操作で何を鳴らすかは docs/research/2026-12-04_round8_sound/ の request_for_dev_chat.md（1回目の表）と
// silent_list_and_proposal.md（2回目の一覧と、最後の「実機で使ってからの直し」）、決定 D-139・D-143・D-145・D-146。音を自由に鳴らせる機能は作らない（規約）。
//   decide … 決める・保存する・送る・記録する・完了（タスク・ミニタスク・日報の保存）（決定ボタンを押す50）
//   close  … 閉じる・やめる・たたむ だけ（きゅうすのふたを閉める）
//   open   … 開ける（下から出る画面・入力の欄・たたんだ所）・戻す（取り消す・元に戻す）・消す・失敗（きゅうすのふたを開ける。前半の「ごとっ」だけ）
//   select … 選ぶ（帯・スイッチ・色の見本・日付など。財布を閉じる）。「選ぶときの音」をオフにすると鳴らない
//   move   … 移る（タブ・前後の日と月・今日・カレンダーの日・戻るのリンク。カーソル移動9）。「選ぶときの音」をオフにすると鳴らない
//   cursor … 輪を長押しで選んだ・タイマーの開始と停止・立ち絵の「写真から選ぶ」（カーソル移動9）
//   tick   … つまみが1時間の目盛りをまたいだ（カーソル移動9。120ms に1回まで。「選ぶときの音」をオフにすると鳴らない）
//   alarm  … タイマーが終わった（アプリを開いているとき。カーソル移動9を間をあけて3回。音は保留中）
// 押しただけで決まる操作は ui.js の SOUND_RULES で、保存などの結果は各画面の処理の中で鳴らす。
// util.js の後、ui.js の前に読み込む。
const Sound = (() => {
  const FILES = { decide: 'decide50.mp3', close: 'kyusu_close.mp3', open: 'kyusu_open.mp3', select: 'saifu_close.mp3', cursor: 'cursor9.mp3' };
  const SOURCE = { move: 'cursor', tick: 'cursor', alarm: 'cursor' }; // 同じファイルを使う鳴らし方
  // 音ごとの大きさ。ファイルの鳴っている所の平均の大きさ（−24〜−39 dB）を、決定ボタン50・きゅうすを閉めるの −28 dB 前後にそろえる。
  // 財布は小さいので上げる（いちばん大きい所が割れない +8 dB まで）。きゅうすを開けるは前半だけにすると平均が −29.8 dB と大きくなるので下げる。
  // ただし低い音が多く iPhone のスピーカーで小さく聞こえるので、決定・閉める（−31.3 dB）より少しだけ大きめ（−30.7 dB。D-146）
  const GAIN = { decide: 1, close: 1, open: 0.9, select: 2.5, cursor: 0.63 };
  // 音ごとの長さの上限（秒）と、最後に消えていく長さ。きゅうすを開けるは、ふたが外れる「ごとっ」だけにし、後ろの陶器がこする音を切る（D-146。
  // 高さは変えない。ファイルは置き換えず、読み込んだあとアプリの中で切る。効果音ラボの規約：使うための加工は可、加工したファイルを配るのは不可）
  const MAX_LEN = { open: [0.17, 0.05] };
  // 設定の大きさは 0〜100 のつまみ（D-142）。0 は鳴らさない。初めは 60。前の版の設定（オン／オフと小・中・大）は近い値に読み替える
  const LEGACY_VOLUME = { low: 35, mid: 60, high: 90 };
  const GAP = { tick: 120 }; // 同じ音を続けて鳴らさない間（ms）。ほかは 80
  const IDS = ['decide', 'close', 'open', 'select', 'move', 'cursor', 'tick', 'alarm'];
  const SELECT_IDS = ['select', 'move', 'tick']; // 「選ぶときの音」で止まる（D-145）
  const DEFAULTS = { select: true, volume: 60 };
  const IDLE_MS = 30000; // 30秒鳴らなければ止めておく（電池のため）

  let ctx = null, comp = null, loading = null, idleTimer = null;
  const buffers = {};
  const last = {};
  const history = []; // 鳴らした音の名前（テストと調べもの用。最後の50個）

  // { volume: 0〜100, select, on（volume が 0 より大きい） }
  function settings() {
    const s = Prefs.get('sound');
    const v = s && typeof s === 'object' ? s : {};
    let volume = Number.isFinite(v.volume) ? Math.round(Math.min(100, Math.max(0, v.volume))) : LEGACY_VOLUME[v.volume] || DEFAULTS.volume;
    if (v.on === false) volume = 0;
    return { on: volume > 0, select: typeof v.select === 'boolean' ? v.select : DEFAULTS.select, volume };
  }
  function set(name, value) {
    const { select, volume } = { ...settings(), [name]: value };
    return Prefs.set('sound', { select, volume });
  }

  // 後ろの無音を切る（決定ボタン50・カーソル移動9は約0.9秒の無音がある）。少しだけ余韻を残す。長さの上限がある音は、そこで切って消えていくようにする
  function trim(buf, id) {
    if (!buf || typeof buf.getChannelData !== 'function' || !ctx.createBuffer) return buf;
    let end = 0;
    for (let c = 0; c < buf.numberOfChannels; c++) {
      const d = buf.getChannelData(c);
      for (let i = d.length - 1; i > end; i--) if (Math.abs(d[i]) > 0.001) { end = i; break; }
    }
    let len = Math.min(buf.length, end + Math.round(buf.sampleRate * 0.02));
    const [maxSec, fadeSec] = MAX_LEN[id] || [];
    if (maxSec) len = Math.min(len, Math.round(buf.sampleRate * maxSec));
    if (len >= buf.length || len <= 0) return buf;
    const out = ctx.createBuffer(buf.numberOfChannels, len, buf.sampleRate);
    const fade = maxSec ? Math.min(len, Math.round(buf.sampleRate * fadeSec)) : 0;
    for (let c = 0; c < buf.numberOfChannels; c++) {
      const d = out.getChannelData(c);
      d.set(buf.getChannelData(c).subarray(0, len));
      for (let i = 0; i < fade; i++) d[len - fade + i] *= 1 - (i + 1) / fade; // 最後は 0 まで下げる（ぷつっと切れないように）
    }
    return out;
  }
  function decode(data) {
    return new Promise((resolve, reject) => {
      const p = ctx.decodeAudioData(data, resolve, reject); // 古い Safari はコールバックの形だけ
      if (p && typeof p.then === 'function') p.then(resolve, reject);
    });
  }
  function load() {
    if (loading) return loading;
    loading = Promise.all(Object.entries(FILES).map(([id, file]) => fetch(`sounds/${file}`)
      .then((r) => r.arrayBuffer()).then(decode).then((buf) => { buffers[id] = trim(buf, id); }).catch(() => {})));
    return loading;
  }
  // 音の出口を作る（最初に画面に触れたとき。iPhone は触る前は鳴らせない）
  function ensure() {
    if (ctx) return true;
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return false;
    // 消音モードでは鳴らさず、ほかのアプリの音楽も止めない（S-08）。playback にはしない
    try { if (navigator.audioSession) navigator.audioSession.type = 'ambient'; } catch (_) {}
    try { ctx = new AC(); } catch (_) { return false; }
    comp = ctx.createDynamicsCompressor ? ctx.createDynamicsCompressor() : null; // 軽い圧縮（大きさの差を縮める）
    if (comp) comp.connect(ctx.destination);
    load();
    return true;
  }
  function wake() {
    if (ctx && ctx.state === 'suspended' && ctx.resume) ctx.resume().catch(() => {});
    clearTimeout(idleTimer);
    idleTimer = setTimeout(sleep, IDLE_MS);
  }
  function sleep() { if (ctx && ctx.state === 'running' && ctx.suspend) ctx.suspend().catch(() => {}); }

  function start(id, delay = 0) {
    const buf = buffers[SOURCE[id] || id];
    if (!buf) return;
    const src = ctx.createBufferSource();
    src.buffer = buf;
    const g = ctx.createGain();
    g.gain.value = GAIN[SOURCE[id] || id] * (settings().volume / 100);
    src.connect(g);
    g.connect(comp || ctx.destination);
    src.start(ctx.currentTime + delay);
  }
  // 鳴らす。鳴らしたら true（大きさが 0・続けて鳴らした・音が出せない環境は false）
  function play(id) {
    if (!IDS.includes(id)) return false;
    const s = settings();
    if (!s.on || (SELECT_IDS.includes(id) && !s.select)) return false;
    const now = performance.now();
    if (last[id] !== undefined && now - last[id] < (GAP[id] || 80)) return false; // S-07
    if (!ensure()) return false;
    last[id] = now;
    history.push(id);
    if (history.length > 50) history.shift();
    wake();
    const go = () => { if (id === 'alarm') [0, 0.25, 0.5].forEach((d) => start(id, d)); else start(id); };
    if (buffers[SOURCE[id] || id]) go();
    else load().then(() => { if (performance.now() - now < 400) go(); }); // 最初の1回：読み込みが間に合えば鳴らす（遅れて鳴るよりは鳴らさない）
    return true;
  }

  // 最初に画面に触れたときに音の出口を作って読み込んでおく（大きさが 0 でないときだけ）
  document.addEventListener('pointerdown', () => { if (settings().on && ensure()) wake(); }, { capture: true, passive: true });
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'hidden') sleep(); });

  return { play, settings, set, IDS, history };
})();
