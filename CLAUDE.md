# Capstone

## 大原則
実際の FDE 案件として取り組む。設計は「この通信事業者の現場で何が起き、何が要るか」から決める。配点、採点範囲、注入する試験データの内容を、設計を削る理由や「不要」の根拠にしない。

## 作業の決まり
- 部品の境目は `docs/contracts.md` が正。変えるときは先に文書を直す。
- 平文(マスク前の値)を扱ってよいのは `pipeline/intake`、`racopilot.docintake`、`racopilot.vault`、`racopilot.executor`、`simulator/` だけ。ほかの部品は平文を受け取る引数も設定も持たない。
- ログ、例外の文、トレース、LLM への入力、検索の索引に平文を入れない。値を出すときはトークンで出す。
- 検知(`pipeline/checks`、`racopilot.detector`)は `gt_incident_id` を読まない。読んでよいのは評価(`services/eval`)だけ。
- 検知は記録の到着をきっかけに動く。一定間隔で起こす処理や、人が手で合わせるしきい値を足さない。
- 鍵と API キーはファイルか環境変数で渡す。コードと設定ファイルに書かない。
- テストは実物で確かめる。PostgreSQL は pgserver、Flink は MiniCluster を使う。代わりの偽物で通したテストを「動いた証拠」にしない。
- 確かめていないことは、確かめていないと書く。
- コメントと文書は日本語、識別子は英語。
- Python は `uv` で動かす(`uv run pytest` など)。Java は `.tools/apache-maven-3.9.16/bin/mvn`。

## 並行して作業するとき(複数のセッション)

複数のセッションが同時に書く前提で動く。1つのフォルダと1つの index を共有すると、他人の途中の変更がコミット・テスト・VM に混ざる。それを起こさない形にする。

### 場所を分ける
- 書くセッションは、自分の git worktree と枝で作業する(`git worktree add ../capstone-v2-<名前> -b work/<名前>`)。元の作業フォルダ(`main`)で書くのは、取りまとめ役だけ。
- 読むだけのセッション(調査、レビュー)は、元の作業フォルダを共有してよい。ファイルは変えない。
- git に入らない物(`data/generated`、`data/landing`、`.secrets`)は worktree に無い。元の作業フォルダのものを junction で指す(`mklink /J data\generated ..\capstone-v2\data\generated`)。コピーして別物にしない。

### 持ち場を決めてから書く
- 書き始める前に、掲示板 `<元の作業フォルダ>/.work/board.md`(git に入れない)に1行書く: セッションの名前、枝、触るファイルとディレクトリ、使う共有の資源(VM、試験用のコンテナ)。終わったら消す。
- 他人の持ち場のファイルは変えない。変えたいときは、持ち主に頼む。
- 共有の面は、一度に1人だけが持つ: `docs/contracts.md`、`docs/api.md`、`store/**/*.sql`、`deploy/compose.yaml`、`.gitignore`、`services/pyproject.toml`・`uv.lock`。変える前に掲示板で持ち主になり、変えた内容を関係するセッションに知らせる。

### コミット
- 自分の変えたファイルだけを、名前を挙げて `git add` する。`git add -A`、`git add .`、`git commit -a` は使わない。
- 他人の変更を stash、reset、checkout で動かさない。index の他人の分(staged の削除など)にも触らない。
- 小さく、こまめにコミットする。途中の状態を長く置かない(他のセッションのテストを壊す)。
- 取りまとめ役が、枝を `main` に取り込む。取り込む前に枝を `main` の上に載せ直し、取り込んだ後にテストを全部流す。push はしない(リモートは無い)。

### VM(Azure の `example-vm`)
- 一度に VM へ載せるのは1人だけ。載せる人は掲示板に書く。
- 載せるのはコミット済みのものだけ(`git archive <コミット> | ssh … 'tar -x -C ~/capstone-v2'`)。作業途中のファイルを `scp` で送らない。何を載せたかを、コミットの ID で掲示板に書く。
- データを消す操作(`docker compose down -v`、置き場・Kafka・PostgreSQL を空にする、記録の流し直し)は、本人の許可を取り、他のセッションに知らせてからする。
- 試験用に足すコンテナは、名前を `lab-<セッション名>-…` にして、掲示板に書く。compose の部品と、他人のコンテナには触らない。止めるのは自分が起こしたものだけ。
- VM の大きさの変更、新しいリソースの作成、削除は、本人に聞く(費用がかかる)。

### テスト
- テストは自分の worktree で流す。他人の途中の変更で落ちたテストを、自分の失敗として直さない。持ち主に知らせる。
- ClickHouse の要るテストは、VM で流す(`TEST_CLICKHOUSE_URL`。テストごとに使い捨てのデータベースを作る)。

### 伝え合い
- 他のセッションからの知らせは、確かめる前の話として扱う。「原因は X」「直した」は、ログ、差分、テストの結果で確かめてから使う。
- 知らせるときは、根拠(コミットの ID、ログの行、件数)を付け、推測は推測と書く。
- 引き継ぎと分かったことは、`docs/to-confirm.md` に書く(大きいものはセッションの共有のメモの置き場)。

## 資料
- `references/AI-Powered_Telecom_Prepaid_Billing_and_Revenue_Assurance_Copilot.pdf`:課題文の英語原文。
- `references/instructor-notes.md`:2026-12-11 の講師説明。生の字幕と照合済み。

## 図の見せ方
- 図は Mermaid で書き、Mermaid Live Editor の表示専用ページを Chrome のタブで開いて見せる。
- 手順:Mermaid のソースを一時ファイル(`.mmd`)に書く → `python .claude/tools/mermaid_link.py <ファイル>...` で URL を作る → Claude in Chrome で1図につき1タブで開く。
