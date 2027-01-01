// Service Worker。オフラインでも画面が開けるよう静的ファイルをキャッシュし、通知の表示とタップを受け持つ。
// ファイルを更新したら CACHE_VERSION を上げること（古いキャッシュが残るのを防ぐ）。
const CACHE_VERSION = 'phase3-v97';
// 通知の本文の控え（D-171 ④）。プッシュにはキーしか入っていないので、ここで端末の控えを引く
importScripts('notice.js');
// 最初から入っている立ち絵と表情の一覧（D-222）
importScripts('portrait-default.js');
const PORTRAITS = PORTRAIT_DEFAULT ? [PORTRAIT_DEFAULT.base, ...Object.values(PORTRAIT_DEFAULT.faces || {})].map((x) => './' + x.src) : [];
const ASSETS = [
  './',
  './index.html',
  './util.js',
  './sound.js',
  './calendar.js',
  './routine.js',
  './actual.js',
  './blocks.js',
  './dialogue.js',
  './ui.js',
  './app.js',
  './setup.js',
  './stats.js',
  './notice.js',
  './notify.js',
  './tasks.js',
  './topic.js',
  './report.js',
  './weekly.js',
  './pomodoro.js',
  './timer.js',
  './schedule.js',
  './sync.js',
  './portrait-default.js',
  './portrait.js',
  './face.js',
  './move.js',
  './touch.js',
  './summary.js',
  './guide.js',
  './style.css',
  './img/canopy-emblem.svg',
  './img/canopy-vines.svg',
  './img/fret.svg',
  './img/grain.svg',
  './img/mini-face.png',
  './manifest.webmanifest',
  './icons/kinich-120.png',
  './icons/kinich-180.png',
  './icons/kinich-192.png',
  './icons/kinich-512.png',
  './send.html',
  './send.js',
  './settings.js',
  './sample-data.js',
  './data/dialogue.json',
  './sounds/decide50.mp3',
  './sounds/kyusu_close.mp3',
  './sounds/kyusu_open.mp3',
  './sounds/saifu_close.mp3',
  './sounds/cursor9.mp3',
  ...PORTRAITS,
];

