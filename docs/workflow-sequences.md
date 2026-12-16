# ワークフローの詳しい図(component と技術)

業務のワークフロー A〜E で、どの component が何を渡すかを並べた図。人の操作と画面の説明は、資料「業務の流れと画面(プレゼン準備用)」(https://example.com/private)にある。

2026-12-16 に develop の 48d62c7 のコードと照合した。component の名前は `docs/architecture.md`、判断の ID(L1、D1、P2 など)は `console/WORKFLOWS.md` と同じ。作りが変わったら、この図も直す。

## A 検知から原因の確定まで

```mermaid
sequenceDiagram
    autonumber
    participant SIM as carrier-simulator (Rust/Python)
    participant IN as file-inbox (SFTP) + file-collector (Python)
    participant MASK as parse-and-mask (Flink)
    participant CHK as revenue-assurance-checks (Flink)
    participant LD as store-loader + incident-builder (Python)
    participant DB as analytics-store (ClickHouse) / case-db (PostgreSQL)
    participant UI as analyst-console (React) / analyst-api (FastAPI)
    participant AG as revenue-assurance-agent (gpt-6.1-sol)
    actor RA as RA analyst
    SIM->>IN: usage・settlement のファイル(SFTP)
    IN->>MASK: raw-queue(Kafka op.*)に1行ずつ
    SIM->>MASK: recharge・log は raw-queue に直接
    MASK->>CHK: 番号を token にして masked-queue(Kafka ra.*)へ
    Note over CHK: 白黒がつく検査 9 種(料金の不一致・未課金・重複・0円課金・連番の抜け・件数の差・仲介の入出・精算・取り込みの拒否)
    CHK->>LD: 外れた記録に finding、窓ごとに alarm(ra.finding / ra.alarm)
    LD->>DB: 記録と finding を analytics-store、alarm を case-db
    LD-->>UI: ファイルごとの格納件数を ra.loaded に(Live の「Stored」)
    Note over LD: 届いている分を入れ終えたときだけ incident-builder を呼ぶ(時計では動かない)
    LD->>DB: alarm を共通点(tariff・service・circle・ne)で incident にまとめ、原因の順位と影響を書く(created_at)
    UI-->>RA: Live に 受け取り→マスク→格納→検出→アラーム→incident が流れる(GET /live/stream)
    RA->>UI: Incidents で New / Over 24h を見て開く(L1)
    RA->>UI: Owner で担当を決める(D5、PUT /incidents/{id}/assignee)
    RA->>UI: Incident detail の Causes・影響・近い時刻の tariff 変更を見る
    RA->>AG: 横の Copilot に聞く(原因と根拠は? 誰がいくら?)
    AG->>DB: 道具で analytics-store / case-db / document-search(Qdrant)を引く
    AG-->>RA: 引用つきの答えと勧め(提案は作らない。ADR 0014)
    opt 装置ごとに分かれていた
        RA->>UI: Merge / Split(D9)
    end
    RA->>UI: Causes の Confirm(D1、PUT /incidents/{id}/confirm)
    UI->>DB: 確定を記録、順位づけへ feedback、苦情の候補を積む(→ ワークフロー D)
```

## B 是正の提案・承認・実行・突き合わせ

```mermaid
sequenceDiagram
    autonumber
    actor RA as RA analyst / Care agent
    participant UI as analyst-console (React) / analyst-api (FastAPI)
    participant DB as case-db (PostgreSQL)
    actor AP as Ops / Finance approver
    participant X as remediation-executor (Python)
    participant V as pii-vault (PostgreSQL, AES-GCM)
    participant OCS as billing-system-stub (OCS)
    participant CRM as crm-stub (FastAPI + SQLite)
    RA->>UI: Propose adjustment(Incident detail)/ Propose credit(Bills)
    UI->>DB: 対象者と額を前もって計算。上限・一括で払い済みの人への二重返金・重ねた保留を止める
    DB-->>AP: Approvals に並ぶ(要対応 → 自分の番 → 他を待つ)
    AP->>UI: Approve / Reject(P2)
    Note over UI,DB: 提案者本人・同じ人の2回目・同じ役割の2人目は断る<br/>単発の補償・精算の保留は1人、一括の補償・料金の巻き戻しは運用と財務の2人
    UI->>DB: 承認がそろったら approved、NOTIFY
    DB-->>X: LISTEN で通知を受ける(再起動時は続きから)
    X->>V: token を番号に戻す(clear zone の中だけ)
    X->>OCS: 500 人ずつ credit / rollback / settlement hold(冪等キーつき)
    X->>DB: 対象ごとに済み・失敗・保留を記録
    X->>OCS: 送った額と OCS の記録を突き合わせ(P3)
    alt 合う
        X->>DB: reconciled。補償ならインシデントを Mitigated、結び付いた苦情を「Credited」に
        X->>CRM: 苦情の状態「credited」(送り箱から)
    else 一部失敗
        DB-->>AP: Needs attention。Retry か Export N failed(P4)
    end
    opt 誤りだった
        RA->>UI: Reverse the whole credit / Request release(P5、P7)
        AP->>UI: 別の承認者が Approve reversal(P6)
        X->>OCS: 取り消し・保留の解除
    end
    RA->>UI: Close incident(D4。是正が済むまでは閉じられない)
```

## C 顧客の問い合わせ(To-Be)

```mermaid
sequenceDiagram
    autonumber
    actor C as 顧客
    participant CRM as crm-stub (FastAPI + SQLite)
    actor K as Care agent
    participant UI as analyst-console Bills (React) / analyst-api (FastAPI)
    participant BA as billing-inquiry-agent (gpt-6-luna → gpt-6.1-sol)
    participant DB as analytics-store (ClickHouse) / case-db (PostgreSQL) / document-search (Qdrant)
    actor AP as Ops / Finance approver
    C->>CRM: 「この請求はおかしい」
    CRM-->>K: チケット(加入者の token)
    K->>UI: Bills を開く(担当外のサークルは理由つきで断られる)
    opt 本人確認(B1)
        K->>UI: 理由を書いて Unmask(30 秒、監査に残る)
    end
    UI->>DB: 期間の利用記録と検知の印(本来の額 / 実際の額)、補償の一覧、結び付いた苦情
    K->>BA: 顧客の言葉を入れて Explain(B2)
    BA->>DB: 記録・タリフ文書の条項を引く
    BA-->>K: 引用つきの説明と勧め(引用の確かめに2回落ちたら強いモデルで答え直す)
    alt 既知の障害の苦情(ワークフロー D)
        UI-->>K: Complaints linked to a known issue に状態と理由
        K-->>C: 「原因は確定し、補償は済みました / 対応中です」
    else この人だけ取りすぎ
        K->>UI: Propose credit(B5。既定は取りすぎの額、自分の上限まで)
        UI->>DB: 一括で払い済みなら止める(別件と明示すれば出せる)
        AP->>UI: Approvals で1人が承認 → ワークフロー B の実行と突き合わせ
        UI-->>K: 補償の状態(済み・額・日付)が Bills に出る
        K-->>C: 最終回答
    end
```

## D 苦情の結び付き(ADR 0012)

```mermaid
sequenceDiagram
    autonumber
    actor C as 顧客
    participant CRM as crm-stub (FastAPI + SQLite)
    participant IN as tariff-complaint-ingest / complaint-intake (Python)
    participant DB as case-db (PostgreSQL)
    actor RA as RA analyst
    participant D as dispute-triage-agent (gpt-6-luna)
    participant X as remediation-executor (Python)
    actor K as Care agent
    C->>CRM: 苦情(「₹199 が2回引かれた」)
    CRM->>IN: 苦情のファイル(landing/complaints)
    IN->>DB: 30 秒ごとに見張り、番号・氏名を token にして保存
    Note over DB: 検知とインシデントは苦情と無関係に進む。この時点では結び付かない
    RA->>DB: Causes の Confirm(ワークフロー A)
    DB->>DB: 影響を受けた加入者 × 障害の最初の記録の日以降 ×(tariff)の苦情を判定待ちに(AI は使わない)
    loop 10 秒ごと
        D->>DB: 確定のあとに届いた苦情も候補に足す
        D->>DB: 判定待ちを拾い、インシデントの要点と本文を 20 件ずつ読む
        D->>DB: この障害の苦情か + 理由の一文(外に出せない値があれば Needs review へ)
    end
    DB->>X: 合うものだけ crm_outbox へ
    X->>CRM: 「cause confirmed」
    Note over DB,X: 補償の突き合わせが済むと「credited」、Withdraw なら「cause withdrawn」(ワークフロー B)
    C->>K: 問い合わせ
    K->>DB: Bills の Complaints linked to a known issue / Explain で状態を見る
    K-->>C: 「原因は確定し、補償は済みました」
```

## E 程度側・運用・監査

```mermaid
flowchart LR
    subgraph sources["見張る材料"]
      ch[("analytics-store<br/>ClickHouse")]
      pg[("case-db<br/>PostgreSQL")]
      prom[("metrics-store<br/>Prometheus")]
      q["masked-queue<br/>Kafka ra.*"]
    end
    agg["baseline-deviation-aggregator<br/>(Python, degree-refresh)"]
    api["analyst-api<br/>(FastAPI)"]
    ch --> agg --> ch
    ch --> api
    pg --> api
    q -- "GET /live/stream" --> api
    api --> dev["Deviations<br/>分析担当: 調べる価値があるか(V1)"]
    api --> ops["Operations<br/>運用: 流れ・収益・苦情・AI の費用(O1–O5)<br/>最初のアラーム → インシデントの秒数(5 分以内)"]
    api --> live["Live<br/>受け取り→マスク→格納→検出→アラーム→incident"]
    api --> aud["Audit<br/>セキュリティ管理: 不審なアクセス・決まりどおりか・改ざん(A1–A3)"]
    prom --> graf["progress-dashboard<br/>(Grafana)"]
    dev -- "同じ特徴のインシデントへ" --> inc["Incident detail<br/>(ワークフロー A)"]
    ops -- "Watch live" --> live
    ops --> inc
```
