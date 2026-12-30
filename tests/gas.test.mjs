// スプレッドシートへの控え（gas/Code.gs）の検証。GAS の道具（SpreadsheetApp など）を偽物にして、Node で実行する。
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

function makeSheet(name) {
  let cells = [];
  return {
    name, cells: () => cells,
    getLastRow: () => cells.length,
    clearContents() { cells = []; },
    getRange(row, col, nrows, ncols) {
      return {
        setNumberFormat() { return this; },
        setValues(values) {
          assert.equal(values.length, nrows);
          values.forEach((v, i) => { assert.equal(v.length, ncols); cells[row - 1 + i] = v.slice(); });
          return this;
        },
        getValues() { return cells.slice(row - 1, row - 1 + nrows).map((r) => r.slice(col - 1, col - 1 + ncols)); },
      };
    },
  };
}
function loadGas(token = 'sync-secret') {
  const sheets = {};
  const ss = { getSheetByName: (n) => sheets[n] || null, insertSheet: (n) => (sheets[n] = makeSheet(n)) };
  const ctx = {
    SpreadsheetApp: { getActiveSpreadsheet: () => ss },
    PropertiesService: { getScriptProperties: () => ({ getProperty: (k) => (k === 'SYNC_TOKEN' ? token : null) }) },
    LockService: { getScriptLock: () => ({ waitLock() {}, releaseLock() {} }) },
    ContentService: { MimeType: { JSON: 'json' }, createTextOutput: (s) => ({ text: s, setMimeType() { return this; } }) },
  };
  vm.runInNewContext(readFileSync(new URL('../gas/Code.gs', import.meta.url), 'utf8'), ctx);
  const post = (body) => JSON.parse(ctx.doPost({ postData: { contents: JSON.stringify(body) } }).text);
  const rows = (n) => sheets[n].cells().slice(1);
  return { ctx, post, rows, sheets };
}
const base = (over = {}) => ({ token: 'sync-secret', sentAt: '2026-11-17 10:00', app: 'phase2-v7', records: {}, reports: [], tasks: [], ...over });

test('合言葉が違う・形式が違うときは書き込まない', () => {
  const g = loadGas();
  assert.match(g.post(base({ token: 'wrong' })).error, /合言葉/);
  assert.deepEqual(g.sheets, {});
  assert.match(JSON.parse(g.ctx.doPost({ postData: { contents: '{' } }).text).error, /形式/);
  assert.match(loadGas(null).post(base()).error, /SYNC_TOKEN/);
});

test('記録：届いた日付の行だけ入れ替え、ほかの日付は残す（端末を入れ直しても消えない）', () => {
  const g = loadGas();
  const r = (kind, time, n = 1) => ({ kind, label: kind, time, n, state: '記録', at: '2026-11-09 ' + time });
  assert.equal(g.post(base({ records: { '2026-11-09': [r('wake', '07:10')], '2026-11-10': [r('wake', '07:00'), r('break', '15:00', 1), r('break', '16:00', 2)] } })).ok, true);
  assert.equal(g.rows('記録').length, 4);
  g.post(base({ records: { '2026-11-10': [r('wake', '07:00')] } })); // 10日の休憩を取り消した。9日は届いていない
  assert.deepEqual(JSON.parse(JSON.stringify(g.rows('記録').map((x) => [x[0], x[1], x[3]]))), [['2026-11-09', 'wake', '07:10'], ['2026-11-10', 'wake', '07:00']]);
  assert.deepEqual(JSON.parse(JSON.stringify(g.sheets['記録'].cells()[0])), ['日付', '種類', '名前', '時刻', '回目', '状態', '記録した日時']);
});