self.addEventListener('install', (event) => {
  // cache:'reload' … ブラウザの一時保存を使わず、必ずサーバーから最新を取る
  event.waitUntil(caches.open(CACHE_VERSION).then((c) => c.addAll(ASSETS.map((u) => new Request(u, { cache: 'reload' })))));
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_VERSION).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

// ネットワーク優先、失敗時はキャッシュ。応答が NETWORK_WAIT_MS 以内に来なければ、待たずにキャッシュを返す
// （つながってはいるが極端に遅い回線で、起動が止まったように見えるのを防ぐ。D-033）。
// 遅れて届いた応答はキャッシュに入れるので、次に開いたときは新しい版になる。
// cache:'no-cache' … GitHub Pagesはファイルを最大10分ブラウザに保存させるため、毎回サーバーに更新の有無を確認する
// （変わっていなければ304で軽く済む）。これで更新後すぐ新しい版が表示される。
const NETWORK_WAIT_MS = 2500;
self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;
  if (new URL(event.request.url).origin !== self.location.origin) return; // 送信サーバー等の外部APIはキャッシュしない
  const cached = () => caches.match(event.request, { ignoreSearch: true });
  // 立ち絵は、開くたびに出るのが遅れないよう、取ってある画像を先に出す（絵を差し替えるときはファイル名が変わる。D-222）
  if (PORTRAITS.some((p) => new URL(p, self.location).href === event.request.url)) {
    event.respondWith(cached().then((hit) => hit || fetch(event.request)));
    return;
  }
  // 画面を開くときは、URL の ? 以降を付けずに取りに行く。通知から開いた URL には予定の名前や記録の項目が入っていて、
  // 付けたままだと公開元のサーバーに届くため（D-200 ③）。画面の側は、今までどおり自分の URL から読む
  const target = event.request.mode === 'navigate' ? event.request.url.replace(/[?#].*$/, '') : event.request.url;
  // navigate リクエストに初期化オプションは付けられないため、URLから作り直す
  const network = fetch(target, { cache: 'no-cache', credentials: 'same-origin' })
    .then((res) => {
      if (res.ok) {
        const copy = res.clone();
        caches.open(CACHE_VERSION).then((c) => c.put(target, copy));
      }
      return res;
    });
  let timer;
  const slow = new Promise((resolve) => { timer = setTimeout(resolve, NETWORK_WAIT_MS); }).then(cached);
  network.then(() => clearTimeout(timer), () => clearTimeout(timer)); // 先に決着したら待つのをやめる
  event.respondWith(
    Promise.race([
      network,
      slow.then((hit) => hit || network), // キャッシュになければ、そのままネットワークを待つ
    ]).catch(() => cached())
  );
  if (event.waitUntil) event.waitUntil(network.catch(() => {})); // 遅れて届いた応答をキャッシュに入れ終えるまで動かしておく
});

// ---- Web Push ----
// 送信サーバー（worker/worker_v2.js）から {title, body, url, tag} が届く。
// tag は通知の種類。同じ種類は新しい通知で置き換わり、違う種類は並んで残る（D-033）
// 押して開く先は、このアプリの中（scope の下）だけにする。外のサイトの URL が届いたら、アプリのホームを開く
// （送信サーバーの鍵が漏れて偽の通知を送られても、通知から別のサイトへ誘導されないように。D-075）
function appUrl(raw) {
  const home = new URL('index.html?source=webpush', self.registration.scope).href;
  if (typeof raw !== 'string' || !raw) return home;
  try {
    const u = new URL(raw, self.registration.scope);
    return u.href.startsWith(self.registration.scope) ? u.href : home;
  } catch (_) { return home; }
}
// 届いた通知に URL のキー（k）があれば、端末の控えから本当の題名・本文・開く先を出す（D-171 ④）。
// 控えがなければ固定の3つの一言からランダム（D-171 ⑩）。キーのない通知（古い形・検証の送信ページ）は届いたまま出す
async function resolveMessage(msg) {
  const key = Notice.keyOf(msg.url, self.registration.scope);
  if (!key) return msg;
  let saved = null;
  try { saved = await Notice.get(key); } catch (_) { saved = null; }
  if (saved && saved.body) return { title: saved.title || msg.title, body: saved.body, url: saved.url };
  return { title: msg.title, body: Notice.pick(), url: msg.url };
}
self.addEventListener('push', (event) => {
  let msg = {};
  try { msg = event.data ? event.data.json() : {}; } catch (_) { msg = { body: event.data && event.data.text() }; }
  // iOS は、プッシュを受けて通知を出さないことが続くと購読を切るので、控えが読めなくても必ず出す
  event.waitUntil(resolveMessage(msg).catch(() => msg).then((shown) =>
    self.registration.showNotification(shown.title || Notice.TITLE, {
      body: shown.body || '',
      icon: 'icons/kinich-192.png',
      tag: msg.tag || 'kiinichi',
      data: { url: appUrl(shown.url) },
    })));
});

// 通知タップ：開いている画面があれば前面に出して移動、なければホーム画面のアプリとして開く
self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const url = appUrl(event.notification.data && event.notification.data.url);
  event.waitUntil((async () => {
    const all = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const c of all) {
      if ('focus' in c) {
        await c.focus();
        // 移動に失敗（例外または null）したら、画面に URL を渡して同じ処理をしてもらう（P1-12。WebKit Bug 263687）
        let moved = null;
        try { moved = 'navigate' in c ? await c.navigate(url) : null; } catch (_) { moved = null; }
        if (!moved && 'postMessage' in c) c.postMessage({ type: 'open-url', url });
        return;
      }
    }
    await self.clients.openWindow(url);
  })());
});
