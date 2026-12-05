# 端末に保存するデータの形

決定は `docs/decisions.md` の D-043。コードの正本は `app/util.js` の `DB`（キーの一覧）と `MIGRATIONS`（形を変えるときの引き継ぎ）。
形を変えたら、このファイルと `SCHEMA`（版）を一緒に直す。

## 方針

- 保存先は端末の localStorage（ホーム画面のアプリの中だけ。Safari とは別。D-009）。読み書きは必ず `Store`（`app/util.js`）を通す。
- データのキーは `db.*`。`db.meta.schema` に形の版を持つ（今は 2）。アプリを開くたびに `migrateData()` が版を確かめ、古ければ引き継ぐ。
- 日付は `'YYYY-MM-DD'`。**1日の区切りは朝4時**（D-034。`todayKey()`）。時刻は `'HH:MM'`、時点は 1970 年からのミリ秒。
- 記録・日報は消さずに残す。完了したタスクだけ、完了日から7日で消す（D-031）。
- 量の見込み：記録は1日あたり約 0.5KB、日報は1件あたり約 1KB。10年分でも 5MB の上限に届かない。2MB を超えるようになったら保存先（IndexedDB）を見直す。

## データ（スプレッドシートに同期する対象。D-050 で送り始めた。送るだけ）

| キー | 形 | 説明 |
| --- | --- | --- |
| `db.tasks` | `[ { id, title, due, priority, subtasks, done, doneAt, createdAt, updatedAt, toReport } ]` | タスク。`priority` は `high`／`mid`／`low`／`null`（なし）。`subtasks` はミニタスク `[ { id, title, done, doneAt } ]`（1段だけ、10個まで。D-070）。どちらもない古いデータは「なし」「ミニタスクなし」として読む。`toReport` は完了したら日報に入れるか（D-059。ないものは false）。`due` は日付か `null`。`updatedAt` は最後に変えた時点（同期で「どちらが新しいか」を決める）。`estimate`（見込み時間の分。15・30・60・120・240 か null）・`plan`（やる日 `YYYY-MM-DD` か null＝期限の日。D-105）。`repeat`（くり返しの曜日 `[1, 3, 5]`。0＝日〜6＝土。なしは `[]`）・`routineId`（同じくり返しの印。最初の1件の id。D-123） |
| `db.reports` | `{ 日付: { mood, log, concern, memo, tasks, left, savedAt } }` | 日報。1日1件。`mood` は `good`／`normal`／`tired`／`null`。`log` 今日の記録・`concern` 気になったこと・`memo` 明日へのメモ（D-149。どれも任意）。`tasks` は完了して「日報に入れる」にしたタスクの名前の配列（本人が書いた文とは分ける）。`left` は前の版の「やり残したこと」（新しい欄に移さず、古い名前のまま残す。W-7）。版 2 までの `done` は `log` に、`tomorrow` は `memo` に移した（前の版でタスクを足した「・名前」の行は `log` に残ったまま） |
| `db.records` | `{ 日付: { 種類: 値 } }` | 毎日の記録。値はふつう `{ time, at }`（`time` は押した時刻、`at` はその時点）、休憩は `[ { time, at }, … ]`（押した回数だけ）、「今日はなし」は `{ skipped: true, at }`（D-046）。時刻を手で入れたものは `manual: true` が付き、`time`・`at` は入れた時刻（1項目につき1日1回。休憩は時刻の順に並べる。D-079）。種類は下の表 |
| `db.blocks` | `[ { id, date, start, end, kind, title, taskId, color, createdAt, updatedAt } ]` | 1日の輪に置いた時間（D-112）。`date` は暦日 `YYYY-MM-DD`、`start`・`end` は `HH:MM`（同じ日の中）、`kind` は `task`（タスクをやる時間。`taskId`）・`free`（自由時間）・`other`（そのほか。`color` は `c1`〜`c8`）。60日より前は消す。Google カレンダーには入れない。スプレッドシートの「輪に置いた時間」に控え |
| `db.timerLog` | `[ { id, taskId, name, start, end, minutes, how } ]` | タスクから始めたタイマーの記録（D-117）。`start`・`end` はミリ秒、`minutes` は実際に動いた分（決めた時間まで）、`how` は `done`（最後まで）か `stopped`（途中で止めた）。90日より前は消す。スプレッドシートの「タイマーの記録」に控え |
| `db.routine` | `{ weekday: { 項目: 'HH:MM' か null }, holiday: { … }, holidays: [曜日の番号], publicHolidays: true か false, updatedAt }` | 毎日の時刻（D-048）。項目は `wake`・`breakfast`・`work_start`・`lunch`・`work_end`・`dinner`・`bath`・`sleep`。曜日は 0＝日〜6＝土。`publicHolidays` は祝日も休日にするか（ないときはオン。D-094） |
| `db.routineOverrides` | `{ 'YYYY-MM-DD': { 項目: 'HH:MM' か null, 食事・入浴の項目_min: 分 } }` | 毎日の時刻をその日だけ変えたもの（D-060 ⑭, D-061）。null は「この日はなし」。`lunch_min: 60` のような「_min」は食事・入浴の長さ（5〜720分。D-129。なければ30分。スプレッドシートには送らない）。60日より前は消す。スプレッドシートには「毎日の時刻」のシートに今日以降の分を1日1行で送る |
| `db.timer` の `custom` | `[ { id, name, minutes } ]` | 利用者が作ったタイマー |
| `db.timer` の `builtin` | `{ 用途別の id: 分数 }` | 用途別のタイマー（`work`・`break`・`bath`・`brush`）のうち、利用者が時間を変えたものだけ（D-044）。ないものは初めの時間 |

