# Capstone

## 大原則
実際の FDE 案件として取り組む。設計は「この通信事業者の現場で何が起き、何が要るか」から決める。配点、採点範囲、注入する試験データの内容を、設計を削る理由や「不要」の根拠にしない。

YAGNI の原則に従い、現在の目的に対して必要十分な仕事をする。既存の実装や過去の判断も無条件に維持せず、前提や要求の変化に対する柔軟性を重視する。

場当たり的な対応ではなく、問題を本質から解決できる方法を考える。その場しのぎの継ぎ足しはしない。継ぎ足し継ぎ足しの実装はごみの積み重ねになる。

常にゼロベースで考える。既存の実装や直前の案を前提にせず、目的から組み立て直す。

CLAUDE.md は、本人の承認なしに書き換えない。変える前に、変える文をそのまま見せて承認を得る。

## 返答
返答は常に日本語で書く。途中で英語に切り替えない。

## 並行して作業するとき
- 1つのスレッドは1つの枝で書く。`main` へは各自で取り込んで push してよい。
- 取り込むときは、先に `origin/main` を自分の枝に merge する。衝突したら、相手の変更の意図を消さずに解く。`main` を force push しない。push 済みの枝を rebase しない。

## 資料
- `references/AI-Powered_Telecom_Prepaid_Billing_and_Revenue_Assurance_Copilot.pdf`:課題文の英語原文。
- `references/instructor-notes.md`:2026-12-11 の講師説明。生の字幕と照合済み。
- `data/generated` と `data/landing` は git に入れない。`cd simulator && uv run python -m opsim.generate --seed 7` で作る(同じ種からは同じバイト列ができる。元データは `data/raw` の bitext と telco-churn、ミラノは集計済みの `data/derived/milano_pattern.json`)。元データの原本は Azure のストレージ `examplestorage` の `raw` にある。

## 図の見せ方
- 図は Mermaid で書き、Mermaid Live Editor の表示専用ページを Chrome のタブで開いて見せる。
- 手順:Mermaid のソースを一時ファイル(`.mmd`)に書く → `python .claude/tools/mermaid_link.py <ファイル>...` で URL を作る → Claude in Chrome で1図につき1タブで開く。
