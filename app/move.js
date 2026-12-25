// 引っ越し（D-152）：公開 URL を変えたり機種変更をしたりすると、新しいアプリは空から始まる（iPhone はデータをサイトごと・端末ごとに持つ）。
// 前のアプリで「書き出す」→ ファイル（JSON）→ 新しいアプリで「読み込む」で、端末のデータを移す。
// ・移すもの：この端末に保存しているもの全部（日報・タスク・予定・記録・毎日の時刻・設定・週報・写真の立ち絵と表情ごとの画像）
// ・移さないもの：招待で登録した端末の鍵、スプレッドシートの送り先と合言葉、予約した声掛けの控え（新しい端末で通知を有効にし直すと作り直す）。
//   書き出すファイルに入れないだけでなく、読み込むファイルに入っていても使わない（D-200 ①）
// ・ファイルはこの端末の中で作り、外には送らない
const Move = (() => {
  const KIND = 'kiinichi-move';
  const V = 1;
  const KEEP = ['push.device', DB.sync]; // この端末で登録・設定したものを残し、ファイルの中身は使わない（D-200 ①）
  const SKIP = new Set([...KEEP, 'db.notify', 'db.pomoNotify', 'phase0.appToken', 'push.server', 'db.lastSeen']); // 予約の控え・招待で登録した端末の鍵（移った先で登録し直す。D-171 ⑦）。前の送信サーバーの合言葉と印も入れない（D-185）。最後に使った時刻は移すと休憩の声掛けを誤るので入れない（D-194）
  const $ = (id) => document.getElementById(id);

  function status(text, ok = true) {
    $('move-status').className = ok ? 'status' : 'status ng';
    $('move-status').textContent = text;
  }

  function blobToDataUrl(blob) {
    return new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(r.result);
      r.onerror = () => reject(r.error || new Error('画像を読めませんでした'));
      r.readAsDataURL(blob);
    });
  }
  function dataUrlToBlob(url) {
    const m = /^data:([^;,]*)(;base64)?,(.*)$/.exec(String(url));
    if (!m || !m[2]) throw new Error('立ち絵の画像の形が違います');
    const bin = atob(m[3]);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return new Blob([bytes], { type: m[1] || 'image/png' });
  }

  // ---------- 書き出す ----------
  async function pack() {
    const data = {};
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (SKIP.has(key)) continue;
      data[key] = localStorage.getItem(key);
    }
    const blob = await Portrait.getBlob();
    const faces = {}; // 表情ごとの画像（D-219）
    for (const id of Object.keys(Store.read(DB.faces, null) || {})) {
      const b = await Portrait.getBlob(Portrait.faceKey(id));
      if (b) faces[id] = await blobToDataUrl(b);
    }
    return { kind: KIND, v: V, app: APP_VERSION, from: location.origin, at: new Date().toISOString(), data, portrait: blob ? await blobToDataUrl(blob) : null, faces };
  }
  function fileName(now = new Date()) {
    const p = (n) => String(n).padStart(2, '0');
    return `kiinichi-hikkoshi-${now.getFullYear()}${p(now.getMonth() + 1)}${p(now.getDate())}.json`;
  }
  async function exportFile() {
    const body = JSON.stringify(await pack());
    const file = new File([body], fileName(), { type: 'application/json' });
    // ホーム画面のアプリ（iPhone）は、共有のシートから「"ファイル"に保存」で残す。使えない所はダウンロード
    if (navigator.canShare && navigator.canShare({ files: [file] })) {
      try {
        await navigator.share({ files: [file], title: fileName() });
        return '書き出しました。新しいアプリで「読み込む」を押して、このファイルを選んでください';
      } catch (e) {
        if (e && e.name === 'AbortError') return 'やめました';
        throw e;
      }
    }
    const a = document.createElement('a');
    a.href = URL.createObjectURL(file);
    a.download = fileName();
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
    return '書き出しました。新しいアプリで「読み込む」を押して、このファイルを選んでください';
  }

  // ---------- 読み込む ----------
  function check(obj) {
    if (!obj || obj.kind !== KIND || typeof obj.data !== 'object' || !obj.data) throw new Error('引っ越しのファイルではありません');
    if (obj.v > V) throw new Error('新しい版で書き出したファイルです。アプリを新しくしてから読み込んでください');
    for (const [k, v] of Object.entries(obj.data)) if (typeof k !== 'string' || typeof v !== 'string') throw new Error('ファイルの中身が壊れています');
    return obj;
  }
  function snapshot() {
    const all = {};
    for (let i = 0; i < localStorage.length; i++) all[localStorage.key(i)] = localStorage.getItem(localStorage.key(i));
    return all;
  }
  function replaceAll(data) {
    localStorage.clear();
    for (const [k, v] of Object.entries(data)) localStorage.setItem(k, v);
  }
  // 途中で保存できなくなったら（容量が足りないなど）、読み込む前のデータに戻す（D-200 ②）
  async function unpack(obj) {
    // 先に形を確かめる（壊れていたら何も変えない）。この端末の表情の画像は、ファイルにないものは消す（前の版のファイルには faces がない）
    const pictures = Object.fromEntries(Object.keys(Store.read(DB.faces, null) || {}).map((id) => [Portrait.faceKey(id), null]));
    for (const [id, url] of Object.entries(obj.faces || {})) pictures[Portrait.faceKey(id)] = dataUrlToBlob(url);
    if (obj.portrait) pictures.portrait = dataUrlToBlob(obj.portrait);
    const before = snapshot();
    const next = {};
    for (const [k, v] of Object.entries(obj.data)) if (!SKIP.has(k)) next[k] = v;
    for (const k of KEEP) if (k in before) next[k] = before[k];
    try {
      replaceAll(next);
      if (Object.keys(pictures).length) await Portrait.putAll(pictures); // 画像は1回の書き込みなので、だめなら前の画像のまま
    } catch (_) {
      replaceAll(before);
      throw new Error('保存できませんでした。この端末のデータは元のままです');
    }
  }
  async function importFile(file) {
    const obj = check(JSON.parse(await file.text()));
    const when = obj.at ? new Date(obj.at).toLocaleString('ja-JP') : '';
    const ok = await confirmDialog(`この端末のデータを、ファイルの中身（${when} に書き出したもの）に置き換えます。今この端末にある日報・タスク・予定・記録・設定は消えます。`, '置き換える', true);
    if (!ok) return 'やめました';
    await unpack(obj);
    location.reload(); // 読み込んだデータで開き直す（古い形のデータはここで新しい形に直る）
    return '読み込みました';
  }

  $('move-export').addEventListener('click', () => {
    status('書き出しています…');
    exportFile().then((t) => status(t), (e) => status(`書き出せませんでした（${e.message}）`, false));
  });
  $('move-import').addEventListener('click', () => $('move-file').click());
  $('move-file').addEventListener('change', (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = '';
    if (!file) return;
    importFile(file).then((t) => status(t), (err) => status(`読み込めませんでした（${err instanceof SyntaxError ? 'ファイルの中身が壊れています' : err.message}）`, false));
  });

  return { pack, check, unpack, fileName };
})();