### 記録の種類（`db.records` の「種類」）

| 種類 | 表示 | ホームに出す時間帯 |
| --- | --- | --- |
| `wake` | 起きた | 4〜11時 |
| `breakfast` | 朝食 | 5〜11時 |
| `work_start` | 仕事開始 | 7〜13時 |
| `lunch` | 昼食 | 11〜15時 |
| `break` | 休憩（1日に何度でも） | 10〜19時 |
| `work_end` | 仕事終わり | 16〜23時 |
| `dinner` | 夕食 | 17〜23時 |
| `bath` | 入浴 | 19〜翌4時 |
| `brush` | 歯磨き | 20〜翌4時 |
| `sleep` | 就寝 | 21〜翌4時 |

右の列はホームに出す時間帯（既定の毎日の時刻のとき。D-046）。実際は設定の「毎日の時刻」の前後で決まる（D-048）。コードの正本は `app/app.js` の `RECORD_KINDS`。

## この端末だけのもの（同期しない）

| キー | 説明 |
| --- | --- |
| `db.meta` | `{ schema, migratedAt }` 形の版 |
| `db.reportDraft` | 日報の書きかけ（D-033） |
| `db.evening` | 夕方の提案（D-073）をホームで出した日 `{ date }`。その日はもう出さない |
| `db.prefs` | 端末ごとの好み。`screenLines`（キィニチの一言を出すか。既定 true。D-047）、`voice`（声掛けの通知。既定 true。D-049）、`weekly`（週次コメント。既定 true。D-058）、`taskFolded`（タスクのたたんだ優先度 `['high', 'none', …]`。既定 []。D-070）、`tone`（キィニチの話し方 `client`＝依頼人版・`friend`＝友人版・`sweet`＝甘やかし版。既定 `client`。D-082）、`callModes`（毎日の時刻の項目ごとの声掛け `{ wake: 'on' / 'late' / 'off', … }`。ない項目は既定：食事は late・就寝は on・ほかは off。D-098）、`routineView`（予定の一覧での毎日の時刻の出し方 `all`・`compact`・`hidden`。既定 `compact`。表示だけで、毎日の時刻のデータは変えない。D-101）、`ringColors`（1日の輪の項目ごとの色 `{ sleep: 'c1', … }`。ないものははじめの色。D-111）、`sound`（効果音 `{ select, volume }`。`volume`＝音の大きさ 0〜100（0 は鳴らさない）、`select`＝選ぶときの音（帯・スイッチ・輪の目盛り）。既定 `{ select: true, volume: 60 }`。前の版の `{ on, volume: 'low' / 'mid' / 'high' }` は読み替える（on が false なら 0、小 35・中 60・大 90）。D-140・D-142） |
| `db.sync` | `{ url, token, lastAt, lastSig, dirty, error }` スプレッドシートへの控えの送り先・合言葉・最後に送った時点・まだ送っていない変更があるか（D-050） |
| `db.calendar` | `{ fetchedAt, from, to, events: [ { id, calendarId, title, start, end, allDay, editable } ], error }` Google カレンダーの予定の控え（D-053。読むだけ。同期しない）。`db.calendarError` は一度も取れていないときの理由 |
| `db.weekly` | `{ 週の初め（月曜）の日付: { text, at, firstSeen, reply } }` 週次コメント（D-058）。`reply` は利用者の返事 `{ text, at, edits }`（300字まで。`edits` が 1 になったら書き直せない。D-063。下の節）。`firstSeen` は初めて日報画面で見せた日（朝4時区切り）。その日だけ日報の上に出す（R5、CR-G05。ないものはまだ見せていない。R5 の参考実装 `round5_app.patch` を当ててから使われる）。スプレッドシートにはまだ送らない |
| `db.stats` | `{ days: { 日付: { notified, missed, skipped, unused } }, closedThrough, lineShown }` 内部の記録（D-060 ⑩, D-062）。利用者には見せない。詳しくは下の「R5 の利用者の決定で足すもの」 |
| `db.portrait` | `{ w, h, alpha, scale, x, y, ui, spots, at }` 写真から選んだ立ち絵の置き方（D-066、D-067）。`w`・`h` は保存した画像の大きさ（長い辺 1,200px まで）、`alpha` は透過があるか（あれば枠なし）、`scale` は 0.5〜3、`x`・`y` はホームの画面の幅・高さに対する %（−100〜100）、`ui` はホームの部品（セリフの面・次の予定・下のタブ）の地の透け具合 %（0〜90。0 は今までどおり。D-067）、`spots` は触る場所の印 `{ head: [ { x, y, r } ], hand: [ …2つまで ], … }`（部位は head・face・neck・hand・body・foot。`x`・`y` は画像の上の位置 0〜1、`r` は画像の幅に対する半径。手と足は2つまで、ほかは1つ。画像を選び直すと消す。D-083、D-084）。**画像そのものは IndexedDB**（データベース `kiinichi`、置き場所 `images`、キー `portrait`。背景のある絵は JPEG、透過の絵は PNG）。送信サーバー・スプレッドシートには送らない |
| `db.notify` | `{ キー: { at, body } }` 送信サーバーに予約した声掛け（D-049）。変わったものだけ送り直すための控え |
| `db.touch` | `{ mutedUntil, stoppedAt, muteLevel, lastAt, stopIndex }`（`stopIndex` は打ち切りで出した文の番号。黙っている間は開き直しても同じ文を出す。D-089） 触る段階の打ち切り（D-087）。黙る時間の終わり・打ち切りの時刻・続けて打ち切りになった回数・最後に触った時刻（ミリ秒）。アプリを閉じても覚える（D-088）。この端末だけ |
| `db.scenes` | ホームを開いたときの場面（D-083）。`first`（初回起動を決めた日。この仕組みより前から使っている人には初回の一言を出さない）、`since`（使い始めた日。節目の数え始め）、`shown`（場面のキーごとに出した日。翌日の再訪・疲れた日・レアは1日1回、節目は1回だけ）、`tasksSeen`（`{ date, done }` 前にホームを見たときの今日完了したタスクの数）。この端末だけ |
| `db.timer` の `running`・`done`・`cancelPending` | 動いているタイマー、終わったタイマー、届いていない取り消し（D-028, D-033） |
| `schedule.view` | 予定画面の表示（リスト／月） |
| `setup.done` | 初回の設定が済んだ印 |
| `phase0.appToken` | 送信サーバーの合言葉（D-014）。名前は検証のときのまま（変えると入れ直しになる危険があるため） |
| `workerUrl.v2` | 送信サーバーの URL を自分で変えたときだけ（D-035） |

