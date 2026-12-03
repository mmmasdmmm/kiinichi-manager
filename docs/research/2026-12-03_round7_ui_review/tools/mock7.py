"""R7 の案の見本を、今のアプリに CSS と JS を差し込んで撮る（リポジトリのファイルは変えない）。
使い方: python3 mock7.py <リポジトリの根> <出力先> [port]
"""
import asyncio, subprocess, sys, time, datetime, json, os, math
from playwright.async_api import async_playwright

ROOT = sys.argv[1]; OUT = sys.argv[2]; PORT = sys.argv[3] if len(sys.argv) > 3 else '8802'
JST = datetime.timezone(datetime.timedelta(hours=9))
D = 3
def T(d, h, m=0): return int(datetime.datetime(2026, 12, d, h, m, tzinfo=JST).timestamp() * 1000)
def sub(i, t, done=False): return {"id": f"s{i}", "title": t, "done": done, "doneAt": T(D, 9) if done else None}
def task(id, title, prio, due=None, plan=None, est=None, subs=(), rep=(), toR=True):
    return {"id": id, "title": title, "due": due, "priority": prio, "subtasks": list(subs), "done": False, "doneAt": None, "createdAt": 1, "updatedAt": 1,
            "toReport": toR, "estimate": est, "plan": plan, "repeat": list(rep), "routineId": id if rep else None}
TASKS = [task('a', '企画書を仕上げる', 'high', '2026-12-05', '2026-12-03', 120, [sub(1, '構成を決める', True), sub(2, '市場の数字を集める', True), sub(3, '図を3枚つくる'), sub(4, '上司に見てもらう'), sub(5, '直して提出')]),
         task('b', '請求書を送る', 'high', '2026-12-02', est=15),
         task('c', '引っ越しの準備', 'mid', '2026-12-20', None, 240, [sub(6, '業者に見積もり', True), sub(7, '段ボールを買う', True), sub(8, '不用品を出す', True), sub(9, '住所変更の届け'), sub(10, 'ネットの解約'), sub(11, '鍵の受け取り日を決める'), sub(12, '冷蔵庫を空にする'), sub(13, '荷造り')]),
         task('d', '歯医者の予約', 'mid', '2026-12-04', est=15),
         task('e', 'プレゼン資料', 'mid', '2026-12-10', '2026-12-08', 60, [sub(14, '目次'), sub(15, '練習'), sub(16, '質問を想定する'), sub(17, '印刷')]),
         task('f', '本棚の整理', 'low', None, '2026-12-05', 30, rep=[6]),
         task('g', '靴を磨く', 'low'),
         task('h', '映画を見る', None)]
REP = {f'2026-11-{d:02d}': {"mood": m, "done": "作業", "left": "", "tomorrow": "", "savedAt": 1} for d, m in ((27, 'good'), (28, 'normal'), (29, 'tired'), (30, 'good'))}
EV = [{"id": "e1", "calendarId": "p", "title": "歯医者", "start": T(D, 10), "end": T(D, 11), "allDay": False, "editable": True},
      {"id": "e2", "calendarId": "p", "title": "チーム定例", "start": T(D, 14), "end": T(D, 15), "allDay": False, "editable": True}]
BASE = {'db.meta': {"schema": 2, "migratedAt": 1}, 'db.tasks': TASKS, 'db.reports': REP,
        'db.calendar': {"fetchedAt": T(D, 7), "from": T(1, 0), "to": T(31, 0), "events": EV, "error": ""},
        'db.sync': {"url": "https://example.invalid/exec", "token": "x", "lastAt": T(D, 7), "lastSig": "s", "dirty": False, "error": ""}}
M = {**BASE, 'db.records': {"2026-12-03": {"wake": {"time": "07:05", "at": T(D, 7, 5)}, "breakfast": {"time": "07:40", "at": T(D, 7, 40)}}}}
E = {**BASE, 'db.records': {"2026-12-03": {"wake": {"time": "07:05", "at": T(D, 7, 5)}, "breakfast": {"time": "07:30", "at": T(D, 7, 30)}, "work_start": {"time": "09:00", "at": T(D, 9)}}}}

