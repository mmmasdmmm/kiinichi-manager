"""R7 追加：1日の輪の利用者の提案（太く・中の件数なし・文字の輪郭・「今日」なし・つまみ）の見本を撮る。
schedule.js は撮るときだけ書き換えて渡す（リポジトリのファイルは変えない）。
使い方: python3 mock7b.py <リポジトリの根> <出力先> [port]
"""
import asyncio, subprocess, sys, time, datetime, json, os, math, re
from playwright.async_api import async_playwright

ROOT = sys.argv[1]; OUT = sys.argv[2]; PORT = sys.argv[3] if len(sys.argv) > 3 else '8805'
JST = datetime.timezone(datetime.timedelta(hours=9))
D = 3
def T(d, h, m=0): return int(datetime.datetime(2026, 12, d, h, m, tzinfo=JST).timestamp() * 1000)
EV = [{"id": "e1", "calendarId": "p", "title": "歯医者", "start": T(D, 10), "end": T(D, 11), "allDay": False, "editable": True},
      {"id": "e2", "calendarId": "p", "title": "チーム定例", "start": T(D, 14), "end": T(D, 15), "allDay": False, "editable": True}]
SEED = {'db.meta': {"schema": 2, "migratedAt": 1}, 'db.tasks': [],
        'db.calendar': {"fetchedAt": T(D, 7), "from": T(1, 0), "to": T(31, 0), "events": EV, "error": ""},
        'db.sync': {"url": "https://example.invalid/exec", "token": "x", "lastAt": T(D, 7), "lastSig": "s", "dirty": False, "error": ""},
        'db.records': {"2026-12-03": {"wake": {"time": "07:05", "at": T(D, 7, 5)}, "breakfast": {"time": "07:30", "at": T(D, 7, 30)}, "work_start": {"time": "09:00", "at": T(D, 9)}}}}

def init(seed):
    s = "localStorage.setItem('setup.done','1');"
    for k, v in seed.items(): s += f"localStorage.setItem({json.dumps(k)},{json.dumps(json.dumps(v))});"
    return s

SRC = open(os.path.join(ROOT, 'app', 'schedule.js'), encoding='utf-8').read()
def patched(r0=86, r1=134, label=150, fs=12):
    s = SRC
    rep = [
        ("const RING = { c: 160, r0: 98, r1: 130, label: 146 };", f"const RING = {{ c: 160, r0: {r0}, r1: {r1}, label: {label} }};"),
        ("$('day-title').textContent = (isToday ? '今日 ' : '') + labelShort(date);",
         "$('day-title').textContent = labelShort(date); $('day-today').setAttribute('aria-pressed', String(isToday));"),
        ("const w = label.length * 10 + 4, h = 13;", f"const w = label.length * {fs} + 4, h = {fs + 3};"),
        ("sub.textContent = `予定${events}件`;", "sub.textContent = '';"),
    ]
    for a, b in rep:
        assert a in s, a
        s = s.replace(a, b)
    s = s.replace("'font-size': 10,", f"'font-size': {fs},")
    return s

NEW_CSS = """
.ring-name { paint-order: stroke; stroke: var(--color-ink); stroke-width: 3px; stroke-linejoin: round; }
.ring-name.gap-name { stroke-width: 2.5px; }
.day-ring-svg.editing .ring-name-in, .day-ring-svg.editing .ring-name-tick { display: none; } /* 選んでいる間は内側の短い名前を消す（中央の時刻と重なるため） */
"""

