# CLAUDE.md

このファイルは毎回自動で読み込まれる。常時ルールのみ記載する。詳細は `docs/` を参照せよ。

## プロジェクト概要

キィニチくん専属マネージャーアプリ。iPhoneのホーム画面に追加するPWA。ユーザーの生活全般（仕事・食事・入浴・歯磨き・睡眠など）を把握し、必要なタイミングでキャラクターが自発的に声を掛ける。単なるスケジュール管理アプリではない。

## 技術構成（決定事項・変更禁止）

| 役割 | 技術 |
| --- | --- |
| アプリ形式 | PWA（ホーム画面に追加して起動。App Store配信はしない） |
| 画面 | HTML / CSS / JavaScript |
| 通知 | PWAのWeb Push（主。送信はCloudflare Workers、予約はD1＋毎分のCron Trigger）＋ ntfy（予備）。経緯は `docs/decisions.md` D-008〜D-015 |
| ローカル保存 | localStorage / IndexedDB（主）＋ GAS経由でGoogleスプレッドシートに同期（従） |
| データ処理 | Google Apps Script（GAS） |
| 予定管理 | Googleカレンダー連携（GASから読み書き） |
| 送信サーバー | Cloudflare Workers（無料プラン）。購読情報・鍵はKV、通知予約はD1。コードは `worker/worker.js` |
| 会話の作り方 | ハイブリッド：定型の挨拶・催促はセリフ集（`data/dialogue_template.yaml`）、相談・提案の場面のみLLM |
| LLM呼び出し | 必ずサーバー経由。APIキーをクライアント（PWA）側に置かない |

この表を変更したい場合は、先に `docs/decisions.md` に理由を追記してから本ファイルを更新すること。無断で変更しない。

## キャラクター（キィニチくん）の振る舞い

関係性は「上司くらいの温度感」。以下を守る。

- 状況を把握したうえで指摘・催促をしてよい
- ユーザーが疲れているときは無理をさせない
- 過剰に褒めない。常に励まし続けない
- 最終判断はユーザーに委ねる（キャラクターが代わりに決定しない）
- 自発的に声を掛けてよいが、頻度は予定・状況に応じて抑える。無差別な通知連打は禁止

## 作業ルール

- 小さい単位で作り、都度コミットする。1コミット＝1つの検証可能な変更
- 各段階の後に、人間が実機で確認できる手順（URL、操作、期待される結果）を `docs/roadmap.md` の該当タスクに書き足す
- 仕様や会話内容に迷ったら、`docs/spec.md` と `docs/decisions.md` を先に確認する。それでも判断できない場合は作業を止め、`NEEDS_HUMAN.md` に追記してユーザーに判断を仰ぐ
- 新しい決定をしたら `docs/decisions.md` に理由とともに記録する
- GitHub（mmmasdmmm/kiinichi-manager）へはClaudeが直接pushする。force pushはしない（D-017）
- Cloudflareへの貼り付け・設定は人間が行う。依頼するときは、貼り付けるファイルと設定箇所を必ず書く（D-016）
- 利用者はホーム画面に追加したPWAだけを使う前提で作る。Safariで開いた画面とは保存データが別（D-009）
- アプリを閉じている間の声掛けは、アプリ内で判定せず通知予約で行う（D-015）

## 禁止事項

- 原神「キィニチ」の公式立ち絵・音声・ボイスの流用（似せた合成音声を含む）
- APIキー・認証情報をクライアント側コード、リポジトリ、ログに置くこと
- プロジェクトフォルダ外のファイルを変更すること
- 破壊的な操作（force push、履歴の書き換え、無断でのファイル削除）
- ユーザーの許可なく外部サービスに課金が発生する操作を行うこと

## 止まって人間に聞く場面

以下は人間でなければ完了できない。作業を止め、`NEEDS_HUMAN.md` に依頼内容を書くこと。

- iPhone実機での通知許可・ホーム画面追加・動作確認
- 外部サービス（Cloudflare・ntfy等）のアカウント作成、設定変更（バインディング・シークレット・Cron）、コードの貼り付けとデプロイ
- Google（スプレッドシート・カレンダー）の認証・権限設定
- キャラクター素材（立ち絵・音声）の用意
- 課金を伴う判断

## ドキュメント一覧

- `docs/spec.md` — 機能・会話設計の仕様
- `docs/decisions.md` — 決定事項と理由の記録
- `docs/roadmap.md` — フェーズ別タスクと完了条件
- `docs/cloudflare_setup.md` — Web Push送信サーバー（Cloudflare Workers）の設定手順
- `docs/ui_knowledge.md` — UI/UX の知識ベース（ルール ID 付き）。画面を作る・直す前に読む
- `docs/design.md` — デザインの決まりごと（トークン・原則・コントラスト表）
- `scripts/contrast_check.py` — 色の明暗差を計算する（トークンを変えたら実行）
- `worker/worker.js` — 送信サーバーのコード（ダッシュボードに貼り付けて使う）
- `app/` — PWA本体（`index.html` が本体、`send.html` は検証用の送信ページ）
- `tests/` — 自動テスト（`python3 -m unittest discover -s tests` と `node --test tests/worker.test.mjs tests/sw.test.mjs`）
- `data/dialogue_template.yaml` — セリフ集テンプレート（編集したら `python3 scripts/build_dialogue.py` で `app/data/dialogue.json` を作り直す）
- `NEEDS_HUMAN.md` — 人間への依頼キュー
