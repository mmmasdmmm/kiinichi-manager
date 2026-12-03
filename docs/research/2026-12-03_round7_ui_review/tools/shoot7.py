import asyncio, subprocess, sys, time, datetime, json, os
from playwright.async_api import async_playwright
ROOT=sys.argv[1]; OUT=sys.argv[2]; PORT=sys.argv[3] if len(sys.argv)>3 else '8801'
JST=datetime.timezone(datetime.timedelta(hours=9))
D=3
def T(d,h,m=0): return int(datetime.datetime(2026,12,d,h,m,tzinfo=JST).timestamp()*1000)
def sub(i,t,done=False): return {"id":f"s{i}","title":t,"done":done,"doneAt":T(D,9) if done else None}
def task(id,title,prio,due=None,plan=None,est=None,subs=(),rep=(),toR=True):
    return {"id":id,"title":title,"due":due,"priority":prio,"subtasks":list(subs),"done":False,"doneAt":None,"createdAt":1,"updatedAt":1,"toReport":toR,"estimate":est,"plan":plan,"repeat":list(rep),"routineId":id if rep else None}
TASKS=[task('a','企画書を仕上げる','high','2026-12-05','2026-12-03',120,[sub(1,'構成を決める',True),sub(2,'市場の数字を集める',True),sub(3,'図を3枚つくる'),sub(4,'上司に見てもらう'),sub(5,'直して提出')]),
 task('b','請求書を送る','high','2026-12-02',est=15),
 task('c','引っ越しの準備','mid','2026-12-20',None,240,[sub(6,'業者に見積もり',True),sub(7,'段ボールを買う',True),sub(8,'不用品を出す',True),sub(9,'住所変更の届け'),sub(10,'ネットの解約'),sub(11,'鍵の受け取り日を決める'),sub(12,'冷蔵庫を空にする'),sub(13,'荷造り')]),
 task('d','歯医者の予約','mid','2026-12-04',est=15),
 task('e','プレゼン資料','mid','2026-12-10','2026-12-08',60,[sub(14,'目次'),sub(15,'練習'),sub(16,'質問を想定する'),sub(17,'印刷')]),
 task('f','本棚の整理','low',None,'2026-12-05',30,rep=[6]),
 task('g','靴を磨く','low'),
 task('h','映画を見る',None)]
REP={f'2026-11-{d:02d}':{"mood":m,"done":"作業","left":"","tomorrow":"","savedAt":1} for d,m in ((27,'good'),(28,'normal'),(29,'tired'),(30,'good'))}
REP['2026-12-01']={"mood":"normal","done":"会議","left":"","tomorrow":"","savedAt":1}
REP['2026-12-02']={"mood":"tired","done":"残業","left":"","tomorrow":"","savedAt":1}
EV=[{"id":"e1","calendarId":"p","title":"歯医者","start":T(D,10),"end":T(D,11),"allDay":False,"editable":True},
{"id":"e2","calendarId":"p","title":"チーム定例","start":T(D,14),"end":T(D,15),"allDay":False,"editable":True},
{"id":"e3","calendarId":"p","title":"友人と食事","start":T(4,19),"end":T(4,21),"allDay":False,"editable":True}]
BASE={'db.meta':{"schema":2,"migratedAt":1},'db.tasks':TASKS,'db.reports':REP,
 'db.calendar':{"fetchedAt":T(D,7),"from":T(1,0),"to":T(31,0),"events":EV,"error":""},
 'db.sync':{"url":"https://example.invalid/exec","token":"x","lastAt":T(D,7),"lastSig":"s","dirty":False,"error":""}}
M={**BASE,'db.records':{"2026-12-03":{"wake":{"time":"07:05","at":T(D,7,5)}}}}
E={**BASE,'db.records':{"2026-12-03":{"wake":{"time":"07:05","at":T(D,7,5)},"breakfast":{"time":"07:30","at":T(D,7,30)},"work_start":{"time":"09:00","at":T(D,9)},"lunch":{"time":"12:10","at":T(D,12,10)}}}}
def init(seed):
    s="localStorage.setItem('setup.done','1');"
    for k,v in seed.items(): s+=f"localStorage.setItem({json.dumps(k)},{json.dumps(json.dumps(v))});"
    return s
async def shot(b,name,w,h,hm,hash_,seed,action=None,full=False):
    ctx=await b.new_context(viewport={'width':w,'height':h},device_scale_factor=2,is_mobile=True,has_touch=True,locale='ja-JP',timezone_id='Asia/Tokyo')
    await ctx.grant_permissions(['notifications'])
    await ctx.route('https://**/*', lambda r: r.abort())
    await ctx.add_init_script(init(seed))
    page=await ctx.new_page()
    await page.clock.install(time=datetime.datetime(2026,12,D,hm[0],hm[1],tzinfo=JST))
    await page.goto(f'http://localhost:{PORT}/app/index.html?mode=standalone#{hash_}')
    await page.clock.run_for(1200); await page.wait_for_timeout(250)
    if action: await action(page); await page.clock.run_for(800); await page.wait_for_timeout(300)
    await page.screenshot(path=f'{OUT}/{name}.png',full_page=full)
    await ctx.close()
