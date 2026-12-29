// 通知の本文の控え（D-171 ④）。画面（notify.js・timer.js）と Service Worker（sw.js）の両方で読み込む。
// 送信サーバーには「キーと時刻」と、中身の分からない汎用の一言だけを渡し、予定の名前・通知の本文・押したときに開く URL は
// この端末の IndexedDB にだけ置く。プッシュが届いたら Service Worker がキー（URL の k）で控えを引いて、本当の文で通知を出す。
// 控えが見つからないとき（データを消した・別の端末で予約した など）は、固定の3つの一言からランダムに選んで出す（D-171 ⑩）。
// 読み込むのは画面と Service Worker なので、window にも document にも頼らない。
const Notice = (() => {
  const DB_NAME = 'kiinichi-notices';
  const STORE = 'notices';
  const KEEP_MS = 6 * 3600 * 1000; // 送る時刻を過ぎてもこれだけは残す（送信サーバーのやり直しは数分。余裕をみる）
  // 控えがないときの一言（D-171 ⑩。セリフ集・話し方の切り替えには入れない）。中身が分からないように、何の通知かは言わない
  const FALLBACK = ['時間だ。開いて確かめてくれ。', '知らせることがある。アプリを開いてくれ。', 'そろそろだ。中を見ておいてくれ。'];
  const TITLE = 'いちにちキィニチ'; // 通知の題名（D-245）。その下の「from ◯◯」は iPhone が付ける、ホーム画面のアイコンの名前

  function pick(random = Math.random) {
    return FALLBACK[Math.min(FALLBACK.length - 1, Math.floor(random() * FALLBACK.length))];
  }

  function open() {
    return new Promise((resolve, reject) => {
      const req = indexedDB.open(DB_NAME, 1);
      req.onupgradeneeded = () => { if (!req.result.objectStoreNames.contains(STORE)) req.result.createObjectStore(STORE); };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
  }

  // 控えを書く。entries = { キー: { at, title, body, url } }。同じキーは上書き。
  // あわせて、今回書かないもので、送る時刻から KEEP_MS 以上たったものを消す
  async function put(entries, now = Date.now()) {
    const db = await open();
    try {
      await new Promise((resolve, reject) => {
        const tx = db.transaction(STORE, 'readwrite');
        const store = tx.objectStore(STORE);
        for (const [key, v] of Object.entries(entries)) {
          store.put({ at: v.at, title: v.title, body: v.body, url: v.url }, key);
        }
        const cursor = store.openCursor();
        cursor.onsuccess = () => {
          const c = cursor.result;
          if (!c) return;
          if (!Object.prototype.hasOwnProperty.call(entries, c.key) && !(c.value && c.value.at > now - KEEP_MS)) c.delete();
          c.continue();
        };
        tx.oncomplete = () => resolve();
        tx.onerror = () => reject(tx.error);
        tx.onabort = () => reject(tx.error);
      });
    } finally {
      db.close();
    }
  }

  // 控えを1つ引く。なければ null（読めないときも null。呼ぶ側は汎用の一言にする）
  async function get(key) {
    const db = await open();
    try {
      return await new Promise((resolve, reject) => {
        const req = db.transaction(STORE, 'readonly').objectStore(STORE).get(key);
        req.onsuccess = () => resolve(req.result || null);
        req.onerror = () => reject(req.error);
      });
    } finally {
      db.close();
    }
  }

  // 送信サーバーに渡す形：キーと時刻のほかは、中身の分からない汎用の題名・一言と、キーだけを付けた URL
  function wire(key, entry, base) {
    return {
      key, at: entry.at, title: TITLE, body: pick(),
      url: new URL(`index.html?source=webpush&k=${encodeURIComponent(key)}`, base).href,
    };
  }

  // 届いた URL からキー（k）を取り出す。なければ null（古い形の通知・検証の送信ページから送ったもの）
  function keyOf(url, base) {
    if (typeof url !== 'string' || !url) return null;
    try { return new URL(url, base).searchParams.get('k') || null; } catch (_) { return null; }
  }

  return { put, get, wire, keyOf, pick, FALLBACK, TITLE, KEEP_MS };
})();
