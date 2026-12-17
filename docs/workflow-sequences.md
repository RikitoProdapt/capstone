# Detailed workflow diagrams (components and technology)

_Japanese version below: [日本語](#japanese)_

Diagrams showing, for business workflows A–E, which component passes what. The human actions and screens are described in the document "Business workflows and screens (for presentation prep)" (https://example.com/private).

Checked against the code at develop 48d62c7 on 2026-12-16. Component names follow `docs/architecture.md`, and decision IDs (L1, D1, P2, etc.) match `console/WORKFLOWS.md`. When the implementation changes, update these diagrams too.

## A From detection to confirming the cause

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
    SIM->>IN: usage and settlement files (SFTP)
    IN->>MASK: line by line to raw-queue (Kafka op.*)
    SIM->>MASK: recharge and log go directly to raw-queue
    MASK->>CHK: numbers tokenized, to masked-queue (Kafka ra.*)
    Note over CHK: 9 yes/no checks (rating mismatch, unbilled, duplicate, zero-rated, sequence gap, count difference, mediation in/out, settlement, ingestion rejects)
    CHK->>LD: finding per failing record, alarm per window (ra.finding / ra.alarm)
    LD->>DB: records and findings to analytics-store, alarms to case-db
    LD-->>UI: stored count per file to ra.loaded (Live "Stored")
    Note over LD: calls incident-builder only after loading everything that has arrived (not driven by the clock)
    LD->>DB: groups alarms into incidents by common attributes (tariff, service, circle, ne), writes cause ranking and impact (created_at)
    UI-->>RA: Live shows received→masked→stored→detected→alarm→incident (GET /live/stream)
    RA->>UI: in Incidents, looks at New / Over 24h and opens one (L1)
    RA->>UI: sets the assignee with Owner (D5, PUT /incidents/{id}/assignee)
    RA->>UI: reviews Causes, impact and nearby tariff changes in Incident detail
    RA->>AG: asks the Copilot on the side (cause and evidence? who, how much?)
    AG->>DB: queries analytics-store / case-db / document-search (Qdrant) via tools
    AG-->>RA: answer with citations and a recommendation (does not create proposals; ADR 0014)
    opt split by network element
        RA->>UI: Merge / Split (D9)
    end
    RA->>UI: Confirm in Causes (D1, PUT /incidents/{id}/confirm)
    UI->>DB: records the confirmation, feedback to ranking, queues complaint candidates (→ workflow D)
```

## B Remediation proposal, approval, execution and reconciliation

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
    RA->>UI: Propose adjustment (Incident detail) / Propose credit (Bills)
    UI->>DB: precomputes targets and amounts. Blocks over-limit, double refunds to people already paid in bulk, and stacked holds
    DB-->>AP: listed in Approvals (needs action → my turn → waiting on others)
    AP->>UI: Approve / Reject (P2)
    Note over UI,DB: refuses the proposer, a second approval by the same person, and a second approver with the same role<br/>single credit and settlement hold need 1 person; bulk credit and rating rollback need 2 (Ops and Finance)
    UI->>DB: when approvals are complete, approved, NOTIFY
    DB-->>X: receives the notification via LISTEN (resumes where it left off on restart)
    X->>V: turns tokens back into numbers (only inside the clear zone)
    X->>OCS: credit / rollback / settlement hold in batches of 500 (with idempotency keys)
    X->>DB: records done / failed / held per target
    X->>OCS: reconciles amounts sent against OCS records (P3)
    alt matches
        X->>DB: reconciled. For a credit, incident to Mitigated and linked complaints to "Credited"
        X->>CRM: complaint status "credited" (from the outbox)
    else partial failure
        DB-->>AP: Needs attention. Retry or Export N failed (P4)
    end
    opt it was a mistake
        RA->>UI: Reverse the whole credit / Request release (P5, P7)
        AP->>UI: a different approver does Approve reversal (P6)
        X->>OCS: reversal and release of holds
    end
    RA->>UI: Close incident (D4; cannot close until remediation is done)
```

## C Customer inquiry (To-Be)

```mermaid
sequenceDiagram
    autonumber
    actor C as Customer
    participant CRM as crm-stub (FastAPI + SQLite)
    actor K as Care agent
    participant UI as analyst-console Bills (React) / analyst-api (FastAPI)
    participant BA as billing-inquiry-agent (gpt-6-luna → gpt-6.1-sol)
    participant DB as analytics-store (ClickHouse) / case-db (PostgreSQL) / document-search (Qdrant)
    actor AP as Ops / Finance approver
    C->>CRM: "This charge is wrong"
    CRM-->>K: ticket (subscriber token)
    K->>UI: opens Bills (circles outside their assignment are refused with a reason)
    opt identity check (B1)
        K->>UI: writes a reason and Unmask (30 s, recorded in audit)
    end
    UI->>DB: usage records for the period and detection marks (expected / actual amount), list of credits, linked complaints
    K->>BA: enters the customer's words and Explain (B2)
    BA->>DB: pulls records and tariff document clauses
    BA-->>K: explanation with citations and a recommendation (answers again with the stronger model after 2 citation-check failures)
    alt complaint about a known issue (workflow D)
        UI-->>K: status and reason in Complaints linked to a known issue
        K-->>C: "The cause is confirmed and the credit is done / in progress"
    else only this person was over-charged
        K->>UI: Propose credit (B5; defaults to the over-charged amount, up to their own limit)
        UI->>DB: blocks if already paid in bulk (can be submitted if marked as a separate case)
        AP->>UI: one person approves in Approvals → execution and reconciliation in workflow B
        UI-->>K: credit status (done, amount, date) appears in Bills
        K-->>C: final answer
    end
```

## D Complaint linking (ADR 0012)

```mermaid
sequenceDiagram
    autonumber
    actor C as Customer
    participant CRM as crm-stub (FastAPI + SQLite)
    participant IN as tariff-complaint-ingest / complaint-intake (Python)
    participant DB as case-db (PostgreSQL)
    actor RA as RA analyst
    participant D as dispute-triage-agent (gpt-6-luna)
    participant X as remediation-executor (Python)
    actor K as Care agent
    C->>CRM: complaint ("₹199 was deducted twice")
    CRM->>IN: complaint file (landing/complaints)
    IN->>DB: watches every 30 s, stores with number and name tokenized
    Note over DB: detection and incidents proceed independently of complaints. No linking at this point
    RA->>DB: Confirm in Causes (workflow A)
    DB->>DB: complaints from affected subscribers × on or after the date of the outage's first record × (tariff) queued for judgement (no AI)
    loop every 10 s
        D->>DB: also adds complaints that arrived after confirmation as candidates
        D->>DB: picks up pending items and reads the incident summary and text, 20 at a time
        D->>DB: whether it is a complaint about this outage + a one-sentence reason (to Needs review if it contains values that must not leave)
    end
    DB->>X: only matches to crm_outbox
    X->>CRM: "cause confirmed"
    Note over DB,X: "credited" once credit reconciliation is done, "cause withdrawn" on Withdraw (workflow B)
    C->>K: inquiry
    K->>DB: checks status in Bills' Complaints linked to a known issue / Explain
    K-->>C: "The cause is confirmed and the credit is done"
```

## E Degree side, operations and audit

```mermaid
flowchart LR
    subgraph sources["Data watched"]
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
    api --> dev["Deviations<br/>RA analyst: is it worth investigating (V1)"]
    api --> ops["Operations<br/>Operations: flow, revenue, complaints, AI cost (O1–O5)<br/>seconds from first alarm → incident (within 5 minutes)"]
    api --> live["Live<br/>received→masked→stored→detected→alarm→incident"]
    api --> aud["Audit<br/>Security admin: suspicious access, policy compliance, tampering (A1–A3)"]
    prom --> graf["progress-dashboard<br/>(Grafana)"]
    dev -- "to incidents with the same features" --> inc["Incident detail<br/>(workflow A)"]
    ops -- "Watch live" --> live
    ops --> inc
```

---

<a id="japanese"></a>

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