test('日報は日付ごとに上書き、タスクは id ごとに上書きして消えたものに日時を付ける', () => {
  const g = loadGas();
  const t = (id, title, state = '未完了') => ({ id, title, due: '', state, doneAt: '', createdAt: '', updatedAt: '' });
  g.post(base({ reports: [{ date: '2026-11-09', mood: '元気', done: 'a', left: '', tomorrow: '', savedAt: '' }], tasks: [t('a', '洗濯'), t('b', '買い物')] }));
  g.post(base({ sentAt: '2026-11-18 09:00', reports: [{ date: '2026-11-10', mood: '疲れた', done: 'b', left: '', tomorrow: '', savedAt: '' }], tasks: [t('a', '洗濯', '完了')] }));
  assert.deepEqual(JSON.parse(JSON.stringify(g.rows('日報').map((x) => [x[0], x[1]]))), [['2026-11-09', '元気'], ['2026-11-10', '疲れた']]);
  assert.deepEqual(JSON.parse(JSON.stringify(g.rows('タスク').map((x) => [x[0], x[3], x[7]]))), [['a', '完了', ''], ['b', '未完了', '2026-11-18 09:00']]);
  g.post(base({ sentAt: '2026-11-19 09:00', tasks: [t('a', '洗濯', '完了')] })); // 消えた日時は最初のまま
  assert.equal(g.rows('タスク')[1][7], '2026-11-18 09:00');
});

test('日報の欄（D-149）：列の位置はそのままで名前を変え、気になったこと・完了したタスクを最後に足す。古いアプリの done・tomorrow も書ける', () => {
  const g = loadGas();
  g.post(base({ reports: [{ date: '2026-12-07', mood: '元気', log: '集計', concern: '研修', memo: '構成', tasks: '週次集計、案内文', left: '', done: '集計', tomorrow: '構成', savedAt: 's' }] }));
  g.post(base({ reports: [{ date: '2026-12-06', mood: 'ふつう', done: '前の版', left: '請求書', tomorrow: '確認', savedAt: 't' }] }));
  assert.deepEqual(JSON.parse(JSON.stringify(g.sheets['日報'].cells()[0])), ['日付', '調子', 'できごと', 'やり残したこと（旧）', '明日へのメモ', '保存した日時', '気になったこと（旧）', '完了したタスク', '知っておいてほしいこと', '気分']);
  assert.deepEqual(JSON.parse(JSON.stringify(g.rows('日報'))), [
    ['2026-12-06', 'ふつう', '前の版', '請求書', '確認', 't', '', '', '', ''],
    ['2026-12-07', '元気', '集計', '', '構成', 's', '研修', '週次集計、案内文', '', ''],
  ]);
  // 知っておいてほしいこと（D-240）：最後の列に入れ、「気になったこと（旧）」には前に書いた分だけを入れる
  g.post(base({ reports: [{ date: '2026-12-08', mood: '元気', log: 'a', concern: '当番の週', know: '当番の週', concernOld: '', memo: '', tasks: '', savedAt: 'u' }] }));
  assert.deepEqual(JSON.parse(JSON.stringify(g.rows('日報')[2])), ['2026-12-08', '元気', 'a', '', '', 'u', '', '', '当番の週', '']);
  // 気分（D-259）：最後の列。送ってこない前のアプリからも書ける
  g.post(base({ reports: [{ date: '2026-12-09', mood: 'ふつう', feel: '少し緊張した', log: 'b', memo: '', savedAt: 'v' }] }));
  assert.deepEqual(JSON.parse(JSON.stringify(g.rows('日報')[3])), ['2026-12-09', 'ふつう', 'b', '', '', 'v', '', '', '', '少し緊張した']);
});

