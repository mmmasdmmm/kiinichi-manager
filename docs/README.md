# ファイルの案内（目次）

このリポジトリのファイルと、**いつ読むか**の一覧。ファイルを追加・移動したらこの表も直す（`tests/test_docs_index.py` が、載っていないファイルを見つける）。

## 作業の種類ごとに、最初に読むもの

| やること | 読む順 |
| --- | --- |
| 何をするにも | `CLAUDE.md` → この目次 → `docs/roadmap.md`（今のタスク）→ `NEEDS_HUMAN.md`（人間待ちの作業） |
| 別のチャットから引き継ぐ | `docs/handoff.md`（現在地・進め方の約束・作業環境のくせ。末尾に新しいチャットに貼り付ける文）→ 上の「何をするにも」 |
| 機能・会話を作る | `docs/spec.md` → `docs/decisions.md` → `docs/data_schema.md`（保存の形）→ `data/dialogue_template.yaml` |
| 画面の見た目を作る・直す | `docs/visual_rules.md`（CR-*）→ `docs/ui_knowledge.md`（V1〜M3）→ `docs/design.md`（トークン・コントラスト表）→ `app/style.css` の `:root` |
| キャラクターらしさを判断する | `docs/research/2026-11-08_round3_visual/kinich_design_research_for_ai.md`（事実と権利の範囲） |
| 見た目の不満に対応する | `docs/feedback/README.md`（原文）→ `docs/research/2026-11-08_round3_visual/first_impression_response_flow_for_ai.md`（手順） |
| 通知・送信サーバー | `docs/cloudflare_setup.md` → `worker/worker_v2.js` → `app/sw.js` |
| スプレッドシートへの控え | `docs/gas_setup.md` → `gas/Code.gs` → `app/sync.js` |
| 決まったことを確かめる | `docs/decisions.md`（D-001〜。上書きせず追記） |
| 複数人で使う・友人に配る | `docs/research/2026-12-18_multi_user/README.md`（今の作りの問題点・設計案・推奨・確認事項 F-1〜F-10）→ `docs/decisions.md` の D-171〜D-173 → `worker/worker_v2.js`（新しい送信サーバー）→ `docs/cloudflare_setup.md` の「送信サーバー v2」→ `app/settings.js`（アプリ側。D-174）→ `app/notify.js` → `app/sw.js` |

## ルート

| パス | 内容 |
| --- | --- |
| `CLAUDE.md` | 常時ルール（技術構成・禁止事項・人間に聞く場面） |
| `NEEDS_HUMAN.md` | 人間への依頼キュー（H-001〜） |
| `.env.example` | PC から ntfy に送るときの設定例（`.env` はコミットしない） |
| `.gitignore` | コミットしないファイル |
| `requirements-dev.txt` | 自動テストに必要な道具（`pip install -r requirements-dev.txt`） |
| `.github/workflows/test.yml` | push のたびに自動テストを両方とも走らせる設定（GitHub Actions。D-033） |

## docs/ — 仕様・決定・手順

