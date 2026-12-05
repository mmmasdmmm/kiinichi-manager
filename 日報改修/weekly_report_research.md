# 週報・週間レビューに関する調査結果

最終更新：2026-12-05。キィニチくん専属マネージャーの週報（週次サマリーの「今週の振り返り」）を作り直すための調査。

## この資料の読み方

- 各項目は **【一般的な知見】**（出典に書かれていること。要約）と **【アプリへの応用】**（この資料が独自に提案すること）を分けて書く。
- 出典は書籍・論文・大学や公的機関の資料を優先した。製品の解説ページ（Todoist など）は使っていない。
- 知見をそのまま詰め込まず、週報の設計で実際に使うものだけを残した。どの知見が設計のどこに入ったかは、最後の「設計への対応表」にまとめた。
- 心理学の知見は「健康な大人が日常の記録を振り返る」場面に当てはめて使う。治療の手法を週報で行うわけではない。

---

## 1. 一週間を振り返るときに有効な項目・質問

### 1-1. GTD の週次レビュー（David Allen）

- 出典：David Allen Company「GTD Weekly Review Checklist」 https://gettingthingsdone.com/wp-content/uploads/2014/10/Weekly_Review_Checklist.pdf
- 【一般的な知見】週次レビューを「片付ける（Get Clear）」「最新にする（Get Current）」「発想を広げる（Get Creative）」の3段に分ける。最新にする段では、やることの一覧に完了の印を付け、**過ぎた週と次の週の予定を両方見る**。各案件に少なくとも一つ「次の行動」があるかを確かめる。
- 【アプリへの応用】
  - 週報は「過ぎた週を見る」と「次の週へつなぐ」を一続きにする。今の週次サマリーの構成（振り返り → 来週の予定 → 気になる点）はこの考えに合っているので、そのまま残す。
  - ただし GTD は1時間かける作業の手順で、アプリの週報は「読むだけで済むもの」にする。チェックリストの量は持ち込まない。
  - 「次の行動を一つ」は依頼人モードの「来週の一手」に取り入れる。

### 1-2. What? So what? Now what?（Rolfe ら 2001／Driscoll 1994）

- 出典：University of Edinburgh「Reflection Toolkit：What? So what? Now what?」 https://reflection.ed.ac.uk/reflectors-toolkit/reflecting-on-experience/what-so-what-now-what
- 【一般的な知見】振り返りを3つの問いで進める。「何があったか」「それは自分にとって何を意味するか」「では次にどうするか」。いちばん単純な振り返りの枠組みで、単純さは長所でもあり、深く掘れないという限界でもあるとされている。
- 【アプリへの応用】
  - 週報の骨組みをこの3段に合わせる：**この週のこと（What）→ 解釈は一言だけ（So what）→ 来週へ（Now what）**。
  - So what（意味づけ）は AI がいちばん踏み込みすぎやすい部分なので、「記録から言えることだけ、1項目に1文まで」に絞る。

### 1-3. コーチングの GROW モデル（Whitmore ら）

- 出典：University of Cambridge 人材開発「The GROW model」 https://www.ppd.admin.cam.ac.uk/files/people_development-grow_model.pdf ／ Australian Sports Commission「The GROW Coaching Model User Guide」 https://ausport.gov.au/__data/assets/pdf_file/0016/1159000/7.-The-GROW-Model_User-Guide.pdf
- 【一般的な知見】目標（Goal）→ 現状（Reality）→ 選択肢（Options）→ 次にやること（Will）の順で、問いを使って本人に考えてもらう。現状を見る段は、目標に届いていないことを責めたり評価したりする場ではなく、今どこにいるかをはっきりさせる場だとされている。
- 【アプリへの応用】
  - 依頼人モードは「現状 → 次にやること」を中心にする。現状は責めずに事実で示す。
  - アプリには目標の入力欄がないので、Goal は「明日へのメモ」「気になったこと」に書かれたことで代わりにする。記録にない目標を AI が作らない。

### 1-4. 振り返りの前提：誰も責めない（Kerth の Retrospective Prime Directive）