test('タスクの優先度は最後の列、ミニタスクは別のシートに書き直す（D-070）', () => {
  const g = loadGas();
  const t = { id: 'a', title: '旅行', due: '', state: '未完了', doneAt: '', createdAt: '', updatedAt: '', priority: '高' };
  const sub = (id, title, state = '未完了') => ({ parentId: 'a', parentTitle: '旅行', id, title, state, doneAt: '' });
  g.post(base({ tasks: [t], subtasks: [sub('s1', '宿', '済み'), sub('s2', '切符')] }));
  assert.equal(g.sheets['タスク'].cells()[0][8], '優先度');
  assert.equal(g.rows('タスク')[0][8], '高');
  assert.deepEqual(JSON.parse(JSON.stringify(g.sheets['ミニタスク'].cells()[0])), ['親のid', '親のやること', 'id', '名前', '状態', '済みにした日時']);
  assert.deepEqual(JSON.parse(JSON.stringify(g.rows('ミニタスク').map((x) => [x[0], x[3], x[4]]))), [['a', '宿', '済み'], ['a', '切符', '未完了']]);
  g.post(base({ tasks: [t], subtasks: [sub('s2', '切符')] })); // 消したミニタスクは残さない
  assert.deepEqual(JSON.parse(JSON.stringify(g.rows('ミニタスク').map((x) => x[2]))), ['s2']);
  g.post(base({ tasks: [t] })); // 古いアプリ（ミニタスクを送らない）からは書き換えない
  assert.equal(g.rows('ミニタスク').length, 1);
});

test('毎日の時刻・タイマー・同期の控えは書き直す', () => {
  const g = loadGas();
  g.post(base({ routine: [['平日', '07:00', '07:30', '09:00', '12:00', '18:30', '19:30', '22:30', '23:30']], timers: [['作業', 50, '用途別（初めは25分）']] }));
  assert.equal(g.rows('毎日の時刻')[0][1], '07:00');
  assert.deepEqual(JSON.parse(JSON.stringify(g.rows('タイマー'))), [['作業', '50', '用途別（初めは25分）']]);
  assert.deepEqual(JSON.parse(JSON.stringify(g.rows('同期'))), [['最後に受け取った日時', '2026-11-17 10:00'], ['アプリの版', 'phase2-v7']]);
});

test('予定（D-165 ④）：id ごとに上書きし、端末から消えたものは行を残して日時を付ける。始まりの順に並べる', () => {
  const g = loadGas();
  const e = (id, title, date, start, extra = {}) => ({ id, title, allDay: '', date, start, endDate: date, end: start ? '11:00' : '', memo: '', repeat: '', createdAt: 'c', updatedAt: 'u', ...extra });
  g.post(base({ events: [e('b', '英会話', '2026-12-16', '19:00', { repeat: '毎週 月・水' }), e('a', '歯医者', '2026-12-15', '10:00', { memo: '保険証' })] }));
  assert.deepEqual(JSON.parse(JSON.stringify(g.sheets['予定'].cells()[0])),
    ['id', '名前', '終日', '始まりの日', '始まり', '終わりの日', '終わり', 'メモ', 'くり返し', '作った日時', '最後に変えた日時', '端末から消えた日時']);
  assert.deepEqual(JSON.parse(JSON.stringify(g.rows('予定').map((x) => [x[0], x[3], x[4], x[7], x[8], x[11]]))),
    [['a', '2026-12-15', '10:00', '保険証', '', ''], ['b', '2026-12-16', '19:00', '', '毎週 月・水', '']]);
  // 歯医者を消した・旅行（終日）を足した
  g.post(base({ sentAt: '2026-12-18 09:00', events: [e('b', '英会話', '2026-12-16', '19:00'), e('c', '旅行', '2026-12-14', '', { allDay: '終日', endDate: '2026-12-15' })] }));
  assert.deepEqual(JSON.parse(JSON.stringify(g.rows('予定').map((x) => [x[0], x[2], x[5], x[11]]))),
    [['c', '終日', '2026-12-15', ''], ['a', '', '2026-12-15', '2026-12-18 09:00'], ['b', '', '2026-12-16', '']]);
  g.post(base({ sentAt: '2026-12-19 09:00', events: [e('b', '英会話', '2026-12-16', '19:00')] })); // 消えた日時は最初のまま
  assert.equal(g.rows('予定').find((x) => x[0] === 'a')[11], '2026-12-18 09:00');
  g.post(base({ sentAt: '2026-12-20 09:00', events: [e('a', '歯医者', '2026-12-15', '10:00'), e('b', '英会話', '2026-12-16', '19:00')] })); // 取り消して戻った
  assert.equal(g.rows('予定').find((x) => x[0] === 'a')[11], '');
  g.post(base({})); // 古いアプリ（予定を送らない）からは書き換えない
  assert.equal(g.rows('予定').length, 3);
});

