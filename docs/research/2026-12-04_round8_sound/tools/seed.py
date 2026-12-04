"""R7 の案の見本を、今のアプリに CSS と JS を差し込んで撮る（リポジトリのファイルは変えない）。
使い方: python3 mock7.py <リポジトリの根> <出力先> [port]
"""
import asyncio, subprocess, sys, time, datetime, json, os, math
from playwright.async_api import async_playwright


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