| パス | 内容 | いつ読むか |
| --- | --- | --- |
| `docs/README.md` | この目次 | 最初に |
| `docs/spec.md` | 機能と会話設計の仕様 | 機能を作る前 |
| `docs/decisions.md` | 決定事項と理由（D-001〜） | 判断に迷ったとき、決定を変える前 |
| `docs/weekly_summary_design.md` | 週次サマリー画面・予定管理機能の設計（利用者の構想、今の実装でできること、足りないデータ、判断の決まり、決めること A〜G と仮の答え、段階的な実装計画） | 週次サマリー・予定の問題検出・調整案を作るとき |
| `docs/data_schema.md` | 端末に保存するデータの形（キー・項目・版の履歴。D-043） | 保存するデータを足す・変える前 |
| `docs/handoff.md` | 引き継ぎ資料（ほかのファイルにない、現在地・利用者との進め方・作業環境のくせだけ。貼り付ける文つき） | 別のチャットで作業を始めるとき、作業を終えるとき（内容を最新にする） |
| `docs/roadmap.md` | フェーズ別タスク、完了条件、実機確認手順、申し送り | 作業の始めと終わり |
| `docs/visual_rules.md` | 見た目の決まり CR-*（色・形・線・文字・地・気配・動き） | 画面を作る・直す前 |
| `docs/ui_knowledge.md` | UI/UX の知識ベース（ルール ID V1〜M3。原文のまま） | 画面を作る・直す前 |
| `docs/design.md` | 画面の原則、キャラクターの声とシステムの声、トークン表、コントラスト表 | トークンを変えるとき |
| `docs/cloudflare_setup.md` | 送信サーバー（Cloudflare Workers）の設定手順 | 送信サーバーを変えるとき |
| `docs/gas_setup.md` | スプレッドシートへの控え（Google Apps Script）の設定手順（D-050） | 控えの仕組みを変えるとき、利用者に設定を頼むとき |
| `docs/feedback/README.md` | 利用者の感想の原文（1 件 1 行） | 見た目・使い心地の対応をするとき |
| `docs/research/2026-12-30_ui_layout_review/` | 画面の配置の見直し（R10。D-264〜D-268。phase3-v95）：`README.md`（気になった所と採用した案A〜D・設定の入口と中身・見た目の方向・作ったときに決めた細かいこと） | 予定の「1日」・週次サマリーの来週の予定・設定の入口・ホームの右上の印を直すとき |
| `docs/research/2026-11-08_home_review/` | ホーム改訂（D-019）の元資料：`01_knowledge_map.md`（知識領域マップ）、`03_home_instructions.md`（指示書）。知識ベース本体は `docs/ui_knowledge.md` | D-019 の経緯を確かめるとき |
| `docs/research/2026-12-15_local_schedule/` | Google カレンダーをやめて予定をアプリの中で管理する（D-164〜D-167。phase3-v54）：`README.md`（利用者の答え・画面で変わったところ・撮り方）、`compare_i15.jpg`・`compare_se.jpg`（改善前と改善後の比べ画像。半分の大きさの JPEG） | 予定の画面・くり返し・メモを直すとき |
| `docs/research/2026-12-15_routine_panel_ui/` | 設定の「毎日の時刻」を見やすくする（案A。D-157）：`README.md`（v49 の気になる所・案A の中身・作り方のメモ）、`request_for_dev_chat.md`（依頼文）、`routine_mock.html`（見本を描いた静的な画面）、`routine_mock_i15.jpg`・`routine_mock_se.jpg`（今・案A・案A のシート・案C の見本）、`impl_15.jpg`・`impl_se.jpg`（作った画面：v49・一覧・下から出る画面・休日） | 毎日の時刻の設定の画面を直すとき |
| `docs/research/2026-12-15_schedule_ui/` | 予定の画面（足す・直す・一覧・くり返しを直す）を見やすくする（D-168。phase3-v55）：`README.md`（今の気になる所・案・作り方のメモ・見本と違えた所）、`schedule_mock_i15.jpg`・`schedule_mock_se.jpg`（見本）、`schedule_mock.html`（見本を描いた静的な画面）、`compare_i16.jpg`・`compare_se.jpg`（今と新しい画面の比べ画像） |
| `docs/research/2026-12-23_month_view/` | 月の予定を見やすくし色を付ける・日付と時刻の欄のはみ出し（D-202・D-203。phase3-v69）：`README.md`（気になる点と答え・見本から外したもの・作るときに決めたこと）、`v69_month_*.jpg`・`v69_form_*.jpg`・`v69_day_*.jpg`（今と新しい画面の比べ画像） | 月の予定・予定の色を直す前に |
| `docs/research/2026-12-24_month_visual/` | 月の予定の見た目を「1日」とそろえる・長いメモをその場で開く・タスクの完了と「編集 ›」・「タスク」の札と完了の四角（D-204〜D-211。phase3-v70・v72）：`README.md`（共通の要素と画面ごとの要素・変えた所と理由）、`v70_*.jpg`（v69 の月・v70 の月・v70 の1日を並べた比べ画像。`v70_memo_*.jpg` は長いメモ、`v72_*.jpg` はタスクの完了・「編集 ›」・札と四角、`v72_idea_*.jpg` は決める前の試しの絵） | 月の予定の見た目を直す前に |
| `docs/research/2026-12-24_timer_pomodoro/` | タイマーの作り直しとポモドーロ（D-206〜D-208。phase3-v71）：`README.md`（調べたこと・先行事例と項目を減らした経緯・画面の組み立て・見た目の方針・確かめたこと）、`compare_*.jpg`（v70 と v71）、`v71_*.jpg`（ポモドーロの各場面。iPhone 15 と SE）、`v73_weekly_*.jpg`（週報に使用回数を含めるか聞く面と設定。D-212） |
| `docs/research/2026-12-24_call_settings/` | 声掛けの通知の設定を「声掛けの量」に（D-213。phase3-v73）：`README.md`（前の画面の困りごと・ほかのサービスの調べ・案と決まったこと）、`ideas.jpg`（今と案A〜C）、`v73_calls_*.jpg`（iPhone 15 と SE）。声掛けの設定を直すときに読む |
| `docs/research/2026-12-25_tasks_timer_report/` | 完了したタスクを予定に残す・タイマーから今日のタスクを選ぶ・日報の「今日」の重なり（D-215〜D-218。phase3-v75）：`README.md`（困りごと・案と決まったこと）、`ideas_*.jpg`（比べた案）、`v75_*.jpg`（iPhone 15 と SE） |
| `docs/research/2026-12-25_faces/` | 表情差分のしくみ（D-219・D-220。phase3-v77）：`README.md`（表情と出す場面の表・資料から変えた所・まだ決めていないこと）、`v76_*.jpg`〜`v78_*.jpg`（iPhone 15 と SE。人形は撮影用の見本）、`line_face.md`・`pair.jpg`（表情をセリフに合わせる提案。食い違いの数・ほかの道具のやり方・案・割り当ての下書き）。表情の条件を直すときに読む |
| `docs/research/2026-12-26_first_run/` | 通常版の初回の画面を作るための資料（まだ何も決まっていない。H-081）：`README.md`（おためし版の案内の考え方・利用者の修正依頼とねらい・選ばなかった案・通常版の今の初回と気になる所・決めること）、`setup_research.md`・`setup_idea.jpg`（初期設定で何を聞くか・画面の分け方の調べものと案）、`setup_try.html`・`setup_idea3_level.jpg`・`setup_idea3_times.jpg`（3つめの見本。いちばん新しい案）、`setup_idea3_off.jpg`（通知を断った人のホームに鈴を出す案。見送り）、`setup_idea2_steps.jpg`・`setup_idea2_calls.jpg`（2つめの見本）、`text_rules.md`（画面の文からAIっぽさを抜く決まりの案と、質問の下書き）、`guide_code.md`（案内のコードの控えと、直す所）、`trial_flow.jpg`・`now.jpg`・`ideas_*.jpg`（今の画面と、比べた案） | 初回の画面・案内（チュートリアル）を作る・直すとき |
| `docs/research/2026-12-23_lines_final/` | セリフの決定版（D-198。phase3-v67）：`kiinichi_serifu_ketteiban.md`（利用者の決定版。837文と書き方のルール）、`README.md`（入れた数・相談すること・知っておくこと）。セリフを足す・直す前に読む |
| `docs/research/2026-12-22_explanations_break_latenight/` | 説明文・気になる点の言い方・休憩の声掛け・深夜（D-192〜D-195。phase3-v65）：`README.md`（直したこと・直さなかったこと・仮に決めたこと）、`compare_settings_*.jpg`・`compare_summary_*.jpg`・`compare_home_break_*.jpg`・`compare_home_night_*.jpg`（今と案の比べ画像。`i15` は iPhone 15、`se` は SE） |
| `docs/research/2026-12-15_schedule_fixes/` | 予定と毎日の時刻の気になる点を直す（D-169。phase3-v56）：`README.md`（気になる点と答え・変えないこと）、`compare_i16.jpg`・`compare_se.jpg`（今と新しい画面の比べ画像） |
| `docs/research/2026-12-18_multi_user/` | 複数人利用・友人への配布に向けた設計検討（2026-12-18 の依頼。H-048）：`request.md`（依頼の原文）、`README.md`（今のデータの流れ・複数人で使うと問題になる所 P-1〜P-7・通知の分け方の案・予定の名前を送らない方式の比べ・週報の選択肢と費用の目安・コードを1つにするか分けるか・推奨・変えるファイル・リスク・確認事項 F-1〜F-10・作る順番）。まだ何も作っていない | 複数人で使う・配る仕組みを作るとき、送信サーバーの認証や保存の形を変えるとき |
| `docs/research/2026-12-14_life_and_character/` | 生活管理とキャラクター体験の改善（2026-12-14 の依頼。H-045）：`request.md`（依頼の原文）、`README.md`（今あるものとの差分・変えるファイルと影響・データの形の案・一言の順の案・確認事項 Q1〜Q12・作る順と版。答えはすべて A：D-155・D-156）、`images/`（版ごとの改善前と改善後の比べ画像。半分の大きさの JPEG） | 毎日の時刻（開始＋長さ）・実績の表示・明日へのメモ・表情差分・放置セリフ・事後反応・前日の引き継ぎを作るとき |
| `docs/research/2026-12-05_weekly_report/` | 週報（週次サマリーの「ふりかえり」）と日報の改修の設計（D-148〜）：`weekly_report_spec.md`（設計仕様書。問題点 P-01〜P-16・構成・段階・作る時期・確かめ・安全・決めること W-1〜W-9）、`weekly_report_modes.md`（依頼人・友人・甘やかしの書き分け）、`weekly_report_prompt.md`（AI への指示文 weekly-v2・入力の形・確かめの決まり・定型の一言）、`weekly_report_examples.md`（出力例と確かめ方）、`weekly_report_heavy_words.md`（つらい言葉・不調・暴力の例文で書かせた結果。D-260）、`weekly_report_sources.md`（参照用のまとめ：週報に渡しているもの・集めた資料から指示文に入れた決まりと入れなかった決まり・抜け落ちを防ぐ仕組み・前と後の見本。D-240）、`weekly_report_research.md`（週の振り返りの調べもの） | 週報・日報・送信サーバーの週次コメントを直すとき |
| `docs/research/2026-12-04_round8_sound/` | 効果音の調べものと、どこで何を鳴らすかの区分け（R8。H-035）：`README.md`（調べたこと・音の決まり S-01〜S-10・区分け一覧・設定の案・作り方のメモ・追記：利用者が効果音ラボで選んだ仮の音と見立て・選び直しの候補）、`sound_sampler.html`（合成の音の試聴ページ。仮の音のファイルは入れない）、`request_for_dev_chat.md`（効果音を入れる依頼文）、`silent_list_and_proposal.md`（phase3-v44 で鳴らない所の一覧と割り振り案・利用者の答え）、`request_for_dev_chat_2.md`（割り振りを広げる依頼文）、`request_for_dev_chat_3.md`（実機で使ってからの直し：きゅうすを開けるを前半だけ・完了を決定ボタンに など）、`tools/`（押せる所を1つずつ押して音を調べる道具 `sweep.py`・見本のデータ `seed.py`・結果）、`silent_list_and_proposal.md`（phase3-v44 で鳴らない所の一覧と、5つの音での割り振り案。利用者の答えつき）、`request_for_dev_chat_2.md`（割り振りを広げる依頼文）、`tools/`（押せる所を全部押して音を調べる道具 `sweep.py` と結果） | 効果音を入れる・直すとき、H-035 の経緯を確かめるとき |
| `docs/research/2026-12-03_round7_ui_review/` | しばらく使って気になった見た目と使い勝手のレビュー（R7。phase3-v41 → D-132 以降）の元資料：`README.md`（指摘・案・追記1〜4の利用者の決定）、`round7_fix_notes_for_ai.md`（直し方のメモ。2. は 2′〜2⁗ の後の節を優先）、`request_for_dev_chat.md`（依頼文）、`images/`（今の画面と見本 mock01〜14）、`tools/`（見本の作り方・色の計算。`solid_colors.json` が輪の8色と札の色） | 輪・タスクのフォーム・ミニタスク・数珠・画面の切り替えを直すとき、R7 の経緯を確かめるとき |
| `docs/research/2026-11-18_round6_review/` | 全画面の見た目のレビュー（D-064。phase3-v7 → v8）の元資料：`README.md`（問題点・対応・直していないものと理由）、`images/`（改善前と後の比べ画像、見送った案。1 倍の JPEG） | R6 の経緯、CR-F12・CR-G06・CR-B04 の理由を確かめるとき |
| `docs/research/2026-11-18_round5_phase3/` | フェーズ3（phase3-v2）までのレビュー（CR-F07〜F11・CR-G05、知識ベース改訂4）の元資料：`README.md`、`01_knowledge_map_v3.md`（知識領域マップ改訂3）、`round5_review_for_ai.md`（問題点と指示）、`round5_app.patch`（参考実装・未適用）、`images/`（今と改善案の画面。半分の大きさの JPEG） | スイッチ・設定・通知・週次コメントを直すとき、R5 の経緯を確かめるとき |
| `docs/research/2026-11-16_round4_functions/` | 機能画面の見た目（CR-F・CR-G、知識ベース改訂3）の元資料：`README.md`、`01_knowledge_map_v2.md`（知識領域マップ改訂）、`round4_function_screens_for_ai.md`（診断と指示）、`round4_app.patch`（参考実装・未適用）、`images/`（v16 と改善案の画面。半分の大きさの JPEG） | 機能画面を直すとき、R4 の経緯を確かめるとき |
| `docs/research/2026-11-08_round3_visual/` | 見た目 v7（D-021）の元資料：`README.md`、`kinich_design_research_for_ai.md`（R3-Q1 事実）、`first_impression_response_flow_for_ai.md`（R3-Q2 手順）、`visual_rules_v7_instructions_for_ai.md`（R3-Q3 指示）、`phase1-v7_canopy.patch`（参考実装）、`images/`（v6・v7 の画面。容量を抑えるため半分の大きさの JPEG） | D-021 の経緯、キャラクターの事実を確かめるとき |