def init(seed):
    s = "localStorage.setItem('setup.done','1');"
    for k, v in seed.items(): s += f"localStorage.setItem({json.dumps(k)},{json.dumps(json.dumps(v))});"
    return s

# ---------- 差し込む見た目 ----------
SUB_CSS = """
.task-item:has(.sub-bar) > .task-row { box-shadow: none; }
.task-item:has(.sub-bar) { box-shadow: inset 0 -1px 0 var(--color-gold-faint); padding-bottom: 6px; }
.sub-bar { min-height: 30px; margin-top: -12px; justify-content: flex-start; gap: 8px; font-size: 12px; }
.sub-track { flex: none; width: 64px; height: 3px; }
.sub-caret { width: auto; }
.sub-list { margin: 2px 0 6px 0; padding: 2px 0 2px 14px; background: rgba(7, 15, 12, 0.38); box-shadow: inset 2px 0 0 var(--color-gold-line); }
.sub-row { min-height: 40px; }
.sub-title { font-size: var(--fs-subhead); color: var(--color-text-secondary); }
.sub-row .task-check { width: 18px; height: 18px; }
.sub-meta { font-size: 12px; padding: 6px 0 0; color: var(--color-text-tertiary); }
.sub-add-btn { font-size: 13px; min-height: 40px; color: var(--color-text-tertiary); }
.mock-done { display: flex; align-items: center; min-height: 34px; font-size: 13px; color: var(--color-text-tertiary); }
"""
SUB_JS = """
for (const ul of document.querySelectorAll('#task-list .sub-list')) {
  const done = [...ul.querySelectorAll('.sub-row.done')];
  if (done.length) {
    done.forEach((li) => { li.style.display = 'none'; });
    const li = document.createElement('li'); li.className = 'mock-done'; li.textContent = `✓ 済み ${done.length}件（押すと見える）`;
    ul.insertBefore(li, ul.querySelector('.sub-add'));
  }
  const add = ul.querySelector('.sub-add-btn'); if (add) add.textContent = '＋ 追加';
}
"""