HANDLE_JS = """
(variant) => {
  const NS = 'http://www.w3.org/2000/svg';
  const mk = (tag, at) => { const e = document.createElementNS(NS, tag); for (const k in at) e.setAttribute(k, at[k]); return e; };
  const sel = document.querySelector('.ring-seg.selected');
  const n = sel ? sel.getAttribute('d').match(/-?\\d+(?:\\.\\d+)?/g).map(Number) : null;
  const edge = n ? { start: Math.atan2(n[1] - 160, n[0] - 160), end: Math.atan2(n[8] - 160, n[7] - 160) } : {};
  const r0 = n ? Math.hypot(n[16] - 160, n[17] - 160) : 98, r1 = n ? Math.hypot(n[0] - 160, n[1] - 160) : 130, rc = (r0 + r1) / 2;
  const P = (x, y, u, t, a, b) => `${(x + u[0] * a + t[0] * b).toFixed(2)},${(y + u[1] * a + t[1] * b).toFixed(2)}`;
  for (const g of document.querySelectorAll('.ring-handle')) {
    const dot = g.querySelector('.ring-handle-dot'); if (!dot) continue;
    const x = +dot.getAttribute('cx'), y = +dot.getAttribute('cy'); const name = g.dataset.drag;
    const len = Math.hypot(x - 160, y - 160); const u = [(x - 160) / len, (y - 160) / len]; const t = [-u[1], u[0]];
    dot.remove();
    // 弧の端からつまみまでの細い線（どちらの端を動かすかが分かる）
    if (edge[name] !== undefined) {
      const a0 = edge[name], a1 = Math.atan2(y - 160, x - 160);
      let d = a1 - a0; while (d > Math.PI) d -= 2 * Math.PI; while (d < -Math.PI) d += 2 * Math.PI;
      if (Math.abs(d) > 0.02) {
        const sx = 160 + rc * Math.cos(a0), sy = 160 + rc * Math.sin(a0);
        const ex = 160 + rc * Math.cos(a1), ey = 160 + rc * Math.sin(a1);
        g.insertBefore(mk('path', { d: `M${sx} ${sy}A${rc} ${rc} 0 0 ${d > 0 ? 1 : 0} ${ex} ${ey}`, fill: 'none', stroke: 'rgba(244,241,232,0.85)', 'stroke-width': 1.25 }), g.firstChild);
      }
      // 弧の端の印（輪をまたぐ細い線）
      const ex0 = Math.cos(a0), ey0 = Math.sin(a0);
      g.insertBefore(mk('line', { x1: 160 + (r0 - 3) * ex0, y1: 160 + (r0 - 3) * ey0, x2: 160 + (r1 + 3) * ex0, y2: 160 + (r1 + 3) * ey0, stroke: '#f4f1e8', 'stroke-width': 2 }), g.firstChild);
    }
    const dia = (s) => `${x},${y - s} ${x + s},${y} ${x},${y + s} ${x - s},${y}`;
    if (variant === 'S1') { // 細い菱形
      g.append(mk('polygon', { points: dia(10), fill: 'rgba(7,15,12,0.92)', stroke: '#f4f1e8', 'stroke-width': 1.25 }));
      g.append(mk('polygon', { points: dia(3), fill: '#e8c45c' }));
    } else if (variant === 'S2') { // 縦長の札（輪の向き）
      const L = 14, W = 5.5;
      const pts = [P(x, y, u, t, -L, 0), P(x, y, u, t, -L + W, -W), P(x, y, u, t, L - W, -W), P(x, y, u, t, L, 0), P(x, y, u, t, L - W, W), P(x, y, u, t, -L + W, W)].join(' ');
      g.append(mk('polygon', { points: pts, fill: 'rgba(7,15,12,0.92)', stroke: '#f4f1e8', 'stroke-width': 1.25 }));
      const a = P(x, y, u, t, -6, 0).split(','), b = P(x, y, u, t, 6, 0).split(',');
      g.append(mk('line', { x1: a[0], y1: a[1], x2: b[0], y2: b[1], stroke: '#e8c45c', 'stroke-width': 1.25 }));
    } else if (variant === 'S3') { // 金の菱形
      g.append(mk('polygon', { points: dia(11.5), fill: 'rgba(7,15,12,0.6)', stroke: '#e8c45c', 'stroke-width': 0.9 }));
      g.append(mk('polygon', { points: dia(7.5), fill: '#e8c45c', stroke: '#070f0c', 'stroke-width': 1.25 }));
    } else if (variant === 'S4') { // 二重の菱
      g.append(mk('polygon', { points: dia(11), fill: 'rgba(7,15,12,0.8)', stroke: '#f4f1e8', 'stroke-width': 1.25 }));
      g.append(mk('polygon', { points: dia(5.5), fill: 'none', stroke: '#e8c45c', 'stroke-width': 1.25 }));
    }
  }
  const hs = [...document.querySelectorAll('.ring-handle .ring-handle-hit')].map((c) => [+c.getAttribute('cx'), +c.getAttribute('cy')]);
  const title = (document.querySelector('.ring-sub') || {}).textContent || '';
  for (const tx of document.querySelectorAll('text.ring-name')) {
    const x = +tx.getAttribute('x'), y = +tx.getAttribute('y');
    const near = hs.some(([hx, hy]) => Math.hypot(hx - x, hy - y) < 26);
    const own = title && tx.textContent && title.startsWith(tx.textContent.replace('…', ''));
    if (near || own) tx.style.display = 'none';
  }
}
"""