## app/ — PWA 本体（GitHub Pages で公開）

| パス | 内容 |
| --- | --- |
| `app/index.html` | 本体の画面（初回導線・ホーム・各タブ・設定（`#settings` は入口だけ。中身は `#set-kiinichi`・`#set-calls`・`#set-plan`・`#set-weekly`。D-266）・通知とデータ（`#system`。D-051）） |
| `app/util.js` | 共通の小道具（日付、1日の区切り＝朝4時 `todayKey`：D-034、端末内の保存 `Store`、保存の形 `DB` と引き継ぎ `migrateData`：D-043、1日の輪の色＝8色の見本・項目ごとの色 `RingColors`：D-111）。最初に読み込む |
| `app/dialogue.js` | セリフ集から選ぶ（`pickLine`・`dialogueReady`） |
| `app/sound.js` | 効果音 `Sound.play(id)`（R8。D-139〜）。最初に画面に触れたときに音の出口を作って5つの音を読み込み、音ごとの大きさをそろえて鳴らす。設定（音の大きさ 0〜100・選ぶときの音）もここ。どの操作で何を鳴らすかは `docs/research/2026-12-04_round8_sound/` の `request_for_dev_chat.md` の表・`silent_list_and_proposal.md` の一覧と D-143・D-145。押しただけで決まる操作の音は `app/ui.js` の `SOUND_RULES` |
| `app/ui.js` | 共通の画面部品（確認ダイアログ・取り消しの表示 `makeToast`・画面の一言 `makeSay`・ごみ箱・画面を開いたときの描き直し `onShow`） |
| `app/app.js` | 本体の動き（画面切替・時計・セリフの表示・主ボタン・記録（10種類 `RECORD_KINDS`・時間帯で出し分け・「…」の一覧：D-046）・復帰時の判定・通知の購読と登録し直し。声の再生はなし：D-023）。`APP_VERSION` |
| `app/summary.js` | 週次サマリー（`#summary`。D-102）：ふりかえりの数（週報と同じ週。割合は出さない。D-150）、来週の予定の一覧、気になる点（重なり・移動・毎日の時刻・休憩）を端末の決まりで調べる。予定は変えない |
| `app/actual.js` | 記録の時刻を予定の表示に反映する（D-158。設定の「記録した時刻に合わせる」がオンのときだけ。はじめはオフ。D-229）：予定と1時間以上ずれた記録は記録の時刻で描き、まだの食事・入浴が重なったら後ろへずらす（表示だけ。声掛けの時刻は変えない）。1日の輪・予定のリスト・見直しの提案が使う |
| `app/blocks.js` | 「1日」の輪に置いた時間（タスク・自由時間・そのほか。`db.blocks`。D-112） |
| `app/style.css` | 見た目。`:root` がトークンの正本 |
| `app/tasks.js` | タスク画面（追加・完了・削除（確認つき）・取り消し・期限の表示・状況に合わせた一言。完了したタスクは完了日から7日で自動で消す。「今日」は朝4時区切り。仮に localStorage の `tasks.v1`。D-026, D-031, D-034） |
| `app/report.js` | 日報画面（1日1件。欄は調子・気分・できごと・明日へのメモ・タスク（D-149・D-259）。つらい言葉があったときに聞く（D-260）。朝4時で日付を区切る。これまでの日報は7日分ずつ表示。書きかけは `reports.draft` に残す。仮に localStorage の `reports.v1`。D-026, D-027, D-031, D-033） |
| `app/topic.js` | 今週の話題を読む（D-244。欄は D-259 でなくした。前に書いた分だけを、その週の週報に渡す） |
| `app/weekly.js` | 週報（週次サマリーの「ふりかえり」。週の決め方・記録の量の段階・送る入力の形・控え・話し方を変えた週の書き直し・つらい言葉の扱い。D-148, D-260） |
| `app/move.js` | 引っ越し（設定 → 通知とデータ）：公開 URL が変わったときや機種変更のときに、この端末のデータをファイルに書き出し、新しいアプリで読み込む。端末の鍵と、スプレッドシートの送り先・合言葉は移さない（ファイルに入っていても使わない）。失敗したら元のデータに戻す（D-152・D-200） |
| `app/timer.js` | タイマー画面の通常タイマー（一覧のテンプレートを足す・直す・消す、その場だけのタイマー、一時停止・再開。ポモドーロと合わせて同時に1つ。終了の通知を予約・取り消し（届かなかった取り消しはやり直す））。動いている間の輪とボタンは、ポモドーロの分もここで描く。D-026, D-028, D-033, D-206 |
| `app/pomodoro.js` | ポモドーロ（作業と休憩のくり返し・回数・自動で始める・設定の画面・切り替わりの通知の予約と取り消し。D-207・D-208） |
| `app/schedule.js` | 予定画面（1日の輪と月のマス目。予定を足す・直す・消す（メモ・毎週のくり返し・「この回だけ／これ以降すべて」・消したあとの取り消し）。D-026, D-030, D-032, D-108, D-164〜D-166） |
| `app/stats.js` | 内部の記録（声掛けの数・記録が無かった分。利用者には見せない。週次コメントの材料とホームのセリフの選び分けに使う。D-060 ⑩） |
| `app/notice.js` | 通知の本文の控え（D-171 ④・D-172）。画面と Service Worker の両方で読み込む。本文・題名・押したときの URL を IndexedDB（`kiinichi-notices`）にだけ置き、送信サーバーに渡す形（キーと時刻・汎用の一言・キーだけの URL）を作る。控えがないときの固定の3つの一言（D-171 ⑩） |
| `app/notify.js` | 声掛けの通知予約（食事・休憩・夜・就寝前・予定の10分前。毎日の時刻と記録から、今日このあと送るものを作り直し、本文は `notice.js` の控えに、キーと時刻だけ送信サーバーに予約・取り消し。D-015, D-049, D-172） |
| `app/portrait.js` | 立ち絵（設定で写真から1枚選び、ホームの画面いっぱいに敷く。位置・大きさ・部品の透け具合と、触る場所の印（頭・顔・首・手・体・足。D-083）はホームの上で合わせる（D-067）。画像は IndexedDB、置き方は `db.portrait`。なければ最初から入っている立ち絵（`portrait-default.js`。D-222）、それもなければ紋章：D-066、D-022 ④） |
| `app/portrait-default.js` | 最初から入っている立ち絵と表情の一覧、最初の置き方（D-222）。絵がそろうまでは `null`（紋章を出す）。`sw.js` も読む |
| `app/face.js` | 表情差分（D-219〜D-221）：出ているセリフの表情か、時刻と記録から今の表情を決めて、ホームの立ち絵を差し替える。セリフごとの割り当てはセリフ集の `face`。替わるのは最初から入っている立ち絵だけで、写真から選んだ画像はいつもその1枚（D-236）。時刻と記録の条件・優先順はここだけに置く |
| `app/touch.js` | キィニチに触ったときの反応（段階・場所・時間帯・長押し）と、ホームを開いたときの場面（初回起動・翌日の再訪・疲れた日・節目・タスクの進み具合・レア）。優先順は D-083 ④ |
| `app/guide.js` | 初回だけの案内（D-261・D-269）：予定の輪を動かす練習・「…」と鉛筆・週報の印・予定のボタンと時刻設定のタブの名前（これから初期設定をする人にだけ）。出す条件と、暗くする面・文の置き場所。練習そのものは `app/schedule.js` の `startPractice` |
| `app/sync.js` | スプレッドシートへの控え（端末のデータを GAS のウェブアプリに送る。送るだけ。設定の「スプレッドシートへの控え」。D-050） |
| `app/setup.js` | 初期設定の画面（話し方・招待コード・声掛けの量・時刻を1つずつ聞く。D-225）。文はセリフ集の `setup` |
| `app/settings.js` | 送信サーバーとのつなぎ。URL（既定値。D-035）と合言葉（前の送信サーバー）、招待制の送信サーバーの端末の ID と鍵・登録・鍵の作り直し・解除・切り替え（D-174）。どれも端末内保存 |
| `app/routine.js` | 毎日の時刻（平日・休日・足した型の予定時刻と曜日。`db.routine`。設定の「毎日の時刻」の画面も。D-048） |
| `app/calendar.js` | 予定の保存（この端末が正本。`db.events`・`db.eventSeries`）：足す・直す・消す、毎週のくり返しの回を再来月の終わりまで作る、終わってから90日たった予定を消す。Google カレンダーは使わない（D-164〜D-166） |
| `app/sample-data.js` | その日の予定の一覧（毎日の生活の時刻＋`calendar.js` の予定）。ホーム・予定画面・月表示が共通で読む `eventsOn(日付)`（名前は仮データだったころのまま。仮の予定はもうない。D-032, D-164） |
| `app/sw.js` | Service Worker（キャッシュ・遅い回線ではキャッシュを先に返す・通知の表示とタップ。届いた通知は URL のキー（`k`）で `notice.js` の控えを引いて出す。D-172）。`CACHE_VERSION` は `APP_VERSION` と同じにする |
| `app/manifest.webmanifest` | ホーム画面に追加したときの名前・色・アイコン |
| `app/send.html`, `app/send.js` | 検証用の送信ページ（ntfy。Web Push の欄は段 8 で外した。D-185） |
| `app/data/dialogue.json` | セリフ集（`data/dialogue_template.yaml` から生成。直接編集しない） |
| `app/img/` | 装飾の SVG（紋章・吊り線・段々の帯・粒）と、週次サマリーの一言に添えるキィニチの顔 `mini-face.png`（利用者のドット絵から `scripts/build_icons.py` で作る。D-226・D-227・D-235）。`mini-emblem.svg` は D-226 まで使っていた小さな紋章で、今は使っていない。最初から入っている立ち絵と表情は `portrait/` に置く（D-222） |
| `app/icons/` | アプリのアイコン。使っているのは `kinich-120.png`・`kinich-180.png`・`kinich-192.png`・`kinich-512.png`（`scripts/build_icons.py` で作る。D-227）。`icon-180.png`・`icon-192.png`・`icon-512.png` は前のアイコンで、今はどこからも使っていない |
| `app/sounds/` | 効果音（効果音ラボ。出典と使い方の決まりは `app/sounds/README.md`。R8 で利用者が選んだ5つ。`app/sound.js` が鳴らす） |

