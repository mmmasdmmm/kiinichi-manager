"""R7 追加2：短い予定の名前を弧の中へ・文字色をトーンオントーンに・つまみを白い縦長の札に。
python3 mock7c.py <リポジトリの根> <出力先> [port]。schedule.js は撮るときだけ書き換えて渡す（リポジトリは変えない）。"""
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


_here = os.path.dirname(os.path.abspath(__file__))
_cj = next(p for p in (os.path.join(_here, 'final_colors.json'), os.path.join(_here, 'color', 'final_colors.json')) if os.path.exists(p))
COLORS = json.load(open(_cj, encoding='utf-8'))
SEED['db.calendar']['events'] = EV + [{"id": "e3", "calendarId": "p", "title": "電話", "start": T(D, 11, 15), "end": T(D, 11, 45), "allDay": False, "editable": True}]
SEED['db.blocks'] = [
    {"id": "b1", "date": "2026-12-03", "start": "16:00", "end": "17:00", "kind": "task", "title": "企画書", "taskId": None, "createdAt": 1, "updatedAt": 1},
    {"id": "b2", "date": "2026-12-03", "start": "20:30", "end": "21:30", "kind": "free", "title": "読書", "createdAt": 1, "updatedAt": 1},
]

BLACK_CSS = ".ring-name { paint-order: stroke; stroke: var(--color-ink); stroke-width: 3px; stroke-linejoin: round; }\n"
EDIT_CSS = ".day-ring-svg.editing .ring-name-in, .day-ring-svg.editing .ring-name-tick { display: none; }\n"
def palette_css():
    # 中間の明るさの3色だけ、濃さを少し変える（タスク .42→.36、自由時間 .55→.60、そのほかの空色 .50→.44）
    return ":root { " + " ".join(f"--ring-{k}: {v['rgba']};" for k, v in COLORS.items()) + " }\n"
GAP_CSS = ".ring-seg:not(.empty):not(.gap) { stroke: #1c3c31; stroke-width: 1.6px; } .ring-seg.selected { stroke: var(--color-text) !important; stroke-width: 2px !important; }\n"

