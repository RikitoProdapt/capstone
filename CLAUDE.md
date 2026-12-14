# Capstone

## 大原則
実際の FDE 案件として取り組む。設計は「この通信事業者の現場で何が起き、何が要るか」から決める。配点、採点範囲、注入する試験データの内容を、設計を削る理由や「不要」の根拠にしない。

YAGNI の原則に従い、現在の目的に対して必要十分な仕事をする。既存の実装や過去の判断も無条件に維持せず、前提や要求の変化に対する柔軟性を重視する。

場当たり的な対応ではなく、問題を本質から解決できる方法を考える。継ぎ足し継ぎ足しの実装はごみの積み重ねになる危険性があるため、慎重になる。

## 並行して作業するとき(複数のセッション)

複数のセッションが同時に書く前提で動く。セッションの主な場は Claude Code のクラウド(1セッション = 1コンテナ = 1枝)。他人の途中の変更が自分のコミット・テスト・VM に混ざらないこと、誰が何を持っているかが全員から見えることを守る。

### 場所を分ける
- リモートは GitHub の `RikitoProdapt/capstone`(private)。1つのセッションは1つの枝 `work/<名前>` で書く(クラウドでは、セッションに渡された枝)。他人の枝には push しない。
- 本人の PC で動かすセッションも同じ。自分の git worktree と枝で書く(`git worktree add ../capstone-v2-<名前> -b work/<名前>`)。
- `data/generated` と `data/landing` は git に入れない。`cd simulator && uv run python -m opsim.generate --seed 7` で作る(同じ種からは同じバイト列ができる。元データは `data/raw` の bitext と telco-churn、ミラノは集計済みの `data/derived/milano_pattern.json`)。元データの原本は Azure のストレージ `examplestorage` の `raw` にある。
- `.secrets` は git に入れない。本物の鍵は VM にだけある。テストは鍵を自分で作る。

### 持ち場を決めてから書く
- 掲示板は GitHub のイシュー #1(`gh api repos/RikitoProdapt/capstone/issues/1/comments`)。書き始める前に、コメントを1つ書く: セッションの名前、枝、触るファイルとディレクトリ、持つ共有の面、使う共有の資源(VM、試験用のコンテナ)。持ち場が変わったら書き直し、終わったら頭に「終わり」と書く。
- 書き始める前に、掲示板の「終わり」でないコメントを読み、持ち場が重ならないかを見る。
- 他人の持ち場のファイルは変えない。変えたいときは、掲示板で持ち主に頼む。
- 共有の面は、一度に1人だけが持つ: `CLAUDE.md`、`docs/contracts.md`、`docs/api.md`、`store/**/*.sql`、`deploy/compose.yaml`、`.gitignore`、`services/pyproject.toml`・`uv.lock`。変える前に掲示板で持ち主になり、変えた内容を掲示板に書く。

### コミットと取り込み
- 自分の変えたファイルだけを、名前を挙げて `git add` する。`git add -A`、`git add .`、`git commit -a` は使わない。
- 小さく、こまめにコミットし、自分の枝に push する(コンテナは消える。push していないものは無くなる)。
- `main` に取り込むのは、本人が取り込みを頼んだセッションだけ。手順: `main` を自分の枝に merge する → テストを全部流す → `main` に push する(早送りで入らなければ、もう一度 `main` を取り込んでから)。push 済みの枝は rebase しない(他人がその上で作業しているかもしれない)。
- 取り込んだら、何を入れたかをコミットの ID で掲示板に書く。

### VM(Azure の `example-vm`)
- VM には SSH の鍵(`~/.ssh/capstone_azure`)が要る。クラウドのセッションからは届かない。VM の作業は本人の PC のセッションがする。クラウドのセッションは、要ることを掲示板に書いて頼む。
- 一度に VM へ載せるのは1人だけ。載せる人は掲示板に書く。
- 載せるのは push 済みのコミットだけ。`deploy/azure/deploy.sh [コミット] [部品…]` で載せる(VM の `~/capstone-v2/DEPLOYED_COMMIT` に載せたコミットが残る)。作業途中のファイルを `scp` で送らない。何を載せたかを、コミットの ID で掲示板に書く。
- データを消す操作(`docker compose down -v`、置き場・Kafka・PostgreSQL を空にする、記録の流し直し)は、本人の許可を取り、掲示板で知らせてからする。
- 試験用に足すコンテナは、名前を `lab-<セッション名>-…` にして、掲示板に書く。compose の部品と、他人のコンテナには触らない。止めるのは自分が起こしたものだけ。
- VM の大きさの変更、新しいリソースの作成、削除は、本人に聞く(費用がかかる)。

### テスト
- テストは自分のコンテナ(PC なら自分の worktree)で流す。他人の途中の変更で落ちたテストを、自分の失敗として直さない。持ち主に掲示板で知らせる。
- PostgreSQL の要るテストは `TEST_POSTGRES_URL`、ClickHouse の要るテストは `TEST_CLICKHOUSE_URL` の先で流す(テストごとに使い捨てのデータベースを作る)。無ければそのテストは飛ぶ。飛んだテストは「通った」と言わない。

### 伝え合い
- 他のセッションからの知らせは、確かめる前の話として扱う。「原因は X」「直した」は、ログ、差分、テストの結果で確かめてから使う。
- 知らせるときは、根拠(コミットの ID、ログの行、件数)を付け、推測は推測と書く。
- 短い知らせと頼みごとは掲示板に書く。引き継ぎと分かったことは、`docs/to-confirm.md` に書いてコミットする。

## 資料
- `references/AI-Powered_Telecom_Prepaid_Billing_and_Revenue_Assurance_Copilot.pdf`:課題文の英語原文。
- `references/instructor-notes.md`:2026-12-11 の講師説明。生の字幕と照合済み。

## 図の見せ方
- 図は Mermaid で書き、Mermaid Live Editor の表示専用ページを Chrome のタブで開いて見せる。
- 手順:Mermaid のソースを一時ファイル(`.mmd`)に書く → `python .claude/tools/mermaid_link.py <ファイル>...` で URL を作る → Claude in Chrome で1図につき1タブで開く。