FORM_CSS = """
#task-form { padding: 12px 12px 4px; margin: 8px 0 16px; background: rgba(7, 15, 12, 0.45); box-shadow: inset 0 1px 0 var(--color-gold-line); }
.m-seg { display: grid; gap: 0; background: var(--color-surface-1);
  clip-path: polygon(var(--cut-s) 0, 100% 0, 100% calc(100% - var(--cut-s)), calc(100% - var(--cut-s)) 100%, 0 100%, 0 var(--cut-s)); }
.m-seg.c4 { grid-template-columns: repeat(4, minmax(0, 1fr)); }
.m-seg .cut-btn { --btn-line: var(--color-surface-1); --btn-fill: var(--color-surface-1); width: 100%; min-width: 0; margin: 0; padding: 0 2px; clip-path: none; color: var(--color-text-secondary); font-weight: 600; font-size: 15px; }
.m-seg .cut-btn::before { clip-path: none; }
.m-seg .cut-btn[aria-pressed="true"] { --btn-line: var(--color-text); --btn-fill: var(--color-surface-2); color: var(--color-text); font-weight: 700; }
.m-group { margin-top: 14px; padding: 8px 10px 12px; background: rgba(7, 15, 12, 0.5); box-shadow: inset 2px 0 0 var(--color-gold-line); }
.m-group-h { font-size: 12px; letter-spacing: 0.08em; color: var(--color-text-tertiary); margin: 0 0 2px; }
.m-lab { display: block; margin: 10px 0 6px; font-size: 15px; font-weight: 600; }
.m-lab small { font-weight: 400; font-size: 12px; color: var(--color-text-tertiary); margin-left: 6px; }
.m-add { display: flex; align-items: center; justify-content: space-between; width: 100%; min-height: 44px; margin: 4px 0 0; padding: 0 12px;
  background: transparent; border: 1px dashed var(--color-line); border-radius: 0; color: var(--color-text-secondary); font-size: 15px; font-weight: 400; }
.sym-h { color: var(--color-ember); } .sym-m { color: var(--color-lime); } .sym-l { color: var(--color-sky); }
"""
FORM_HTML = """
<label for="m-title">やること</label>
<input id="m-title" type="text" autocomplete="off">
<div class="m-group">
  <p class="m-group-h">日にち</p>
  <span class="m-lab">やる日<small>取りかかる日。その日の予定に出ます</small></span>
  <div class="m-seg c4"><button type="button" class="cut-btn quiet chip" aria-pressed="true">今日</button><button type="button" class="cut-btn quiet chip">明日</button><button type="button" class="cut-btn quiet chip">日付…</button><button type="button" class="cut-btn quiet chip">決めない</button></div>
  <span class="m-lab">期限<small>しめきり。過ぎると「期限切れ」</small></span>
  <div class="m-seg c4"><button type="button" class="cut-btn quiet chip">今日</button><button type="button" class="cut-btn quiet chip">明日</button><button type="button" class="cut-btn quiet chip" aria-pressed="true">12/5(土)</button><button type="button" class="cut-btn quiet chip">なし</button></div>
  <span class="m-lab">くり返し</span>
  <div class="due-chips repeat-chips routine-days"><button type="button" class="cut-btn quiet chip">日</button><button type="button" class="cut-btn quiet chip">月</button><button type="button" class="cut-btn quiet chip">火</button><button type="button" class="cut-btn quiet chip">水</button><button type="button" class="cut-btn quiet chip">木</button><button type="button" class="cut-btn quiet chip">金</button><button type="button" class="cut-btn quiet chip">土</button></div>
</div>
<span class="m-lab">優先度</span>
<div class="m-seg c4"><button type="button" class="cut-btn quiet chip"><span class="sym-h">▲</span>&nbsp;高</button><button type="button" class="cut-btn quiet chip" aria-pressed="true"><span class="sym-m">●</span>&nbsp;中</button><button type="button" class="cut-btn quiet chip"><span class="sym-l">▼</span>&nbsp;低</button><button type="button" class="cut-btn quiet chip">なし</button></div>
<span class="m-lab">見込み時間</span>
<div class="m-seg c4"><button type="button" class="cut-btn quiet chip">15分</button><button type="button" class="cut-btn quiet chip" aria-pressed="true">30分</button><button type="button" class="cut-btn quiet chip">1時間</button><button type="button" class="cut-btn quiet chip">入力…</button></div>
<span class="m-lab">ミニタスク <span class="n">0/10</span></span>
<button type="button" class="m-add"><span>＋ ミニタスクを追加</span></button>
<details class="more task-more"><summary>詳しく</summary></details>
<div class="form-actions"><button type="button" class="cut-btn quiet">やめる</button><button type="button" class="cut-btn primary">追加</button></div>
"""

def next_css(beads, color, dim='var(--color-surface-2)'):
    """beads: 上から 4 粒が点いているか（True/False）。color: 点いている粒の色（None なら今の 4 色）"""
    cols = ['var(--color-lime)', 'var(--color-sky)', 'var(--color-ember)', 'var(--color-text)'] if color is None else [color] * 4
    stops = []
    for i, on in enumerate(beads):
        a, b = i * 26, i * 26 + 22
        stops.append(f"{cols[i] if on else dim} {a}% {b}%")
        if i < 3: stops.append(f"transparent {b}% {b + 4}%")
    return ".next-strip::before { width: 4px; background: linear-gradient(180deg, " + ", ".join(stops) + "); }"