## その他のフォルダ

| パス | 内容 |
| --- | --- |
| `data/dialogue_template.yaml` | セリフ集の正本。編集したら `python3 scripts/build_dialogue.py` |
| `data/icon/kinich-64.png` | アプリのアイコンと小さな顔の元の絵（利用者が描いた 64×64 マスのドット絵。背景は透明。D-227・D-235） |
| `gas/Code.gs` | スプレッドシートへの控えの受け口（Google Apps Script。スプレッドシートの「拡張機能 → Apps Script」に貼り付けて使う。D-050） |
| `worker/worker_v2.js` | 送信サーバー（D-171・D-173。Cloudflare の Worker `kiinichi-push-v2` のダッシュボードに貼り付けて使う。前の `worker.js` は段 8 で消した。D-185）。端末ごとの鍵と招待コードで登録し、購読・キー付きの予約と取り消し・週報の回数を端末ごとに分ける。通知の本文・予定の名前・週報の結果は残さない |
| `worker/package.json` | テストで読み込むための設定（デプロイには不要） |
| `scripts/build_dialogue.py` | セリフ集の YAML → JSON |
| `scripts/build_icons.py` | 元の絵からアプリのアイコンと、週次サマリーの小さな顔を作る（整数倍で広げるので、ぼけない） |
| `scripts/contrast_check.py` | 色の明暗差の計算（トークンを変えたら実行し、`docs/design.md` に貼る） |
| `scripts/ntfy_send.py` | PC から ntfy に通知を送る（予備経路） |
| `tests/` | 自動テスト。`python3 -m unittest discover -s tests` と `node --test tests/worker_v2.test.mjs tests/sw.test.mjs tests/gas.test.mjs` |
| `tests/test_pwa.py` | 画面の動き（ヘッドレス Chrome） |
| `tests/fixtures/dialogue_fixture.json` | 画面のテスト用の、文面を固定したセリフ集（2026-11-20 までの文。文面を直してもテストを書き直さずに済むように。本物は `/real/` の下で確かめる。D-085） |
| `tests/test_style.py` | トークン・コントラスト・装飾画像のキャッシュ |
| `tests/test_dialogue.py` | セリフ集の YAML と JSON の一致 |
| `tests/test_ntfy_send.py` | ntfy 送信スクリプト |
| `tests/test_docs_index.py` | この目次にすべてのファイルが載っているか |
| `tests/worker_v2.test.mjs` | 送信サーバー（招待・端末の鍵・暗号化と VAPID の署名・端末ごとの予約と週報の回数・週報の確かめ・解除・再発行・本文を残さないこと） |
| `tests/gas.test.mjs` | スプレッドシートへの控えの受け口（合言葉、記録・日報・タスクを消さずに書く） |
| `tests/sw.test.mjs` | Service Worker（通知の表示とタップ・キャッシュの取り方） |
