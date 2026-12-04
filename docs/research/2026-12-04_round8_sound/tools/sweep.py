import asyncio, subprocess, sys, time, datetime, json, os
from playwright.async_api import async_playwright
exec(open(__import__('os').path.join(__import__('os').path.dirname(__file__), 'seed.py'), encoding='utf-8').read())
ROOT = __import__('os').environ.get('ROOT', '.'); PORT = '8820'
CLICK = 'button:not([disabled]), a[href], summary, label.seg-date, [role="button"]'
ENUM = """([scope, sel]) => {
  const root = document.querySelector(scope); if (!root) return [];
  const vis = (e) => { const r = e.getBoundingClientRect(); const cs = getComputedStyle(e); return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && !e.closest('[hidden]'); };
  return [...root.querySelectorAll(sel)].filter(vis).map((e) => ({ id: e.id, label: e.getAttribute('aria-label') || '', text: (e.innerText || e.textContent || '').trim().replace(/\\s+/g, ' ').slice(0, 30), cls: (e.className && e.className.baseVal === undefined ? e.className : '').slice(0, 40), tag: e.tagName.toLowerCase(), role: e.getAttribute('role') || '' }));
}"""
async def go(page, hash_):
    await page.evaluate(f"location.hash = '#{hash_}'"); await page.clock.run_for(600); await page.wait_for_timeout(150)
async def clickt(page, sel):
    await page.locator(sel).first.click(); await page.clock.run_for(500); await page.wait_for_timeout(150)
SC = {
 'home': ('home', None, '#view-home'),
 'records-sheet': ('home', lambda p: clickt(p, '#records-more'), '#records-sheet'),
 'schedule-day': ('schedule', None, '#view-schedule'),
 'schedule-month': ('schedule', lambda p: clickt(p, '#schedule-mode-month'), '#view-schedule'),
 'routine-panel': ('schedule', lambda p: clickt(p, '#routine-open'), '#routine-panel'),
 'event-form': ('schedule', lambda p: clickt(p, '#event-add-open'), '#view-schedule form'),
 'tasks': ('tasks', None, '#view-tasks'),
 'task-actions': ('tasks', lambda p: clickt(p, '#task-list .task-item[data-id="d"] .task-main'), '#task-actions'),
 'task-edit': ('tasks', lambda p: (clickt(p, '#task-list .task-item[data-id="a"] .task-main')), '#task-actions'),
 'timer': ('timer', None, '#view-timer'),
 'report': ('report', None, '#view-report'),
 'settings': ('settings', None, '#view-settings'),
 'system': ('system', None, '#view-system'),
 'summary': ('summary', None, '#view-summary'),
 'tabbar': ('home', None, 'nav'),
}
async def setup(b, name):
    hash_, act, scope = SC[name]
    ctx = await b.new_context(viewport={'width': 393, 'height': 852}, is_mobile=True, has_touch=True, locale='ja-JP', timezone_id='Asia/Tokyo', service_workers='block')
    await ctx.grant_permissions(['notifications'])
    await ctx.route('https://**/*', lambda r: r.abort())
    await ctx.add_init_script(init(M))
    page = await ctx.new_page()
    page.on('dialog', lambda d: asyncio.ensure_future(d.dismiss()))
    await page.clock.install(time=datetime.datetime(2026, 12, D, 9, 30, tzinfo=JST))
    await page.goto(f'http://localhost:{PORT}/app/index.html?mode=standalone#{hash_}')
    await page.clock.run_for(1200); await page.wait_for_timeout(200)
    await page.mouse.click(5, 5)  # 音の出口を作る
    if act: await act(page)
    await page.evaluate("Sound.history.length = 0")
    return ctx, page, scope
async def main():
    srv = subprocess.Popen([sys.executable, '-m', 'http.server', PORT, '--bind', '127.0.0.1'], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); time.sleep(1)
    res = {}
    only = os.environ.get('ONLY')
    try:
        async with async_playwright() as pw:
            b = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox', '--autoplay-policy=no-user-gesture-required'])
            for name in SC:
                if only and name not in only.split(','): continue
                ctx, page, scope = await setup(b, name)
                items = await page.evaluate(ENUM, [scope, CLICK]); await ctx.close()
                out = []
                for i, it in enumerate(items):
                    ctx, page, scope = await setup(b, name)
                    try:
                        els = await page.evaluate("([s, q]) => { const r = document.querySelector(s); const vis = (e) => { const x = e.getBoundingClientRect(); return x.width > 0 && x.height > 0 && getComputedStyle(e).visibility !== 'hidden' && !e.closest('[hidden]'); }; const l = [...r.querySelectorAll(q)].filter(vis); l.forEach((e, k) => e.setAttribute('data-sw', k)); return l.length; }", [scope, CLICK])
                        await page.locator(f'{scope} [data-sw="{i}"]').first.click(timeout=3000)
                        await page.clock.run_for(700); await page.wait_for_timeout(150)
                        h = await page.evaluate("[...Sound.history]")
                        url = await page.evaluate("location.hash")
                    except Exception as e:
                        h = ['ERR:' + str(e)[:60]]; url = ''
                    out.append({**it, 'sound': h, 'hash': url})
                    await ctx.close()
                res[name] = out
                print(name, len(out), flush=True)
            await b.close()
    finally:
        srv.terminate()
    json.dump(res, open('sweep.json', 'w'), ensure_ascii=False, indent=1)
asyncio.run(main())