LABEL_JS = r"""
({ colors, halo }) => {
  const NS = 'http://www.w3.org/2000/svg', C = 160;
  const mk = (tag, at) => { const e = document.createElementNS(NS, tag); for (const k in at) e.setAttribute(k, at[k]); return e; };
  const root = document.querySelector('#day-ring svg');
  const segs = [...root.querySelectorAll('path.ring-seg')].filter((p) => !p.classList.contains('empty') && !p.classList.contains('gap'));
  const norm = (a) => ((a % (2 * Math.PI)) + 2 * Math.PI) % (2 * Math.PI);
  const arcs = segs.map((p, i) => {
    const n = p.getAttribute('d').match(/-?\d+(?:\.\d+)?/g).map(Number);
    const a0 = Math.atan2(n[1] - C, n[0] - C), a1 = Math.atan2(n[8] - C, n[7] - C);
    const r1 = Math.hypot(n[0] - C, n[1] - C), r0 = Math.hypot(n[16] - C, n[17] - C);
    return { i, p, a0, a1, r0, r1, span: norm(a1 - a0) || 2 * Math.PI, cls: [...p.classList].find((c) => /^c\d$/.test(c)) };
  });
  const inArc = (s, a) => norm(a - s.a0) <= s.span;
  const topAt = (a) => { for (let i = arcs.length - 1; i >= 0; i--) if (inArc(arcs[i], a)) return arcs[i]; return null; };
  // その区間が上に何も重なっていない、角度 a を含む範囲
  const freeAround = (s, a) => {
    const st = Math.PI / 720; let lo = a, hi = a;
    for (let k = 0; k < 1440 && topAt(lo - st) === s; k++) lo -= st;
    for (let k = 0; k < 1440 && topAt(hi + st) === s; k++) hi += st;
    return [lo, hi];
  };
  if (halo) {
    const defs = root.querySelector('defs') || root.insertBefore(mk('defs', {}), root.firstChild);
    for (const [k, v] of Object.entries(colors)) {
      const f = mk('filter', { id: `halo-${k}`, x: '-30%', y: '-30%', width: '160%', height: '160%' });
      f.append(mk('feMorphology', { in: 'SourceAlpha', operator: 'dilate', radius: '0.6', result: 'd' }),
               mk('feGaussianBlur', { in: 'd', stdDeviation: '1.1', result: 'b' }),
               mk('feFlood', { 'flood-color': v.halo, 'flood-opacity': '0.9', result: 'c' }),
               mk('feComposite', { in: 'c', in2: 'b', operator: 'in', result: 'h' }));
      const m = mk('feMerge', {}); m.append(mk('feMergeNode', { in: 'h' }), mk('feMergeNode', { in: 'SourceGraphic' })); f.append(m);
      defs.append(f);
    }
  }
  const paint = (el, cls) => { const v = colors[cls]; if (!v) return; el.setAttribute('fill', v.text); el.style.fill = v.text; el.style.stroke = 'none'; if (halo) el.setAttribute('filter', `url(#halo-${cls})`); };
  const before = root.querySelector('.ring-tick');
  const items = [];
  const ticks = [...root.querySelectorAll('line.ring-name-tick')];
  [...root.querySelectorAll('text.ring-name-in')].forEach((t, i) => {
    const tk = ticks[i]; const a = tk ? Math.atan2(+tk.getAttribute('y1') - C, +tk.getAttribute('x1') - C) : null;
    items.push({ t, a, label: t.textContent }); if (tk) tk.remove();
  });
  for (const t of root.querySelectorAll('text.ring-name:not(.ring-name-in):not(.gap-name)')) {
    items.push({ t, a: Math.atan2(+t.getAttribute('y') - C, +t.getAttribute('x') - C), label: t.textContent });
  }
  for (const { t, a, label } of items) {
    t.remove();
    if (a === null) continue;
    const s = topAt(a); if (!s) continue;
    const [lo, hi] = freeAround(s, a); const mid = (lo + hi) / 2;
    const rc = (s.r0 + s.r1) / 2, band = s.r1 - s.r0, arcW = rc * (hi - lo);
    const u = [Math.cos(mid), Math.sin(mid)], ax = Math.abs(u[0]), ay = Math.abs(u[1]);
    const base = label.replace('…', '');
    const texts = [base]; for (let k = base.length - 1; k >= 2; k--) texts.push(base.slice(0, k) + '…');
    const fits = { H: (n, fs) => ay * n * fs + ax * fs <= arcW - 3 && ax * n * fs + ay * fs <= band - 6,
                   V: (n, fs) => ay * fs + ax * n * fs <= arcW && ax * fs + ay * n * fs <= band - 6,
                   R: (n, fs) => fs <= arcW - 2 && n * fs <= band - 6 };
    let done = null;
    outer: for (const tx of texts) {
      const n = [...tx].length;
      for (const o of ['H', 'V']) for (const fs of [12, 11, 10]) if (fits[o](n, fs)) { done = { tx, o, fs }; break outer; }
      for (const fs of [12, 11, 10]) if (fits.R(n, fs)) { done = { tx, o: 'R', fs }; break outer; }
    }
    if (!done) continue; // 入らないものは名前を出さない（押すと中央に出る・下の一覧にある）
    const { tx, o, fs } = done; const cx = C + u[0] * rc, cy = C + u[1] * rc;
    if (o === 'H') {
      const e = mk('text', { x: cx, y: cy, class: 'ring-name', 'font-size': fs, 'text-anchor': 'middle', 'dominant-baseline': 'central' }); e.textContent = tx; paint(e, s.cls); root.insertBefore(e, before);
    } else if (o === 'V') { // 縦書き（文字は立てたまま、上から下へ）
      const chars = [...tx];
      chars.forEach((ch, k) => { const e = mk('text', { x: cx, y: cy + (k - (chars.length - 1) / 2) * fs * 1.02, class: 'ring-name', 'font-size': fs, 'text-anchor': 'middle', 'dominant-baseline': 'central' }); e.textContent = ch === '…' ? '︙' : ch; paint(e, s.cls); root.insertBefore(e, before); });
    } else {
      let deg = mid * 180 / Math.PI; if (u[0] < 0) deg += 180;
      const e = mk('text', { x: cx, y: cy, class: 'ring-name', 'font-size': fs, 'text-anchor': 'middle', 'dominant-baseline': 'central', transform: `rotate(${deg.toFixed(1)} ${cx.toFixed(1)} ${cy.toFixed(1)})` }); e.textContent = tx; paint(e, s.cls); root.insertBefore(e, before);
    }
  }
}
"""