- 出典：Martin Fowler「Priming Prime Directive」 https://www.martinfowler.com/bliki/PrimingPrimeDirective.html
- 【一般的な知見】ソフトウェア開発の振り返りで広く使われる前提で、「何が分かっても、皆その時の知識・力・状況の中でできる限りのことをした」と考えてから振り返りを始める。目的は誰かを責めることではなく、次に生かすことにある。
- 【アプリへの応用】3モード共通の前提として、指示文に「その週の利用者は、その時の体調と状況の中でできることをしていた、という前提で読む」を入れる。依頼人モードの「詰まった点」の指摘も、この前提の上で行う。

---

## 2. 出来事と感情をどう整理すると振り返りやすいか

### 2-1. 感情を書くこと（Pennebaker の筆記開示）

- 出典：APA Monitor「Writing to heal」（2002） https://www.apa.org/monitor/jun02/writing ／ Harvard Health Publishing「Writing about emotions may ease stress and trauma」 https://www.health.harvard.edu/staying-healthy/writing-about-emotions-may-ease-stress-and-trauma
- 【一般的な知見】
  - ストレスのある出来事について気持ちを書くことには、心と体の健康への効果が報告されている。ただし万能ではなく、重い心の不調を抱えている人には効きにくいとされる。
  - 効いているのは気持ちを吐き出すことそのものより、**書くことで出来事の意味を理解し、学ぶこと**だと研究者は考えている。
- 【アプリへの応用】
  - 日報の「気になったこと」は、出来事と気持ちを書ける欄として意味がある。週報はそこを拾って「出来事」と「そのとき書かれていた気持ち」を結び付けて返す。
  - ただし週報は治療ではない。気持ちを深掘りさせる問いは出さない。

### 2-2. 気持ちに名前を付けること（感情のラベリング）

- 出典：Lieberman ら（2007）「Putting feelings into words」Psychological Science https://pubmed.ncbi.nlm.nih.gov/17576282/
- 【一般的な知見】気持ちを言葉にすると、嫌な刺激に対する脳の情動の反応が弱まることが脳画像の研究で示されている。研究者自身は、効果は大きくないだろうとも述べている。
- 【アプリへの応用】
  - 週報では **利用者が自分で書いた気持ちの言葉（「情けない」「楽しかった」など）をそのまま使う**。AI が「不安だったのでしょう」のように、書かれていない気持ちを名付けて当てはめるのは禁止する（推測で補うことになるため）。
  - 日報の「今日の調子」（元気・ふつう・疲れた）は、本人が付けた気持ちの名前として扱う。

### 2-3. 反すう（ぐるぐる考えること）と、具体的に振り返ることの違い

- 出典：Watkins（2008）「Constructive and Unconstructive Repetitive Thought」Psychological Bulletin https://pmc.ncbi.nlm.nih.gov/articles/PMC2672052/ ／ Watkins ら（2008）「Distinct Effects of Abstract Versus Concrete Construal on Emotional Response」 https://pmc.ncbi.nlm.nih.gov/articles/PMC2672048
- 【一般的な知見】
  - 同じことを繰り返し考えることには、役に立つ場合と悪化させる場合がある。分かれ目の一つは、**抽象的に「なぜ」「自分はどういう人間か」と考えるか、具体的に「何が、どの順で起きたか」を考えるか**にある。
  - 具体的に考えるほうが、自分全体への否定的な評価が減り、問題解決もしやすくなることが実験で示されている。
- 【アプリへの応用】
  - 週報は「なぜ」を使わない。「何があった・どう動いた・次に何をするか」の具体的な言い方にする。
  - 「お前は〜な性格だ」「〜しがちだ」のような、その人全体についての言い方を禁止する（自己否定の強い記録への対応で特に重要）。
  - 自己否定の記録には、同じ週の**具体的な事実**（その日もこれはやっている、など）を添える。性格や価値の話に広げない。

---

## 3. 日々の記録から週の傾向や変化を見つける方法

### 3-1. 日記式の記録は思い出しより正確（Diary methods）

- 出典：Bolger, Davis & Rafaeli（2003）「Diary Methods: Capturing Life as It Is Lived」Annual Review of Psychology https://doi.org/10.1146/annurev.psych.54.101601.145030
- 【一般的な知見】日々の出来事や体験をこまめに記録する方法は、あとから思い出して答える方法では取れない細部をとらえられる。記録が遅れると、あとからの思い出しに頼ることになり正確さが落ちる。
- 【アプリへの応用】
  - 週報は「一週間の印象」ではなく、日ごとの記録から組み立てる。AI には日ごとに区切った記録を渡し、根拠にした日を出力させる（設計書の「根拠の曜日」）。
  - 日報を書かなかった日を、あとから推測で埋めない。