async def ring_select(p):
    box = await p.locator('#day-ring svg').bounding_box()
    ang = math.radians((14.5 / 24) * 360 - 90); r = box['width'] * 0.36
    x = box['x'] + box['width'] / 2 + r * math.cos(ang); y = box['y'] + box['height'] / 2 + r * math.sin(ang)
    await p.mouse.move(x, y); await p.mouse.down(); await p.clock.run_for(700); await p.mouse.up()

async def shot(b, name, new, select=False, variant=None, w=393, h=852, size=None):
    ctx = await b.new_context(viewport={'width': w, 'height': h}, device_scale_factor=2, is_mobile=True, has_touch=True, bypass_csp=True,
                              service_workers='block', locale='ja-JP', timezone_id='Asia/Tokyo')
    await ctx.grant_permissions(['notifications'])
    await ctx.route('https://**/*', lambda r: r.abort())
    if new:
        body = patched()
        await ctx.route('**/app/schedule.js', lambda r: r.fulfill(status=200, content_type='text/javascript; charset=utf-8', body=body))
    await ctx.add_init_script(init(SEED))
    page = await ctx.new_page()
    await page.clock.install(time=datetime.datetime(2026, 12, D, 9, 30, tzinfo=JST))
    await page.goto(f'http://localhost:{PORT}/app/index.html?mode=standalone#schedule')
    await page.clock.run_for(1200); await page.wait_for_timeout(250)
    if new:
        css = NEW_CSS + (f".day-ring {{ max-width: {size}px; }}" if size else '')
        await page.add_style_tag(content=css)
    if select:
        await ring_select(page); await page.clock.run_for(800); await page.wait_for_timeout(300)
    if variant: await page.evaluate(HANDLE_JS, variant)
    await page.evaluate("window.scrollTo(0, 330)")
    await page.wait_for_timeout(200)
    await page.screenshot(path=f'{OUT}/{name}.png')
    await ctx.close()

async def main():
    os.makedirs(OUT, exist_ok=True)
    srv = subprocess.Popen([sys.executable, '-m', 'http.server', PORT, '--bind', '127.0.0.1'], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); time.sleep(1)
    jobs = [('rp_now', False, False, None), ('rp_new', True, False, None), ('rp_sel_now', False, True, None),
            ('rp_sel_s1', True, True, 'S1'), ('rp_sel_s2', True, True, 'S2'), ('rp_sel_s3', True, True, 'S3'), ('rp_sel_s4', True, True, 'S4'),
            ('rp_sel_new_plain', True, True, None)]
    only = os.environ.get('ONLY')
    if only: jobs = [j for j in jobs if j[0] in only.split(',')]
    try:
        async with async_playwright() as pw:
            b = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
            for name, new, sel, var in jobs:
                try: await shot(b, name, new, sel, var)
                except Exception as e: print('ERR', name, str(e)[:300])
            # SE（375×667）で太い輪
            try: await shot(b, 'rp_new_se', True, False, None, 375, 667)
            except Exception as e: print('ERR se', str(e)[:300])
            await b.close()
    finally:
        srv.terminate()

asyncio.run(main())