HANDLE_JS = r"""
(variant) => {
  const NS = 'http://www.w3.org/2000/svg', C = 160;
  const mk = (tag, at) => { const e = document.createElementNS(NS, tag); for (const k in at) e.setAttribute(k, at[k]); return e; };
  const root = document.querySelector('#day-ring svg');
  const defs = root.querySelector('defs') || root.insertBefore(mk('defs', {}), root.firstChild);
  const sh = mk('filter', { id: 'hshadow', x: '-50%', y: '-50%', width: '200%', height: '200%' });
  sh.append(mk('feDropShadow', { dx: '0', dy: '1', stdDeviation: '1.3', 'flood-color': '#04140e', 'flood-opacity': '0.6' }));
  defs.append(sh);
  const sel = root.querySelector('.ring-seg.selected');
  const n = sel ? sel.getAttribute('d').match(/-?\d+(?:\.\d+)?/g).map(Number) : null;
  const edge = n ? { start: Math.atan2(n[1] - C, n[0] - C), end: Math.atan2(n[8] - C, n[7] - C) } : {};
  const r0 = n ? Math.hypot(n[16] - C, n[17] - C) : 98, r1 = n ? Math.hypot(n[0] - C, n[1] - C) : 130;
  const P = (x, y, u, t, a, b) => `${(x + u[0] * a + t[0] * b).toFixed(2)},${(y + u[1] * a + t[1] * b).toFixed(2)}`;
  const hs = [];
  for (const g of root.querySelectorAll('.ring-handle')) {
    const dot = g.querySelector('.ring-handle-dot'); if (!dot) continue;
    const x = +dot.getAttribute('cx'), y = +dot.getAttribute('cy'); const name = g.dataset.drag; hs.push([x, y]);
    const len = Math.hypot(x - C, y - C); const u = [(x - C) / len, (y - C) / len]; const t = [-u[1], u[0]];
    dot.remove();
    if (edge[name] !== undefined) { const e = [Math.cos(edge[name]), Math.sin(edge[name])];
      g.insertBefore(mk('line', { x1: C + (r0 - 3) * e[0], y1: C + (r0 - 3) * e[1], x2: C + (r1 + 3) * e[0], y2: C + (r1 + 3) * e[1], stroke: '#f4f1e8', 'stroke-width': 2 }), g.firstChild); }
    const L = 14, W = 5.5;
    const pts = [P(x, y, u, t, -L, 0), P(x, y, u, t, -L + W, -W), P(x, y, u, t, L - W, -W), P(x, y, u, t, L, 0), P(x, y, u, t, L - W, W), P(x, y, u, t, -L + W, W)].join(' ');
    const line = (a0, a1, off, color, w) => { const p = P(x, y, u, t, a0, off).split(','), q = P(x, y, u, t, a1, off).split(','); return mk('line', { x1: p[0], y1: p[1], x2: q[0], y2: q[1], stroke: color, 'stroke-width': w, 'stroke-linecap': 'round' }); };
    if (variant === 'W1') { // 白い札＋深緑の溝2本＋緑がかった影
      g.append(mk('polygon', { points: pts, fill: '#f4f1e8', filter: 'url(#hshadow)' }));
      g.append(line(-6, 6, -1.5, '#2f6e5b', 1), line(-6, 6, 1.5, '#2f6e5b', 1));
    } else if (variant === 'W2') { // 真珠色＋金の細い縁＋金の溝1本
      const id = `pearl-${name}`;
      const gr = mk('linearGradient', { id, gradientUnits: 'userSpaceOnUse', x1: x - t[0] * W, y1: y - t[1] * W, x2: x + t[0] * W, y2: y + t[1] * W });
      gr.append(mk('stop', { offset: '0', 'stop-color': '#fffdf6' }), mk('stop', { offset: '1', 'stop-color': '#e2dac6' }));
      defs.append(gr);
      g.append(mk('polygon', { points: pts, fill: `url(#${id})`, stroke: '#c9a646', 'stroke-width': 1, filter: 'url(#hshadow)' }));
      g.append(line(-7, 7, 0, '#9c7a22', 1.2));
    } else if (variant === 'W3') { // 白い札＋金の小さな菱形だけ
      g.append(mk('polygon', { points: pts, fill: '#f4f1e8', filter: 'url(#hshadow)' }));
      const k = 2.8; g.append(mk('polygon', { points: `${x},${y - k} ${x + k},${y} ${x},${y + k} ${x - k},${y}`, fill: '#b8922e' }));
    }
  }
  const title = (root.querySelector('.ring-sub') || {}).textContent || '';
  for (const tx of root.querySelectorAll('text.ring-name')) {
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

async def shot(b, name, label=None, handle=None, select=False, black=False, gap=False, w=393, h=852):
    ctx = await b.new_context(viewport={'width': w, 'height': h}, device_scale_factor=2, is_mobile=True, has_touch=True, bypass_csp=True,
                              service_workers='block', locale='ja-JP', timezone_id='Asia/Tokyo')
    await ctx.grant_permissions(['notifications'])
    await ctx.route('https://**/*', lambda r: r.abort())
    body = patched()
    await ctx.route('**/app/schedule.js', lambda r: r.fulfill(status=200, content_type='text/javascript; charset=utf-8', body=body))
    await ctx.add_init_script(init(SEED))
    page = await ctx.new_page()
    await page.clock.install(time=datetime.datetime(2026, 12, D, 9, 30, tzinfo=JST))
    await page.goto(f'http://localhost:{PORT}/app/index.html?mode=standalone#schedule')
    await page.clock.run_for(1200); await page.wait_for_timeout(250)
    css = EDIT_CSS + (BLACK_CSS if black else palette_css()) + (GAP_CSS if gap else '')
    await page.add_style_tag(content=css)
    if select:
        await ring_select(page); await page.clock.run_for(800); await page.wait_for_timeout(300)
    if label: await page.evaluate(LABEL_JS, {'colors': COLORS, 'halo': label == 'halo'})
    if handle: await page.evaluate(HANDLE_JS, handle)
    await page.evaluate("(() => { const r = document.querySelector('#day-ring').getBoundingClientRect(); window.scrollBy(0, r.top - 40); })()")
    await page.wait_for_timeout(200)
    await page.screenshot(path=f'{OUT}/{name}.png')
    await ctx.close()

async def main():
    os.makedirs(OUT, exist_ok=True)
    srv = subprocess.Popen([sys.executable, '-m', 'http.server', PORT, '--bind', '127.0.0.1'], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); time.sleep(1)
    jobs = [
        ('c_black', dict(black=True)),
        ('c_l1', dict(label='plain')),
        ('c_l2', dict(label='halo')),
        ('c_l1_gap', dict(label='plain', gap=True)),
        ('c_sel_w1', dict(label='plain', handle='W1', select=True)),
        ('c_sel_w2', dict(label='plain', handle='W2', select=True)),
        ('c_sel_w3', dict(label='plain', handle='W3', select=True)),
        ('c_se_l1', dict(label='plain', w=375, h=667)),
    ]
    only = os.environ.get('ONLY')
    if only: jobs = [j for j in jobs if j[0] in only.split(',')]
    try:
        async with async_playwright() as pw:
            b = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
            for name, kw in jobs:
                try: await shot(b, name, **kw)
                except Exception as e: print('ERR', name, str(e)[:400])
            await b.close()
    finally:
        srv.terminate()

asyncio.run(main())