HANDLE_JS = """
(variant) => {
  const NS = 'http://www.w3.org/2000/svg';
  const mk = (tag, at) => { const e = document.createElementNS(NS, tag); for (const k in at) e.setAttribute(k, at[k]); return e; };
  const P = (c, u, t, r, w) => `${(160 + u[0] * r + t[0] * w).toFixed(2)},${(160 + u[1] * r + t[1] * w).toFixed(2)}`;
  for (const g of document.querySelectorAll('.ring-handle')) {
    const dot = g.querySelector('.ring-handle-dot'); if (!dot) continue;
    const x = +dot.getAttribute('cx'), y = +dot.getAttribute('cy'); const name = g.dataset.drag;
    const len = Math.hypot(x - 160, y - 160); const u = [(x - 160) / len, (y - 160) / len]; const t = [-u[1], u[0]];
    dot.remove();
    if (variant === 'A') { // 中空の菱形＋金の芯
      const s = 10;
      g.append(mk('polygon', { points: `${x},${y - s} ${x + s},${y} ${x},${y + s} ${x - s},${y}`, fill: '#070f0c', stroke: '#f4f1e8', 'stroke-width': 1.75 }));
      const k = 3.2;
      g.append(mk('polygon', { points: `${x},${y - k} ${x + k},${y} ${x},${y + k} ${x - k},${y}`, fill: '#e8c45c' }));
    } else if (variant === 'B') { // 輪をまたぐ細い板（斜めの角）＋つまみの溝
      const r0 = 92, r1 = 136, w = 4.5, c = 3;
      const pts = [P(0, u, t, r0, -w), P(0, u, t, r1 - c, -w), P(0, u, t, r1, -w + c), P(0, u, t, r1, w), P(0, u, t, r0 + c, w), P(0, u, t, r0, w - c)].join(' ');
      g.append(mk('polygon', { points: pts, fill: '#070f0c', stroke: '#f4f1e8', 'stroke-width': 1.5 }));
      for (const off of [-1.4, 1.4]) {
        const a = P(0, u, t, 106, off).split(','), b = P(0, u, t, 122, off).split(',');
        g.append(mk('line', { x1: a[0], y1: a[1], x2: b[0], y2: b[1], stroke: '#e8c45c', 'stroke-width': 1 }));
      }
    } else if (variant === 'C') { // 伸ばす向きを指す矢じり（始まりは戻る向き、終わりは進む向き）
      const dir = name === 'start' ? [-t[0], -t[1]] : t;
      const tip = [x + dir[0] * 11, y + dir[1] * 11], back = [x - dir[0] * 6, y - dir[1] * 6], notch = [x - dir[0] * 1, y - dir[1] * 1];
      const pts = [tip, [back[0] + u[0] * 10, back[1] + u[1] * 10], notch, [back[0] - u[0] * 10, back[1] - u[1] * 10]].map((p) => p.map((v) => v.toFixed(2)).join(',')).join(' ');
      g.append(mk('polygon', { points: pts, fill: '#070f0c', stroke: '#f4f1e8', 'stroke-width': 1.75, 'stroke-linejoin': 'miter' }));
    }
  }
}
"""

async def ring_select(p):
    box = await p.locator('#day-ring svg').bounding_box()
    ang = math.radians((14.5 / 24) * 360 - 90); r = box['width'] * 0.41
    x = box['x'] + box['width'] / 2 + r * math.cos(ang); y = box['y'] + box['height'] / 2 + r * math.sin(ang)
    await p.mouse.move(x, y); await p.mouse.down(); await p.clock.run_for(700); await p.mouse.up()

async def open_subs(p):
    for tid in ('a', 'c', 'e'):
        await p.click(f'#task-list .task-item[data-id="{tid}"] .sub-bar'); await p.clock.run_for(200)

async def add_form(p):
    await p.click('#task-list .task-group[data-priority="mid"] button:not(.prio-tag)'); await p.clock.run_for(300)