### 3-2. 行動と気分の記録（行動活性化の活動記録）

- 出典：Psychology Tools「Behavioral Activation Activity Diary」 https://www.psychologytools.com/resource/behavioral-activation-activity-diary ／ Michigan Medicine「Behavioral Activation for Depression」 https://medicine.umich.edu/sites/default/files/content/downloads/Behavioral-Activation-for-Depression.pdf
- 【一般的な知見】うつ病の治療の一つ（行動活性化）では、一週間の活動と気分を並べて記録し、どんな活動が気分を上げ下げしているかの**パターン**を本人と一緒に見る。
- 【アプリへの応用】
  - 「調子」と「その日の記録」を並べて見ると、傾向を拾える（例：元気だった日は外に出ている）。
  - ただし週報は治療ではないので、「この活動をすれば気分が上がる」と断定しない。並びとして見えたことを、利用者の言葉で返すにとどめる。2日以上同じ組み合わせがあるときだけ「傾向」と呼ぶ。

### 3-3. 自分の記録を集める仕組みの5段階（Personal informatics）

- 出典：Li, Dey & Forlizzi（2010）「A Stage-Based Model of Personal Informatics Systems」CHI 2010 https://courses.cs.washington.edu/courses/cse440/15au/readings/PersonalInformatics-Li2010.pdf
- 【一般的な知見】自分の記録を使う仕組みは「準備 → 集める → まとめる → 振り返る → 行動する」の5段階でできていて、どの段階にもつまずきがある。振り返りの段階では、時間がないことや情報を読み取れないことがつまずきになる。
- 【アプリへの応用】
  - 日報（集める）、アプリの計算（まとめる）、週報（振り返る）、来週の予定・調整案（行動する）と、段階ごとに役割を分ける。数を数えるのはアプリ、言葉で返すのは AI、と分けることで、AI の計算間違いと読み取りの負担を減らす。
  - 「読むのが面倒」にならないよう、週報は1画面＋少しに収める。

---

## 4. 達成だけでなく、停滞・休息・何もできなかった期間をどう扱うか

### 4-1. 小さな前進の力（Progress principle）

- 出典：Harvard Business School Working Knowledge「How Small Wins Unleash Creativity」 https://www.library.hbs.edu/working-knowledge/how-small-wins-unleash-creativity ／ AMA「The Worth of Small Wins」 https://www.amanet.org/articles/the-worth-of-small-wins-teresa-amabile-and-steven-kramer-on-the-progress-principle/
- 【一般的な知見】238人の会社員の日々の日記（約1万2千日分）を分析した研究で、仕事の日の気持ちや意欲をいちばん大きく左右したのは、意味のある仕事が少しでも前に進むことだった。小さな前進は思った以上に気持ちを上げ、小さなつまずきは思った以上に下げた。
- 【アプリへの応用】
  - 大きな成果がない週でも「小さく前に進んだこと」を拾う。
  - つまずきの影響も大きいので、詰まったことに触れるときは、その週の小さな前進と組にして返す（依頼人モード）。
  - 研究は仕事の場面なので、仕事以外（家事・趣味）の「進んだこと」にも同じ扱いを広げるのはこの資料の独自の判断。

### 4-2. 休息の中身（回復経験）

- 出典：Sonnentag & Fritz（2007）「The Recovery Experience Questionnaire」 https://pubmed.ncbi.nlm.nih.gov/17638488/ ／ 仕事から心理的に離れることについての研究の総説（CDC stacks 掲載） https://stacks.cdc.gov/view/cdc/203151/cdc_203151_DS1.pdf
- 【一般的な知見】仕事以外の時間の回復には、①仕事のことを考えずに離れる、②くつろぐ、③趣味などで手応えのあることをする、④時間の使い方を自分で決める、の4つの経験が関わっている。とくに仕事から心理的に離れることは、疲れや心身の健康と強く結び付いている。
- 【アプリへの応用】
  - 休んだ日・寝ていた日・趣味の時間を「何もしなかった日」ではなく、**回復の記録**として扱う。
  - 甘やかしモードでは、休めたことを積極的に拾う。友人モードでは、趣味の手応え（③）を拾う。
  - 依頼人モードでも、休日に仕事の話を持ち込んだ提案はしない（①を壊さない）。