## R5 の利用者の決定で足すもの（2026-11-18。D-060 ⑩⑪⑭。実装しながら上の表に移す）

迷う点は `NEEDS_HUMAN.md` の H-022 で利用者に確かめる。答えが出るまでは、ここに書いた「仮の答え」で作る。

### `db.routineOverrides`（D-060 ⑭。同期の対象。**実装済み**：上の表に移した）

```
{ 'YYYY-MM-DD': { wake: '08:30', breakfast: null } }
```

- 毎日の時刻を**その日だけ**変えたもの。日付は朝4時区切り（D-034）。項目は `db.routine` と同じ8つ
- 値が `'HH:MM'` ならその日だけその時刻、`null` なら「この日はなし」、項目が無ければ平日・休日の時刻のまま
- `Routine.timesFor(日)` がこれを先に見る。だから、ホームの記録ボタンの時間帯・声掛けの予約（D-049）・予定のリスト・次の予定（NEXT）・起きたときの一言は、すべて上書きを優先する（月表示は生活の時刻を出さないので関係しない）
- 60日より前の日付は、開いたときに消す
- スプレッドシートへは「毎日の時刻」のシートに、今日以降の上書きを1日1行で足して送る（仮の答え。H-022 ⑤）

### `db.weekly` の `reply`（D-060 ⑪。この端末だけ。**実装済み**：上の表に足した。D-063）