async def shot(b, name, hm, hash_, seed, action=None, css=None, js=None, jsarg=None, full=False, w=393, h=852, scroll=None):
    ctx = await b.new_context(viewport={'width': w, 'height': h}, device_scale_factor=2, is_mobile=True, has_touch=True, bypass_csp=True, locale='ja-JP', timezone_id='Asia/Tokyo')
    await ctx.grant_permissions(['notifications'])
    await ctx.route('https://**/*', lambda r: r.abort())
    await ctx.add_init_script(init(seed))
    page = await ctx.new_page()
    await page.clock.install(time=datetime.datetime(2026, 12, D, hm[0], hm[1], tzinfo=JST))
    await page.goto(f'http://localhost:{PORT}/app/index.html?mode=standalone#{hash_}')
    await page.clock.run_for(1200); await page.wait_for_timeout(250)
    if action: await action(page); await page.clock.run_for(800); await page.wait_for_timeout(300)
    if css: await page.add_style_tag(content=css)
    if js:
        if jsarg is not None: await page.evaluate(js, jsarg)
        else: await page.evaluate(js)
    if scroll: await page.evaluate(scroll)
    await page.wait_for_timeout(200)
    await page.screenshot(path=f'{OUT}/{name}.png', full_page=full)
    await ctx.close()

async def main():
    os.makedirs(OUT, exist_ok=True)
    srv = subprocess.Popen([sys.executable, '-m', 'http.server', PORT, '--bind', '127.0.0.1'], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); time.sleep(1)
    form_js = "(h) => { const f = document.getElementById('task-form'); f.innerHTML = h; f.hidden = false; }"
    sc_form = "document.getElementById('task-form').scrollIntoView({block:'start'}); window.scrollBy(0,-12)"
    jobs = [
        ('sub_now', (9, 30), 'tasks', M, open_subs, None, None, None, False),
        ('sub_mock', (9, 30), 'tasks', M, open_subs, SUB_CSS, SUB_JS, None, False),
        ('sub_now_full', (9, 30), 'tasks', M, open_subs, None, None, None, True),
        ('sub_mock_full', (9, 30), 'tasks', M, open_subs, SUB_CSS, SUB_JS, None, True),
        ('form_mock', (9, 30), 'tasks', M, add_form, FORM_CSS, form_js, FORM_HTML, False),
        ('form_mock_full', (9, 30), 'tasks', M, add_form, FORM_CSS, form_js, FORM_HTML, True),
        ('form_now_full', (9, 30), 'tasks', M, add_form, None, None, None, True),
        ('next_now', (8, 25), 'home', M, None, None, None, None, False),
        ('next_a', (8, 25), 'home', M, None, next_css([False, True, True, True], 'var(--color-lime)'), None, None, False),
        ('next_b', (8, 25), 'home', M, None, next_css([True] * 4, '#4fb08f'), None, None, False),
        ('next_ab', (8, 25), 'home', M, None, next_css([False, True, True, True], '#4fb08f'), None, None, False),
        ('handle_a', (9, 30), 'schedule', E, ring_select, None, HANDLE_JS, 'A', False),
        ('handle_b', (9, 30), 'schedule', E, ring_select, None, HANDLE_JS, 'B', False),
        ('handle_c', (9, 30), 'schedule', E, ring_select, None, HANDLE_JS, 'C', False),
        ('handle_now', (9, 30), 'schedule', E, ring_select, None, None, None, False),
    ]
    only = os.environ.get('ONLY')
    if only: jobs = [j for j in jobs if j[0] in only.split(',')]
    try:
        async with async_playwright() as pw:
            b = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
            for name, hm, hash_, seed, action, css, js, arg, full in jobs:
                try:
                    await shot(b, name, hm, hash_, seed, action, css, js, arg, full, scroll=sc_form if name == 'form_mock' else None)
                except Exception as e:
                    print('ERR', name, str(e)[:300])
            await b.close()
    finally:
        srv.terminate()

asyncio.run(main())