### 4-3. 自分への思いやり（Self-compassion）

- 出典：APA Monitor（2011年7・8月号）の自分への思いやりについての記事 https://www.apa.org/monitor/2011/07-08/golden-rule ／ UC Berkeley Greater Good in Education「Self-Compassion」 https://ggie.berkeley.edu/?p=434
- 【一般的な知見】Neff は自分への思いやりを3つの要素で説明する：自分を責めずに優しく扱う、つらさは誰にでもあることだと知る、つらい気持ちを無視も誇張もせずに見る。自分に甘くなると成長しなくなると心配されがちだが、そうではないとされる。
- 【アプリへの応用】
  - 調子の悪い週・自己否定の強い記録への応答の型にする：①書かれたつらさを無かったことにしない、②大げさにもしない、③責めない。
  - 「つらさは誰にでもある」は、キィニチの口調だと説教に聞こえやすいので、言葉で一般論を言うのではなく「休んでいい」「それで十分だ」の形で示す（甘やかしモード）。

### 4-4. うまくいっている部分を見る（解決志向）

- 出典：Journal of Contemporary Psychotherapy 掲載の解決志向ブリーフセラピーの解説論文 https://link.springer.com/article/10.1007/s10879-006-9040-y ／ Solution Focused Brief Therapy Association「Treatment Manual」（2013） https://foundrybc.ca/wp-content/uploads/2020/04/SFBT_Revised_Treatment_Manual_2013.pdf
- 【一般的な知見】解決志向の考え方では、問題の原因を探るより、すでにうまくいっていること・問題が起きなかった場面（例外）に目を向け、「うまくいっているならそれを続ける」「うまくいかないなら違うことをする」と考える。
- 【アプリへの応用】
  - 悪い週でも「その中でできていたこと」を一つ拾う（例外を探す）。
  - 翌週への提案は「新しく何かを足す」より「うまくいったことを続ける」「一つ減らす」を優先する。

### 4-5. 良かったことを書く（Three good things）とその限界

- 出典：Seligman ら（2005）「Positive Psychology Progress」American Psychologist https://pubmed.ncbi.nlm.nih.gov/16045394/ ／ Mongrain & Anselmo-Matthews（2012）による再現研究 https://pubmed.ncbi.nlm.nih.gov/24469930/
- 【一般的な知見】1週間、毎日「良かったこと3つ」を書く練習には、幸福感を高める効果があると報告された。一方、のちの再現研究では、うつへの効果は思われていたより小さい可能性が示されている。
- 【アプリへの応用】
  - 良かったことを拾うのは有効だが、**良かったことだけを並べる週報にはしない**（無理にポジティブにしない、という依頼の要件とも合う）。
  - 友人モードの「今週の楽しかったこと」は、利用者が書いたものだけを拾う。

---

## 5. 翌週の行動につなげる振り返り

### 5-1. もし〜なら〜する、という計画（実行意図）

- 出典：National Cancer Institute「Implementation Intentions」 https://cancercontrol.cancer.gov/brp/research/constructs/implementation-intentions ／ Gollwitzer & Oettingen「Planning promotes goal striving」 https://www.socmot.uni-konstanz.de/sites/default/files/Gollwitzer_Oettingen_11_Planning_Goal_Striving.pdf
- 【一般的な知見】「状況Xになったら、行動Yをする」と前もって決めておく計画は、目標の達成を助ける。94の研究（8,000人以上）をまとめた分析では、中くらいから大きい効果が出ている。
- 【アプリへの応用】
  - 翌週への提案は、ぼんやりした「頑張ろう」ではなく、**いつ・何を**が分かる一つの行動にする（例：「月曜の朝は、FAQの確認を頼むところから」）。
  - ただし提案は一つまで。決めるのは本人（CLAUDE.md の「最終判断はユーザー」）。

---

## 6. 記録を続けやすくするための文章量・構成