```
{ '2026-11-09': { text, at, firstSeen, reply: { text: '…', at, edits: 0 } } }
```

- 先週のひとことへの利用者の返事。300字まで。書いたあと1回だけ書き直せる（`edits` が 1 になったら直せない）
- 次の週のコメントを作るとき（`/api/weekly`）に、前の週のひとことと返事を `previous: { comment, reply }`（ひとことは600字、返事は300字で切る）として一緒に送る。返事が無い週は送らない。送信サーバーはそれを Claude への指示に「先週のひとことへの返事」として入れる（言い回しの好み・不満を反映するため）。作り直し（再生成）はしない
- 返事を送った直後は、定型のセリフ（`weekly_reply.*`。LLM は使わない）で短く受け答えする

### `db.stats`（D-060 ⑩。この端末だけ。利用者には見せない。**実装済み**：上の表に移した。D-062）

```
{
  days: {
    'YYYY-MM-DD': {
      notified: { meal: 2, break: 1, night: 1, sleep: 1, event: 0 },  // 声掛けの通知の数（種類ごと）
      missed:   { lunch: 1, bath: 1 },                                 // 予定の時刻があったのに記録が無かった
      skipped:  { breakfast: 1 },                                      // 「今日はなし」にした
      unused: true                                                     // その日、記録が1つも無い（アプリを使わなかった日）
    }
  },
  closedThrough: 'YYYY-MM-DD',   // missed・skipped を数え終えた最後の日
  lineShown: { 'pattern_check.lunch_missed': 'YYYY-MM-DD' }  // ホームのセリフを最後に出した日
}
```

- **notified**：声掛けの予約（`db.notify`）のうち、取り消されないまま予約の時刻を過ぎたものを「送った」とみなして、その日（キーの日付）に数える。種類はキーの最初の `:` より前（`meal`・`break`・`night`・`sleep`・`event`）。タイマーの通知は利用者が自分で始めたものなので数えない。送信サーバーで実際に届いたかまでは見ない（仮の答え。H-022 ⑥）
- **missed・skipped**：その日が終わってから（朝4時を過ぎて、次に開いたとき）数える。対象は毎日の時刻に予定のある記録（起きた・朝食・仕事開始・昼食・仕事終わり・夕食・入浴・歯磨き・就寝。休憩は数えない）。予定の時刻は、その日の上書きと、数えるときの平日・休日の時刻から決める
- **unused**：その日に記録が1つも無ければ、missed は数えず `unused: true` だけを残す（使わなかった日を「全部忘れた日」にしない。仮の答え。H-022 ①）
- **使い道1・週次コメント**：`weekSummary` に、その週の合計を数だけで足す（例「声掛けの通知：食事3回、休憩2回」「記録が無かった分：昼食2日」「使わなかった日：1日」）。日報の中身と同じく送信サーバーを通して Claude に送る（D-058）
- **使い道2・ホームのセリフ**：条件に当てはまったら、ホームを開いたときの時間帯の一言（`idle_greeting`）の代わりに、その条件のセリフを出す。最初の条件は「同じ食事の記録なしが3日続いた」（`pattern_check.<朝食|昼食|夕食>_missed`）。同じセリフは1日1回まで（`lineShown`）。文面は仮案（H-022 ③）
- 400日より前の日付は消す
- スプレッドシートには送らない（仮の答え。H-022 ②）

## これから足すもの（決まったら上の表に移す）

- 同期のための印：タスクを消したことを伝える印（`deletedAt`）、最後に同期した時点。スプレッドシート同期を作るときに決める。

## 版の履歴

| 版 | 内容 |
| --- | --- |
| 1 | フェーズ1の仮の保存先（`tasks.v1`・`reports.v1`・`reports.draft`・`timer.v1`・`records.today`） |
| 2 | キーを `db.*` に移す。記録を当日分だけから日付ごとの履歴にする。タスクに `updatedAt` を足す（D-043。版 phase2-v1） |
| 3 | 日報の欄の改定（D-149。版 phase3-v47）：`done` → `log`、`tomorrow` → `memo`（日報と書きかけ）。`left` はそのまま |
