# 人間への依頼キュー

Claude Codeが自力で完了できない作業をここに追記する。追記したら作業を止め、該当タスクを `docs/roadmap.md` 側では未完了のままにしておく。ユーザーが対応したら、この表の状態を「完了」にする（削除はしない）。

| ID | 日付 | 依頼内容 | 関連タスク | 状態 |
| --- | --- | --- | --- | --- |
| H-001 | 2026-11-06 | iPhoneにntfyアプリ（無料・アカウント不要）を入れる。PCで `python3 scripts/ntfy_send.py init` を実行して `.env` を作り、そこに書かれた `NTFY_TOPIC` をntfyアプリで購読し、通知を許可する。トピック名はパスワード相当なので人に見せない | フェーズ0 タスク1 | 完了（iPhone側。2026-11-06）。PCの `.env` は未作成だが、`app/send.html` から送れるようにしたため必須ではなくなった |
| H-002 | 2026-11-06 | PWAをHTTPSで公開する場所を決めて公開する（iPhoneのホーム画面追加にはHTTPSが必要）。候補：GitHub Pages（無料。GitHubアカウントとリポジトリ作成が必要）でこのリポジトリを公開し、`…/app/index.html` を `.env` の `APP_URL` に書く。別の置き場所がよければ指定してほしい | フェーズ0 タスク1 | 完了（2026-11-07）。GitHub Pages（otamesi1.01）で公開。現在の公開URLは https://mmmasdmmm.github.io/kiinichi-manager/app/index.html |
| H-003 | 2026-11-06 | `docs/roadmap.md` フェーズ0の3タスクの「実機確認手順」をiPhoneで実施し、結果（特にタスク1の手順6「通知タップでどこが開いたか」、タスク3の遅延秒数）を教えてほしい | フェーズ0 タスク1〜3 | 完了（2026-11-07）。Web Push経由で3項目とも確認（D-011, D-013） |
| H-004 | 2026-11-06 | 【判断】通知はntfyアプリに届き、タップで開くURLはSafariで開く可能性が高い（iOSはURLをホーム画面のPWAに渡さない）。H-003でそうなった場合の方針を選んでほしい：(a) Safariで開いて会話する形を許容する (b) PWA自身のWeb Push（iOS 16.4以降、ホーム画面追加時のみ）を併用する＝CLAUDE.mdの技術構成変更とプッシュ送信用サーバーが必要 (c) 通知はntfyに任せて「呼びかけ」だけにし、会話はユーザーがホーム画面アイコンから開く運用に割り切る (d) Swiftでのネイティブ化を検討する。※2026-11-06の実機確認でSafariで開くことが確定（D-009）。Safariとホーム画面のPWAは保存領域が別なので、(a)ではPWA側のデータが見えない点に注意 | フェーズ0 タスク1・2 | 完了（2026-11-06）。追加費用なしで成立する見込みのため案(b)を採用（D-010） |
| H-005 | 2026-11-06 | 【判断】キャラクターの声素材の用意方針を決めてほしい（公式ボイスや似せた合成音声は禁止事項のため不可）。現在はPythonで作った合成チャイムで代用している | フェーズ0 タスク2 | 完了（2026-11-15）。権利関係で声素材は用意できないため、声の再生は見送る（D-023） |
| H-006 | 2026-11-06 | 【確認】通知サービスをntfyに仮決定した（D-008）。Pushoverは30日試用後に$4.99の買い切り課金が必要で、予約配信もないため。ntfyで確定してよいか、実機確認の結果と合わせて判断してほしい | フェーズ0 全体 | 完了（2026-11-07）。主経路はWeb Pushに変更し、ntfyは予備経路として確定（D-013） |
| H-007 | 2026-11-06 | リポジトリ otamesi1.0 を上げ直す。現状は全ファイルが直下に並び（`app/` などのフォルダがない）、隠しフォルダ `.git` の中身も上がっているため、`app/index.html` が開けない。手順：①GitHubで今のファイルをすべて削除 ②zipを「すべて展開」してから、展開したフォルダの中の `app`・`docs`・`data`・`scripts`・`tests` フォルダと `CLAUDE.md`・`NEEDS_HUMAN.md` をChromeかEdgeでドラッグ＆ドロップ（`.git` は入れない）③`https://mmmasdmmm.github.io/kiinichi-manager/app/index.html` が開くことを確認 | フェーズ0 タスク1 | 完了（2026-11-06）。新規リポジトリ otamesi1.01 に上げ直し。フォルダが `otamesi-upload/otamesi-upload/` と二重になっているが、そのURLで動作するためフェーズ0はこのまま進める |
| H-008 | 2026-11-06 | Cloudflareアカウント（無料）を作成してほしい。Web Pushの送信サーバー（Workers）を置くため。有料プラン（Workers Paid）には申し込まないこと。作成後、デプロイ方法（ダッシュボードに貼り付けるか、PCでwranglerを使うか）を相談したい | フェーズ0 Web Push検証 | 完了（2026-11-06）。デプロイはダッシュボードへの貼り付けで行う |
| H-009 | 2026-11-06 | `docs/cloudflare_setup.md` の手順0〜6でWorkerを設定する（合言葉の作成、Worker作成、`worker/worker.js` の貼り付け、KVバインディング `PUSH_KV`、シークレット `APP_TOKEN`、Cron `* * * * *`）。手順6の3つのURLの表示結果と、WorkerのURL（`…workers.dev`）を教えてほしい。合言葉はチャットに書かない | フェーズ0 Web Push検証 | 完了（2026-11-07）。Worker URL https://kiinichi-push.numwm.workers.dev 、3つのURLとも想定どおり。Cloudflare Accessは解除済み |
| H-010 | 2026-11-06 | GitHubのリポジトリ otamesi1.01 で `otamesi-upload/otamesi-upload/` フォルダを開き、新しいzipを展開した中身（`app`・`docs`・`tests`・`worker` フォルダなど）を「Upload files」でドラッグ＆ドロップして上書きコミットする。数分後、`…/app/index.html` に「Web Push」の欄が出ればOK | フェーズ0 Web Push検証 | 完了（2026-11-07）。ファイルは `otamesi-upload/otamesi-upload/otamesi-update-webpush/` に入ったため、公開URLは https://mmmasdmmm.github.io/kiinichi-manager/app/index.html に変更。ホーム画面のアイコンは新しいURLで追加し直す |
| H-011 | 2026-11-07 | 予約通知の遅れ対策。`docs/cloudflare_setup.md` の「3b. D1」の手順でD1データベースを作り、変数名 `DB` でWorkerにつなぎ、新しい `worker/worker.js` を貼り付け直してデプロイする。続けて GitHub の `otamesi-update-webpush/app/` に新しい `send.js` と `sw.js` を上書きアップロードし、roadmap.md の再検証手順で遅れた秒数を教えてほしい | フェーズ0 Web Push検証（予約） | 完了（2026-11-07）。予約の保存先D1、遅延約20秒（D-013） |
| H-012 | 2026-11-07 | 【相談】公開URLとアップロードの整理（フェーズ1の準備）。次のどちらかを選んでほしい：(a) Claudeに新しいリポジトリへのpush権限を付与する（この画面から追加できる）。Claudeが手元の履歴ごとリポジトリ直下に `app/` がある形で直接反映するので、以後アップロード作業は不要になる (b) 今のリポジトリを人間が整理する（`otamesi-update-webpush` の中身を直下に移すか、新しいリポジトリに上げ直す）。どちらの場合も、公開URLが変わるのでホーム画面のアイコン追加と通知の有効化をやり直す必要がある | フェーズ1 準備 | 完了（2026-11-07）。kiinichi-managerでGitHub Pages公開、iPhoneでホーム画面追加・通知有効化、送信ページの「今すぐ」「1分後」でホーム画面のアプリが開くことを確認 |
| H-013 | 2026-11-15 | 立ち絵を用意してほしい（急がない）。オリジナルの絵に限る（公式の立ち絵・それをなぞった絵は不可）。透過 WebP（または PNG）、縦横比 3:4、長辺 1,200px 以下、足元に余白なし。ファイル名を `portrait.webp`（または `portrait.png`）にしてチャットに添付すれば、Claude が `app/img/` に置いて反映する。コードの書き換えは不要（D-022 ④。手順は `docs/roadmap.md` の「立ち絵の差し替え手順」） | 見た目 v7 | 未対応（受け入れ準備は済み） |
| H-014 | 2026-11-15 | 送信サーバーを新しい版にする（タイマー終了の通知を予約・取り消しできるようにするため）。Cloudflare ダッシュボード →「Workers & Pages」→ `kiinichi-push` →「コードを編集」→ 左の `worker.js` の中身を全部消し、このリポジトリの `worker/worker.js`（https://github.com/mmmasdmmm/kiinichi-manager/blob/main/worker/worker.js の「Raw」表示をコピー）を丸ごと貼り付け →「デプロイ」。バインディング・シークレット・Cron は変えない（`docs/cloudflare_setup.md` の「7. コードを更新するとき」）。済むまでは、タイマー画面に「送信サーバーの更新が必要です」と出て、通知は届かない（タイマー自体は動く） | フェーズ1 タイマー画面（D-028） | 完了（2026-11-15）。デプロイされたコードに `/api/schedule` があることを確認 |
| H-015 | 2026-11-15 | 送信サーバーを新しい版にする（送れなかった通知のやり直し、送信結果の記録、購読切れの検知のため。D-033）。**アプリ側の変更が main に反映されたあとで行う。** Cloudflare ダッシュボード →「Workers & Pages」→ `kiinichi-push` →「コードを編集」→ 左の `worker.js` の中身を全部消し、このリポジトリの `worker/worker.js`（https://github.com/mmmasdmmm/kiinichi-manager/blob/main/worker/worker.js の「Raw」表示をコピー）を丸ごと貼り付け →「デプロイ」。バインディング（`PUSH_KV`・`DB`）・シークレット（`APP_TOKEN`）・Cron は変えない（`docs/cloudflare_setup.md` の「7. コードを更新するとき」）。確認：送信ページ（…/app/send.html）の「送信サーバーの状態を見る」がこれまでどおり出る。済むまでも、アプリはこれまでどおり動く（やり直しと購読切れの検知だけが効かない） | D-033 | 未対応 |
| H-016 | 2026-11-15 | 旧リポジトリ otamesi1.01（と otamesi1.0）の GitHub Pages の公開が残っていれば止める（急がない）。GitHub で旧リポジトリを開く →「Settings」→「Pages」→「Unpublish site」（または Source を None）。古い送信ページを誤って使うのを防ぎ（2026-11-15 に一度起きた）、同じ `mmmasdmmm.github.io` の下に古いアプリが残らないようにするため | D-033（コードレビュー） | 未対応 |
| H-017 | 2026-11-15 | 履歴の書き換え（D-036）の後片づけ。①GitHub でブランチ `claude/admiring-tesla-6fouis` を削除する（古い履歴を指したままのため。Claude の作業環境からは削除できなかった）：リポジトリの画面 → ブランチの一覧（「main」の横の「Branches」）→ `claude/admiring-tesla-6fouis` の右のごみ箱。②注釈つきタグ `history-rewrite-2026-11-15` を、最初から数えて16件目のコミットに付けて push する（PC から。コマンドはチャットで渡した。Claude の作業環境からはタグを push できなかった）。③別のチャットや PC にある古いコピーは使わず、取得し直す。④（任意）GitHub サポートに、どのブランチからもたどれなくなった古いコミットの削除を依頼する（依頼文の下書きはチャットで渡した） | D-036 | 未対応 |

## 記入例

```
| H-00X | YYYY-MM-DD | 何を・なぜ依頼するか（具体的な操作名まで） | roadmap.mdのどのタスクか | 未対応 / 完了 |
```

## よくある依頼パターン（参考）

- iPhone実機での通知許可・ホーム画面追加・実際のタップ確認
- Cloudflare・ntfy 等のアカウント作成、設定変更（バインディング・シークレット・Cron）、コードの貼り付け
- GitHubへのファイルのアップロード（上げ先フォルダはClaudeが明記する）
- Googleアカウントでの認証・スプレッドシートやカレンダーへのアクセス権限付与
- キャラクター素材（立ち絵・表情差分・音声）の用意、または調達方針の決定
- 課金が発生する外部サービスの契約可否判断