### 6-1. 記録の負担

- 出典：Eisele ら「The effects of sampling frequency and questionnaire length on perceived burden, compliance, and careless responding in experience sampling data」Assessment（KU Leuven リポジトリ） https://lirias.kuleuven.be/retrieve/588620 ／ Wrzus & Neubauer（2022）「Ecological Momentary Assessment: A Meta-Analysis on Designs, Samples, and Compliance」 https://pmc.ncbi.nlm.nih.gov/articles/PMC9999286
- 【一般的な知見】日常の中で繰り返し記録してもらう研究では、1回の質問が長いと負担が増え、雑な回答が増える。一方、記録の回数が多いこと自体はそれほど悪影響がなかった。研究全体を見ると、負担と続けやすさの関係ははっきりしない部分もある。
- 【アプリへの応用】
  - 日報は「選ぶ1つ＋自由記述3つ、すべて任意」で短く保つ（改定案の方向と合う）。
  - 週報が「もっと書け」という圧にならないよう、**記録の少なさを指摘しない**。「書いた日が少ない」は数字として表示するだけで、AI のコメントの材料にしない。

### 6-2. 記録が途切れること（Lapsing）

- 出典：Epstein ら（2015）「A Lived Informatics Model of Personal Informatics」UbiComp 2015 https://my.eng.utah.edu/~cs5540/au16/readings/PersonalInformatics-Epstein2015.pdf ／ Epstein ら（2016）「Reconsidering the Device in the Drawer」UbiComp 2016 https://homes.cs.washington.edu/~jfogarty/publications/ubicomp2016.pdf
- 【一般的な知見】自分の記録は、途中で途切れ、また再開されるのがふつうである。記録をやめたことに罪悪感を持つ人も多い。長期の記録では、データの空白を尊重することが研究課題として挙げられている。
- 【アプリへの応用】
  - 日報のない日・記録の少ない週を「怠けた」として扱わない。週報に空白を責める言葉を入れない。
  - 記録がほとんどない週は AI を呼ばず、短い定型の一言にする（無理に総括しない）。
  - 久しぶりに書いた週は、再開したこと自体を責めずに受け止める。

---

## 7. AI が日々の記録から振り返るときの注意点

### 7-1. 要約で、書かれていないことを足してしまう

- 出典：Maynez ら（2020）「On Faithfulness and Factuality in Abstractive Summarization」 https://arxiv.org/pdf/2005.00661 ／ Yang ら（2025）「Hallucinate at the Last in Long Response Generation」 https://arxiv.org/html/2505.15291
- 【一般的な知見】文章を要約する AI は、元の文書にない内容を書き足すことがよくある。長い出力では、終わりのほうで書き足しが起きやすいという報告もある。
- 【アプリへの応用】
  - 出力を短く区切り（ひとこと・項目・来週へ）、**項目ごとに根拠の曜日を出させる**。アプリ側で、その曜日に日報か記録があるかを確かめる。
  - 「記録がない」を「していない」と読ませない。押し忘れがあり得ることを入力に明記する。
  - 締めの一文（終わりのほう）は任意にし、長くさせない。

### 7-2. 相手に合わせて事実を曲げる（迎合）

- 出典：Sharma ら（Anthropic, 2023）「Towards Understanding Sycophancy in Language Models」 https://www.anthropic.com/research/towards-understanding-sycophancy-in-language-models
- 【一般的な知見】人の評価で調整された AI は、正確な答えより、相手の考えに合う答えを返す傾向（迎合）を広く持つ。人も、もっともらしく書かれた迎合的な答えを好むことがある。
- 【アプリへの応用】
  - 甘やかしモードは迎合が起きやすいので、「事実は3モードで同じ」「褒めるのは記録にある事実だけ」「体に関わる崩れは止める」を指示文に明記する。
  - 前の週への返事（好みや不満）は、**言い回し**には反映するが、**事実の扱い**は変えない、と分ける。

### 7-3. 心の健康の場面での AI の使い方

