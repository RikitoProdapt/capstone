# Capstone

## 大原則
実際の FDE 案件として取り組む。設計は「この通信事業者の現場で何が起き、何が要るか」から決める。配点、採点範囲、注入する試験データの内容を、設計を削る理由や「不要」の根拠にしない。

## 作業の決まり
- `AGENTS.md` に従う。複数のセッションが並行して書く時の決まり(worktree、持ち場、コミット、VM)もそこにある。

## 資料
- `references/AI-Powered_Telecom_Prepaid_Billing_and_Revenue_Assurance_Copilot.pdf`:課題文の英語原文。
- `references/instructor-notes.md`:2026-12-11 の講師説明。生の字幕と照合済み。

## 図の見せ方
- 図は Mermaid で書き、Mermaid Live Editor の表示専用ページを Chrome のタブで開いて見せる。
- 手順:Mermaid のソースを一時ファイル(`.mmd`)に書く → `python .claude/tools/mermaid_link.py <ファイル>...` で URL を作る → Claude in Chrome で1図につき1タブで開く。
