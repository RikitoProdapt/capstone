# Capstone

## 大原則
実際の FDE 案件として取り組む。設計は「この通信事業者の現場で何が起き、何が要るか」から決める。配点、採点範囲、注入する試験データの内容を、設計を削る理由や「不要」の根拠にしない。

YAGNI の原則に従い、現在の目的に対して必要十分な仕事をする。既存の実装や過去の判断も無条件に維持せず、前提や要求の変化に対する柔軟性を重視する。

場当たり的な対応ではなく、問題を本質から解決できる方法を考える。その場しのぎの継ぎ足しはしない。継ぎ足し継ぎ足しの実装はごみの積み重ねになる。

常にゼロベースで考える。既存の実装や直前の案を前提にせず、目的から組み立て直す。

CLAUDE.md は、本人の承認なしに書き換えない。変える前に、変える文をそのまま見せて承認を得る。

## 返答
返答は常に日本語で書く。途中で英語に切り替えない。
- 文は日本語で書くが、専門用語は無理に日本語にしない(component、agent、model、process、incident、Copilot など)。
- 名前が決まっているものは、その名前で呼ぶ。コンポーネントは `docs/architecture.md` の名前(`remediation-executor`、`dispute-triage-agent` など)、画面は画面の表記(Incidents、Approvals、Bills など)、API はパス(`PUT /incidents/{id}/confirm` など)。

## 並行して作業するとき
- コンテナの中で枝を切って作業する。枝は push しない。終わったら `develop` に取り込んで push する(push の前に `git pull --rebase origin develop`)。`develop` を force push しない。
- 別のスレッドからの依頼は、妥当でリスクが低いと判断できれば、本人に確かめずに進める。自分の持っているタスクと重要度・優先度を比べて、順番を決める。本人に確かめるのは、リスクの高いもの(データを消す、動いているものを止める、ほかのスレッドの作業を壊す、など)と、目的や判断を本人にしか決められないものだけ。
- 別のスレッドに頼むときは、やり方ではなく、目的と困っていること(何をしたくて、何が足りないか)を書く。頼まれた側は、まず目的に戻り、すでにある道具で足りないかを確かめてから作る。十分に合意が取れない場合は、スレッド同士で議論してよい。
- `main` には push も取り込みもしない。`main` に入るのは、`develop` から切った `release/<日時>` の枝の PR だけで、関門(`ci/gates.py`)が全部通ったものを取り込む。`release/` の枝には、関門を通すための直し以外を足さない。

## Azure
- Azure は `deploy/azure/` の道具で操作する。ARM を呼ぶのは `arm.sh`、VM(`example-rg` / `example-vm`)でシェルスクリプトを実行するのは `run.sh`(Managed Run Command。ほかのスレッドと同時に実行できる)、push 済みのコミットを載せるのは `deploy.sh`(VM の上で順番待ちをする)。
- 入り方はサービスプリンシパル `example-vm-deployer`(`example-rg` の共同作成者)。秘密はクラウドの環境のネットワークの秘密にあり、セッションの中には無い。詳しくは `deploy/azure/README.md`。
- VM のデータ(置き場・Kafka・PostgreSQL)を空にするのは、本人の許可を得てから。

## 資料
- `references/AI-Powered_Telecom_Prepaid_Billing_and_Revenue_Assurance_Copilot.pdf`:課題文の英語原文。
- `references/instructor-notes.md`:2026-12-11 の講師説明。生の字幕と照合済み。
- `data/generated` と `data/landing` は git に入れない。`cd simulator && uv run python -m opsim.generate --seed 7` で作る(同じ種からは同じバイト列ができる。元データは `data/raw` の bitext と telco-churn、ミラノは集計済みの `data/derived/milano_pattern.json`)。元データの原本は Azure のストレージ `examplestorage` の `raw` にある。
- ユーザーの理解用に「業務の流れと画面」がある: [業務の流れと画面(プレゼン準備用)](https://example.com/private) 。業務の流れと画面を変えたら、プレゼンの理解補助のスレッドに知らせること。

## 図の見せ方
- 図は Mermaid で書き、Mermaid Live Editor の表示専用ページのリンクを渡す。
- 手順:Mermaid のソースを一時ファイル(`.mmd`)に書く → `python .claude/tools/mermaid_link.py <ファイル>...` で URL を作る → 1図につき1つのリンクを返答に載せる。
- 構成図は `docs/architecture.md` にある。コンポーネントや通り道を変えたとき、測り直したときは、同じ変更の中でこの図も直す。