- 出典：American Psychological Association「Health advisory: Use of generative AI chatbots and wellness applications for mental health」（2025年11月） https://apa.org/topics/artificial-intelligence-machine-learning/health-advisory-chatbots-wellness-apps ／ APA「Guide to navigating AI-generated advice」 https://www.apa.org/topics/artificial-intelligence-machine-learning/guide-navigating-ai ／ 厚生労働省「まもろうよ こころ」 https://www.mhlw.go.jp/mamorouyokokoro/
- 【一般的な知見】
  - APA の勧告は、生成 AI や健康アプリだけで心の問題を解決することはできないとし、利用者と AI の間に不健全な依存が生まれないようにすることを勧めている。
  - APA の利用者向けの案内は、AI は考えの整理や振り返りのきっかけには役立つが、専門家の代わりにはならず、危機のときに AI に頼らないよう呼びかけている。
  - 厚生労働省の「まもろうよ こころ」は、電話や SNS の相談窓口をまとめている。
- 【アプリへの応用】
  - 週報は「考えの整理と振り返りのきっかけ」の範囲にとどめ、心理の分析・診断・治療に見える言い方をしない。
  - 重い言葉が日報にあった週は、AI の文とは別に、**キャラクターの口調ではない**相談先の案内をアプリが出す（キャラクター資料の 9-1 と同じ考え）。
  - 甘やかしモードでも「頼り切らせる言い方」を禁止し、人と会う・休むことを送り出す（D-082）。

### 7-4. AI の文が毎回似てくる

- 出典：Zhang ら（2025）「Verbalized Sampling: How to Mitigate Mode Collapse and Unlock LLM Diversity」 https://arxiv.org/abs/2510.01171
- 【一般的な知見】人の好みで調整された AI は、ありふれた文を好む人の傾向を受け継いで、出力の幅が狭くなる（いつも似た答えになる）。複数の候補を言葉で出させる指示の工夫で、幅を取り戻せると報告されている。
- 【アプリへの応用】
  - 毎週同じ書き出し・同じ褒め方になりやすい前提で設計する。
  - 前の週の週報を入力に入れ、「同じ書き出し・同じ言い回しを使わない」と指示する。
  - 書き出しは「その週の記録にある具体的な言葉」から始めさせる（ありふれた文を避ける）。
  - 候補を複数出させる方法は費用が増えるので、今回は採らない（必要になったら検討）。

---

## 設計への対応表

| 依頼の観点 | 主な知見 | 設計に入れたこと（どの資料のどこ） |
| --- | --- | --- |
| 有効な項目・質問 | 1-1 GTD、1-2 What/So what/Now what、1-3 GROW | 週報の骨組み「この週のこと → 来週へ」（spec §4）。依頼人モードの「現状 → 一手」（modes） |
| 出来事と感情の整理 | 2-1 筆記開示、2-2 ラベリング、2-3 具体的な振り返り | 本人の気持ちの言葉をそのまま使う。「なぜ」を使わない。人柄の決めつけ禁止（prompt 共通ルール） |
| 傾向・変化の見つけ方 | 3-1 日記法、3-2 活動記録、3-3 5段階 | 日ごとの入力・根拠の曜日・数はアプリが計算（spec §6・§8） |
| 停滞・休息・何もできなかった週 | 4-1〜4-5 | 休息は回復の記録。例外を一つ拾う。良いことだけ並べない（spec §5、modes の「調子の悪い週」） |
| 翌週への接続 | 5-1 実行意図、1-1 次の行動 | 来週へは「いつ・何を」の一つだけ。記録から導けないときは出さない（spec §4、prompt） |
| 続けやすい文章量 | 6-1 負担、6-2 途切れ | 記録の少なさを責めない。少ない週は AI を呼ばない（spec §5） |
| AI の注意点 | 7-1〜7-4 | 根拠の曜日の検査、迎合への歯止め、安全の案内、前週の文を渡して言い回しを変える（spec §8〜§10、prompt） |

## この調査の限界

- 心理学の研究の多くは英語圏の参加者で、治療や実験の場面のもの。日常のアプリの週報で同じ効果が出るとは限らない。
- 「良かったことを書く」「気持ちを書く」の効果は、研究によって大きさがまちまちで、小さいとする報告もある。週報に「効果」をうたう文は入れない。
- AI の書き足し・迎合・出力の似通いの研究は、汎用の評価課題のもの。この週報での起きやすさは、実際に動かして確かめる必要がある（examples の「実機で確かめること」）。