async def open_subs(p):
    for tid in ('a','c','e'):
        await p.click(f'#task-list .task-item[data-id="{tid}"] .sub-bar'); await p.clock.run_for(200)
async def open_subs_scroll(p):
    await open_subs(p); await p.evaluate("window.scrollTo(0, 600)")
async def add_form(p):
    await p.click('#task-list .task-group[data-priority="mid"] button:not(.prio-tag)'); await p.clock.run_for(300)
async def add_form_scroll(p):
    await add_form(p); await p.evaluate("document.getElementById('task-form').scrollIntoView({block:'start'})")
async def add_form_bottom(p):
    await add_form(p); await p.evaluate("document.getElementById('task-submit').scrollIntoView({block:'end'})")
async def edit_form(p):
    await p.click('#task-list .task-item[data-id="a"] .task-main'); await p.clock.run_for(300)
async def ring_select(p):
    box=await p.locator('#day-ring svg').bounding_box()
    # 14:30 の位置（0時が上・時計回り）
    import math
    ang=math.radians((14.5/24)*360-90); r=box['width']*0.41
    x=box['x']+box['width']/2+r*math.cos(ang); y=box['y']+box['height']/2+r*math.sin(ang)
    await p.mouse.move(x,y); await p.mouse.down(); await p.clock.run_for(700); await p.mouse.up()
async def ring_select_lunch(p):
    box=await p.locator('#day-ring svg').bounding_box()
    import math
    ang=math.radians((12.25/24)*360-90); r=box['width']*0.41
    x=box['x']+box['width']/2+r*math.cos(ang); y=box['y']+box['height']/2+r*math.sin(ang)
    await p.mouse.move(x,y); await p.mouse.down(); await p.clock.run_for(700); await p.mouse.up()
async def main():
    srv=subprocess.Popen([sys.executable,'-m','http.server',PORT,'--bind','127.0.0.1'],cwd=ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); time.sleep(1)
    async def more(p): await p.click('#records-more')
    jobs=[('home',393,852,(7,40),'home',M,None),('home_evening',393,852,(18,10),'home',E,None),('home_more',393,852,(7,40),'home',M,more),
     ('tasks',393,852,(9,30),'tasks',M,None),('tasks_subs',393,852,(9,30),'tasks',M,open_subs),('tasks_subs_scroll',393,852,(9,30),'tasks',M,open_subs_scroll),
     ('tasks_full',393,852,(9,30),'tasks',M,open_subs,True),
     ('task_add',393,852,(9,30),'tasks',M,add_form_scroll),('task_add_bottom',393,852,(9,30),'tasks',M,add_form_bottom),('task_add_full',393,852,(9,30),'tasks',M,add_form,True),
     ('task_edit',393,852,(9,30),'tasks',M,edit_form),('task_edit_full',393,852,(9,30),'tasks',M,edit_form,True),
     ('schedule',393,852,(9,30),'schedule',E,None),('schedule_full',393,852,(9,30),'schedule',E,None,True),('ring_sel',393,852,(9,30),'schedule',E,ring_select),('ring_sel_lunch',393,852,(9,30),'schedule',E,ring_select_lunch),
     ('timer',393,852,(18,10),'timer',E,None),('report',393,852,(21,0),'report',E,None),('summary',393,852,(21,0),'summary',E,None),('summary_full',393,852,(21,0),'summary',E,None,True),
     ('settings',393,852,(21,0),'settings',E,None),('settings_full',393,852,(21,0),'settings',E,None,True),('night_home',393,852,(23,30),'home',E,None),
     ('se_home',375,667,(7,40),'home',M,None),('se_tasks_subs',375,667,(9,30),'tasks',M,open_subs),('se_task_add',375,667,(9,30),'tasks',M,add_form_scroll),('se_schedule',375,667,(9,30),'schedule',E,None),('se_ring_sel',375,667,(9,30),'schedule',E,ring_select)]
    only=os.environ.get('ONLY')
    if only: jobs=[j for j in jobs if j[0] in only.split(',')]
    try:
        async with async_playwright() as pw:
            b=await pw.chromium.launch(executable_path='/usr/bin/google-chrome',args=['--no-sandbox'])
            for j in jobs:
                try: await shot(b,*j)
                except Exception as e: print('ERR',j[0],str(e)[:200])
            await b.close()
    finally: srv.terminate()
asyncio.run(main())