test('Google カレンダーは使わない（D-164）：古いアプリの読み書きの頼みには断りを返し、シートにも書かない', () => {
  const g = loadGas();
  for (const action of ['events', 'add', 'update', 'remove']) assert.match(g.post({ token: 'sync-secret', action, title: 'x', start: 1, end: 2 }).error, /D-164/);
  assert.deepEqual(g.sheets, {});
  assert.match(g.post({ token: 'wrong', action: 'events' }).error, /合言葉/);
  assert.equal(/CalendarApp|CALENDAR_IDS/.test(readFileSync(new URL('../gas/Code.gs', import.meta.url), 'utf8')), false);
});

test('タスクの見込み時間（分）とやる日は、優先度の後ろの列（D-105）。古いアプリからの行は空', () => {
  const g = loadGas();
  const t = (id, extra = {}) => ({ id, title: 'x', due: '', state: '未完了', doneAt: '', createdAt: '', updatedAt: '', priority: 'なし', ...extra });
  g.post(base({ tasks: [t('a', { estimate: 60, plan: '2026-12-01' }), t('b')] }));
  assert.deepEqual(JSON.parse(JSON.stringify(g.sheets['タスク'].cells()[0].slice(8))), ['優先度', '見込み（分）', 'やる日', 'くり返し']);
  assert.deepEqual(JSON.parse(JSON.stringify(g.rows('タスク').map((x) => [x[0], x[9], x[10]]))), [['a', '60', '2026-12-01'], ['b', '', '']]);
});

test('1日の輪に置いた時間は「輪に置いた時間」のシートに書き直す（D-112）', () => {
  const g = loadGas();
  g.post(base({ blocks: [['2026-11-30', '14:00', '15:30', 'タスク', '資料', 'a'], ['2026-11-30', '16:00', '17:00', '自由時間', '自由時間', '']] }));
  assert.deepEqual(JSON.parse(JSON.stringify(g.sheets['輪に置いた時間'].cells()[0])), ['日付', '始まり', '終わり', '種類', '名前', 'タスクのid']);
  assert.equal(g.rows('輪に置いた時間').length, 2);
  g.post(base({})); // 送らないときは書き換えない
  assert.equal(g.rows('輪に置いた時間').length, 2);
});

test('タスクから始めたタイマーの記録は「タイマーの記録」のシートに書き直す（D-117）', () => {
  const g = loadGas();
  g.post(base({ timerLog: [['2026-11-30', '14:00', '14:25', 25, '最後まで', 'a', '資料']] }));
  assert.deepEqual(JSON.parse(JSON.stringify(g.sheets['タイマーの記録'].cells()[0])), ['日付', '始めた時刻', '終えた時刻', '分', '終わり方', 'タスクのid', 'タスク']);
  assert.deepEqual(JSON.parse(JSON.stringify(g.rows('タイマーの記録'))), [['2026-11-30', '14:00', '14:25', '25', '最後まで', 'a', '資料']]);
  g.post(base({}));
  assert.equal(g.rows('タイマーの記録').length, 1);
});

test('タスクのくり返しの曜日は、やる日の後ろの列（D-123）', () => {
  const g = loadGas();
  g.post(base({ tasks: [{ id: 'a', title: '洗濯', due: '', state: '未完了', doneAt: '', createdAt: '', updatedAt: '', priority: 'なし', repeat: '月・水・金' }] }));
  assert.equal(g.rows('タスク')[0][11], '月・水・金');
});
