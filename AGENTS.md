# 作業の決まり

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
